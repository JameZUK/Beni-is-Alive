"""beni.media tests: synthetic data only, no device or network.

The references used here are independent of beni.media: a minimal protobuf reader, an Ogg page
parser, a bit-by-bit CRC, an SPS bit writer with emulation-prevention insertion, and the heartbeat
shifts/masks copied from the Dart decoder 0x6c2e40. Optional integration tests run ffmpeg/ffprobe
(libx265 / Ogg Opus) when they are installed. Run them with
    app/gateway/.venv/bin/python -m pytest -q app/gateway/tests/test_media.py"""
import io
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATEWAY = os.path.dirname(HERE)
if GATEWAY not in sys.path:
    sys.path.insert(0, GATEWAY)

from beni import media as m  # noqa: E402

RNG = random.Random(1234)
MSS = 1460


# ------------------------------------------------------------------ synthetic HEVC
def nal(t, n=40, first_slice=True):
    """NAL unit (no start code): 2-byte header + payload of non-zero bytes (so no start-code emulation)."""
    body = bytes(RNG.randrange(1, 256) for _ in range(n))
    if t < 32:                                             # VCL: first_slice_segment_in_pic_flag = bit 7
        body = bytes([(body[0] | 0x80) if first_slice else (body[0] & 0x7F) or 1]) + body[1:]
    return bytes([(t << 1) & 0x7E, 0x01]) + body


def au(*nals, four=True):
    sc = m.START4 if four else m.START3
    return b"".join(sc + x for x in nals)


class BitWriter:
    def __init__(self):
        self.bits = []

    def u(self, v, n):
        self.bits += [(v >> (n - 1 - i)) & 1 for i in range(n)]

    def ue(self, v):
        x = v + 1
        n = x.bit_length()
        self.u(0, n - 1)
        self.u(x, n)

    def rbsp(self):
        bits = self.bits + [1]
        bits += [0] * (-len(bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def add_epb(rbsp):
    out, zeros = bytearray(), 0
    for b in rbsp:
        if zeros >= 2 and b <= 3:
            out.append(3)
            zeros = 0
        out.append(b)
        zeros = zeros + 1 if b == 0 else 0
    return bytes(out)


def make_sps(w, h, crop=None, msl=0, chroma=1):
    bw = BitWriter()
    bw.u(0, 4); bw.u(msl, 3); bw.u(1, 1)
    bw.u(0, 2); bw.u(0, 1); bw.u(1, 5); bw.u(0, 32)       # compat flags all zero -> needs EPB
    bw.u(0b1001, 4); bw.u(0, 43); bw.u(0, 1); bw.u(120, 8)
    for _ in range(msl):
        bw.u(1, 1); bw.u(1, 1)
    if msl:
        for _ in range(msl, 8):
            bw.u(0, 2)
    for _ in range(msl):
        bw.u(0, 88); bw.u(0, 8)
    bw.ue(0); bw.ue(chroma)
    if chroma == 3:
        bw.u(0, 1)
    bw.ue(w); bw.ue(h)
    if crop:
        bw.u(1, 1)
        for c in crop:
            bw.ue(c)
    else:
        bw.u(0, 1)
    bw.ue(0); bw.ue(0); bw.ue(4)                          # bit depths, log2_max_poc_lsb (ignored)
    return bytes([m.NAL_SPS << 1, 0x01]) + add_epb(bw.rbsp())


def fragments(data, mss=MSS):
    return [data[i:i + mss] for i in range(0, len(data), mss)] or [b""]


def gop(n_trail=4, sps=None):
    sps = sps or make_sps(1920, 1440)
    aus = [au(nal(32, 20), sps, nal(34, 8), nal(19, 5000))]
    aus += [au(nal(1, RNG.randrange(200, 4000))) for _ in range(n_trail)]
    return aus


def write_capture(aus, flags=True, audio_every=2):
    """Fragment AUs like Beni (MSS chunks, 0x07 ... 0x05) and interleave audio records."""
    f, t, k = io.BytesIO(), 1_000_000_000, 0
    times = []
    for a in aus:
        frs = fragments(a)
        times.append(t)
        for i, fr in enumerate(frs):
            fl = m.FLAGS_VIDEO_MID if i < len(frs) - 1 else m.FLAGS_VIDEO_LAST
            m.write_record(f, m.SUB_VIDEO, fr, t, fl if flags else None)
            t += 100_000
            k += 1
            if k % audio_every == 0:
                m.write_record(f, m.SUB_AUDIO, b"\xf8", t, 0x0A if flags else None)
        t += 16_000_000
    f.seek(0)
    return f, times


# ------------------------------------------------------------------ independent readers
def pb_read(b):
    out, i = {}, 0

    def varint():
        nonlocal i
        v = s = 0
        while True:
            c = b[i]; i += 1
            v |= (c & 0x7F) << s; s += 7
            if not c & 0x80:
                return v
    while i < len(b):
        key = varint()
        tag, wt = key >> 3, key & 7
        if wt == 0:
            out.setdefault(tag, []).append(varint())
        elif wt == 2:
            n = varint()
            out.setdefault(tag, []).append(b[i:i + n]); i += n
        else:
            raise ValueError("wire type %d" % wt)
    return out


def crc_bitwise(data):
    c = 0
    for byte in data:
        c ^= byte << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if c & 0x80000000 else (c << 1) & 0xFFFFFFFF
    return c


def ogg_pages(blob):
    pages, i = [], 0
    while i < len(blob):
        assert blob[i:i + 4] == b"OggS", "capture pattern at %d" % i
        ver, ht, gran, serial, seq, crc, nseg = struct.unpack_from("<BBqIIIB", blob, i + 4)
        lac = blob[i + 27:i + 27 + nseg]
        n = 27 + nseg + sum(lac)
        page = bytearray(blob[i:i + n])
        page[22:26] = b"\0\0\0\0"
        assert crc_bitwise(bytes(page)) == crc, "page %d CRC" % seq
        pages.append(dict(ver=ver, ht=ht, granule=gran, serial=serial, seq=seq, lacing=lac,
                          body=blob[i + 27 + nseg:i + n]))
        i += n
    return pages


def ogg_packets(pages):
    """-> list of (packet, page index where it ends)."""
    out, cur = [], b""
    for pi, p in enumerate(pages):
        pos = 0
        if not p["ht"] & 1:
            assert cur == b"", "unterminated packet before page %d" % pi
        for v in p["lacing"]:
            cur += p["body"][pos:pos + v]; pos += v
            if v < 255:
                out.append((cur, pi)); cur = b""
    assert cur == b""
    return out


# ================================================================== tests
class TestCapture(unittest.TestCase):
    def test_round_trip_legacy_and_flags(self):
        f = io.BytesIO()
        m.write_record(f, 1, b"abc", 11)
        m.write_record(f, 1, b"defg", 22, flags=0x07)
        m.write_record(f, 2, b"\xf8", 33, flags=0x0A)
        m.write_record(f, 0, b"", 44)
        f.seek(0)
        recs = list(m.iter_records(f))
        self.assertEqual([(r.sub, r.t_ns, r.body, r.flags, r.more) for r in recs],
                         [(1, 11, b"abc", None, None), (1, 22, b"defg", 7, True),
                          (2, 33, b"\xf8", 0x0A, True), (0, 44, b"", None, None)])
        # legacy records are byte-identical to what link.py writes today
        self.assertEqual(f.getvalue()[:16], struct.pack("<BIQ", 1, 3, 11) + b"abc")

    def test_truncated_tail_and_demux(self):
        f = io.BytesIO()
        for i in range(5):
            m.write_record(f, i % 3, bytes([i]) * 10, i)
        blob = f.getvalue()[:-4]
        st = {}
        recs = list(m.iter_records(io.BytesIO(blob), st))
        self.assertEqual(len(recs), 4)
        self.assertEqual(st["truncated"], 1)
        d = m.demux(io.BytesIO(f.getvalue()))
        self.assertEqual({k: len(v) for k, v in d.items()}, {0: 2, 1: 2, 2: 1})

    def test_write_record_validation(self):
        with self.assertRaises(ValueError):
            m.write_record(io.BytesIO(), 2, b"x", 0, flags=0x05)       # 0x05 is substream 1
        with self.assertRaises(ValueError):
            m.write_record(io.BytesIO(), 4, b"x", 0)

    def test_flag_bits(self):
        self.assertEqual(m.flags_substream(0x07), 1)
        self.assertEqual(m.flags_substream(0x05), 1)
        self.assertEqual(m.flags_substream(0x0F), 3)
        self.assertTrue(0x07 & m.F_MORE and not 0x05 & m.F_MORE)


class TestHevc(unittest.TestCase):
    def test_app_keyframe_rule(self):
        self.assertTrue(m.app_is_keyframe(au(nal(19))))
        self.assertTrue(m.app_is_keyframe(au(nal(20))))
        self.assertTrue(m.app_is_keyframe(au(nal(21))))                # CRA
        self.assertTrue(m.app_is_keyframe(au(nal(32, 10), nal(1))))    # VPS counts as key
        self.assertFalse(m.app_is_keyframe(au(nal(1))))
        self.assertFalse(m.app_is_keyframe(au(nal(16))))               # BLA is not in the app's mask
        self.assertFalse(m.app_is_keyframe(au(nal(19), four=False)))   # app only sees 00 00 00 01

    def test_split_nals(self):
        a, b, c = nal(32, 5), nal(33, 7), nal(1, 9)
        data = b"\x12\x34" + m.START4 + a + m.START3 + b + m.START4 + c
        self.assertEqual(m.split_nals(data), [a, b, c])
        self.assertEqual(m.split_nals(data, four_byte_only=True), [a + m.START3 + b, c])

    def test_sps_resolution(self):
        self.assertEqual(m.parse_sps_resolution(make_sps(1920, 1440)), (1920, 1440))
        self.assertEqual(m.parse_sps_resolution(make_sps(960, 720)), (960, 720))
        self.assertEqual(m.parse_sps_resolution(make_sps(1920, 1088, crop=(0, 0, 0, 4))), (1920, 1080))
        self.assertEqual(m.parse_sps_resolution(make_sps(1280, 720, msl=2)), (1280, 720))
        self.assertEqual(m.parse_sps_resolution(make_sps(640, 480, crop=(2, 2, 0, 0), chroma=3)), (636, 480))
        self.assertIn(b"\x00\x00\x03", make_sps(1920, 1440))           # EPB path really exercised
        with self.assertRaises(ValueError):
            m.parse_sps_resolution(nal(34))
        with self.assertRaises(ValueError):
            m.parse_sps_resolution(make_sps(1920, 1440)[:8])

    def _reassemble(self, cap):
        r, out = m.VideoReassembler(), []
        for rec in m.iter_records(cap):
            if rec.sub == m.SUB_VIDEO:
                out += r.push(rec.body, rec.more, rec.t_ns)
        return out + r.flush(), r

    def test_flagged_reassembly_matches_app(self):
        aus = gop(5) + gop(3)
        cap, times = write_capture(aus, flags=True)
        got, r = self._reassemble(cap)
        self.assertEqual([g.data for g in got], aus)
        self.assertEqual([g.t_ns for g in got], times)
        self.assertEqual([g.keyframe for g in got], [m.app_is_keyframe(a) for a in aus])
        self.assertEqual(sum(g.keyframe for g in got), 2)
        self.assertEqual([g.segments for g in got], [len(fragments(a)) for a in aus])
        self.assertEqual(r.stats["aus"], len(aus))

    def test_legacy_reassembly_by_nal_headers(self):
        aus = gop(4) + [au(nal(35, 1), nal(1, 300))] + gop(2)        # AUD-led AU too
        aus.append(au(nal(1, 500), nal(1, 600, first_slice=False)))   # 2-slice picture stays one AU
        cap, times = write_capture(aus, flags=False)
        got, r = self._reassemble(cap)
        self.assertEqual([g.data for g in got], aus)
        self.assertEqual([g.t_ns for g in got], times)
        self.assertEqual(r.stats["junk_bytes"], 0)

    def test_legacy_split_inside_start_code(self):
        aus = gop(2)
        stream = b"".join(aus)
        r, got = m.VideoReassembler(), []
        cut = [0, len(aus[0]) - 1, len(aus[0]) + 2, len(stream)]        # cuts inside 00 00 00 01
        for a, b in zip(cut, cut[1:]):
            got += r.push(stream[a:b], None, a)
        got += r.flush()
        self.assertEqual(b"".join(g.data for g in got), stream)
        self.assertEqual([g.data for g in got], aus)

    def test_oversize_reset(self):
        r = m.VideoReassembler(max_au=3000)
        self.assertEqual(r.push(b"\0" * 2000, True), [])
        self.assertEqual(r.push(b"\0" * 2000, True), [])                # > max: frame dropped
        self.assertEqual(r.stats["oversize_resets"], 1)
        out = r.push(au(nal(1, 50)), False)
        self.assertEqual(len(out), 1)

    def test_writer_waits_for_keyframe_and_prepends_params(self):
        vps, sps, pps = nal(32, 12), make_sps(960, 720), nal(34, 6)
        aus = [au(nal(1, 100)),                                         # mid-GOP: dropped
               au(vps, sps, pps, nal(1, 100)),                          # params but no IRAP: dropped
               au(nal(19, 300)),                                        # IRAP without params
               au(nal(1, 100)),
               au(nal(32, 12), make_sps(1920, 1440), nal(34, 6), nal(19, 300))]
        out, tc = io.BytesIO(), io.BytesIO()
        w = m.HevcAnnexBWriter(out, timecodes=tc)
        for i, a in enumerate(aus):
            w.write(m.AccessUnit(a, 1_000_000 * i, m.app_is_keyframe(a)))
        self.assertEqual(w.stats["dropped_before_key"], 2)
        self.assertEqual(out.getvalue(), au(vps, sps, pps) + aus[2] + aus[3] + aus[4])
        self.assertEqual([wh for _, *wh in w.resolutions], [[960, 720], [1920, 1440]])
        self.assertEqual(tc.getvalue().split(b"\n")[:4], [b"# timestamp format v2", b"0.000", b"1.000", b"2.000"])

    def test_extract_video_file(self):
        aus = gop(6)
        cap, _ = write_capture(aus, flags=True)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.bin")
            with open(p, "wb") as f:
                f.write(cap.getvalue())
            st = m.extract_video(p, os.path.join(d, "v.hevc"), os.path.join(d, "v.tc"))
            with open(os.path.join(d, "v.hevc"), "rb") as f:
                self.assertEqual(f.read(), b"".join(aus))
        self.assertEqual(st["aus"], 7)
        self.assertEqual(st["keyframes"], 1)
        self.assertEqual(st["resolutions"], [(1920, 1440)])
        self.assertAlmostEqual(st["fps_estimate"], 1e9 / (16_000_000 + 100_000 * 2.5), delta=15)


class TestOggOpus(unittest.TestCase):
    def test_crc(self):
        self.assertEqual(m.ogg_crc32(b"123456789"), 0x89A1897F)
        for n in (0, 1, 7, 255, 1000):
            d = bytes(RNG.randrange(256) for _ in range(n))
            self.assertEqual(m.ogg_crc32(d), crc_bitwise(d))

    def test_opus_toc_samples(self):
        self.assertEqual(m.opus_packet_samples(b"\xf8"), 960)              # CELT FB 20 ms, code 0
        self.assertEqual(m.opus_packet_samples(b"\xf9\x00"), 1920)         # code 1: 2 frames
        self.assertEqual(m.opus_packet_samples(b"\xe0"), 120)              # CELT 2.5 ms
        self.assertEqual(m.opus_packet_samples(b"\x0b\x03"), 2880)         # SILK NB 20 ms x3 (code 3)
        self.assertEqual(m.opus_packet_samples(b"\x18"), 2880)             # SILK NB 60 ms
        self.assertEqual(m.opus_packet_samples(b"\x60"), 480)              # hybrid SWB 10 ms (cfg 12)
        self.assertEqual(m.opus_packet_samples(b"\x78"), 960)              # hybrid FB 20 ms (cfg 15)
        with self.assertRaises(ValueError):
            m.opus_packet_samples(b"")
        with self.assertRaises(ValueError):
            m.opus_packet_samples(b"\x1b\x03")                             # 3 x 60 ms > 120 ms

    def _write(self, packets, **kw):
        f = io.BytesIO()
        w = m.OggOpusWriter(f, serial=0x1234ABCD, **kw)
        for p in packets:
            w.write_packet(p)
        w.close()
        return f.getvalue(), w

    def test_pages_headers_granules(self):
        pk = [b"\xf8" + bytes([i]) * (i * 7 % 300) for i in range(120)]
        blob, w = self._write(pk)
        pages = ogg_pages(blob)
        self.assertEqual([p["seq"] for p in pages], list(range(len(pages))))
        self.assertTrue(all(p["serial"] == 0x1234ABCD and p["ver"] == 0 for p in pages))
        self.assertEqual([p["ht"] & 2 for p in pages], [2] + [0] * (len(pages) - 1))
        self.assertEqual([p["ht"] & 4 for p in pages], [0] * (len(pages) - 1) + [4])
        pkts = ogg_packets(pages)
        head, tags = pkts[0][0], pkts[1][0]
        self.assertEqual((pkts[0][1], pkts[1][1]), (0, 1))                 # each header alone on its page
        magic, ver, ch, pre, rate, gain, fam = struct.unpack("<8sBBHIhB", head)
        self.assertEqual((magic, ver, ch, pre, rate, gain, fam), (b"OpusHead", 1, 1, 312, 48000, 0, 0))
        self.assertTrue(tags.startswith(b"OpusTags"))
        self.assertEqual([p for p, _ in pkts[2:]], pk)
        self.assertEqual(pages[0]["granule"], 0)
        self.assertEqual(pages[1]["granule"], 0)
        ends = {}
        for k, (_, pi) in enumerate(pkts[2:]):
            ends[pi] = (k + 1) * 960
        for pi, p in enumerate(pages[2:], 2):
            self.assertEqual(p["granule"], ends.get(pi, -1))
        self.assertEqual(w.stats["samples"], 120 * 960)

    def test_lacing_edge_cases_and_spanning(self):
        pk = [b"\xf8" * 255, b"\xf8" * 510, b"\xf8", b"\xf8" * 140000, b"\xf8" * 3]   # 140000 B spans 3 pages
        blob, _ = self._write(pk, packets_per_page=2)
        pages = ogg_pages(blob)
        self.assertEqual([p for p, _ in ogg_packets(pages)[2:]], pk)
        self.assertTrue(any(p["ht"] & 1 for p in pages))                    # a continued page exists
        self.assertTrue(any(p["granule"] == -1 for p in pages))             # page with no packet end
        self.assertTrue(all(len(p["lacing"]) <= 255 for p in pages))

    def test_extract_audio_and_raw(self):
        f = io.BytesIO()
        for i in range(10):
            m.write_record(f, m.SUB_AUDIO, b"\xf8\x01", i * 20_000_000)
            m.write_record(f, m.SUB_VIDEO, b"\x00\x00\x00\x01\x02\x01", i)
        m.write_record(f, m.SUB_AUDIO, b"\xf8\x02", 400_000_000)           # 200 ms gap
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.bin")
            with open(p, "wb") as g:
                g.write(f.getvalue())
            st = m.extract_audio(p, os.path.join(d, "a.opus"))
            self.assertEqual((st["packets"], st["gaps_over_35ms"]), (11, 1))
            self.assertAlmostEqual(st["seconds"], 0.22)
            st = m.extract_audio(p, os.path.join(d, "a.bin"), raw=True)
            with open(os.path.join(d, "a.bin"), "rb") as g:
                raw = g.read()
        self.assertEqual(st["packets"], 11)
        self.assertEqual(raw[:12], struct.pack("<QH", 0, 2) + b"\xf8\x01")

    @unittest.skipUnless(shutil.which("ffprobe"), "ffprobe not installed")
    def test_ffprobe_reads_ogg_opus(self):
        blob, _ = self._write([b"\xf8"] * 50)                               # 1 s of 20 ms PLC frames
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.opus")
            with open(p, "wb") as f:
                f.write(blob)
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                  "stream=codec_name,channels,sample_rate:format=duration",
                                  "-of", "default=nw=1", p], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("codec_name=opus", out.stdout)
        self.assertIn("channels=1", out.stdout)
        dur = float([x for x in out.stdout.split() if x.startswith("duration=")][0].split("=")[1])
        self.assertAlmostEqual(dur, 1.0 - 312 / 48000, delta=0.03)


def _has_x265():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return False
    r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return "libx265" in r.stdout


class TestHevcFfmpeg(unittest.TestCase):
    @unittest.skipUnless(_has_x265(), "ffmpeg with libx265 not installed")
    def test_real_hevc_through_ucp_framing(self):
        """Encode 24 real HEVC frames, cut them into Beni-style UCP segments (MSS chunks, MORE flag),
        reassemble, and check the output is byte-identical and ffprobe counts every frame."""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "src.hevc")
            r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                                "-frames:v", "24", "-c:v", "libx265", "-x265-params", "keyint=8:log-level=none",
                                "-f", "hevc", src], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(src, "rb") as f:
                stream = f.read()
            ra = m.VideoReassembler()                                       # AU split by NAL headers
            aus = ra.push(stream, None, 0) + ra.flush()
            self.assertEqual(b"".join(a.data for a in aus), stream)
            self.assertEqual(len(aus), 24)
            cap, _ = write_capture([a.data for a in aus], flags=True)
            cp, out = os.path.join(d, "c.bin"), os.path.join(d, "out.hevc")
            with open(cp, "wb") as f:
                f.write(cap.getvalue())
            st = m.extract_video(cp, out)
            with open(out, "rb") as f:
                self.assertEqual(f.read(), stream)
            self.assertEqual(st["resolutions"], [(320, 240)])
            self.assertEqual(st["aus"], 24)
            pr = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_read_frames,width,height", "-of",
                                 "default=nw=1", out], capture_output=True, text=True, timeout=60)
            self.assertIn("nb_read_frames=24", pr.stdout)
            self.assertIn("width=320", pr.stdout)


class TestHeartbeat(unittest.TestCase):
    LOG = 0x1A020FBEFA1F43E8           # "[heartbeat] 0x1a020fbefa1f43e8 {ch0=1000, ...}" (sysdump)

    def dart_decode(self, v):
        """Shifts/masks exactly as in the Dart decoder 0x6c2e40 (independent of HB_FIELDS)."""
        return {"ch0": v & 0x7FF, "ch1": v >> 11 & 0x7FF, "ch2": v >> 22 & 0x7FF, "ch3": v >> 33 & 0x3F,
                "roll": v >> 39 & 0x3F, "height": v >> 45 & 0x1F, "jump_cmd": v >> 50 & 1,
                "flip_cmd": v >> 51 & 7, "max_speed": v >> 54 & 3, "nav_flag": v >> 56 & 3,
                "ispause": v >> 58 & 1, "islock": v >> 59 & 1, "min_turn_mode": v >> 60 & 1,
                "third_person_mode": v >> 61 & 1, "jump_mode": v >> 62 & 1, "no_liveview": v >> 63 & 1}

    def test_idle_locked_value(self):
        hb = m.idle_locked()
        self.assertEqual(hb.to_u64(), self.LOG)
        self.assertEqual(hb.pack(), bytes.fromhex("e8431ffabe0f021a"))
        self.assertEqual(hb.log_hex(), "0x1a020fbefa1f43e8")
        self.assertTrue(hb.video_enabled)

    def test_unpack_matches_sysdump_log(self):
        hb = m.RcHeartbeat.unpack(bytes.fromhex("e8431ffabe0f021a"))
        want = dict(ch0=1000, ch1=1000, ch2=1000, ch3=31, roll=31, height=16, jump_cmd=0, flip_cmd=0,
                    max_speed=0, nav_flag=2, ispause=0, islock=1, min_turn_mode=1, third_person_mode=0)
        for k, v in want.items():
            self.assertEqual(getattr(hb, k), v, k)
        self.assertEqual(vars(hb), self.dart_decode(self.LOG))

    def test_layout_against_dart_decoder(self):
        for _ in range(200):
            v = RNG.getrandbits(64)
            hb = m.RcHeartbeat.from_u64(v)
            self.assertEqual(vars(hb), self.dart_decode(v))
            self.assertEqual(hb.to_u64(), v)
            self.assertEqual(m.RcHeartbeat.unpack(v.to_bytes(8, "little")).pack(), v.to_bytes(8, "little"))

    def test_packer_mirror(self):
        self.assertEqual(m.heartbeat_from_controls(locked=True, nav_flag=2, min_turn=True), m.idle_locked())
        locked = m.heartbeat_from_controls((1, -1, 1, 1, -1), locked=True, max_speed=2, flip=3, jump=True,
                                           third_person=True, jump_mode=True)
        self.assertEqual((locked.ch0, locked.ch1, locked.ch2, locked.ch3, locked.roll), (1000, 1000, 1000, 31, 31))
        self.assertEqual((locked.max_speed, locked.flip_cmd, locked.jump_cmd, locked.third_person_mode,
                          locked.jump_mode), (0, 0, 0, 0, 0))
        live = m.heartbeat_from_controls((1, -1, 0.5, 1, -1), locked=False, max_speed=7, flip=9, jump=True,
                                         height=40, video_enabled=False)
        self.assertEqual((live.ch0, live.ch1, live.ch2, live.ch3, live.roll), (2000, 0, 1500, 62, 0))
        self.assertEqual((live.max_speed, live.flip_cmd, live.jump_cmd, live.height, live.no_liveview),
                         (2, 4, 1, 31, 1))
        ch2 = m.heartbeat_from_controls((0, 0, 1), locked=True, ch2_live_when_locked=True)
        self.assertEqual(ch2.ch2, 2000)

    def test_ranges(self):
        self.assertEqual([m.stick_to_channel(x) for x in (-2, -1, 0, 0.5, 1, 9)], [0, 0, 1000, 1500, 2000, 2000])
        self.assertEqual([m.stick_to_6bit(x) for x in (-1, 0, 1)], [0, 31, 62])
        with self.assertRaises(ValueError):
            m.RcHeartbeat(ch0=2048).pack()
        with self.assertRaises(ValueError):
            m.RcHeartbeat.unpack(b"\0" * 7)


class TestTalkback(unittest.TestCase):
    def test_playback_data_fields(self):
        opus = bytes(range(1, 101))
        plain = m.build_talkback_packet(opus, seq=42, timestamp=123456, encoding_type=1)
        top = pb_read(plain)
        self.assertEqual(pb_read(top[1][0]), {1: [42]})
        d = pb_read(top[2][0])
        self.assertEqual({k: v[0] for k, v in d.items() if k != 8},
                         {1: 1, 2: 48000, 3: 1, 4: 20, 5: 123456, 6: 42, 7: 100})
        self.assertEqual(len(d[8][0]), 960)
        self.assertEqual(d[8][0][:100], opus)
        self.assertEqual(d[8][0][100:], b"\0" * 860)
        d2 = pb_read(pb_read(m.build_talkback_packet(opus, 1, 0, pad=False))[2][0])
        self.assertEqual(d2[8][0], opus)
        self.assertEqual(pb_read(pb_read(m.build_talkback_packet(opus, 0, 0))[1][0]), {1: [1]})  # seq 0 -> 1

    def test_limits(self):
        with self.assertRaises(ValueError):
            m.build_talkback_packet(b"", 1, 0)
        with self.assertRaises(ValueError):
            m.build_talkback_packet(b"x" * 961, 1, 0)

    def test_native_recorder_packet(self):
        p = m.native_recorder_packet(b"\xf8abc", seq=7, timestamp=99)
        self.assertEqual(len(p), 18 + 4)
        self.assertEqual(p[:18], bytes([0]) + struct.pack("<I", 48000) + bytes([1]) + struct.pack("<HIIH", 20, 99, 7, 4))
        d = m.parse_native_recorder_packet(p)
        self.assertEqual((d["seqNumAudio"], d["timestamp"], d["dataSize"], d["data"]), (7, 99, 4, b"\xf8abc"))
        with self.assertRaises(ValueError):
            m.parse_native_recorder_packet(p[:17])
        with self.assertRaises(ValueError):
            m.parse_native_recorder_packet(p[:-1])

    def test_commands(self):
        self.assertEqual(m.audio_op_data(0), b"\x08\x00")
        self.assertEqual(m.audio_op_data(1), b"\x08\x01")
        self.assertEqual(m.speaker_play_data(300), b"\x08\xac\x02")

    def test_rtt_probe(self):
        b = m.ucp_rtt_probe(0x11223344)
        self.assertEqual(b, b"UCP:\x05\x01\x44\x33\x22\x11")
        self.assertEqual(m.parse_ucp_probe(b), ((5, 1), 0x11223344, None))
        self.assertIsNone(m.parse_ucp_probe(b"\xae"))


if __name__ == "__main__":
    unittest.main()
