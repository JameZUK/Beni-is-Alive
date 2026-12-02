"""LiveVideo: feeds a real HEVC capture through ffmpeg and gets MJPEG frames out (needs ffmpeg)."""
import asyncio
import glob
import os
import shutil

import pytest

from beni import media
from beni.livevideo import LiveVideo
from beni.snapshot import FrameStore

CAPS = sorted(glob.glob(os.path.expanduser("~/.local/share/beni-gateway/captures/media-*.bin")))


def test_multipart_framing_and_idle():
    lv = LiveVideo({})
    assert lv.status()["running"] is False
    lv.feed(b"\x00\x00\x00\x01\x26\x01", True)        # not running: ignored
    assert lv.stats["aus_in"] == 0


@pytest.mark.skipif(not shutil.which("ffmpeg") or not CAPS, reason="needs ffmpeg and a live capture")
def test_live_capture_to_mjpeg():
    async def run():
        fs = FrameStore()
        lv = LiveVideo(fs.params, fps=25)
        fs.on_au.append(lv.feed)
        gen = lv.stream()
        first = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.2)                       # ffmpeg started by the first viewer
        for r in media.iter_records(open(CAPS[-1], "rb")):
            if r.sub == 1:
                fs.push(r.body, r.flags)
        part = await asyncio.wait_for(first, 20)
        await gen.aclose()
        lv._stop()
        return part, lv.status()
    part, st = asyncio.run(run())
    assert part.startswith(b"--benimjpegframe\r\nContent-Type: image/jpeg")
    jpg = part.split(b"\r\n\r\n", 1)[1]
    assert jpg[:2] == b"\xff\xd8" and jpg.rstrip(b"\r\n")[-2:] == b"\xff\xd9"
    assert st["frames_out"] >= 1
