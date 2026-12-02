"""Camera moves: Beni flies a short path around the person it is tracking, on its own localisation
(camera/relative_trajectory_replay_upload_and_start; re_work/media/fw/FEATURES_GAP.md §2.4, ROUTES_GAP.md §3 #6).

A move is 2..128 samples of (time, bearing offset round the subject, distance ratio offset, framing offsets,
zoom). Beni first drives to its start placement, then follows the profile, then hands back to Spotlight on the same
person. It needs someone tracked first (Watch). The robot catalog on this Beni is empty (live 2026-11-18), so the
conventions are from the firmware strings only: positive distance ratio = further away [I], zoom per sample is the
camera zoom factor [I]. Kept small by default (+-30 deg, +-20 %) and marked experimental until tried live.

Status: status/camera/relative_trajectory_replay_status {phase, sampleIndex, terminalReason, elapsedMs, durationMs,
robotRelativeXM/YM, ...}. Leaving early: camera Manual (follow.stop()).
"""
from __future__ import annotations

import itertools
import math

from beni import codec

RET = ["accepted", "unavailable", "rejected", "catalog error", "invalid definition", "ineligible", "busy",
       "request id conflict", "unsupported version", "infeasible geometry"]          # names [C], order [I]
TERMINAL = ["completed", "preparation timeout", "waypoint timeout", "cancelled", "external request",
            "target lost", "safety stop", "paused", "manual takeover", "camera exit", "catalog reload"]
KINDS = ("orbit_left", "orbit_right", "push_in", "pull_out", "reveal")
MAX_DEG, MAX_RATIO = 90.0, 0.4
_req = itertools.count(1)


class PathError(RuntimeError):
    pass


def _ease(u: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, u)))


def build(kind: str, degrees: float = 30.0, ratio: float = 0.2, seconds: float = 6.0, zoom: float = 1.0,
          n: int = 13) -> dict:
    """The sample arrays for one move (eased). orbit: bearing 0 -> +-degrees; push/pull: distance ratio
    0 -> -+ratio; reveal: bearing -degrees/2 -> +degrees/2 while pulling out by ratio."""
    if kind not in KINDS:
        raise PathError("kind must be one of " + ", ".join(KINDS))
    deg = max(5.0, min(MAX_DEG, abs(float(degrees))))
    r = max(0.05, min(MAX_RATIO, abs(float(ratio))))
    secs = max(2.0, min(30.0, float(seconds)))
    n = max(2, min(128, int(n)))
    t, b, d = [], [], []
    for i in range(n):
        u = i / (n - 1)
        e = _ease(u)
        t.append(int(round(u * secs * 1000)))
        if kind == "orbit_left":
            b.append(-math.radians(deg) * e), d.append(0.0)
        elif kind == "orbit_right":
            b.append(math.radians(deg) * e), d.append(0.0)
        elif kind == "push_in":
            b.append(0.0), d.append(-r * e)
        elif kind == "pull_out":
            b.append(0.0), d.append(r * e)
        else:
            b.append(math.radians(deg) * (e - 0.5)), d.append(r * e)
    return {"timeMs": t, "bearingOffsetRad": b, "distanceRatioOffset": d, "targetHfovOffsetRatio": [0.0] * n,
            "targetVfovOffsetRatio": [0.0] * n, "zoom": [float(zoom)] * n}


class CameraPath:
    def __init__(self, link):
        self.link = link
        self.last: dict | None = None

    def _stream(self, key: str) -> dict:
        st = self.link.streams.get(key)
        return (st.value if st else None) or {}

    async def start(self, kind: str, degrees: float = 30.0, ratio: float = 0.2, seconds: float = 6.0) -> dict:
        trk = self._stream("status/tracking/status")
        if trk.get("status") != 1:
            raise PathError("track someone first (Watch them): a camera move flies round the tracked person")
        if self._stream("status/robot/status").get("robotState") != 3:
            raise PathError("Beni must be standing: it drives the move")
        cam = getattr(self.link, "camera", None)
        zoom = cam.summary()["zoom"] if cam is not None else 1.0
        s = build(kind, degrees, ratio, seconds, zoom)
        tid = ("bl_%s" % kind).encode()[:16]               # id and name: 16-byte fields
        rid = next(_req)
        data = codec.encode_request("camera/relative_trajectory_replay_upload_and_start", {
            "version": 1, "clientRequestId": rid, "trajectoryIdLen": len(tid), "trajectoryId": tid.hex(),
            "trajectoryNameLen": len(tid), "trajectoryName": tid.hex(), "sampleCount": len(s["timeMs"]),
            "hasInitialPlacement": 0, "initRelativeBearingDeg": 0.0, "initRelativeDistM": 0.0, **s}, None)
        _, plain, _ = await self.link.request("camera/relative_trajectory_replay_upload_and_start", data, 5000)
        r = codec.decode_reply("camera/relative_trajectory_replay_upload_and_start", plain)
        rc = int(r.get("retCode", 0) or 0)
        self.last = {"kind": kind, "ret": RET[rc] if rc < len(RET) else rc, "session": r.get("replaySessionId")}
        if rc != 0:
            raise PathError("Beni didn't take the move: %s" % self.last["ret"])
        return self.status()

    def status(self) -> dict:
        st = self._stream("status/camera/relative_trajectory_replay_status")
        term = st.get("terminalReason")
        return {"last": self.last, "phase": st.get("phase"), "sample": st.get("sampleIndex"),
                "elapsed_ms": st.get("elapsedMs"), "duration_ms": st.get("durationMs"),
                "ended": (TERMINAL[term] if isinstance(term, int) and 0 <= term < len(TERMINAL) else term) if term else None,
                "relative_m": [st.get("robotRelativeXM"), st.get("robotRelativeYM")] if st.get("robotPositionValid") else None}
