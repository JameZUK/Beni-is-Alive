"""Two-way audio between browsers and Beni, plus playing any clip through Beni's speaker.

Listen (Beni -> browser): with the intercom on (`audio/op 0`), Beni sends raw Opus (48 kHz mono, 20 ms)
on UCP substream 2 (live-verified 2026-11-17). Packets are wrapped in Ogg pages and piped into ONE
long-running ffmpeg that decodes to s16le 48 kHz mono; the PCM goes to every listener over the binary
WebSocket /api/audio/ws.

Talk / play (browser or clip -> Beni): PCM (or any file / synthesized clip) is encoded by ffmpeg with
libopus (48 kHz mono, 20 ms, VoIP) into Ogg; the Opus packets are sent one-way as AudioPlaybackData on
app/data/audio/playback_data (media.build_talkback_packet; app path in re_work/media/NOTES.md §4). Live
mic packets go out as they are encoded; clips are paced at 20 ms.

ffmpeg always runs with a fixed argument list (no shell). Blocking pipe I/O lives in threads; the event
loop only enqueues (bounded queues: drop rather than stall the link).
"""
from __future__ import annotations

import asyncio
import collections
import os
import queue
import shutil
import struct
import subprocess
import threading
import time
from typing import Callable

from beni import media

TOPIC_PLAYBACK = media.TOPIC_PLAYBACK
PCM_FRAME_BYTES = 960 * 2           # 20 ms of s16le 48 kHz mono
IDLE_OFF_S = 15.0                    # intercom off this long after the last listener / talker / clip
MAX_CLIP_S = 45.0                    # the longest dance track is 40 s (beni/music.py)
LEAD_SILENCE_MS = 300

# Built-in "personality" sounds, synthesized (Beni's own speaker/play only has ids 0 and 1).
# ffmpeg aevalsrc expressions, 48 kHz mono; phase = 2*pi*(f0*t + k*t^2) gives a linear chirp.
SYNTH = {
    "happy":   ("0.5*sin(2*PI*(600*t+4000*t*t))*between(t,0,0.15)"
                "+0.5*sin(2*PI*(900*(t-0.18)+5200*(t-0.18)*(t-0.18)))*between(t,0.18,0.34)", 0.4),
    "sad":     ("0.5*sin(2*PI*(760*t-420*t*t))*lt(t,0.8)*(1-t/0.85)", 0.85),
    "curious": ("0.5*sin(2*PI*(420*t+1100*t*t))*lt(t,0.5)", 0.5),
    "hello":   ("0.5*sin(2*PI*523*t)*between(t,0,0.12)+0.5*sin(2*PI*659*t)*between(t,0.14,0.26)"
                "+0.5*sin(2*PI*784*t)*between(t,0.28,0.48)", 0.5),
    "alert":   ("0.5*sin(2*PI*1250*t)*lt(mod(t,0.2),0.1)*lt(t,0.6)", 0.6),
    "excited": ("0.4*sin(2*PI*1400*t+25*sin(2*PI*11*t))*lt(t,0.7)", 0.7),
    "sleepy":  ("0.4*sin(2*PI*(260*t-60*t*t))*lt(t,1.4)*(1-t/1.5)", 1.5),
    "uh-oh":   ("0.5*sin(2*PI*620*t)*between(t,0,0.16)+0.5*sin(2*PI*440*t)*between(t,0.22,0.5)", 0.5),
    # Earcons for the brain, made to be heard across a room on Beni's small speaker (2026-11-19: the first,
    # 60-70 ms ones were too faint to notice): listen = "I'm listening" (two rising notes), gotit = request
    # received (a quick double), ready = your turn (one clear note), stopped = a heard "stop" (falling).
    "listen":  ("0.7*sin(2*PI*660*t)*between(t,0,0.11)*(1-t/0.13)"
                "+0.7*sin(2*PI*990*t)*between(t,0.12,0.30)*(1-(t-0.12)/0.2)", 0.32),
    "gotit":   ("0.5*sin(2*PI*988*t)*between(t,0,0.08)*(1-t/0.09)"
                "+0.5*sin(2*PI*1319*t)*between(t,0.1,0.2)*(1-(t-0.1)/0.11)", 0.22),
    "ready":   ("0.45*sin(2*PI*1175*t)*lt(t,0.14)*(1-t/0.15)", 0.15),
    "stopped": ("0.6*sin(2*PI*(900*t-1200*t*t))*lt(t,0.3)*(1-t/0.32)", 0.32),
}
EARCONS = ("listen", "gotit", "ready", "stopped")       # not offered as "sounds" in the app


def ffmpeg_path() -> str | None:
    """BENI_FFMPEG if set (the Android app's bundled build), else ffmpeg on PATH."""
    return os.environ.get("BENI_FFMPEG") or shutil.which("ffmpeg")


_ENCODERS: dict[str, bool] = {}


def has_encoder(name: str) -> bool:
    """Whether this ffmpeg has an encoder (the phone's build has no libx264: android/ffmpeg/README.md)."""
    if name not in _ENCODERS:
        try:
            r = subprocess.run([ffmpeg(), "-hide_banner", "-encoders"], capture_output=True, timeout=15, check=False)
            _ENCODERS[name] = (" %s " % name).encode() in r.stdout
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return False                                   # no ffmpeg at all: ask again next time
    return _ENCODERS[name]


def ffmpeg() -> str:
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError("ffmpeg is not installed on the gateway host")
    return exe


# ------------------------------------------------------------------------------------------- Ogg
class OggPacketReader:
    """Incremental Ogg page parser -> Opus packets (skips OpusHead / OpusTags)."""

    def __init__(self):
        self.buf = b""
        self.partial = b""
        self.n = 0

    def feed(self, data: bytes) -> list[bytes]:
        self.buf += data
        out = []
        while True:
            i = self.buf.find(b"OggS")
            if i < 0:
                self.buf = self.buf[-3:]
                return out
            if len(self.buf) < i + 27:
                self.buf = self.buf[i:]
                return out
            nseg = self.buf[i + 26]
            hdr_end = i + 27 + nseg
            if len(self.buf) < hdr_end:
                self.buf = self.buf[i:]
                return out
            lac = self.buf[i + 27:hdr_end]
            body_len = sum(lac)
            if len(self.buf) < hdr_end + body_len:
                self.buf = self.buf[i:]
                return out
            body = self.buf[hdr_end:hdr_end + body_len]
            self.buf = self.buf[hdr_end + body_len:]
            pos = 0
            for seg in lac:
                self.partial += body[pos:pos + seg]
                pos += seg
                if seg < 255:
                    pkt, self.partial = self.partial, b""
                    self.n += 1
                    if not (pkt.startswith(b"OpusHead") or pkt.startswith(b"OpusTags")):
                        out.append(pkt)


def encode_clip(argv_input: list[str], data: bytes | None, timeout: float = 30.0) -> list[bytes]:
    """Any input ffmpeg understands -> list of 20 ms Opus packets (48 kHz mono)."""
    argv = [ffmpeg(), "-hide_banner", "-loglevel", "error", *argv_input, "-t", str(MAX_CLIP_S),
            "-af", "adelay=%d:all=1" % LEAD_SILENCE_MS,   # Beni swallows a clip's first ~100-300 ms
            "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "48000", "-application", "audio",
            "-frame_duration", "20", "-f", "ogg", "pipe:1"]
    r = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, check=False)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: %s" % r.stderr.decode(errors="replace")[-300:])
    return OggPacketReader().feed(r.stdout)


def synth_args(name: str) -> list[str]:
    expr, dur = SYNTH[name]
    return ["-f", "lavfi", "-i", "aevalsrc='%s':s=48000:d=%.2f" % (expr, dur)]   # quoted: commas in expr


# ------------------------------------------------------------------------------------------- bridge
class AudioBridge:
    def __init__(self, send_packet: Callable[[bytes], None], set_intercom: Callable[[bool], "asyncio.Future"]):
        """send_packet(plain): one-way PUT of a wrapped AudioPlaybackData; set_intercom(on): audio/op."""
        self.send_packet, self.set_intercom = send_packet, set_intercom
        self.loop: asyncio.AbstractEventLoop | None = None
        self.listeners: set[asyncio.Queue] = set()
        self.talkers = 0
        self.intercom = False
        self._off_handle: asyncio.TimerHandle | None = None
        self.dec: subprocess.Popen | None = None
        self.dec_q: queue.Queue = queue.Queue(maxsize=200)
        self.enc: subprocess.Popen | None = None
        self.enc_q: queue.Queue = queue.Queue(maxsize=200)
        self.seq = 0
        self.t0 = time.monotonic()
        self.ts = 0                   # AudioPlaybackData.timestamp: +20 per packet, never backwards
        # live talk: encoder output -> jitter buffer -> steady 20 ms pacer (Wi-Fi delivers mic frames in
        # bursts; sending them as they came made talk-through choppy, 2026-11-17)
        self.talk_q: collections.deque = collections.deque()
        self.talk_active = False
        self.talk_task: asyncio.Task | None = None
        self._silence: list[bytes] | None = None
        # LIVE 2026-11-17 format test: first heard as "4 beeps", re-run heard as 5 -> variant 5 with the
        # first beep swallowed the first time (Beni drops a clip's start; clips now lead with silence).
        # Variant 5 = NO WireHeader (the app's publisher sends seq=null on "none"-semantics topics),
        # encodingType 0, data NOT padded (like wifi_connect, Beni rejects zero-padded buffers). Its
        # neighbours each differ in one thing and were silent: padded (2), encodingType 1 (6).
        self.encoding_type = 0
        # Packet-shape variants for the playback format test. The app's generic publisher passes seq=null
        # for "none"-semantics topics like playback_data (0x12d6a68), so the header may carry no seqNum.
        self.header = "none"          # "seq" | "empty" (WireHeader{}) | "none" (no field 1)
        self.pad = False              # True = zero-pad data to 960 (silent on Beni)
        self.playing: str | None = None
        self.busy_until = 0.0              # a sound playing on the robot itself (audio/play_file) until then
        self.stats = {"beni_opus_in": 0, "pcm_out": 0, "pcm_in": 0, "opus_to_beni": 0, "dropped": 0,
                      "clips": 0}

    # ---------------------------------------------------------------- intercom (audio/op)
    async def _ensure_intercom(self):
        if self._off_handle is not None:
            self._off_handle.cancel()
            self._off_handle = None
        if not self.intercom:
            await self.set_intercom(True)
            self.intercom = True

    def _maybe_off(self):
        if self.listeners or self.talkers or self.playing or self.loop is None:
            return
        if self._off_handle is None:
            self._off_handle = self.loop.call_later(IDLE_OFF_S, lambda: asyncio.ensure_future(self._off()))

    async def _off(self):
        self._off_handle = None
        if self.listeners or self.talkers or self.playing:
            return
        self._stop_decoder()
        self._stop_encoder()
        if self.talk_task is not None:
            self.talk_task.cancel()
            self.talk_task = None
        self.talk_q.clear()
        if self.intercom:
            self.intercom = False
            try:
                await self.set_intercom(False)
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- listen: Beni -> browsers
    def on_beni_opus(self, pkt: bytes):
        """link hook: one Opus packet from UCP substream 2."""
        self.stats["beni_opus_in"] += 1
        if self.dec is None or not pkt:
            return
        try:
            self.dec_w.write_packet(pkt)
        except Exception:  # noqa: BLE001
            self.stats["dropped"] += 1

    def _start_decoder(self):
        if self.dec is not None:
            return
        argv = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
                "-probesize", "4096", "-analyzeduration", "0", "-f", "ogg", "-i", "pipe:0",
                "-f", "s16le", "-ar", "48000", "-ac", "1", "pipe:1"]
        self.dec = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, bufsize=0)
        self.dec_q = queue.Queue(maxsize=200)
        q = self.dec_q

        class _QFile:                                       # OggOpusWriter -> queue (never blocks)
            def write(_, b):
                try:
                    q.put_nowait(bytes(b))
                except queue.Full:
                    self.stats["dropped"] += 1

        self.dec_w = media.OggOpusWriter(_QFile(), packets_per_page=1)
        proc = self.dec
        threading.Thread(target=self._pipe_writer, args=(proc, q), daemon=True, name="aud-dec-w").start()
        threading.Thread(target=self._dec_reader, args=(proc,), daemon=True, name="aud-dec-r").start()

    def _stop_decoder(self):
        proc, self.dec = self.dec, None
        if proc is not None:
            self._kill(proc, self.dec_q)

    def _dec_reader(self, proc):
        while True:
            pcm = proc.stdout.read(PCM_FRAME_BYTES)
            if not pcm:
                return
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self._fanout, pcm)

    def _fanout(self, pcm: bytes):
        self.stats["pcm_out"] += 1
        for q in list(self.listeners):
            if q.qsize() > 25:                               # >0.5 s behind: drop for that listener
                continue
            q.put_nowait(pcm)

    async def listen(self) -> asyncio.Queue:
        self.loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        self.listeners.add(q)
        try:
            await self._ensure_intercom()
        except BaseException:                          # audio/op failed: don't leave a listener behind (it
            self.unlisten(q)                           # would keep Beni's mic streaming for good)
            raise
        self._start_decoder()
        return q

    def unlisten(self, q: asyncio.Queue):
        self.listeners.discard(q)
        if not self.listeners:
            self._stop_decoder()
        self._maybe_off()

    # ---------------------------------------------------------------- talk: browser mic -> Beni
    async def talk_start(self):
        """Start (or resume) talking. The encoder and pacer stay up for the whole intercom session, so a
        push-to-talk press costs nothing; each burst leads with 300 ms of silence because Beni swallows
        the start of a burst."""
        self.loop = asyncio.get_running_loop()
        self.talkers += 1
        await self._ensure_intercom()
        if self._silence is None:
            self._silence = await asyncio.to_thread(
                encode_clip, ["-f", "lavfi", "-i", "aevalsrc='0':s=48000:d=0.01"], None)
        self._start_encoder()
        if self.talk_task is None or self.talk_task.done():
            self.talk_task = self.loop.create_task(self._talk_pacer(), name="talk-pacer")
        if not self.talk_active:
            self.talk_q.extend(self._silence)
        self.talk_active = True

    def _start_encoder(self):
        if self.enc is None:
            argv = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", "48000", "-ac", "1",
                    "-i", "pipe:0", "-c:a", "libopus", "-b:a", "32000", "-application", "voip",
                    "-frame_duration", "20", "-f", "ogg", "-page_duration", "20000", "-flush_packets", "1",
                    "pipe:1"]
            self.enc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0)
            self.enc_q = queue.Queue(maxsize=200)
            proc = self.enc
            threading.Thread(target=self._pipe_writer, args=(proc, self.enc_q), daemon=True, name="aud-enc-w").start()
            threading.Thread(target=self._enc_reader, args=(proc,), daemon=True, name="aud-enc-r").start()

    def talk_pcm(self, pcm: bytes, force: bool = False):
        if self.enc is None or not (self.talk_active or force):
            return
        self.stats["pcm_in"] += 1
        try:
            self.enc_q.put_nowait(pcm)
        except queue.Full:
            self.stats["dropped"] += 1

    def talk_stop(self):
        self.talkers = max(0, self.talkers - 1)
        if not self.talkers:
            self.talk_active = False
            for _ in range(3):                         # flush the encoder's last frame + lookahead
                self.talk_pcm(b"\x00" * PCM_FRAME_BYTES, force=True)
        self._maybe_off()

    def _talk_enqueue(self, pkt: bytes):
        self.talk_q.append(pkt)
        while len(self.talk_q) > 15:                   # > 300 ms behind: drop the oldest
            self.talk_q.popleft()
            self.stats["dropped"] += 1

    async def _talk_pacer(self):
        """Send queued talk packets at a steady 20 ms. Pre-buffer 3 packets (60 ms) before (re)starting."""
        next_t = None
        while True:
            if not self.talk_q:
                next_t = None                          # underrun: pre-buffer again
                await asyncio.sleep(0.005)
                continue
            if next_t is None:
                if len(self.talk_q) < 3 and self.talk_active:
                    await asyncio.sleep(0.005)
                    continue
                next_t = time.monotonic()
            delay = next_t - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._send_opus(self.talk_q.popleft())
            next_t += 0.02
            if time.monotonic() - next_t > 0.1:       # event loop stalled: resync, don't burst
                next_t = time.monotonic()

    def _stop_encoder(self):
        proc, self.enc = self.enc, None
        if proc is not None:
            self._kill(proc, self.enc_q)

    def _enc_reader(self, proc):
        rd = OggPacketReader()
        while True:
            data = proc.stdout.read(4096)
            if not data:
                return
            for pkt in rd.feed(data):
                if self.loop is not None:
                    self.loop.call_soon_threadsafe(self._talk_enqueue, pkt)

    # ---------------------------------------------------------------- clips
    async def play_clip(self, packets: list[bytes], name: str):
        """Send pre-encoded 20 ms Opus packets paced in real time (3 packets of lead)."""
        if self.playing:
            raise RuntimeError("already playing %s" % self.playing)
        self.loop = asyncio.get_running_loop()
        self.playing = name
        self._cancel_clip = False
        try:
            await self._ensure_intercom()
            t0 = time.monotonic()
            for i, pkt in enumerate(packets):
                if self._cancel_clip:                 # the Stop button (Brain.stop): cut it off now
                    break
                delay = t0 + (i - 3) * 0.02 - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                self._send_opus(pkt)
            self.stats["clips"] += 1
        finally:
            self.playing = None
            self._maybe_off()

    def cancel_clip(self):
        """Stop the clip that is playing (it ends within one 20 ms packet)."""
        if self.playing:
            self._cancel_clip = True

    # ---------------------------------------------------------------- shared
    def _send_opus(self, pkt: bytes):
        if not pkt or len(pkt) > media.PLAYBACK_DATA_LEN:
            return
        self.seq = (self.seq + 1) & 0xFFFFFFFF or 1
        self.ts = max(self.ts + 20, int((time.monotonic() - self.t0) * 1000))
        ts = self.ts & 0xFFFFFFFF
        try:
            self.send_packet(talkback_packet(pkt, self.seq, ts, self.encoding_type, self.header, self.pad))
            self.stats["opus_to_beni"] += 1
        except Exception:  # noqa: BLE001 — link down etc.
            self.stats["dropped"] += 1

    @staticmethod
    def _pipe_writer(proc, q):
        while True:
            b = q.get()
            if b is None or proc.poll() is not None:
                return
            try:
                proc.stdin.write(b)
            except (BrokenPipeError, OSError, ValueError):
                return

    @staticmethod
    def _kill(proc, q):
        try:
            q.put_nowait(None)
        except queue.Full:
            pass
        from beni.livevideo import reap
        reap(proc)

    def status(self) -> dict:
        return {"intercom": self.intercom, "listeners": len(self.listeners), "talkers": self.talkers,
                "playing": self.playing, "encoding_type": self.encoding_type, "header": self.header,
                "pad": self.pad, "sounds": sorted(k for k in SYNTH if k not in EARCONS),
                "decoder": self.dec is not None, "encoder": self.enc is not None,
                "talk_queue": len(self.talk_q), **self.stats}


def talkback_packet(opus: bytes, seq: int, ts: int, encoding_type: int, header: str, pad: bool) -> bytes:
    """AudioPlaybackData {1: WireHeader, 2: AudioPlaybackDataData} with a selectable header shape."""
    data = opus + b"\x00" * (media.PLAYBACK_DATA_LEN - len(opus)) if pad else opus
    inner = (media._pb_u32(1, encoding_type) + media._pb_u32(2, media.OPUS_FS) + media._pb_u32(3, 1) +
             media._pb_u32(4, 20) + media._pb_u32(5, ts) + media._pb_u32(6, seq) + media._pb_u32(7, len(opus)) +
             media._pb_bytes(8, data))
    hdr = {"seq": media._pb_bytes(1, media._pb_u32(1, seq or 1)), "empty": media._pb_bytes(1, b""),
           "none": b""}[header]
    return hdr + media._pb_bytes(2, inner)


# Playback format variants (A..I = index 0..8). Each is played on its own from the app so the listener
# only has to say heard / not heard (counting beeps proved error-prone: Beni drops a clip's start).
FORMAT_VARIANTS = [
    {"header": "seq", "encoding_type": 0, "pad": True},      # 1 beep  (what we sent first; silent)
    {"header": "none", "encoding_type": 0, "pad": True},     # 2
    {"header": "empty", "encoding_type": 0, "pad": True},    # 3
    {"header": "none", "encoding_type": 1, "pad": True},     # 4
    {"header": "none", "encoding_type": 0, "pad": False},    # 5  <- heard (re-run); default now
    {"header": "none", "encoding_type": 1, "pad": False},    # 6
    {"header": "seq", "encoding_type": 1, "pad": False},     # 7
    {"header": "none", "encoding_type": 2, "pad": True},     # 8
    {"header": "none", "encoding_type": 3, "pad": True},     # 9
]


def beeps_args(n: int) -> list[str]:
    """n short 880 Hz beeps (0.12 s on, 0.18 s off)."""
    dur = 0.3 * n + 0.1
    return ["-f", "lavfi", "-i",
            "aevalsrc='0.6*sin(2*PI*880*t)*lt(mod(t,0.3),0.12)*lt(t,%.2f)':s=48000:d=%.2f" % (0.3 * n, dur)]


def pcm_level(pcm: bytes) -> float:
    """RMS of s16le PCM, 0..1 (for level meters)."""
    n = len(pcm) // 2
    if not n:
        return 0.0
    vals = struct.unpack("<%dh" % n, pcm[:n * 2])
    return (sum(v * v for v in vals) / n) ** 0.5 / 32768.0
