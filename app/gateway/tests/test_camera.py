"""Camera settings over camera/unified (beni/camera.py): the full current state, one setting changed."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from beni import camera as C
from beni import codec, link as L


def make(**status):
    st = {"zoomData": 10, "eisStatus": 1, "currentProfileId": 5, "proShutterIdx": 20, "proIsoIdx": 11,
          "proEvIdx": 9, "proWbIdx": 4, "recordingState": 0, **status}
    link = NS(streams={"status/camera/status": NS(value=st)})
    sent = []

    async def request(path, data, timeout_ms=None):
        sent.append((path, data))
        d = codec.decode_reply  # noqa: F841
        if path == "camera/unified":          # the camera applies it a moment later
            from beni import proto
            f = proto.decode("CameraUnifiedCmdData", data)
            if f["cmdType"] == C.PROFILE:
                st["currentProfileId"] = f["recordProfileId"]
            if f["cmdType"] == C.ZOOM:
                st["zoomData"] = f["zoomData"]
        return "", b"", 1.0
    link.request = request
    return C.Camera(link), st, sent


def test_profile_change_carries_the_current_state():
    cam, st, sent = make()
    r = asyncio.run(cam.set_profile(17))
    assert r == {"ok": True, "profile_id": 17}
    from beni import proto
    f = proto.decode("CameraUnifiedCmdData", sent[0][1])
    assert f["cmdType"] == 16 and f["recordProfileId"] == 17 and f["zoomData"] == 10 and f["evIndex"] == 9
    assert f["vtConfigIndex"] == 255          # "no change", as the app sends it


def test_zoom_is_clamped_and_profile_refused_while_recording():
    cam, st, sent = make()
    assert asyncio.run(cam.set_zoom(3.0))["zoom"] == 2.0
    cam, st, sent = make(recordingState=1)
    with pytest.raises(C.CameraError):
        asyncio.run(cam.set_profile(17))
    cam, st, sent = make()
    with pytest.raises(C.CameraError):
        asyncio.run(cam.highlight())        # only while recording


def test_camera_one_ways_go_without_a_header():
    assert L.ONEWAY_ENVELOPE["camera/unified"] == "none"
