"""A short allow-list of Beni's system settings over common/get_parameter / set_parameter
(re_work/media/fw/FEATURES_GAP.md §6.2, docs/command_semantics.md). The brain can't reach common/set_parameter
directly (it also holds the activation state and the odometer override), so these go through here.

  robot_volume_db     cat 4 id 3, int16 millibels (0 = what Beni shipped with; quieter is negative). md_audio
                      persists it (audio.robot_volume_millibel). We only allow -30..0 dB.
  intercom_volume_db  cat 4 id 4, int16 millibels (the talk-through volume), -30..0 dB.
  noise_reduction     cat 4 id 1, u8 0/1 (smart noise reduction on the microphones).
  voice_language      cat 3 id 1, u8 1 Chinese / 2 English (Beni's own voice prompts and onboard voice commands).
  wake_word           cat 4 id 5, u8: Beni's own "Beni Beni" (used by its personality; the gateway has its own).
                      Once off at boot it can't be switched back on until Beni restarts [C].
  wake_head_turn      cat 4 id 6, u8: turn the head towards whoever said it.
  wake_led            cat 4 id 7, u8: light the eyes when it hears it.
  name                cat 1 id 2, string (custom_name), up to 32 bytes.
  record_sound        cat 2 id 17 camera.record_audio_enabled, int32 (read). Set the official app's way:
                      mic/source_select {kind 1 Beni's built-in mic | 0 off}; md_audio writes the parameter. A
                      reset Beni has it off, so its videos were silent (live 2026-11-20).
Read live 2026-11-18: volumes 0, noise reduction 1, language 2, wake word 1, head-turn 1, LED 0, name empty.

Beni's spoken clips (game and remote-mode announcements, /md/etc/voice_packages/{ZH-CN,EN-US}) follow
voice_language. The official app sets it; a reset or a full firmware reinstall may put it back to Chinese. So
the gateway keeps the language the person chose (English unless they pick Chinese here) and puts it back on
every connect (keep_language).
"""
from __future__ import annotations

import json
import os
import struct

from beni import codec

U8, I16, STR = 2, 3, 12
QUIET_DB = -30.0         # the volume floor: Beni as quiet as it goes (used to mute the error beep)
SETTINGS = {
    "robot_volume_db": {"cat": 4, "id": 3, "type": I16, "min": -30.0, "max": 0.0},
    "intercom_volume_db": {"cat": 4, "id": 4, "type": I16, "min": -30.0, "max": 0.0},
    "noise_reduction": {"cat": 4, "id": 1, "type": U8, "bool": True},
    "voice_language": {"cat": 3, "id": 1, "type": U8, "choices": {"chinese": 1, "english": 2}},
    "wake_word": {"cat": 4, "id": 5, "type": U8, "bool": True},
    "wake_head_turn": {"cat": 4, "id": 6, "type": U8, "bool": True},
    "wake_led": {"cat": 4, "id": 7, "type": U8, "bool": True},
    "name": {"cat": 1, "id": 2, "type": STR, "max_len": 32},
    "record_sound": {"cat": 2, "id": 17, "type": 5, "bool": True},
}


class SettingsError(ValueError):
    pass


def encode_value(spec: dict, value) -> bytes:
    if spec["type"] == I16:
        db = float(value)
        if not spec["min"] <= db <= spec["max"]:
            raise SettingsError("volume must be %g..%g dB" % (spec["min"], spec["max"]))
        return struct.pack("<h", int(round(db * 100)))
    if spec["type"] == U8:
        if "choices" in spec:
            v = spec["choices"].get(str(value).lower(), value)
            if v not in spec["choices"].values():
                raise SettingsError("one of %s" % ", ".join(spec["choices"]))
            return bytes([int(v)])
        return bytes([1 if value in (True, 1, "1", "on", "true") else 0])
    b = str(value).strip().encode("utf-8")
    if len(b) > spec["max_len"]:
        raise SettingsError("at most %d bytes" % spec["max_len"])
    return b


def decode_value(spec: dict, hexv: str | None):
    b = bytes.fromhex(hexv or "")
    if spec["type"] == 5:
        return bool(struct.unpack("<i", b[:4])[0]) if len(b) >= 4 else None
    if spec["type"] == I16:
        return struct.unpack("<h", b[:2])[0] / 100.0 if len(b) >= 2 else None
    if spec["type"] == U8:
        if not b:
            return None
        if "choices" in spec:
            return next((k for k, v in spec["choices"].items() if v == b[0]), b[0])
        return bool(b[0])
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


class RobotSettings:
    def __init__(self, link, data_dir: str | None = None):
        self.link = link
        self._prefs = os.path.join(data_dir, "robot_prefs.json") if data_dir else None
        self.prefs = {"voice_language": "english"}
        try:
            with open(self._prefs or "", encoding="utf-8") as f:
                self.prefs.update(json.load(f))
        except (OSError, ValueError):
            pass
        self._mutes: set[str] = set()                 # active mute reasons (e.g. "manual", "drive", "nudge")
        self._normal_db = self.prefs.get("robot_volume_db")  # the volume to restore to when nothing is muting

    def _save_prefs(self):
        if not self._prefs:
            return
        with open(self._prefs + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.prefs, f)
        os.replace(self._prefs + ".tmp", self._prefs)

    async def keep_language(self) -> str | None:
        """On connect: if Beni's voice language isn't the one chosen, set it back. Returns what was done."""
        want = self.prefs.get("voice_language", "english")
        have = await self.get("voice_language")
        if have is None or have == want:
            return None
        await self.set("voice_language", want, remember=False)
        return "Beni's voice language was %s; set it back to %s" % (have, want)

    # ---- mute: quiet Beni's speaker (the HMS error beep can't be suppressed at the source, only the volume) ----
    async def _set_volume_raw(self, db: float):
        spec = SETTINGS["robot_volume_db"]
        db = max(spec["min"], min(spec["max"], float(db)))
        b = encode_value(spec, db)
        await self._call("common/set_parameter", {"category": spec["cat"], "parameterId": spec["id"],
                                                  "type": spec["type"], "len": len(b), "value": b.hex()})

    async def _apply_mute(self):
        target = QUIET_DB if self._mutes else (self._normal_db if self._normal_db is not None else 0.0)
        try:
            if abs((await self.get("robot_volume_db") or 99) - target) < 0.5:
                return
        except Exception:  # noqa: BLE001
            pass
        await self._set_volume_raw(target)

    async def mute(self, reason: str, on: bool) -> bool:
        """Add/remove a mute reason; Beni is quiet while any is active. On the first mute, the current volume is
        remembered as the level to restore to. Returns whether Beni is muted now."""
        had = bool(self._mutes)
        if on:
            if not self._mutes and self._normal_db is None:
                v = await self.get("robot_volume_db")
                self._normal_db = v if v is not None and v > QUIET_DB + 0.5 else 0.0
                self.prefs["robot_volume_db"] = self._normal_db
                self._save_prefs()
            self._mutes.add(reason)
        else:
            self._mutes.discard(reason)
        if bool(self._mutes) != had:
            await self._apply_mute()
        return bool(self._mutes)

    def muted(self) -> bool:
        return bool(self._mutes)

    async def keep_volume(self) -> None:
        """On connect: restore the remembered volume if a previous session left Beni muted (e.g. a crash mid-drive)."""
        if self._normal_db is not None and not self._mutes:
            try:
                if abs((await self.get("robot_volume_db") or 0) - self._normal_db) >= 0.5:
                    await self._set_volume_raw(self._normal_db)
            except Exception:  # noqa: BLE001
                pass

    async def _call(self, path: str, data: dict) -> dict:
        _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), 3000)
        return codec.decode_reply(path, plain)

    async def get(self, key: str):
        spec = SETTINGS[key]
        r = await self._call("common/get_parameter", {"category": spec["cat"], "parameterId": spec["id"]})
        if r.get("returnCode", 0) != 0:
            return None
        return decode_value(spec, r.get("value"))

    async def get_all(self) -> dict:
        out = {}
        for k in SETTINGS:
            try:
                out[k] = await self.get(k)
            except Exception:  # noqa: BLE001
                out[k] = None
        return out

    async def set(self, key: str, value, remember: bool = True):
        if key not in SETTINGS:
            raise SettingsError("unknown setting %s (allowed: %s)" % (key, ", ".join(SETTINGS)))
        spec = SETTINGS[key]
        if key == "record_sound":
            on = value in (True, 1, "1", "on", "true")
            r = await self._call("mic/source_select", {"kind": 1 if on else 0, "mac": "00" * 6})
            if r.get("retCode", 0) != 0:
                raise SettingsError("Beni refused record_sound (retCode %s)" % r.get("retCode"))
            import asyncio
            for _ in range(10):                          # md_audio updates the parameter a moment later
                if await self.get(key) == on:
                    break
                await asyncio.sleep(0.3)
            return await self.get(key)
        if key == "robot_volume_db":
            encode_value(spec, value)             # validates the range (raises SettingsError if out of bounds)
            self._normal_db = float(value)
            self.prefs["robot_volume_db"] = self._normal_db
            self._save_prefs()
            await self._apply_mute()              # apply the chosen level now, unless a mute is holding Beni quiet
            return await self.get(key)
        b = encode_value(spec, value)
        r = await self._call("common/set_parameter", {"category": spec["cat"], "parameterId": spec["id"],
                                                      "type": spec["type"], "len": len(b), "value": b.hex()})
        if r.get("returnCode", 0) != 0:
            raise SettingsError("Beni refused %s (returnCode %s)" % (key, r.get("returnCode")))
        if remember and key == "voice_language":
            self.prefs["voice_language"] = decode_value(spec, b.hex())
            self._save_prefs()
        return await self.get(key)
