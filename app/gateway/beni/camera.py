"""Camera settings through camera/unified_cmd, the way the official app sends them (docs/command_semantics.md
"camera/unified"; re_work/media/fw/FEATURES_GAP.md §4.1).

The command is one-way and always carries the camera's whole current state; cmdType says which setting changed,
and on the LZ110 the A350 camera chip applies just that one: 0x4 zoom (zoomData x10, 10..20), 0x8 EIS level,
0x10 record profile (refused while recording or pre-recording), 0x40 RAW frame / RAW recording, 0x80 pro exposure,
0x100 a manual highlight in the current recording (the app never sends it; it shows up in the media server's
highlights). camera/config_switch_cmd is accepted but does nothing on this camera (live 2026-11-18). Horizon lock
and the EIS on/off switch are "not yet supported by pipeline" in this firmware, so they aren't offered.
"""
from __future__ import annotations

import asyncio

from beni import codec

ZOOM, EIS, PROFILE, RAW, PRO, HIGHLIGHT = 0x4, 0x8, 0x10, 0x40, 0x80, 0x100

# camera/capture_controls_set updateMask bits and the shutter/ISO/WB mode enum (schema/semantics.json)
CC_PRO, CC_SHUTTER, CC_ISO, CC_WB, CC_EV = 1, 2, 4, 8, 16
CC_AUTO, CC_MANUAL = 1, 2


class CameraError(RuntimeError):
    pass


class Camera:
    def __init__(self, link):
        self.link = link

    def status(self) -> dict:
        st = self.link.streams.get("status/camera/status")
        return (st.value if st else None) or {}

    def recording(self) -> bool:
        return self.status().get("recordingState") == 1

    def unified_fields(self, cmd_type: int, **override) -> dict:
        s = self.status()
        f = {"cmdType": cmd_type, "triggerFlags": 0, "zoomData": int(s.get("zoomData") or 10), "eisEnable": 1,
             "eisLevel": int(s.get("eisStatus") or 1), "horizonLock": 0, "storageType": 0, "rawRecordEnable": 0,
             "recordProfileId": int(s.get("currentProfileId") or 0), "vtConfigIndex": 255, "proModeEnable": 0,
             "expTimeIndex": int(s.get("proShutterIdx") or 0), "isoIndex": int(s.get("proIsoIdx") or 0),
             "evIndex": int(s.get("proEvIdx") or 9), "wbIndex": int(s.get("proWbIdx") or 0), "reserved": 0}
        f.update(override)
        return f

    async def send(self, cmd_type: int, **override):
        data = codec.encode_request("camera/unified", self.unified_fields(cmd_type, **override), None)
        await self.link.request("camera/unified", data, 3000)

    async def _wait(self, key: str, want, seconds: float = 4.0) -> bool:
        for _ in range(int(seconds / 0.2)):
            if self.status().get(key) == want:
                return True
            await asyncio.sleep(0.2)
        return self.status().get(key) == want

    async def set_profile(self, profile_id: int) -> dict:
        if self.recording():
            raise CameraError("stop recording first: Beni won't change the video mode while recording")
        await self.send(PROFILE, recordProfileId=int(profile_id))
        ok = await self._wait("currentProfileId", int(profile_id))
        return {"ok": ok, "profile_id": self.status().get("currentProfileId")}

    async def set_zoom(self, zoom: float) -> dict:
        z = int(round(max(1.0, min(2.0, float(zoom))) * 10))
        await self.send(ZOOM, zoomData=z)
        ok = await self._wait("zoomData", z, 2.0)
        return {"ok": ok, "zoom": (self.status().get("zoomData") or 10) / 10}

    async def set_eis(self, level: int) -> dict:
        lv = int(max(0, min(3, int(level))))
        await self.send(EIS, eisLevel=lv, eisEnable=1 if lv else 0)
        ok = await self._wait("eisStatus", lv, 2.0)
        return {"ok": ok, "eis_level": self.status().get("eisStatus")}

    async def highlight(self) -> dict:
        if not self.recording():
            raise CameraError("not recording: a highlight marks a moment in a recording")
        await self.send(HIGHLIGHT, triggerFlags=1)
        return {"ok": True}

    async def raw_frame(self) -> dict:
        await self.send(RAW, triggerFlags=1)
        return {"ok": True}

    # --- manual exposure (pro mode): shutter, ISO, white balance, EV (camera/capture_controls_set) ---
    def capture_controls(self) -> dict:
        """Beni's effective manual-exposure state (device/status/camera/capture_controls), or {} if none yet."""
        st = self.link.streams.get("status/camera/capture_controls")
        return (st.value if st else None) or {}

    async def set_capture_controls(self, *, pro=None, shutter=None, iso=None, wb=None, ev=None) -> dict:
        """Update only what's given. shutter/iso/wb each: None = leave, "auto", or a positive number (shutter in
        ns, ISO value, WB in Kelvin). ev: None or a float (0 = neutral). pro: None, or True/False to switch the
        overall pro/auto mode. Beni validates the final combination and reports appliedMask/failedMask; an empty
        mask, a manual value <= 0, or an invalid combination is refused whole."""
        cur = self.capture_controls()
        f: dict = {}
        mask = 0
        if pro is not None:
            mask |= CC_PRO
            f["isProMode"] = bool(pro)
        elif cur.get("isProMode"):
            f["isProMode"] = True  # keep pro on while tweaking a parameter

        def chan(bit: int, mode_key: str, val_key: str, v, label: str):
            nonlocal mask
            if v is None:
                return
            mask |= bit
            if v == "auto":
                f[mode_key] = CC_AUTO
            else:
                n = int(v)
                if n <= 0:
                    raise CameraError("%s must be greater than 0 in manual mode" % label)
                f[mode_key], f[val_key] = CC_MANUAL, n

        chan(CC_SHUTTER, "shutterMode", "shutterNs", shutter, "shutter speed")
        chan(CC_ISO, "isoMode", "iso", iso, "ISO")
        chan(CC_WB, "wbMode", "wbKelvin", wb, "white balance")
        if ev is not None:
            mask |= CC_EV
            f["evCompensation"] = float(ev)
        if not mask:
            raise CameraError("give at least one of pro, shutter, iso, wb or ev to change")
        f["updateMask"] = mask
        _, plain, _ = await self.link.request(
            "camera/capture_controls_set", codec.encode_request("camera/capture_controls_set", f, None), 5000)
        rsp = codec.decode_reply("camera/capture_controls_set", plain) or {}
        applied, failed = rsp.get("appliedMask") or 0, rsp.get("failedMask") or 0
        ok = rsp.get("result") == 0 and applied == mask and failed == 0
        return {"ok": ok, "sent_mask": mask, "applied_mask": applied, "failed_mask": failed,
                "result": rsp.get("result"), "status": self.capture_controls()}

    def summary(self) -> dict:
        s = self.status()
        return {"profile_id": s.get("currentProfileId"), "recording": s.get("recordingState") == 1,
                "zoom": (s.get("zoomData") or 10) / 10, "eis_level": s.get("eisStatus"),
                "size": [s.get("curRecWidth"), s.get("curRecHeight")], "fps": s.get("recFrameRate"),
                "lux": s.get("curLux")}
