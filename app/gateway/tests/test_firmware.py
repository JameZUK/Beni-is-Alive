"""Firmware (beni/firmware.py): package library, plan, browser upload, and the staged install against a fake Beni
(control commands) and a mock of its update service's HTTPS (:8085)."""
import asyncio
import io
import json
import zipfile
from types import SimpleNamespace as NS

import httpx
import pytest

from beni import drive as DR
from beni import firmware as F

CFG = """[package]
version = '26.10.28.04'
package_id = 'upgrade_20261028_26102804'

[[firmwares]]
part = '0300'
device_type = 'X5'
"""
NAME = "V26.10.28.04_0x3001_lz100-PRE-20260601-001_1GB.96a061.zip"


def make_zip(parts=None) -> bytes:
    parts = parts or {"0300": "26.10.27.45", "0701": "26.10.19.52", "0702": "26.10.19.52", "0200": "26.09.12.77"}
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for p, v in parts.items():
            z.writestr("lz110_%s_V%s_20261028.mass.fw.plain.unsign" % (p, v), b"x" * 64)
        z.writestr("lz110_0000_V26.10.28.04_20261028.mass.cfg.plain.unsign", CFG)
    return b.getvalue()


def vhex(v: str | None) -> str:
    return bytes(reversed([int(x) for x in v.split(".")])).hex() if v else "00000000"


def test_versions_and_package_and_plan(tmp_path):
    assert F.fmt_version("3412091a") == "26.09.18.52" and F.fmt_version("00000000") is None
    assert F.fmt_version("13000000") == "00.00.00.19"
    p = tmp_path / NAME
    p.write_bytes(make_zip())
    pkg = F.read_package(str(p))
    assert pkg["version"] == "26.10.28.04" and pkg["board"] == "0x3001" and pkg["parts"]["0701"] == "26.10.19.52"
    e = {x["part"]: x for x in pkg["details"]["entries"]}
    assert e["0701"]["built"] == "2026-10-28" and e["0701"]["plain"] and not e["0701"]["signed"]
    newer = dict(pkg, parts={**pkg["parts"], "0300": "26.11.18.01"})
    assert F.compare(pkg, newer) == [{"part": "0300", "name": "Main board (X5)", "from": "26.10.27.45", "to": "26.11.18.01"}]
    pl = {r["part"]: r["action"] for r in F.plan({"0300": "26.10.27.45", "0701": "26.09.18.52", "0702": None}, pkg)}
    assert pl["0300"] == "up to date" and pl["0701"] == "update" and pl["0702"] == "not fitted"
    assert pl["0A00"] == "not in package"
    (tmp_path / "junk.zip").write_bytes(b"nope")
    with pytest.raises(ValueError):
        F.read_package(str(tmp_path / "junk.zip"))


def test_browser_upload_in_chunks_adds_it_to_the_library(tmp_path):
    fw = F.Firmware(NS(state="off", device={"hardware": "0x3001"}), str(tmp_path), "SN1")
    data = make_zip()
    half = len(data) // 2
    assert fw.receive_chunk(NAME, 0, len(data), data[:half]) == {"received": half, "total": len(data), "done": False}
    with pytest.raises(F.FirmwareError, match="expected offset"):
        fw.receive_chunk(NAME, half + 5, len(data), data[half + 5:])
    r = fw.receive_chunk(NAME, half, len(data), data[half:])
    assert r["done"] and r["package"]["version"] == "26.10.28.04" and r["package"]["matches_board"] is True
    assert [p["file"] for p in fw.packages()] == [NAME]
    with pytest.raises(F.FirmwareError, match="already in the library"):
        fw.receive_chunk(NAME, 0, len(data), data)
    with pytest.raises(F.FirmwareError, match="plain name"):
        fw.receive_chunk("../x.zip", 0, 3, b"abc")
    bad = b"not a zip at all"
    with pytest.raises(F.FirmwareError, match="not a zip"):
        fw.receive_chunk("bad.zip", 0, len(bad), bad)
    fw.delete(NAME)
    assert fw.packages() == []


class FakeBeni:
    """md_upgrade's control plane (ota/upgrade_control, get_module_version) and its HTTPS service."""

    def __init__(self):
        self.versions = {"0300": "26.10.27.45", "0701": "26.09.18.52", "0702": "26.09.18.52", "0200": "26.09.12.77"}
        self.task = None
        self.received = b""
        self.polls = 0
        self.controls = []

    async def request(self, path, data):
        if path == "common/get_module_version":
            part = "%04X" % data["receiver"]
            return {"retCode": 0, "firmwareVersion": vhex(self.versions.get(part))}
        cmd, t = data["controlCmd"], data.get("task") or {}
        self.controls.append((cmd, dict(t)))
        assert all(t.get(k) for k in ("sha256", "version", "originalFilename", "size", "deviceId")) or not t
        if cmd == 3 and t.get("upgradeId") == "active":
            return {"retCode": 1, "task": {"errorCode": "NO_ACTIVE_TASK"}, "taskObservation": {"active": 0}}
        if cmd == 0:
            self.task = {"upgradeId": t["upgradeId"], "state": "CREATED", "size": t["size"]}
            return {"retCode": 0, "task": {"state": "CREATED", "uploadGrantToken": "tok-123"}}
        if cmd == 3:
            return {"retCode": 0, "task": {"state": self.task["state"]}}
        if cmd == 4:
            self.task["state"] = "INSTALLING"
            return {"retCode": 0, "task": {"state": "INSTALLING"}}
        if cmd == 1:
            self.task["state"] = "CANCELLED"
            return {"retCode": 0, "task": {"state": "CANCELLED"}}
        raise AssertionError(cmd)

    def http(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        assert req.headers["authorization"].startswith("Bearer ")
        if path == "/health":
            return httpx.Response(200, json={"status": "healthy"})
        if path == "/v2/upgrades/status":
            return httpx.Response(200, json={"active": bool(self.task), "lastResult": None})
        if path.endswith("/upload"):
            assert req.headers["Upload-Token"] == "tok-123"
            if req.method == "HEAD":
                return httpx.Response(200, headers={"Upload-Offset": str(len(self.received))})
            assert int(req.headers["Upload-Offset"]) == len(self.received)
            self.received += req.content
            if len(self.received) >= self.task["size"]:
                self.task["state"] = "READY"
            return httpx.Response(204)
        if path.startswith("/v2/upgrades/"):
            self.polls += 1
            if self.task["state"] == "INSTALLING" and self.polls > 2:
                self.task["state"] = "AWAITING_REBOOT"
            elif self.task["state"] == "AWAITING_REBOOT":
                self.task["state"] = "SUCCEEDED"
                self.versions.update({"0701": "26.10.19.52", "0702": "26.10.19.52"})
            return httpx.Response(200, json={"upgradeId": self.task["upgradeId"], "state": self.task["state"]})
        return httpx.Response(404)


def make_fw(tmp_path, monkeypatch, soc=80):
    real_sleep = asyncio.sleep

    async def fast(_s=0, *a, **k):
        await real_sleep(0)
    monkeypatch.setattr(F.asyncio, "sleep", fast)
    beni = FakeBeni()
    link = NS(state="ready", target={"ip": "10.0.0.50"}, device={"hardware": "0x3001", "firmware": "26.10.28.4"},
              streams={"status/pmu/osd_status": NS(value={"soc": soc})}, drive=NS(robot_state=1, state="locked"))
    fw = F.Firmware(link, str(tmp_path), "SN1", transport=httpx.MockTransport(beni.http))

    async def request(path, data, timeout_ms=8000):
        return await beni.request(path, data)
    fw._request = request
    (tmp_path / "firmware").mkdir(exist_ok=True)
    (tmp_path / "firmware" / NAME).write_bytes(make_zip())
    return fw, beni, link


def test_stage_upload_install_and_the_remote_is_updated(tmp_path, monkeypatch):
    fw, beni, link = make_fw(tmp_path, monkeypatch)
    d = DR.DriveController()
    d.blocked = fw.drive_block

    async def run():
        st = await fw.status(refresh=True)
        plan = {r["part"]: r["action"] for r in st["plans"][NAME]}
        assert plan["0701"] == "update" and plan["0300"] == "up to date"
        assert all(c["ok"] for c in st["preflight"])
        await fw.stage(NAME)
        await fw._task
        assert fw.job["phase"] == "ready" and beni.received == (tmp_path / "firmware" / NAME).read_bytes()
        assert "token" not in fw.public_job() and fw.job["sha256"]
        with pytest.raises(F.FirmwareError, match="type the version"):
            await fw.install("yes")
        await fw.install("26.10.28.04")
        assert fw.drive_block()                         # no driving while it installs
        with pytest.raises(DR.DriveError, match="firmware"):
            d.arm(owner="me")
        with pytest.raises(F.FirmwareError, match="can't be stopped"):
            await fw.cancel()
        await fw._task
        assert fw.job["phase"] == "done", fw.job["log"]
        assert fw.job["changed"] == {"0701": ["26.09.18.52", "26.10.19.52"], "0702": ["26.09.18.52", "26.10.19.52"]}
        assert fw.versions["0701"] == "26.10.19.52" and fw.drive_block() is None
        h = fw.history()
        assert h[0]["version"] == "26.10.28.04" and h[0]["result"] == "SUCCEEDED" and "0701" in h[0]["changed"]
        assert (await fw.status())["parts"][8]["part"] == "0701"
        fw.clear()
        assert fw.job is None
    asyncio.run(run())


def test_refuses_when_not_ready_and_cancels_a_staged_task(tmp_path, monkeypatch):
    fw, beni, link = make_fw(tmp_path, monkeypatch, soc=12)

    async def run():
        with pytest.raises(F.FirmwareError, match="Battery 12"):
            await fw.stage(NAME)
        link.streams["status/pmu/osd_status"].value["soc"] = 70
        link.drive.robot_state = 3
        with pytest.raises(F.FirmwareError, match="sitting down"):
            await fw.stage(NAME)
        link.drive.robot_state = 1
        await fw.stage(NAME)
        await fw._task
        assert fw.job["phase"] == "ready"
        await fw.cancel()
        assert fw.job["phase"] == "cancelled" and beni.task["state"] == "CANCELLED"
        assert beni.controls[-1][0] == 1 and beni.controls[-1][1]["upgradeId"] == fw.job["id"]
    asyncio.run(run())


def test_a_restart_during_the_upload_cancels_it_on_beni(tmp_path, monkeypatch):
    fw, beni, link = make_fw(tmp_path, monkeypatch)
    beni.task = {"upgradeId": "u1", "state": "RECEIVING", "size": 10}
    (tmp_path / "firmware" / "job.json").write_text(json.dumps({
        "id": "u1", "package": NAME, "version": "26.10.28.04", "size": 10, "sha256": "a" * 64,
        "phase": "uploading", "token": "tok-123", "log": []}))
    fw2 = F.Firmware(link, str(tmp_path), "SN1", transport=httpx.MockTransport(beni.http))
    fw2._request = fw._request
    asyncio.run(fw2.on_ready())
    assert fw2.job["phase"] == "cancelled" and beni.task["state"] == "CANCELLED"
