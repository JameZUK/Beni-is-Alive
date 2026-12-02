"""Snapshots: FrameStore on a real HEVC stream (libx265), the sim test card, the API, and the SPA fallback."""
import asyncio
import os
import shutil
import subprocess
import tempfile
import time

import pytest
from fastapi.testclient import TestClient

from beni import media
from beni.snapshot import FrameStore, SnapshotUnavailable
from server.app import create_app
from server.config import Config

HAS_X265 = bool(shutil.which("ffmpeg")) and "libx265" in subprocess.run(
    ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout if shutil.which("ffmpeg") else False


def _hevc(frames=24, keyint=8):
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                        "-frames:v", str(frames), "-c:v", "libx265", "-x265-params", "keyint=%d:log-level=none" % keyint,
                        "-f", "hevc", "pipe:1"], capture_output=True, check=True)
    return r.stdout


@pytest.mark.skipif(not HAS_X265, reason="ffmpeg with libx265 not installed")
def test_framestore_snapshot_latest_and_key():
    stream = _hevc()
    reasm = media.VideoReassembler()
    aus = reasm.push(stream, None) + reasm.flush()          # NAL mode → access units
    assert len(aus) == 24
    fs = FrameStore()
    for au in aus:                                          # feed as Beni does: 0x07… then 0x05 per AU
        chunks = [au.data[i:i + 1000] for i in range(0, len(au.data), 1000)]
        for j, ch in enumerate(chunks):
            fs.push(ch, 0x07 if j < len(chunks) - 1 else 0x05, time.time_ns())
    st = fs.status()
    keys = [i for i, a in enumerate(aus) if a.keyframe]       # x265 places keyframes itself (scenecut etc.)
    expect_gop = len(aus) - keys[-1]
    assert st["keyframes"] == len(keys) and st["gop_frames"] == expect_gop
    jpg, meta = asyncio.run(fs.snapshot(width=200))       # last GOP starts at a CRA with RASL frames
    assert jpg[:2] == b"\xff\xd8" and meta["gop_frames"] == expect_gop
    key, kmeta = asyncio.run(fs.snapshot(width=None, mode="key"))
    assert key[:2] == b"\xff\xd8" and kmeta["frame_index"] == 0
    dims = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", "-"], input=jpg, capture_output=True, text=False).stdout.decode().strip()
    assert dims == "200,150"


def test_framestore_empty():
    with pytest.raises(SnapshotUnavailable):
        asyncio.run(FrameStore().snapshot())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_sim_snapshot_api_and_spa_fallback():
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, "assets"))
        open(os.path.join(td, "index.html"), "w").write("<!doctype html><title>Beni Local</title>")
        open(os.path.join(td, "sw.js"), "w").write("self.addEventListener('fetch',()=>{})")
        open(os.path.join(td, "assets", "app.js"), "w").write("console.log(1)")
        cfg = Config(); cfg.mode, cfg.web_dist = "sim", td
        with TestClient(create_app(cfg)) as c:
            for _ in range(50):
                if c.get("/api/link").json()["state"] == "ready":
                    break
                time.sleep(0.1)
            r = c.get("/api/snapshot.jpg?width=320")
            assert r.status_code == 200 and r.content[:2] == b"\xff\xd8" and r.headers["x-beni-mode"] == "sim"
            assert c.get("/api/video/status").json()["sim"] is True
            assert "Beni Local" in c.get("/pilot").text                       # client-side route → index.html
            assert c.get("/sw.js").headers["cache-control"] == "no-cache"
            assert "immutable" in c.get("/assets/app.js").headers["cache-control"]
            assert c.get("/api/nope").status_code == 404
            assert c.get("/../../etc/passwd").status_code in (200, 404)        # never escapes dist
            assert "root:" not in c.get("/..%2F..%2Fetc%2Fpasswd").text
