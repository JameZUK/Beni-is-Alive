"""Camera moves (beni/camerapath.py): sample arrays and the upload request."""
import asyncio
import math
from types import SimpleNamespace as NS

import pytest

from beni import camerapath as P


def test_moves_are_eased_and_bounded():
    s = P.build("orbit_right", degrees=200, seconds=1)
    assert s["timeMs"][0] == 0 and s["timeMs"][-1] == 2000            # at least 2 s
    assert s["bearingOffsetRad"][-1] == pytest.approx(math.radians(P.MAX_DEG))
    assert all(len(v) == 13 for v in s.values())
    assert P.build("push_in", ratio=0.2)["distanceRatioOffset"][-1] == pytest.approx(-0.2)
    with pytest.raises(P.PathError):
        P.build("loop_the_loop")


def test_needs_a_tracked_standing_beni_and_reports_refusals():
    streams = {"status/tracking/status": NS(value={"status": 0}), "status/robot/status": NS(value={"robotState": 3})}
    sent = []

    async def request(path, data, timeout_ms=None):
        sent.append(path)
        from beni import proto
        from beni.transport import core as tc
        body = proto.encode("CameraRelativeTrajectoryReplayUploadAndStartRspData", {"clientRequestId": 1, "retCode": 9})
        return "", tc.wrap_req(1, body), 3.0               # a reply as Beni sends it: header + data
    cp = P.CameraPath(NS(streams=streams, request=request, camera=None))
    with pytest.raises(P.PathError, match="track someone"):
        asyncio.run(cp.start("orbit_left"))
    streams["status/tracking/status"] = NS(value={"status": 1})
    with pytest.raises(P.PathError, match="infeasible geometry"):
        asyncio.run(cp.start("orbit_left"))
    assert sent == ["camera/relative_trajectory_replay_upload_and_start"]
