from beni import follow


def test_follow_params_layout():
    assert follow.follow_params("tail") == bytes(9)
    p = follow.follow_params("parallel", 1.5, -30, 1)
    assert len(p) == 9 and p[0] == 1 and p[7] == 1 and p[8] == 0
    st = follow.decode_submode_state(p.hex())
    assert st == {"track_mode": "parallel", "dist_m": 1.5, "angle_deg": -30, "orbit": 1}


def test_manual_params_and_modes():
    assert follow.MANUAL_PARAMS.hex() == "000000000200000000"
    assert follow.MODES == {"spotlight": 1, "tail": 2, "parallel": 2}


def test_start_requests_the_mission_before_beni_reports_tracking():
    """Live 2026-11-17: target_data marks the target selected at once, but status/tracking/status stays idle
    until mission/request. start() must not wait for tracking before requesting the mission."""
    import asyncio
    from types import SimpleNamespace as NS

    streams = {
        "status/tracking/status": NS(value={"status": 0, "trackingId": 255}),
        "data/tracking/target_data": NS(value={"targets": [{"id": 1, "centerPosX": 0.5, "centerPosY": 0.6, "width": 0.15, "height": 0.5, "targetState": 0}]}),
        "status/robot/status": NS(value={"robotState": 3}),
        "status/scheduler/status": NS(value={"isLocked": 0, "isPaused": 0}),
    }
    sent = []
    f = follow.Follow(NS(state="ready", streams=streams))

    async def cmd(path, data, timeout_ms=5000):
        sent.append(path)
        if path == "tracking/ctrl":
            streams["data/tracking/target_data"].value["targets"][0]["targetState"] = 1
            return {"result": 0, "selectedId": data["selectedId"], "startTracking": data["startTracking"]}
        if path == "mission/request":
            streams["status/tracking/status"].value = {"status": 1, "trackingId": 1}
            return {"resultCode": 0}
        return {}

    f._cmd = cmd
    st = asyncio.run(f.start("spotlight", 1))
    assert sent == ["tracking/ctrl", "mission/request"]
    assert st["mode"] == "spotlight" and st["tracking_id"] == 1 and st["locked"] is True


# ---- driving vs following
import asyncio  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402

from beni import drive as _drive  # noqa: E402


def _rig(sub_mode):
    link = NS(state="ready", streams={"status/scheduler/status": NS(value={"currentMode": 1, "subMode": sub_mode}),
                                      "status/tracking/status": NS(value={"status": 1, "trackingId": 3})})
    f = follow.Follow(link)
    stops = []

    async def stop():
        stops.append(1)
        link.streams["status/scheduler/status"].value["subMode"] = 0
        return {"mode": None}

    f.stop = stop
    d = _drive.DriveController()
    d.on_drive, d.on_halt = f.on_person_driving, f.on_halt
    d.status_extra = lambda: {"follow": f.brief()}
    d.engage()
    d.arm(owner="me")
    return f, d, stops


def _run(fn):
    async def go():
        fn()
        for _ in range(5):
            await asyncio.sleep(0)
    asyncio.run(go())


def test_kind_comes_from_beni_scheduler():
    assert _rig(2)[0].kind() == "follow"
    assert _rig(1)[0].kind() == "watch"
    assert _rig(0)[0].kind() is None


def test_drive_stick_ends_follow_once_and_says_so():
    f, d, stops = _rig(2)
    assert d.status()["follow"]["kind"] == "follow" and d.status()["follow"]["target"] == 3
    _run(lambda: d.update(owner="me", forward=0.05))      # inside the dead zone: still following
    assert stops == []
    _run(lambda: [d.update(owner="me", forward=0.6) for _ in range(5)])
    assert stops == [1]
    st = d.status()["follow"]
    assert st["kind"] is None and "you're driving" in st["notice"]["text"]


def test_watch_survives_driving_but_not_stop():
    f, d, stops = _rig(1)
    _run(lambda: d.update(owner="me", forward=0.8, turn=0.5))
    assert stops == [] and f.kind() == "watch"
    _run(lambda: d.estop("STOP"))
    assert stops == [1] and "STOP" in f.notice["text"]


def test_sit_ends_follow():
    f, d, stops = _rig(2)
    _run(lambda: d.disarm("sit"))
    assert stops == [1]


def test_hooks_without_a_loop_are_harmless():
    f, d, stops = _rig(2)
    d.update(owner="me", forward=1.0)                     # no running loop: nothing scheduled, no error
    assert stops == []


def test_follow_options_go_into_the_mission_and_persist():
    import struct
    from beni import follow as F
    assert F.spotlight_params(1, 0) == bytes([1, 0]) + bytes(7)
    p = F.follow_params("tail", 3.0, 0, 2)
    assert struct.unpack("<BfhBB", p) == (0, 3.0, 0, 2, 0)
    f = F.Follow(type("L", (), {"streams": {}, "state": "ready"})())
    o = f.set_options(dist_m=9, orbit="cw", orbit_speed=5)
    assert o["dist_m"] == F.DIST_MAX and o["orbit"] == 1 and o["orbit_speed"] == F.ORBIT_SPEED[1]
    assert f.set_options(dist_m=0.4)["dist_m"] == F.DIST_MIN and f.opts["orbit"] == 1      # kept
    assert f.set_options(dist_m=0, orbit="none")["dist_m"] == 0.0 and f.opts["orbit"] == 0
    assert F.decode_submode_state("0100" + "00" * 7, 1) == {"orbit": 1, "view": 0}
    import pytest
    with pytest.raises(F.FollowError):
        f.set_options(orbit="sideways")


def test_dogs_are_marked_in_the_target_list():
    from types import SimpleNamespace as NS
    from beni import follow as F
    tg = {"targets": [{"id": 3, "centerPosX": 0.5, "centerPosY": 0.5, "width": 0.2, "height": 0.4, "reservedStateFlags": 0x10},
                      {"id": 7, "centerPosX": 0.2, "centerPosY": 0.7, "width": 0.1, "height": 0.1, "reservedStateFlags": 0x21}]}
    f = F.Follow(NS(streams={"data/tracking/target_data": NS(value=tg)}, state="ready"))
    assert [(t["id"], t["kind"]) for t in f.targets()] == [(3, "person"), (7, "dog")]
