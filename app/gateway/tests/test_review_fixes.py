"""Regression tests for the 2026-11-20 code review fixes."""
import asyncio
import os
import shutil
import subprocess
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from beni import drive as DR
from beni import firmware as F
from beni import gallery as G
from beni import link as L
from beni import mp4audio as M
from beni import nav as N
from beni import odometry as O
from tests.test_firmware import NAME, make_fw, make_zip


def test_firmware_listing_ignores_an_upload_in_progress_and_drops_abandoned_ones(tmp_path):
    fw = F.Firmware(NS(state="off", device={"hardware": "0x3001"}), str(tmp_path), "SN1")
    data = make_zip()
    fw.receive_chunk(NAME, 0, len(data), data[:100])                   # half uploaded
    assert fw.packages() == []                                           # used to raise "bad package name"
    part = tmp_path / "firmware" / (".incoming-" + NAME)
    old = time.time() - F.INCOMING_KEEP_S - 10
    os.utime(part, (old, old))
    fw.packages()
    assert not part.exists()


def test_a_failed_upload_cancels_the_task_on_beni(tmp_path, monkeypatch):
    fw, beni, _ = make_fw(tmp_path, monkeypatch)
    real = beni.http

    def broken(req):
        if req.method == "PATCH":
            return httpx.Response(500)
        return real(req)
    fw._transport = httpx.MockTransport(broken)

    async def run():
        await fw.stage(NAME)
        await fw._task
    asyncio.run(run())
    assert fw.job["phase"] == "failed" and fw.job.get("beni_cleared")
    assert [c for c, _ in beni.controls][-1] == F.CONTROL["cancel"]


def test_cancel_clears_a_failed_task_still_on_beni(tmp_path, monkeypatch):
    fw, beni, _ = make_fw(tmp_path, monkeypatch)
    fw.job = {"id": "u1", "package": NAME, "version": "26.10.28.04", "size": 10, "phase": "failed", "token": "t",
              "log": []}
    beni.task = {"upgradeId": "u1", "state": "RECEIVING", "size": 10}
    asyncio.run(fw.cancel())
    assert fw.job["phase"] == "cancelled" and beni.task["state"] == "CANCELLED"


def test_version_sweep_is_parallel_and_keeps_the_silent_parts(tmp_path, monkeypatch):
    fw, beni, _ = make_fw(tmp_path, monkeypatch)
    inflight, peak = [0], [0]

    async def request(path, data, timeout_ms=8000):
        inflight[0] += 1
        peak[0] = max(peak[0], inflight[0])
        await asyncio.sleep(0)
        inflight[0] -= 1
        if data["receiver"] == 0x0711:
            raise TimeoutError("no reply")
        return await beni.request(path, data)
    fw._request = request

    async def run():
        a, b = await asyncio.gather(fw.refresh_versions(), fw.refresh_versions())
        return a, b
    a, b = asyncio.run(run())
    assert a == b and a["0300"] == "26.10.27.45"
    assert fw.versions_error and "no answer from" in fw.versions_error
    assert 1 < peak[0] <= F.VERSION_PARALLEL


def test_head_look_is_refused_while_firmware_installs():
    d = DR.DriveController()
    d.engage()
    d.blocked = lambda: "a firmware update is installing: wait for it to finish"
    with pytest.raises(DR.DriveError, match="firmware"):
        d.look(0.2)


def test_nav_timers_start_again_when_beni_restarts():
    ns = N.NavSense(NS(drive=None, odometry=None))
    ns._log_path, ns._t_surf, ns._t_ray = "/files/log/sortie_0070/topic/a", 3600.0, 3600.0
    ns._on_tail(b"", NS(_path="/files/log/sortie_0071/topic/a", boot_to_mono=None))
    assert ns._t_surf < 0 and ns._t_ray < 0


def test_places_leave_out_unchanged_obstacles():
    o = O.Odometry()
    o.add_obstacles([(1.0, 1.0), (1.2, 1.0)], "seen")
    full = o.status()
    assert full["obstacles"] and not full["obstacles_unchanged"]
    again = o.status(since_rev=full["obstacles_rev"])
    assert again["obstacles"] is None and again["obstacles_unchanged"]
    assert o.status(trail_points=0)["obstacles"] == []                   # the drive status: no cells at all


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_recording_without_sound_is_told_apart_from_an_unreadable_one(tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10",
                    "-t", "1", "-c:v", "libx264", str(src)], check=True)
    data = src.read_bytes()

    async def fetch(a, b):
        return data[a:b + 1]
    assert asyncio.run(M.extract_adts(fetch, len(data))) == b""         # read the index: no sound track
    assert asyncio.run(M.extract_adts(fetch, 0)) is None                  # size unknown: not remembered


def test_range_read_refuses_a_whole_file_answer():
    def h(req):
        return httpx.Response(200, content=b"x" * 1000)
    ms = G.MediaServer(NS(target={"ip": "10.0.0.50"}), "SN1", transport=httpx.MockTransport(h))
    with pytest.raises(G.GalleryError, match="range read"):
        asyncio.run(ms.read_range("12", 0, 9))


def test_play_with_sound_falls_back_to_the_silent_preview_without_beni():
    from tests.test_api_sim import _client
    with _client() as c:
        r = c.get("/api/gallery/files/12/play?audio=13", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "content"


def _link_cls():
    return next(v for v in vars(L).values() if isinstance(v, type) and hasattr(v, "_fix_clock"))


@pytest.mark.parametrize("skew,sent", [(1.2, False), (30.0, True), (None, True)])
def test_clock_is_only_corrected_when_it_is_really_off(skew, sent):
    o = _link_cls().__new__(_link_cls())
    calls, o._event = [], lambda *a: None

    async def fake_skew():
        return skew

    async def req(path, data, timeout_ms=None):
        calls.append(path)
        return "x", b"", 1.0
    o._clock_skew, o.request = fake_skew, req
    asyncio.run(o._fix_clock(10.0))
    assert (calls == ["time/correction"]) == sent
