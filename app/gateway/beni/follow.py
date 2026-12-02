"""Follow-me / tracking, as the official app does it (re_work/media/FOLLOW.md, static RE 2026-11-17).

Two requests, in this order:
  1. tracking/ctrl {selectedId, startTracking 1, selectedPosX/Y = the BOX CENTRE from target_data,
     requestMode 0}: selects the target. Accept only if the ACK echoes the id with startTracking 1.
  2. mission/request {version 1, missionId 1 (= camera on the wire), subMode, modeParams[9]}:
       subMode 1 Spotlight - head locks on the target, Beni stays put (works while folded [I]);
       subMode 2 Follow    - Beni drives after the target; modeParams byte0 0 = tail, 1 = parallel
                             (parallel needs Beni standing, not e-stopped), bytes1-4 dist f32,
                             5-6 angle i16, 7 orbit, 8 = 0 (all 0 = robot defaults).
Stop: mission/request Manual {1, 0, 00 00 00 00 02 00 00 00 00}, then tracking/ctrl {currentId, 0, 0, 0}.
Before this module the gateway sent only tracking/ctrl (and to the wrong topic until 2026-11-17), which is
why tracking "started but didn't work properly".
NB the older lEb/nEb tables (missionId 2 = following) are app-side values; on the wire 2 = GAME mode.
"""
from __future__ import annotations

import asyncio
import struct
import time

from beni import codec

VIRTUAL_TARGET = 254
MANUAL_PARAMS = bytes([0, 0, 0, 0, 2, 0, 0, 0, 0])     # landscape orientation, differential drive


def manual_params(omni: bool = False) -> bytes:
    """modeParams for camera Manual (subMode 0): byte 0 = 1 omni (the camera keeps its world heading and the body
    steers, or reverses, under it towards the stick direction) / 0 differential; byte 4 = 2 landscape (omni is
    refused in portrait). Every Manual request carries it, so the flag has to be resent each time
    (re_work/media/fw/FEATURES_GAP.md §2.1)."""
    return bytes([1 if omni else 0, 0, 0, 0, 2, 0, 0, 0, 0])
MODES = {"spotlight": 1, "tail": 2, "parallel": 2}
ORBITS = {None: 0, "none": 0, "off": 0, "cw": 1, "ccw": 2, 0: 0, 1: 1, 2: 2}
DIST_MIN, DIST_MAX = 1.0, 5.0       # Beni clamps Follow distance to <= 5 m, >= 1.0 / 1.5 m (FEATURES_GAP.md §2.2)
ORBIT_SPEED = (0.1, 1.5)            # m/s, parameter 4 circlingLinearVelocity (range on Beni unknown: kept modest)
ORBIT_SPEED_PARAM = 4


class FollowError(RuntimeError):
    pass


def follow_params(mode: str, dist_m: float = 0.0, angle_deg: int = 0, orbit: int = 0) -> bytes:
    """modeParams for camera subMode 2 (encoder 0x83ec44): u8 0 tail / 1 parallel, f32 dist (m),
    i16 angle (deg), u8 orbit (0 stick, 1 cw, 2 ccw), u8 0. Little-endian, 9 bytes."""
    return struct.pack("<BfhBB", 1 if mode == "parallel" else 0, float(dist_m), int(angle_deg), int(orbit), 0)


def spotlight_params(orbit: int = 0, view: int = 0) -> bytes:
    """modeParams for camera subMode 1 (Spotlight): u8 orbit (0 none / stick, 1 clockwise, 2 counter-clockwise:
    Beni circles the person on its own), u8 view (0 first person, 1 third person: the stick orbits), 7 x 0."""
    return bytes([int(orbit), int(view)]) + bytes(7)


def decode_submode_state(hexstr: str | None, sub_mode: int = 2) -> dict | None:
    """scheduler subModeState: Follow = trackMode, dist f32, angle i16, orbit; Spotlight = orbit, view."""
    try:
        b = bytes.fromhex(hexstr or "")
    except ValueError:
        return None
    if sub_mode == 1:
        return {"orbit": b[0], "view": b[1]} if len(b) >= 2 else None
    if len(b) < 8:
        return None
    mode, dist, angle, orbit = struct.unpack_from("<BfhB", b)
    return {"track_mode": "parallel" if mode == 1 else "tail", "dist_m": round(dist, 2), "angle_deg": angle,
            "orbit": orbit}


class Follow:
    def __init__(self, link):
        self.link = link
        self.mode: str | None = None
        self.target: int | None = None
        self.last: dict = {}
        self.notice: dict | None = None           # {"text", "t"}: why Follow/Watch just ended (shown in Drive)
        # options carried into every (re)start: 0 = Beni's default distance; orbit 0 none / 1 cw / 2 ccw
        self.opts = {"dist_m": 0.0, "angle_deg": 0, "orbit": 0, "view": 0, "orbit_speed": None}
        self.omni = False                          # camera Manual with omni drive (set_omni)
        self._ending = False
        self._ended_at = -1e9

    def _stream(self, key: str) -> dict:
        st = self.link.streams.get(key)
        return (st.value if st else None) or {}

    async def _cmd(self, path: str, data: dict, timeout_ms: int = 5000) -> dict:
        _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), timeout_ms)
        return {k: v for k, v in codec.decode_reply(path, plain).items() if not k.startswith("_")}

    def targets(self) -> list[dict]:
        d = self._stream("data/tracking/target_data")
        out = []
        for t in d.get("targets") or []:
            if not isinstance(t, dict) or t.get("id") in (None, VIRTUAL_TARGET):
                continue
            # reservedStateFlags & 0x30: 0x10 person, 0x20 dog (FOLLOW.md §3). Selecting a dog switches Beni's
            # tracker to dogs by itself (tracking/model_switch is ignored by design, FEATURES_GAP.md §2.5)
            kind = "dog" if (int(t.get("reservedStateFlags") or 0) & 0x30) == 0x20 else "person"
            out.append({"id": t["id"], "x": t.get("centerPosX", 0.0), "y": t.get("centerPosY", 0.0),
                        "w": t.get("width", 0.0), "h": t.get("height", 0.0), "kind": kind})
        return out

    async def mission(self, sub_mode: int, params: bytes) -> dict:
        r = await self._cmd("mission/request", {"version": 1, "missionId": 1, "subMode": sub_mode,
                                                "modeParams": params.hex()})
        if r.get("resultCode", 1) != 0:
            raise FollowError("mission request refused (resultCode %s)" % r.get("resultCode"))
        return r

    def set_options(self, dist_m=None, angle_deg=None, orbit=None, view=None, orbit_speed=None) -> dict:
        """Validate and keep the follow options (None = unchanged). dist_m 0 = Beni's default, else 1..5 m."""
        o = dict(self.opts)
        if dist_m is not None:
            d = float(dist_m)
            o["dist_m"] = 0.0 if d <= 0 else max(DIST_MIN, min(DIST_MAX, d))
        if angle_deg is not None:
            o["angle_deg"] = int(max(-180, min(180, round(float(angle_deg)))))
        if orbit is not None:
            if orbit not in ORBITS:
                raise FollowError("orbit must be cw, ccw or none")
            o["orbit"] = ORBITS[orbit]
        if view is not None:
            o["view"] = 1 if view in (1, "third", "third_person") else 0
        if orbit_speed is not None:
            o["orbit_speed"] = None if float(orbit_speed) <= 0 else max(ORBIT_SPEED[0], min(ORBIT_SPEED[1], float(orbit_speed)))
        self.opts = o
        return o

    async def start(self, mode: str = "spotlight", target_id: int | None = None, **opts) -> dict:
        if mode not in MODES:
            raise FollowError("mode must be spotlight, tail or parallel")
        if self.link.state != "ready":
            raise FollowError("Beni is not connected")
        o = self.set_options(**opts) if opts else self.opts
        if mode != "spotlight" or o["orbit"]:          # circling drives Beni round the person too
            rs = self._stream("status/robot/status").get("robotState")
            sch = self._stream("status/scheduler/status")
            if rs != 3 or sch.get("isLocked") == 1:
                raise FollowError("Beni must be standing to %s (stand it up first)" % (
                    "follow" if mode != "spotlight" else "circle someone"))
            if mode == "parallel" and sch.get("isPaused") == 1:
                raise FollowError("Beni is e-stopped")
        trk = self._stream("status/tracking/status")
        current = trk.get("trackingId")
        want = target_id if target_id is not None else (current if trk.get("status") == 1 else None)
        if want is None or (trk.get("status") != 1 or current != want):
            tg = self.targets()
            if not tg:
                raise FollowError("no target in view")
            pick = next((t for t in tg if t["id"] == want), None) if want is not None else \
                max(tg, key=lambda t: t["w"] * t["h"])
            if pick is None:
                raise FollowError("target %s is not in view" % want)
            ack = await self._cmd("tracking/ctrl", {"selectedId": pick["id"], "startTracking": 1,
                                                    "selectedPosX": pick["x"], "selectedPosY": pick["y"],
                                                    "requestMode": 0})
            # As the app: accepted only if Beni echoes the id and startTracking 1 with result 0.
            if (ack.get("result", 1) != 0 or ack.get("selectedId") != pick["id"] or ack.get("startTracking") != 1):
                raise FollowError("Beni did not accept the target (%s)" % ack)
            want = pick["id"]
            # Beni marks the target selected in target_data (targetState 1) straight away, but its tracking
            # status only turns to 1 once the mission (Spotlight / Follow) is requested (live 2026-11-17).
            # So wait briefly for the selection, then request the mission either way.
            for _ in range(8):
                if self._selected(want) or self._tracking(want):
                    break
                await asyncio.sleep(0.2)
        params = (spotlight_params(o["orbit"], o["view"]) if mode == "spotlight"
                  else follow_params(mode, o["dist_m"], o["angle_deg"], o["orbit"]))
        if o["orbit"] and o["orbit_speed"]:
            try:                                       # circling speed, before the mission (param 4, m/s)
                await self._cmd("parameter/update", {"modeType": 1, "paramId": ORBIT_SPEED_PARAM,
                                                     "paramValue": float(o["orbit_speed"])})
            except Exception:  # noqa: BLE001
                pass
        try:
            ack = await self.mission(MODES[mode], params)
        except FollowError:
            await self._cancel(want)                   # as the app does when the mission fails
            raise
        self.mode, self.target = mode, want
        for _ in range(15):                            # tracking status follows the mission within ~1 s
            if self._tracking(want):
                break
            await asyncio.sleep(0.2)
        self.last = {"started_ms": int(time.time() * 1000), "mission_ack": ack, "locked": self._tracking(want)}
        return self.status()

    # ---------------------------------------------------------------- driving vs following
    def kind(self) -> str | None:
        """What Beni is doing: "follow" (drives after someone), "watch" (Spotlight: the head stays on them)
        or None. Beni's scheduler is the source of truth (mission 1 = camera, subMode 1 spotlight / 2 follow),
        so it is right even when Beni dropped the mode itself; our own record covers the second before the
        scheduler reports a mission we just started."""
        s = self._stream("status/scheduler/status")
        if s.get("currentMode") in (1, None) and s.get("subMode") in (1, 2):
            return "follow" if s["subMode"] == 2 else "watch"
        if self.mode and time.time() * 1000 - self.last.get("started_ms", 0) < 3000:
            return "watch" if self.mode == "spotlight" else "follow"
        return None

    def brief(self) -> dict:
        """For the Drive panel (drive status "follow")."""
        k = self.kind()
        tid = self.target if self.target is not None else self._stream("status/tracking/status").get("trackingId")
        n = self.notice
        return {"kind": k, "target": tid if k and tid != 255 else None, "omni": self.omni,
                "notice": {"text": n["text"], "age_ms": int((time.monotonic() - n["t"]) * 1000)} if n else None}

    async def end(self, text: str, watch_too: bool = False) -> bool:
        """End Follow (and Watch too if asked). Returns True if something was running."""
        k = self.kind()
        if k is None or (k == "watch" and not watch_too):
            return False
        st = await self.stop()
        self._ended_at = time.monotonic()
        self.notice = {"text": text if not st.get("warnings") else "Tried to end %s, but Beni didn't confirm" % (
            "Follow" if k == "follow" else "Watch"), "t": time.monotonic()}
        return True

    def _end_soon(self, text: str, watch_too: bool):
        # called from the drive controller (sync, ~30 Hz while driving): one stop at a time, and none while
        # Beni's scheduler still reports the mode we just ended
        if self._ending or time.monotonic() - self._ended_at < 2.0:
            return
        k = self.kind()
        if k is None or (k == "watch" and not watch_too):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._ending = True

        async def run():
            try:
                await self.end(text, watch_too)
            finally:
                self._ending = False
        loop.create_task(run())

    def on_person_driving(self):
        """The drive stick moved past the dead zone: Follow ends at once (the person is driving; Beni would
        otherwise ignore the stick and keep driving after its target). Watch keeps going: you can drive
        around while the camera stays on someone, as in the official app."""
        self._end_soon("Follow off: you're driving", watch_too=False)

    def on_halt(self, why: str):
        """STOP or Sit: Follow and Watch both end."""
        self._end_soon("%s: Follow and Watch are off" % why, watch_too=True)

    def _tracking(self, tid) -> bool:
        t = self._stream("status/tracking/status")
        return t.get("status") == 1 and t.get("trackingId") == tid

    def _selected(self, tid) -> bool:
        for t in self._stream("data/tracking/target_data").get("targets") or []:
            if isinstance(t, dict) and t.get("id") == tid and t.get("targetState") == 1:
                return True
        return False

    async def _cancel(self, tid: int | None):
        if tid is None:
            tid = self._stream("status/tracking/status").get("trackingId")
        if tid is None or tid == 255:
            return
        try:
            await self._cmd("tracking/ctrl", {"selectedId": tid, "startTracking": 0, "selectedPosX": 0.0,
                                              "selectedPosY": 0.0, "requestMode": 0})
        except Exception:  # noqa: BLE001
            pass

    async def stop(self) -> dict:
        errs = []
        try:
            await self.mission(0, manual_params(self.omni))   # ends Spotlight / Follow; Beni keeps standing [I]
        except Exception as e:  # noqa: BLE001
            errs.append("manual: %s" % e)
        await self._cancel(self.target)
        self.mode, self.target = None, None
        st = self.status()
        if errs:
            st["warnings"] = errs
        return st

    async def set_omni(self, on: bool) -> dict:
        """Omni drive on/off (a camera Manual request with the omni flag). Ends Watch / Follow."""
        if self.link.state != "ready":
            raise FollowError("Beni is not connected")
        if self.kind() is not None:
            raise FollowError("stop Watch / Follow first (omni drive is part of the normal camera mode)")
        await self.mission(0, manual_params(on))
        self.omni = bool(on)
        drive = getattr(self.link, "drive", None)
        if drive is not None:
            drive.omni = self.omni                     # the head no longer tells the body's heading
        return {"omni": self.omni, "sub_mode_state": self._stream("status/scheduler/status").get("subModeState")}

    def status(self) -> dict:
        t = self._stream("status/tracking/status")
        s = self._stream("status/scheduler/status")
        sub = s.get("subMode")
        return {"mode": self.mode, "target": self.target,
                "tracking": {0: "idle", 1: "tracking", 2: "lost", 3: "idle", 255: "error"}.get(t.get("status"), t.get("status")),
                "tracking_id": None if t.get("trackingId") in (None, 255) else t.get("trackingId"),
                "scheduler": {"mode": s.get("currentMode"), "sub_mode": {0: "manual", 1: "spotlight", 2: "follow"}.get(sub, sub),
                              "source": s.get("requestSource")},
                "follow_state": decode_submode_state(s.get("subModeState"), sub) if sub in (1, 2) else None,
                "options": dict(self.opts),
                "locked": self.last.get("locked") if self.mode else None,
                "targets": self.targets()}
