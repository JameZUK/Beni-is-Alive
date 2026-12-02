"""beni.media: offline helpers for Beni's live media streams (pure stdlib).

Everything here comes from static RE of libmondo_native.so (exported symbols, so the native names are
real) and libapp.so (Dart AOT). Evidence and confidence tags are in re_work/media/NOTES.md:
[C] read from disassembly, [I] inferred, [?] open. Short version:

UCP substreams. ucp_rx_thread 0x742c8 picks the callback with `ubfx flags16, #10, #2` [C]
  0 msg   -> native_rx_msg_callback   0x60228  (Java onDataReceived; hb 'a7' -> zenoh, hb 'ae' -> ack only)
  1 video -> native_rx_video_callback 0x60d4c  (HEVC Annex-B access units)
  2 audio -> native_rx_audio_callback 0x613d8  (one raw Opus packet per segment, 48 kHz mono)
  3 dds   -> native_rx_dds_callback   0x609ac  (MZU / zenoh byte stream)
UCP flags byte: bit0 reliable, bit1 MORE ("another segment of this message follows"; ucp_send
0x72c0c clears it on the last segment), bits2-3 substream, bit4 hb [C]. So Beni's video arrives as 0x07
(reliable, more, video) ... 0x05 (reliable, last, video): one message = one access unit.

Capture file written by BeniLink.start_media_capture: records of struct "<BIQ" (B, len, time_ns) + body.
In the current gateway B is the substream (0..3) and the UCP flags are lost. This module also reads an
extended form where B = 0x80 | raw_flags (bit 7 never occurs in a substream number), which keeps
the MORE bit. Passing the flags through UcpEndpoint._deliver -> on_media is a one-line change in
transport/core.py; it is NOT done here. Without the MORE bit, VideoReassembler finds access unit
boundaries by parsing NAL headers (ITU-T H.265 7.4.2.4.4), and the .hevc output is identical either way.

CLI:  python -m beni.media <capture.bin> [-o outdir]  -> video.hevc (+ .timecodes.txt), audio.opus (Ogg)
"""
from __future__ import annotations

import os
import random
import struct
import sys
from dataclasses import dataclass, field
from typing import BinaryIO, Iterable, Iterator

# ============================================================== UCP constants
SUB_MSG, SUB_VIDEO, SUB_AUDIO, SUB_DDS = 0, 1, 2, 3          # [C] callback table 0x33f4b0/b8/c0/c8
SUB_NAMES = {SUB_MSG: "msg", SUB_VIDEO: "video", SUB_AUDIO: "audio", SUB_DDS: "dds"}
F_REL, F_MORE, F_HB = 0x01, 0x02, 0x10                       # [C] ucp_send 0x72ae8..0x72c14, rx 0x74414
FLAGS_VIDEO_MID, FLAGS_VIDEO_LAST = 0x07, 0x05               # live: what Beni sends on substream 1


def flags_substream(flags: int) -> int:
    return (flags >> 2) & 3


# ============================================================== capture file (gateway format)
REC = struct.Struct("<BIQ")                                  # link.py _on_media: sub, len, time_ns
REC_FLAGS_MARK = 0x80                                        # extended record: B = 0x80 | ucp flags


@dataclass
class MediaRecord:
    sub: int
    t_ns: int
    body: bytes
    flags: int | None = None                                 # raw UCP flags byte if the capture kept it

    @property
    def more(self) -> bool | None:
        """True = another segment of the same message follows; None = unknown (legacy capture)."""
        return None if self.flags is None else bool(self.flags & F_MORE)


def write_record(f: BinaryIO, sub: int, body: bytes, t_ns: int, flags: int | None = None) -> None:
    """Write one capture record. flags=None writes the legacy form (B = substream)."""
    if flags is None:
        if not 0 <= sub <= 3:
            raise ValueError("substream must be 0..3")
        b = sub
    else:
        if flags & 0xE0:
            raise ValueError("UCP flags use bits 0..4 only")
        if flags_substream(flags) != sub:
            raise ValueError("flags 0x%02x are substream %d, not %d" % (flags, flags_substream(flags), sub))
        b = REC_FLAGS_MARK | flags
    f.write(REC.pack(b, len(body), t_ns) + body)


def iter_records(src, stats: dict | None = None) -> Iterator[MediaRecord]:
    """Read a capture (path or binary file object). A truncated final record (capture closed while
    writing) is skipped and counted in stats['truncated']."""
    f = open(src, "rb") if isinstance(src, (str, os.PathLike)) else src
    try:
        while True:
            hdr = f.read(REC.size)
            if not hdr:
                return
            if len(hdr) < REC.size:
                _bump(stats, "truncated"); return
            b, n, t_ns = REC.unpack(hdr)
            body = f.read(n)
            if len(body) < n:
                _bump(stats, "truncated"); return
            if b & REC_FLAGS_MARK:
                fl = b & 0x7F
                yield MediaRecord(flags_substream(fl), t_ns, body, fl)
            else:
                yield MediaRecord(b & 3, t_ns, body, None)
    finally:
        if f is not src:
            f.close()


def demux(src) -> dict[int, list[MediaRecord]]:
    """Split a capture by substream: {sub: [records in arrival order]}."""
    out: dict[int, list[MediaRecord]] = {}
    for r in iter_records(src):
        out.setdefault(r.sub, []).append(r)
    return out


def _bump(stats, k, n=1):
    if stats is not None:
        stats[k] = stats.get(k, 0) + n


# ============================================================== HEVC (substream 1)
START4, START3 = b"\x00\x00\x00\x01", b"\x00\x00\x01"
NAL_VPS, NAL_SPS, NAL_PPS, NAL_AUD, NAL_EOS, NAL_EOB, NAL_FD, NAL_SEI_PREFIX, NAL_SEI_SUFFIX = \
    32, 33, 34, 35, 36, 37, 38, 39, 40
APP_KEY_TYPES = (19, 20, 21, 32)          # IDR_W_RADL, IDR_N_LP, CRA_NUT, VPS: mask 0x1_0038_0000 @0x60e88 [C]
MAX_AU = 0x200000                         # 2 MiB: "[VIDEO-QUEUE] frame too large (%d), reset" @0x60e48 [C]


def nal_type(nal: bytes) -> int:
    """NAL type of a NAL unit (bytes start at the 2-byte NAL header, no start code)."""
    return (nal[0] >> 1) & 0x3F


def is_vcl(t: int) -> bool:
    return t < 32


def is_irap(t: int) -> bool:
    return 16 <= t <= 23


def split_nals(data: bytes, four_byte_only: bool = False) -> list[bytes]:
    """Split an Annex-B buffer into NAL units (start codes removed). Bytes before the first start code
    are dropped. four_byte_only=True mirrors NativeH265Decoder::onVideoData 0x66690, which splits only
    on 00 00 00 01 [C]; the default also splits on 3-byte start codes, like ffmpeg."""
    out, starts = [], []
    i, n = 0, len(data)
    while True:
        j = data.find(START3, i)
        if j < 0:
            break
        four = j > 0 and data[j - 1] == 0
        if four or not four_byte_only:
            starts.append((j - 1 if four else j, j + 3))
        i = j + 3
    for k, (s, e) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else n
        nal = data[e:end]
        if not four_byte_only:
            nal = nal.rstrip(b"\x00") if k + 1 < len(starts) else nal   # trailing_zero_8bits
        if nal:
            out.append(nal)
    return out


def app_is_keyframe(frame: bytes) -> bool:
    """Exact mirror of the app's per-frame keyframe test (native_rx_video_callback 0x60e6c..0x60f00) [C]:
    scan for 00 00 00 01 (4-byte start codes only) and report a key frame if a NAL type is 19, 20, 21
    (IDR/CRA) or 32 (VPS)."""
    n = len(frame)
    if n < 6:
        return False
    i = 0
    while i < n - 5:
        if frame[i] == 0 and frame[i + 1] == 0 and frame[i + 2] == 0 and frame[i + 3] == 1:
            t = (frame[i + 4] >> 1) & 0x3F
            if t in APP_KEY_TYPES:
                return True
            i += 5
        else:
            i += 1
    return False


# ---- SPS -> resolution (the app does the same in parseHevcSpsResolution 0x68b14 to detect switches)
def _rbsp(nal: bytes) -> bytes:
    out, zeros = bytearray(), 0
    for b in nal:
        if zeros >= 2 and b == 3:
            zeros = 0
            continue
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


class _Bits:
    def __init__(self, data: bytes):
        self.d, self.p = data, 0

    def u(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.d[self.p >> 3]                       # IndexError on truncated input
            v = (v << 1) | ((byte >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v

    def ue(self) -> int:
        z = 0
        while self.u(1) == 0:
            z += 1
            if z > 31:
                raise ValueError("bad exp-golomb")
        return (1 << z) - 1 + self.u(z)


def parse_sps_resolution(nal: bytes) -> tuple[int, int]:
    """(width, height) after the conformance window, from an SPS NAL (2-byte header included, no
    start code). Raises ValueError on a non-SPS or malformed NAL."""
    if len(nal) < 4 or nal_type(nal) != NAL_SPS:
        raise ValueError("not an SPS NAL")
    try:
        r = _Bits(_rbsp(nal[2:]))
        r.u(4)                                               # sps_video_parameter_set_id
        msl = r.u(3)                                         # sps_max_sub_layers_minus1
        r.u(1)                                               # sps_temporal_id_nesting_flag
        r.u(96)                                              # general profile/tier/level (88 + 8)
        sub_p, sub_l = [], []
        for _ in range(msl):
            sub_p.append(r.u(1)); sub_l.append(r.u(1))
        if msl > 0:
            for _ in range(msl, 8):
                r.u(2)
        for i in range(msl):
            if sub_p[i]:
                r.u(88)
            if sub_l[i]:
                r.u(8)
        r.ue()                                               # sps_seq_parameter_set_id
        chroma = r.ue()
        sep = r.u(1) if chroma == 3 else 0
        w, h = r.ue(), r.ue()
        if r.u(1):                                           # conformance_window_flag
            cl, cr, ct, cb = r.ue(), r.ue(), r.ue(), r.ue()
            cat = 0 if sep else chroma
            sw = 2 if cat in (1, 2) else 1
            sh = 2 if cat == 1 else 1
            w -= sw * (cl + cr)
            h -= sh * (ct + cb)
    except IndexError:
        raise ValueError("truncated SPS") from None
    return w, h


# ---- access-unit reassembly
@dataclass
class AccessUnit:
    data: bytes                     # Annex-B bytes exactly as Beni sent them
    t_ns: int                       # arrival time of the first segment (the app uses the same, as PTS)
    keyframe: bool                  # app rule (app_is_keyframe)
    nal_types: list[int] = field(default_factory=list)
    segments: int = 0


def _au_nal_types(data: bytes) -> list[int]:
    return [nal_type(n) for n in split_nals(data) if len(n) >= 2]


def _first_slice(nal: bytes) -> bool:
    return len(nal) > 2 and bool(nal[2] & 0x80)              # first_slice_segment_in_pic_flag


def _starts_new_au(t: int, nal: bytes) -> bool:
    """NAL types that begin a new access unit when they follow a VCL NAL (H.265 7.4.2.4.4)."""
    if is_vcl(t):
        return _first_slice(nal)
    return t in (NAL_AUD, NAL_VPS, NAL_SPS, NAL_PPS, NAL_SEI_PREFIX) or 41 <= t <= 44 or 48 <= t <= 55


class VideoReassembler:
    """Turns video-substream segment bodies into access units.

    push(body, more, t_ns):
      more is True/False  -> the app's framing [C 0x60e14..0x60ff8]: append to the frame buffer, emit
                             one AU when a segment with MORE clear arrives; drop a frame > 2 MiB.
      more is None        -> legacy capture without flags: AU boundaries come from NAL headers.
    Concatenating every AU's data reproduces the input byte stream (minus anything before the first
    start code in NAL mode)."""

    def __init__(self, max_au: int = MAX_AU):
        self.max_au = max_au
        self.stats = {"segments": 0, "bytes": 0, "aus": 0, "keyframes": 0, "oversize_resets": 0,
                      "junk_bytes": 0}
        self._buf, self._t0, self._nseg = bytearray(), None, 0          # flagged mode
        self._sbuf = bytearray()                                         # NAL mode: unparsed tail
        self._au, self._au_t, self._au_vcl = bytearray(), None, False
        self._seg_times: list[tuple[int, int]] = []                     # (stream offset, t_ns)
        self._soff = 0                                                   # bytes consumed so far

    def push(self, body: bytes, more: bool | None, t_ns: int = 0) -> list[AccessUnit]:
        self.stats["segments"] += 1
        self.stats["bytes"] += len(body)
        if more is None:
            return self._push_nal(body, t_ns)
        if not self._buf:
            self._t0 = t_ns
        if len(self._buf) + len(body) > self.max_au:
            self.stats["oversize_resets"] += 1
            self._buf.clear(); self._nseg = 0
            return []
        self._buf += body
        self._nseg += 1
        if more:
            return []
        au = self._mk(bytes(self._buf), self._t0, self._nseg)
        self._buf.clear(); self._nseg = 0
        return [au]

    def flush(self) -> list[AccessUnit]:
        """Emit what is left (an incomplete flagged frame is dropped, as the app would never queue it)."""
        out = []
        if self._sbuf or self._au:
            self._sbuf += START4                               # sentinel terminates the last NAL
            out = self._drain(final=True)                      # (the sentinel itself is never emitted)
            if self._au:
                out.append(self._mk(bytes(self._au), self._au_t, 0))
                self._au.clear(); self._au_vcl = False
        self._buf.clear(); self._sbuf.clear(); self._nseg = 0
        return out

    # -- NAL mode
    def _push_nal(self, body: bytes, t_ns: int) -> list[AccessUnit]:
        self._seg_times.append((self._soff + len(self._sbuf), t_ns))
        self._sbuf += body
        return self._drain()

    def _drain(self, final: bool = False) -> list[AccessUnit]:
        """Consume complete NALs (start code .. next start code) from the stream buffer. Each chunk is
        kept byte-exact (Beni's own 3/4-byte start codes and trailing zeros)."""
        out, buf = [], self._sbuf
        while True:
            s = buf.find(START3)
            if s < 0:                                          # no start code yet: junk, but keep 3
                drop = len(buf) if final else max(0, len(buf) - 3)   # bytes (one may straddle)
                if drop:
                    self.stats["junk_bytes"] += drop
                    self._consume(drop)
                return out
            b0 = s - 1 if s > 0 and buf[s - 1] == 0 else s     # 4-byte start code begins one earlier
            if b0:                                             # junk before the first start code
                self.stats["junk_bytes"] += b0
                self._consume(b0)
                continue
            sc = 4 if buf[:4] == START4 else 3
            nxt = buf.find(START3, sc)
            if nxt < 0:
                return out                                     # NAL not complete yet
            end = nxt - 1 if nxt - 1 >= sc and buf[nxt - 1] == 0 else nxt
            chunk, start = bytes(buf[:end]), self._soff
            self._consume(end)
            nal = chunk[sc:]
            t = nal_type(nal) if len(nal) >= 2 else -1
            if self._au and self._au_vcl and t >= 0 and _starts_new_au(t, nal):
                out.append(self._mk(bytes(self._au), self._au_t, 0))
                self._au.clear(); self._au_vcl = False
            if not self._au:
                self._au_t = self._time_at(start)
            self._au += chunk
            if t >= 0 and is_vcl(t):
                self._au_vcl = True

    def _consume(self, n: int):
        if n:
            del self._sbuf[:n]
            self._soff += n

    def _time_at(self, off: int) -> int:
        t = 0
        for o, tt in self._seg_times:
            if o <= off:
                t = tt
            else:
                break
        while len(self._seg_times) > 1 and self._seg_times[1][0] <= off:
            self._seg_times.pop(0)
        return t

    def _mk(self, data: bytes, t_ns, nseg) -> AccessUnit:
        key = app_is_keyframe(data)
        self.stats["aus"] += 1
        self.stats["keyframes"] += key
        return AccessUnit(data, t_ns or 0, key, _au_nal_types(data), nseg)


class HevcAnnexBWriter:
    """Writes access units as an Annex-B elementary stream (`ffmpeg -framerate 60 -i x.hevc ...`).
    wait_for_keyframe drops AUs until the first one with an IRAP slice; if that AU has no in-band
    VPS/SPS/PPS, the most recent ones seen are written in front of it (the app instead passes
    VPS+SPS+PPS as csd-0, configureDecoder 0x69ae0). Beni's in-band parameter sets are kept, so
    resolution switches (960x720 <-> 1920x1440 seen live) stay decodable."""

    def __init__(self, f: BinaryIO, wait_for_keyframe: bool = True, timecodes: BinaryIO | None = None):
        self.f, self.wait, self.tc = f, wait_for_keyframe, timecodes
        self.params: dict[int, bytes] = {}
        self.started = not wait_for_keyframe
        self.t0 = None
        self.stats = {"written": 0, "dropped_before_key": 0, "bytes": 0}
        self.resolutions: list[tuple[int, int, int]] = []    # (au index, w, h) on change
        if self.tc:
            self.tc.write(b"# timestamp format v2\n")

    def write(self, au: AccessUnit) -> bool:
        nals = split_nals(au.data)
        types = [nal_type(n) for n in nals if len(n) >= 2]
        for n in nals:
            if len(n) >= 2 and nal_type(n) in (NAL_VPS, NAL_SPS, NAL_PPS):
                self.params[nal_type(n)] = n
                if nal_type(n) == NAL_SPS:
                    try:
                        wh = parse_sps_resolution(n)
                    except ValueError:
                        wh = None
                    if wh and (not self.resolutions or self.resolutions[-1][1:] != wh):
                        self.resolutions.append((self.stats["written"], *wh))
        data = au.data
        if not self.started:
            if not any(is_irap(t) for t in types):
                self.stats["dropped_before_key"] += 1
                return False
            missing = [t for t in (NAL_VPS, NAL_SPS, NAL_PPS) if t not in types and t in self.params]
            data = b"".join(START4 + self.params[t] for t in missing) + data
            s = data.find(START3)                             # strip junk before the first start code
            data = data[s - 1 if s > 0 and data[s - 1] == 0 else max(s, 0):]
            self.started = True
        self.f.write(data)
        if self.tc:
            if self.t0 is None:
                self.t0 = au.t_ns
            self.tc.write(b"%.3f\n" % ((au.t_ns - self.t0) / 1e6))
        self.stats["written"] += 1
        self.stats["bytes"] += len(data)
        return True


def extract_video(capture, out_path: str, timecodes_path: str | None = None,
                  wait_for_keyframe: bool = True) -> dict:
    """capture (gateway format) -> Annex-B .hevc. Returns stats incl. fps estimate and resolutions."""
    re_ = VideoReassembler()
    rd: dict = {}
    with open(out_path, "wb") as f, (open(timecodes_path, "wb") if timecodes_path else _Null()) as tc:
        w = HevcAnnexBWriter(f, wait_for_keyframe, tc if timecodes_path else None)
        times: list[int] = []

        def emit(aus):
            for au in aus:
                w.write(au)
                times.append(au.t_ns)
        for r in iter_records(capture, rd):
            if r.sub == SUB_VIDEO:
                emit(re_.push(r.body, r.more, r.t_ns))
        emit(re_.flush())
    st = {**re_.stats, **w.stats, "truncated": rd.get("truncated", 0),
          "resolutions": [(w_, h_) for _, w_, h_ in w.resolutions]}
    if len(times) > 1 and times[-1] > times[0]:
        st["fps_estimate"] = round((len(times) - 1) / ((times[-1] - times[0]) / 1e9), 2)
    return st


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ============================================================== Opus / Ogg (substream 2)
OPUS_FS, OPUS_CHANNELS, OPUS_FRAME = 48000, 1, 960          # [C] opus_decoder_create(48000,1) 0x6d2d4,
#                                                             opus_decode(...,960,fec) 0x6de08/0x6df1c
OPUS_PRE_SKIP = 312                                          # [I] libopus look-ahead at 48 kHz


def opus_packet_samples(pkt: bytes, fs: int = OPUS_FS) -> int:
    """Samples (per channel, at fs) in one Opus packet, from its TOC (RFC 6716 3.1)."""
    if not pkt:
        raise ValueError("empty Opus packet")
    toc = pkt[0]
    cfg = toc >> 3
    if cfg < 12:                                             # SILK: 10/20/40/60 ms
        per = (fs // 100, fs // 50, fs // 25, fs * 3 // 50)[cfg & 3]
    elif cfg < 16:                                           # hybrid: 10/20 ms
        per = (fs // 100, fs // 50)[cfg & 1]
    else:                                                    # CELT: 2.5/5/10/20 ms
        per = (fs // 400, fs // 200, fs // 100, fs // 50)[cfg & 3]
    code = toc & 3
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        if len(pkt) < 2:
            raise ValueError("code-3 Opus packet without frame count")
        frames = pkt[1] & 0x3F
        if frames == 0:
            raise ValueError("code-3 Opus packet with 0 frames")
    if per * frames > fs * 120 // 1000:
        raise ValueError("Opus packet longer than 120 ms")
    return per * frames


def _crc_table():
    t = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else (c << 1)
        t.append(c & 0xFFFFFFFF)
    return t


_OGG_CRC = _crc_table()


def ogg_crc32(data: bytes) -> int:
    """Ogg page CRC: poly 0x04C11DB7, init 0, not reflected, no final xor (RFC 3533)."""
    c = 0
    for b in data:
        c = ((c << 8) & 0xFFFFFFFF) ^ _OGG_CRC[((c >> 24) ^ b) & 0xFF]
    return c


OGG_CONTINUED, OGG_BOS, OGG_EOS = 0x01, 0x02, 0x04


def ogg_page(serial: int, seqno: int, granule: int, lacing: bytes, body: bytes, header_type: int = 0) -> bytes:
    if len(lacing) > 255:
        raise ValueError("an Ogg page holds at most 255 segments")
    hdr = struct.pack("<4sBBqIIIB", b"OggS", 0, header_type, granule, serial, seqno, 0, len(lacing)) + lacing
    page = bytearray(hdr + body)
    struct.pack_into("<I", page, 22, ogg_crc32(bytes(page)))
    return bytes(page)


def _lacing(n: int) -> bytes:
    return b"\xff" * (n // 255) + bytes([n % 255])


def opus_head(channels: int = OPUS_CHANNELS, pre_skip: int = OPUS_PRE_SKIP, input_rate: int = OPUS_FS,
              gain_q8: int = 0) -> bytes:
    """RFC 7845 5.1 identification header, channel mapping family 0."""
    if not 1 <= channels <= 2:
        raise ValueError("mapping family 0 supports 1 or 2 channels")
    return b"OpusHead" + struct.pack("<BBHIhB", 1, channels, pre_skip, input_rate, gain_q8, 0)


def opus_tags(vendor: str = "beni-gateway media.py", comments: Iterable[str] = ()) -> bytes:
    v = vendor.encode()
    cs = [c.encode() for c in comments]
    return (b"OpusTags" + struct.pack("<I", len(v)) + v + struct.pack("<I", len(cs)) +
            b"".join(struct.pack("<I", len(c)) + c for c in cs))


class OggOpusWriter:
    """Minimal Ogg Opus muxer. Granule positions count 48 kHz samples (pre-skip included)."""

    def __init__(self, f: BinaryIO, channels: int = OPUS_CHANNELS, pre_skip: int = OPUS_PRE_SKIP,
                 input_rate: int = OPUS_FS, serial: int | None = None, comments: Iterable[str] = (),
                 packets_per_page: int = 50):
        self.f = f
        self.serial = random.getrandbits(32) if serial is None else serial & 0xFFFFFFFF
        self.seq, self.granule, self.ppp = 0, 0, packets_per_page
        self._lac, self._body, self._npk = bytearray(), bytearray(), 0   # _npk: packets ending here
        self._cont = False                                   # this page starts mid-packet
        self.stats = {"packets": 0, "pages": 0, "samples": 0, "bad_toc": 0}
        self._header_page(opus_head(channels, pre_skip, input_rate), OGG_BOS)   # must be alone on page 0
        self._header_page(opus_tags(comments=comments), 0)  # audio starts on a fresh page (RFC 7845 3)
        self.closed = False

    def _header_page(self, packet: bytes, header_type: int):
        lac = _lacing(len(packet))
        if len(lac) > 255:
            raise ValueError("header packet too large")
        self.f.write(ogg_page(self.serial, self.seq, 0, lac, packet, header_type))
        self.seq += 1
        self.stats["pages"] += 1

    def write_packet(self, pkt: bytes, samples: int | None = None) -> None:
        if self.closed:
            raise ValueError("writer closed")
        if samples is None:
            try:
                samples = opus_packet_samples(pkt)
            except ValueError:
                self.stats["bad_toc"] += 1
                samples = OPUS_FRAME
        lac = _lacing(len(pkt))
        pos = 0
        while True:                                          # a packet may span pages (255 segs/page)
            room = 255 - len(self._lac)
            take, lac = lac[:room], lac[room:]
            nbytes = sum(take)
            self._lac += take
            self._body += pkt[pos:pos + nbytes]
            pos += nbytes
            if not lac:
                break
            # page full in the middle of this packet: granule = end of the last packet completed on
            # this page, or -1 if none completed here (RFC 3533 6)
            self._flush_page(self.granule if self._npk else -1, final=False, cont_next=True)
        self.granule += samples
        self.stats["samples"] += samples
        self.stats["packets"] += 1
        self._npk += 1
        if self._npk >= self.ppp or len(self._lac) >= 255:
            self._flush_page(self.granule, final=False)

    def _flush_page(self, granule: int, final: bool, cont_next: bool = False):
        if not self._lac and not final:
            return
        ht = (OGG_CONTINUED if self._cont else 0) | (OGG_EOS if final else 0)
        self.f.write(ogg_page(self.serial, self.seq, granule, bytes(self._lac), bytes(self._body), ht))
        self.seq += 1
        self.stats["pages"] += 1
        self._lac.clear(); self._body.clear(); self._npk = 0
        self._cont = cont_next

    def close(self) -> None:
        if not self.closed:
            self._flush_page(self.granule, final=True)
            self.closed = True


def write_lp_packets(f: BinaryIO, packets: Iterable[tuple[int, bytes]]) -> int:
    """Raw fallback: per packet u64le t_ns | u16le len | bytes. Returns the count."""
    n = 0
    for t_ns, p in packets:
        f.write(struct.pack("<QH", t_ns, len(p)) + p)
        n += 1
    return n


def extract_audio(capture, out_path: str, raw: bool = False) -> dict:
    """capture -> Ogg Opus (or raw length-prefixed packets). One substream-2 segment body = one Opus
    packet, as native_audio_player_feed_data passes the body straight to opus_decode [C 0x61518, 0x6df1c].
    Beni sends no sequence numbers: the app detects loss from the arrival gap (35..100 ms -> decode
    with FEC, 0x6ddd4..0x6de08) [C]. Gaps over 35 ms are counted here, not concealed."""
    pk = [(r.t_ns, r.body) for r in iter_records(capture) if r.sub == SUB_AUDIO and r.body]
    gaps = sum(1 for a, b in zip(pk, pk[1:]) if b[0] - a[0] > 35_000_000)
    with open(out_path, "wb") as f:
        if raw:
            return {"packets": write_lp_packets(f, pk), "gaps_over_35ms": gaps}
        w = OggOpusWriter(f)
        for _, p in pk:
            w.write_packet(p)
        w.close()
    return {**w.stats, "gaps_over_35ms": gaps, "seconds": w.stats["samples"] / OPUS_FS}


# ============================================================== RC heartbeat (app -> Beni, 8 bytes)
# Layout [C]: Dart ControlDataPacker 0x6bd538 packs a u64 (0x6bd85c..0x6bd9bc) and stores it LSB first
# (0x6bd9c8..0x6bda14); the Dart decoder 0x6c2e40 and the "[heartbeat] 0x%016x" formatter 0x6c3164
# read it back the same way. Java hands the byte[] to nativeSendHeartBeat 0x62534 -> ucp_send type 0x800
# (hb, substream 0) unchanged.
HB_FIELDS = (                       # name, lsb, width      (Dart decoder names; Java log names in ())
    ("ch0", 0, 11), ("ch1", 11, 11), ("ch2", 22, 11),
    ("ch3", 33, 6), ("roll", 39, 6), ("height", 45, 5),
    ("jump_cmd", 50, 1), ("flip_cmd", 51, 3), ("max_speed", 54, 2), ("nav_flag", 56, 2),
    ("ispause", 58, 1), ("islock", 59, 1),
    ("min_turn_mode", 60, 1),       # Java log "min_turn_mode"; Dart decoder "pitch_input_is_stick" [?]
    ("third_person_mode", 61, 1), ("jump_mode", 62, 1),
    ("no_liveview", 63, 1),         # = NOT videoEnabled (packer 0x6bd848); Java log calls a bit "video_enabled"
)


@dataclass
class RcHeartbeat:
    ch0: int = 1000
    ch1: int = 1000
    ch2: int = 1000
    ch3: int = 31
    roll: int = 31
    height: int = 16
    jump_cmd: int = 0
    flip_cmd: int = 0
    max_speed: int = 0
    nav_flag: int = 0
    ispause: int = 0
    islock: int = 0
    min_turn_mode: int = 0
    third_person_mode: int = 0
    jump_mode: int = 0
    no_liveview: int = 0

    def to_u64(self) -> int:
        v = 0
        for name, lsb, width in HB_FIELDS:
            x = int(getattr(self, name))
            if not 0 <= x < (1 << width):
                raise ValueError("%s=%d does not fit in %d bits" % (name, x, width))
            v |= x << lsb
        return v

    def pack(self) -> bytes:
        """The 8 bytes on the wire (little-endian u64)."""
        return self.to_u64().to_bytes(8, "little")

    @classmethod
    def from_u64(cls, v: int) -> "RcHeartbeat":
        return cls(**{n: (v >> lsb) & ((1 << w) - 1) for n, lsb, w in HB_FIELDS})

    @classmethod
    def unpack(cls, b: bytes) -> "RcHeartbeat":
        if len(b) != 8:
            raise ValueError("数据长度必须为8字节 (heartbeat must be 8 bytes)")
        return cls.from_u64(int.from_bytes(b, "little"))

    def log_hex(self) -> str:
        """Same string the app logs: '0x' + 16 hex digits of the u64."""
        return "0x%016x" % self.to_u64()

    @property
    def video_enabled(self) -> bool:
        return not self.no_liveview


def idle_locked() -> RcHeartbeat:
    """The idle, locked frame from the live sysdump: 0x1a020fbefa1f43e8 (wire e8 43 1f fa be 0f 02 1a)."""
    return RcHeartbeat(nav_flag=2, islock=1, min_turn_mode=1)


def stick_to_channel(x: float) -> int:
    """Stick (-1..1) -> 11-bit channel 0..2000, centre 1000 (0x6bdb78: clamp, *1000+1000, round,
    clamp 0..2000) [C; round() vs floor is I]."""
    return max(0, min(2000, int(round(max(-1.0, min(1.0, float(x))) * 1000 + 1000))))


def stick_to_6bit(x: float) -> int:
    """Stick (-1..1) -> 6-bit channel 0..62, centre 31 (0x6bda60, used for ch3 and roll)."""
    return max(0, min(62, int(round(max(-1.0, min(1.0, float(x))) * 31 + 31))))


def heartbeat_from_controls(sticks=(0.0, 0.0, 0.0, 0.0, 0.0), *, locked: bool = True, paused: bool = False,
                            height: int = 16, flip: int = 0, max_speed: int = 0, nav_flag: int = 0,
                            min_turn: bool = False, third_person: bool = False, jump: bool = False,
                            jump_mode: bool = False, video_enabled: bool = True,
                            ch2_live_when_locked: bool = False) -> RcHeartbeat:
    """Mirror of ControlDataPacker 0x6bd538 [C]. While locked the packer forces the safe pose:
    ch0=ch1=1000, ch2=1000 (unless unpaused and ch2_live_when_locked), ch3=roll=31, max_speed=0,
    flip=0, and jump/third_person/jump_mode=0. sticks = (s0..s4) -> ch0, ch1, ch2, ch3, roll."""
    s = list(sticks) + [0.0] * (5 - len(sticks))
    c0, c1, c2 = (stick_to_channel(v) for v in s[:3])
    c3, rl = stick_to_6bit(s[3]), stick_to_6bit(s[4])
    ms = max(0, min(2, int(max_speed)))
    fl = max(0, min(4, int(flip)))
    if locked:
        c2 = c2 if (not paused and ch2_live_when_locked) else 1000
        c0 = c1 = 1000
        c3 = rl = 31
        ms = fl = 0
    return RcHeartbeat(
        ch0=c0, ch1=c1, ch2=c2, ch3=c3, roll=rl, height=max(0, min(31, int(height))),
        jump_cmd=int(jump and not locked), flip_cmd=fl, max_speed=ms, nav_flag=int(nav_flag) & 3,
        ispause=int(paused), islock=int(locked), min_turn_mode=int(min_turn),
        third_person_mode=int(third_person and not locked), jump_mode=int(jump_mode and not locked),
        no_liveview=int(not video_enabled))


# ============================================================== app -> Beni audio (talk-back)
# Path [C, Dart]: native recorder (Opus 48 kHz mono VOIP, 960-sample frames, FEC on, complexity 10,
# 0x6e438..0x6e4f0) -> JNI onOpusDataCallback([BI)V (opus bytes, seq) -> Java builds an 18-byte header
# -> EventChannel "mondo/audio_recorder_stream" -> Dart 0x7aac24 parses it -> AudioPlaybackData
# (0x7ab078) -> zenoh PUT "app" + "/data/audio/playback_data" (0x7aa4d8, 0x12d69f8 -> 0x6603c0), one-way.
# It does NOT use UCP substream 2: the app only ever calls ucp_send with types 0x000/0x100/0x103/0x800.
TOPIC_PLAYBACK = "app/data/audio/playback_data"
PLAYBACK_DATA_LEN = 960                     # AudioPlaybackDataData.data is a fixed 960-byte buffer [C 0x7ab334]
NATIVE_HDR = struct.Struct("<BIBHIIH")      # Java -> Dart packet header, 18 bytes [C 0x7aaee4..0x7aaf38]


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb_u32(tag: int, v: int) -> bytes:
    return _varint(tag << 3) + _varint(v)


def _pb_bytes(tag: int, b: bytes) -> bytes:
    return _varint((tag << 3) | 2) + _varint(len(b)) + b


def native_recorder_packet(opus: bytes, seq: int, timestamp: int, encoding_type: int = 0,
                           sample_rate: int = OPUS_FS, channels: int = OPUS_CHANNELS,
                           frame_ms: int = 20) -> bytes:
    """The Java -> Dart EventChannel packet: u8 encodingType | u32 sampleRate | u8 channels |
    u16 frameDurationMs | u32 timestamp | u32 seqNumAudio | u16 dataSize | opus (all little-endian)."""
    if len(opus) > PLAYBACK_DATA_LEN:
        raise ValueError("Opus packet > 960 bytes")
    return NATIVE_HDR.pack(encoding_type, sample_rate, channels, frame_ms, timestamp & 0xFFFFFFFF,
                           seq & 0xFFFFFFFF, len(opus)) + opus


def parse_native_recorder_packet(pkt: bytes) -> dict:
    """Inverse of native_recorder_packet, with the Dart checks (len >= 18, dataSize <= 960,
    len >= 18 + dataSize)."""
    if len(pkt) < NATIVE_HDR.size:
        raise ValueError("音频包长度不足: %d" % len(pkt))
    enc, sr, ch, fd, ts, seq, n = NATIVE_HDR.unpack_from(pkt)
    if n > PLAYBACK_DATA_LEN or len(pkt) < NATIVE_HDR.size + n:
        raise ValueError("音频数据长度非法: dataSize=%d packetBytes=%d" % (n, len(pkt)))
    return {"encodingType": enc, "sampleRate": sr, "channels": ch, "frameDurationMs": fd,
            "timestamp": ts, "seqNumAudio": seq, "dataSize": n, "data": pkt[18:18 + n]}


def build_talkback_packet(opus: bytes, seq: int, timestamp: int, header_seq: int | None = None,
                          encoding_type: int = 0, sample_rate: int = OPUS_FS, channels: int = OPUS_CHANNELS,
                          frame_ms: int = 20, pad: bool = True) -> bytes:
    """Plaintext AudioPlaybackData for one Opus packet:
         {1: WireHeader{1: seqNum}, 2: AudioPlaybackDataData{1 encodingType, 2 sampleRate, 3 channels,
          4 frameDurationMs, 5 timestamp, 6 seqNumAudio, 7 dataSize, 8 data[960]}}
    Seal it like any business message and PUT it on TOPIC_PLAYBACK (AAD topic = TOPIC_PLAYBACK), e.g.
        core._put(TOPIC_PLAYBACK, env_sealed(core.chan.seal(plain, topic=aad_suffix(TOPIC_PLAYBACK))))
    pad=True copies the app, which zero-pads data to exactly 960 bytes (dataSize gives the real length).
    encoding_type: LIVE 2026-11-17 Beni plays only encodingType 1 with NO WireHeader and data padded
    to 960 (beni.audio.talkback_packet(header="none")); this helper's seq header variant stays silent.
    header_seq defaults to seq (must be non-zero; the app's data topics use 'none' sequence semantics)."""
    if not opus:
        raise ValueError("empty Opus packet")
    if len(opus) > PLAYBACK_DATA_LEN:
        raise ValueError("Opus packet > 960 bytes")
    hs = (seq if header_seq is None else header_seq) & 0xFFFFFFFF or 1
    data = opus + b"\x00" * (PLAYBACK_DATA_LEN - len(opus)) if pad else opus
    inner = (_pb_u32(1, encoding_type) + _pb_u32(2, sample_rate) + _pb_u32(3, channels) +
             _pb_u32(4, frame_ms) + _pb_u32(5, timestamp & 0xFFFFFFFF) + _pb_u32(6, seq & 0xFFFFFFFF) +
             _pb_u32(7, len(opus)) + _pb_bytes(8, data))
    return _pb_bytes(1, _pb_u32(1, hs)) + _pb_bytes(2, inner)


def audio_op_data(operation_type: int) -> bytes:
    """AudioOpReqData{1: operationType} for '/cmd/audio/op' (req app/cmd/audio/op_req). The app's
    startPlayback sends 0 and the stop path sends 1 (0x12f8e84: operationType = enable ? 0 : 1) [C];
    the meaning is probably 'start/stop Beni's mic uplink on substream 2' [I]."""
    return _pb_u32(1, operation_type)


def speaker_play_data(sound_effect_id: int) -> bytes:
    """SpeakerPlayCmdData{1: soundEffectId} for '/cmd/speaker/play' (req topic app/cmd/speaker/play_cmd,
    rsp device/cmd/speaker/play_rsp{retCode}). Plays a built-in sound effect; carries no audio."""
    return _pb_u32(1, sound_effect_id)


# ============================================================== UCP RTT probe (msg substream)
UCP_PROBE_FRAME = b"UCP:\x05\x01"            # app -> Beni every 30th completed video frame [C 0x7457c..0x745d0]
UCP_PROBE_RTT_REPORT = b"UCP:\x09\x02"       # app -> Beni every 25th received hb, + u32 avg rtt [C 0x74628..]


def ucp_rtt_probe(ts_us: int) -> bytes:
    """10-byte probe body (UCP type 0: unreliable, substream 0, flags 0x00). Beni echoes it; the app
    takes RTT = now_us - ts (ucp_rx_thread 0x74480)."""
    return UCP_PROBE_FRAME + struct.pack("<I", ts_us & 0xFFFFFFFF)


def parse_ucp_probe(body: bytes):
    """-> (kind bytes 4..5, ts_us, extra u32 or None) or None if the body is not a 'UCP:' probe."""
    if len(body) < 10 or body[:4] != b"UCP:":
        return None
    ts = struct.unpack_from("<I", body, 6)[0]
    extra = struct.unpack_from("<I", body, 10)[0] if len(body) >= 14 else None
    return (body[4], body[5]), ts, extra


# ============================================================== CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Split a Beni gateway media capture into .hevc / .opus")
    ap.add_argument("capture")
    ap.add_argument("-o", "--outdir", default=None)
    ap.add_argument("--raw-audio", action="store_true", help="length-prefixed packets instead of Ogg")
    ap.add_argument("--no-wait-key", action="store_true", help="write video from the first byte")
    a = ap.parse_args(argv)
    out = a.outdir or os.path.splitext(a.capture)[0]
    os.makedirs(out, exist_ok=True)
    counts: dict[int, int] = {}
    for r in iter_records(a.capture):
        counts[r.sub] = counts.get(r.sub, 0) + len(r.body)
    print("bytes per substream:", {SUB_NAMES[k]: v for k, v in sorted(counts.items())})
    if counts.get(SUB_VIDEO):
        v = os.path.join(out, "video.hevc")
        st = extract_video(a.capture, v, v + ".timecodes.txt", not a.no_wait_key)
        print("video ->", v, st)
    if counts.get(SUB_AUDIO):
        p = os.path.join(out, "audio.bin" if a.raw_audio else "audio.opus")
        print("audio ->", p, extract_audio(a.capture, p, a.raw_audio))
    return 0


if __name__ == "__main__":
    sys.exit(main())
