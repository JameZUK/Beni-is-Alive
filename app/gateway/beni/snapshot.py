"""Still frames from Beni's live HEVC stream (for the PWA and Claude's beni_look tool).

FrameStore keeps the access units since the last keyframe (one AU = one picture; framing per
re_work/media/NOTES.md). snapshot() decodes that GOP with ffmpeg and returns the newest picture
as JPEG — or only the keyframe (`mode="key"`, cheaper, up to one GOP old, ~1 s at 56 frames/60 fps).
ffmpeg runs with a fixed argument list (no shell); only frame bytes are passed on stdin.
"""
from __future__ import annotations

import asyncio
import subprocess
import time

from beni import audio, media

MAX_GOP_AUS = 600                  # ~10 s at 60 fps; Beni's GOP is ~56 frames
MAX_GOP_BYTES = 40 * 1024 * 1024


class SnapshotUnavailable(RuntimeError):
    pass


class FrameStore:
    def __init__(self):
        self.reasm = media.VideoReassembler()
        self.gop: list[bytes] = []
        self.gop_bytes = 0
        self.last_au_ns = 0
        self.last_key_ns = 0
        self.params: dict[int, bytes] = {}      # latest VPS (32) / SPS (33) / PPS (34) NAL units
        self.stats = {"aus": 0, "keyframes": 0, "dropped_before_key": 0}
        self.on_au: list = []                   # callbacks(data, keyframe): live MJPEG (beni.livevideo)

    def push(self, body: bytes, flags: int | None, t_ns: int | None = None) -> None:
        more = None if flags is None else bool(flags & media.F_MORE)
        for au in self.reasm.push(body, more, t_ns or time.time_ns()):
            self.add_au(au.data, au.keyframe, au.t_ns)

    def add_au(self, data: bytes, keyframe: bool, t_ns: int) -> None:
        self.stats["aus"] += 1
        if keyframe or not self.params:
            for nal in media.split_nals(data):
                t = media.nal_type(nal)
                if t in (32, 33, 34):
                    self.params[t] = nal
        for cb in self.on_au:
            cb(data, keyframe)
        if keyframe:
            self.stats["keyframes"] += 1
            self.gop, self.gop_bytes, self.last_key_ns = [data], len(data), t_ns
        elif self.gop:
            if len(self.gop) >= MAX_GOP_AUS or self.gop_bytes + len(data) > MAX_GOP_BYTES:
                return                     # keep what we have; wait for the next keyframe
            self.gop.append(data)
            self.gop_bytes += len(data)
        else:
            self.stats["dropped_before_key"] += 1
            return
        self.last_au_ns = t_ns

    def status(self) -> dict:
        return {"gop_frames": len(self.gop), "gop_bytes": self.gop_bytes, "last_frame_ns": self.last_au_ns,
                "last_keyframe_ns": self.last_key_ns, **self.stats, "reassembler": dict(self.reasm.stats)}

    async def snapshot(self, width: int | None = 1280, mode: str = "latest", timeout: float = 10.0) -> tuple[bytes, dict]:
        if not self.gop:
            raise SnapshotUnavailable("no keyframe received yet (is Beni streaming video?)")
        gop = self.gop[:1] if mode == "key" else list(self.gop)
        idx = len(gop) - 1
        # Newest DECODABLE picture: after a CRA keyframe, RASL leading pictures (NAL 8/9) reference the
        # previous GOP and are dropped by the decoder, so "frame N-1" may not exist. Scale first (keeps
        # memory small), then reverse and take the first output frame.
        scale = "scale='min(%d,iw)':-2" % int(width) if width else "null"
        vf = scale if mode == "key" else scale + ",reverse"
        # A GOP that starts at a later keyframe may not repeat VPS/SPS/PPS (x265 default; Beni unknown):
        # prepend the latest parameter sets so the decoder can start there.
        first_types = {media.nal_type(n) for n in media.split_nals(gop[0])}
        prefix = b""
        if not {32, 33, 34} <= first_types and all(t in self.params for t in (32, 33, 34)):
            prefix = b"".join(b"\x00\x00\x00\x01" + self.params[t] for t in (32, 33, 34))
        jpg = await run_ffmpeg(["-f", "hevc", "-i", "pipe:0", "-vf", vf, "-frames:v", "1", "-q:v", "3",
                                "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"], prefix + b"".join(gop), timeout)
        ts = self.last_key_ns if mode == "key" else self.last_au_ns
        return jpg, {"mode": mode, "frame_index": idx, "gop_frames": len(self.gop), "frame_ns": ts,
                     "age_ms": int((time.time_ns() - ts) / 1e6)}


def _ffmpeg_blocking(argv: list[str], data: bytes, timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=data, capture_output=True, timeout=timeout, check=False)


async def run_ffmpeg(args: list[str], data: bytes, timeout: float) -> bytes:
    exe = audio.ffmpeg_path()
    if not exe:
        raise SnapshotUnavailable("ffmpeg is not installed on the gateway host")
    argv = [exe, "-hide_banner", "-loglevel", "error", *args]
    try:
        r = await asyncio.to_thread(_ffmpeg_blocking, argv, data, timeout)
    except subprocess.TimeoutExpired:
        raise SnapshotUnavailable("ffmpeg timed out")
    if r.returncode != 0 or not r.stdout.startswith(b"\xff\xd8"):
        raise SnapshotUnavailable("ffmpeg failed: %s" % r.stderr.decode(errors="replace")[-300:])
    return r.stdout


async def test_pattern(width: int | None = 1280, label: str = "Beni simulator") -> tuple[bytes, dict]:
    """Simulator stand-in: an ffmpeg test card (no camera)."""
    w = max(160, min(int(width or 1280), 3840)) // 2 * 2
    h = (w * 9 // 16) // 2 * 2
    jpg = await run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=%dx%d:rate=1" % (w, h),
                            "-frames:v", "1", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"], b"", 10.0)
    return jpg, {"mode": "sim", "frame_ns": time.time_ns(), "age_ms": 0, "label": label}
