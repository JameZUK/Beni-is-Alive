"""Live video for browsers: GET /api/video.mjpg (multipart/x-mixed-replace MJPEG).

Beni's live-view stream is HEVC (960x720 @ 60, one access unit per message, in-band VPS/SPS/PPS;
re_work/media/NOTES.md). Browsers can't play raw HEVC reliably, and the old live view polled
/api/snapshot.jpg about once a second (each one a fresh ffmpeg decode of the GOP), hence "the frame
rate is awful". Here ONE long-running ffmpeg decodes the stream as it arrives and re-encodes it as MJPEG
at `fps`; every viewer gets the newest JPEG (slow viewers skip frames instead of lagging). An <img> plays
it everywhere, iOS Safari included.

ffmpeg runs with a fixed argument list (no shell). Two threads keep it off the event loop: a writer
(bounded queue; on overflow we drop and resync at the next keyframe, so the link loop never blocks) and
a reader that splits stdout into JPEGs at the EOI marker (FF D9 cannot occur inside entropy-coded data).
ffmpeg starts with the first viewer and stops IDLE_STOP_S after the last one leaves.
"""
from __future__ import annotations

import asyncio
import queue
import subprocess
import threading
import time
from typing import AsyncIterator

from beni import audio

IDLE_STOP_S = 10.0
SRC_FPS = 60                     # live-view stream rate (measured 59.7 fps); raw HEVC carries no timestamps
BOUNDARY = "benimjpegframe"



def reap(proc) -> None:
    """Stop an ffmpeg without blocking the event loop (a slow exit used to stall the gateway, RC heartbeat
    included, for up to 2 s): terminate now, wait and kill in a thread."""
    try:
        proc.terminate()
    except Exception:  # noqa: BLE001
        pass

    def wait():
        try:
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=wait, name="ffmpeg-reap", daemon=True).start()

class LiveVideo:
    def __init__(self, params: dict[int, bytes], fps: int = 30, quality: int = 5, width: int | None = None):
        self.params = params                       # FrameStore.params (VPS/SPS/PPS cache), shared
        self.fps, self.quality, self.width = fps, quality, width
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue(maxsize=240)
        self.need_key = True
        self.latest: bytes | None = None
        self.latest_ns = 0
        self.seq = 0
        self.viewers = 0
        self.loop: asyncio.AbstractEventLoop | None = None
        self._event: asyncio.Event | None = None
        self._stop_handle: asyncio.TimerHandle | None = None
        self.error: str | None = None
        self.stats = {"aus_in": 0, "aus_dropped": 0, "resyncs": 0, "frames_out": 0, "starts": 0}
        self._t_out: list[float] = []

    # ---------------------------------------------------------------- input (event-loop thread)
    def feed(self, data: bytes, keyframe: bool) -> None:
        """FrameStore hook: one HEVC access unit. Never blocks."""
        if self.proc is None:
            return
        if self.need_key:
            if not keyframe:
                return
            self.need_key = False
            ps = b"".join(b"\x00\x00\x00\x01" + self.params[t] for t in (32, 33, 34) if t in self.params)
            data = ps + data                       # harmless if the AU already carries them in-band
        try:
            self.q.put_nowait(data)
            self.stats["aus_in"] += 1
        except queue.Full:                          # ffmpeg is behind: drop and restart at a keyframe
            self.stats["aus_dropped"] += 1
            self.stats["resyncs"] += 1
            self.need_key = True

    # ---------------------------------------------------------------- ffmpeg lifecycle
    def _argv(self, exe: str) -> list[str]:
        vf = "fps=%d" % self.fps + (",scale=%d:-2" % self.width if self.width else "")
        return [exe, "-hide_banner", "-loglevel", "error", "-nostats",
                "-fflags", "nobuffer", "-flags", "low_delay", "-probesize", "65536", "-analyzeduration", "0",
                "-threads", "1", "-f", "hevc", "-framerate", str(SRC_FPS), "-i", "pipe:0",
                "-an", "-vf", vf, "-q:v", str(self.quality), "-f", "mjpeg", "-flush_packets", "1", "pipe:1"]

    def _start(self) -> None:
        if self.proc is not None:
            return
        exe = audio.ffmpeg_path()
        if not exe:
            self.error = "ffmpeg is not installed on the gateway host"
            raise RuntimeError(self.error)
        self.loop = asyncio.get_running_loop()
        self._event = asyncio.Event()
        self.q = queue.Queue(maxsize=240)
        self.need_key, self.error = True, None
        self.proc = subprocess.Popen(self._argv(exe), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0)
        self.stats["starts"] += 1
        proc = self.proc
        self._err_tail = b""
        threading.Thread(target=self._writer, args=(proc,), name="mjpeg-writer", daemon=True).start()
        threading.Thread(target=self._reader, args=(proc,), name="mjpeg-reader", daemon=True).start()
        threading.Thread(target=self._drain_err, args=(proc,), name="mjpeg-stderr", daemon=True).start()

    def _stop(self) -> None:
        proc, self.proc = self.proc, None
        self._stop_handle = None
        if proc is None:
            return
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass
        reap(proc)

    def _drain_err(self, proc: subprocess.Popen) -> None:
        """Read ffmpeg's stderr as it comes, keeping the end: a full stderr pipe (HEVC decode warnings over hours
        of viewing) would block ffmpeg and freeze the live view."""
        while True:
            try:
                chunk = proc.stderr.read(4096)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            self._err_tail = (self._err_tail + chunk)[-600:]

    def _writer(self, proc: subprocess.Popen) -> None:
        q = self.q
        while True:
            data = q.get()
            if data is None or proc.poll() is not None:
                return
            try:
                proc.stdin.write(data)
            except (BrokenPipeError, OSError, ValueError):
                return

    def _reader(self, proc: subprocess.Popen) -> None:
        buf = b""
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                soi = buf.find(b"\xff\xd8")
                if soi < 0:
                    buf = b""
                    break
                eoi = buf.find(b"\xff\xd9", soi + 2)
                if eoi < 0:
                    buf = buf[soi:]
                    break
                frame, buf = buf[soi:eoi + 2], buf[eoi + 2:]
                if self.loop is not None:
                    try:
                        self.loop.call_soon_threadsafe(self._publish, frame)
                    except RuntimeError:               # the loop closed (shutdown) while ffmpeg was exiting
                        return
        try:
            proc.wait(timeout=2)                       # stdout closed: it is exiting; its returncode, please
        except subprocess.TimeoutExpired:
            pass
        err = self._err_tail.decode(errors="replace")[-300:]
        if self.loop is not None and proc.returncode not in (0, -15):
            try:
                self.loop.call_soon_threadsafe(self._died, err)
            except RuntimeError:
                pass

    def _publish(self, frame: bytes) -> None:
        self.latest, self.latest_ns = frame, time.time_ns()
        self.seq += 1
        self.stats["frames_out"] += 1
        now = time.monotonic()
        self._t_out = [t for t in self._t_out if now - t < 2.0] + [now]
        ev, self._event = self._event, asyncio.Event()
        if ev is not None:
            ev.set()

    def _died(self, err: str) -> None:
        self.error = "ffmpeg exited: %s" % (err.strip() or "no message")
        self.proc = None
        if self.viewers:                            # restart for the viewers still watching
            try:
                self._start()
            except RuntimeError:
                pass

    # ---------------------------------------------------------------- viewers
    async def stream(self) -> AsyncIterator[bytes]:
        """multipart/x-mixed-replace body: the newest JPEG each time one is produced."""
        if self._stop_handle is not None:
            self._stop_handle.cancel()
            self._stop_handle = None
        self._start()
        self.viewers += 1
        last = 0
        try:
            while True:
                ev = self._event
                try:
                    await asyncio.wait_for(ev.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue                        # no video right now (Beni idle / reconnecting)
                if self.latest is None or self.seq == last:
                    continue
                last, jpg = self.seq, self.latest
                yield (b"--" + BOUNDARY.encode() + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
        finally:
            self.viewers -= 1
            if self.viewers <= 0 and self.loop is not None:
                self._stop_handle = self.loop.call_later(IDLE_STOP_S, self._stop)

    def running_or_startable(self) -> bool:
        return self.proc is not None or audio.ffmpeg_path() is not None

    def status(self) -> dict:
        now = time.monotonic()
        recent = [t for t in self._t_out if now - t < 2.0]
        return {"running": self.proc is not None, "viewers": self.viewers, "fps_target": self.fps,
                "fps_out": round(len(recent) / 2.0, 1), "quality": self.quality, "error": self.error,
                "latest_age_ms": round((time.time_ns() - self.latest_ns) / 1e6) if self.latest_ns else None,
                **self.stats}


def media_type() -> str:
    return "multipart/x-mixed-replace; boundary=%s" % BOUNDARY



class TsRelay:
    """Beni's native HEVC, stream-copied (~no CPU), in one of two containers:
      - "mpegts" for go2rtc: GET /api/video.ts;
      - "mp4" (fragmented, one fragment per frame) for a browser's own decoder through Media Source Extensions:
        GET /api/video.mp4. The phone's WebView decodes it in hardware (away mode), instead of this gateway
        decoding it in software to MJPEG (~90% of a phone core, live 2026-11-23).
    One ffmpeg per connection; starts at the next keyframe with VPS/SPS/PPS."""

    CONTAINERS = {
        "mpegts": ["-f", "mpegts", "-mpegts_flags", "+resend_headers"],
        # empty_moov: the init segment (with hvcC, from the in-band parameter sets) comes first, then a moof+mdat
        # per frame, so a player starts at once and runs a frame behind.
        "mp4": ["-f", "mp4", "-movflags", "empty_moov+default_base_moof+frag_every_frame"],
    }

    def __init__(self, frames, container: str = "mpegts"):
        if container not in self.CONTAINERS:
            raise ValueError("container must be one of %s" % ", ".join(self.CONTAINERS))
        self.frames = frames                      # beni.snapshot.FrameStore (on_au hook + params cache)
        self.container = container
        self.clients = 0

    async def stream(self) -> AsyncIterator[bytes]:
        exe = audio.ffmpeg_path()
        if not exe:
            raise RuntimeError("ffmpeg is not installed on the gateway host")
        loop = asyncio.get_running_loop()
        out: asyncio.Queue = asyncio.Queue(maxsize=400)
        q: queue.Queue = queue.Queue(maxsize=240)
        state = {"need_key": True}
        argv = [exe, "-hide_banner", "-loglevel", "error", "-fflags", "+genpts+nobuffer", "-flags", "low_delay",
                "-probesize", "65536", "-analyzeduration", "0", "-f", "hevc", "-framerate", str(SRC_FPS),
                "-i", "pipe:0", "-c", "copy", *self.CONTAINERS[self.container],
                "-muxdelay", "0", "-muxpreload", "0", "-flush_packets", "1", "pipe:1"]
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)

        def feed(data: bytes, keyframe: bool):
            if state["need_key"]:
                if not keyframe:
                    return
                state["need_key"] = False
                ps = b"".join(b"\x00\x00\x00\x01" + self.frames.params[t] for t in (32, 33, 34) if t in self.frames.params)
                data = ps + data
            try:
                q.put_nowait(data)
            except queue.Full:
                state["need_key"] = True          # behind: drop and resync at a keyframe

        def writer():
            while True:
                d = q.get()
                if d is None or proc.poll() is not None:
                    return
                try:
                    proc.stdin.write(d)
                except (BrokenPipeError, OSError, ValueError):
                    return

        def reader():
            while True:
                chunk = proc.stdout.read(188 * 64 if self.container == "mpegts" else 65536)
                def put(c=chunk):
                    if not c or out.qsize() < 390:
                        out.put_nowait(c)
                try:
                    loop.call_soon_threadsafe(put)
                except RuntimeError:                  # the event loop is gone (gateway shutting down)
                    return
                if not chunk:
                    return

        self.frames.on_au.append(feed)
        self.clients += 1
        threading.Thread(target=writer, daemon=True, name="ts-writer").start()
        threading.Thread(target=reader, daemon=True, name="ts-reader").start()
        try:
            while True:
                chunk = await out.get()
                if not chunk:
                    return
                yield chunk
        finally:
            self.clients -= 1
            try:
                self.frames.on_au.remove(feed)
            except ValueError:
                pass
            try:
                q.put_nowait(None)
            except queue.Full:
                pass
            reap(proc)
