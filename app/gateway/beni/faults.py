"""Beni's faults (HMS), explained in plain English.

Beni's health manager broadcasts fault changes on status/hms/event_broadcast and answers
status/hms/query_active {filterKind, pad0, moduleId, requestId} with status/hms/active_snapshot
{faultCodes[], severities[], moduleIds[], ...} (re_work/media/fw/BEHAVIOURS.md §5). We ask for the active
set on every link-up and again after every broadcast, so the snapshot is always the source of truth.

Code layout 0xF0MMxxxx: module MM = 01 system, 02 video link, 03 control, 04 battery, 05 LTE, 06 remote,
07 freezer, 08 perception, 09 imaging, 0A upgrade. The explanations below are our own wording for the
faults a person would notice; anything else is shown by code and module.
"""
from __future__ import annotations

import itertools
import time

from beni import codec

MODULES = {0x01: "system", 0x02: "video link", 0x03: "motion control", 0x04: "battery", 0x05: "mobile data",
           0x06: "remote", 0x07: "freezer", 0x08: "obstacle sensing", 0x09: "camera", 0x0A: "firmware update"}
SEVERITY = {0: "info", 1: "warning", 2: "error", 3: "fatal"}   # wire numbering [C: Mondo SDK protocol-reference]

# code -> (short title, what it means for you)
EXPLAIN = {
    0xF0010001: ("Storage almost full", "Beni's internal storage is running out: free space in the gallery."),
    0xF0010002: ("SD card almost full", "The SD card is running out of space."),
    0xF0010003: ("Busy with a USB connection", "Files are being accessed over USB, so some features wait until that ends."),
    0xF0010004: ("Charging by cable", "Beni won't stand up while it charges from a cable."),
    0xF0010005: ("Battery under 25 %", "No jumps or flips until Beni has charged a bit."),
    0xF0010006: ("Battery under 10 %", "Movement is limited: time to go and charge."),
    0xF0010007: ("Low on space", "Under 1 GiB free on the storage Beni is using: clear some room in the gallery."),
    0xF0010008: ("SD card removed", "The SD card was taken out while Beni was recording."),
    0xF0010009: ("Shutting down", "Beni is powering off."),
    0xF0010010: ("Fan problem", "The cooling fan isn't working right; restart Beni."),
    0xF0010011: ("Too hot", "Beni is overheating and has sat down to cool off."),
    0xF0010012: ("Exporting logs", "Beni is busy exporting its logs; it will sit until that's done."),
    0xF0020001: ("Weak video signal", "The live video link is weak: move Beni closer to the Wi-Fi."),
    0xF0020002: ("Video interference", "The live video link is getting interference."),
    0xF0020003: ("Video feed problem", "The live video stopped working; restarting Beni usually fixes it."),
    0xF0030101: ("Balance sensor not responding", "Beni's motion sensor stopped answering; restart it if it continues."),
    0xF0030102: ("Balance sensor readings off", "Beni's motion sensor reported odd values; restart it if it continues."),
    0xF0030301: ("Depth feed hiccup", "Beni briefly lost its depth-camera data."),
    0xF0030201: ("Motor problem", "One of the motors reported an error."),
    0xF0030202: ("Motor getting hot", "A motor is warm, so some moves are switched off for now."),
    0xF0030203: ("Something is blocking a motor", "A leg, wheel or the head can't move freely: check nothing is caught."),
    0xF0030204: ("Motor problem", "One of the motors reported an error."),
    0xF0030205: ("Something is blocking a motor", "A motor can't move freely: check nothing is caught."),
    0xF0030206: ("Something is blocking a motor", "A motor can't move freely: check nothing is caught."),
    0xF0030401: ("Tilted", "Beni noticed it was tilted."),
    0xF0030402: ("Lost the control signal", "Beni's drive-command stream was interrupted."),
    0xF0030403: ("Flip didn't land well", "A flip ended in a bad position, or Beni fell after landing."),
    0xF0031001: ("Head stuck", "The head couldn't return to its start position: check for anything in the way."),
    0xF0031002: ("Legs stuck", "The legs couldn't return to their start position: check for anything in the way."),
    0xF0031003: ("Couldn't stand up", "Make sure Beni is fully folded and its legs are free, then try again."),
    0xF0031004: ("Wheel problem", "Check the wheels."),
    0xF0031005: ("Not activated", "Beni hasn't been activated, so it stops standing up after a few tries."),
    0xF0031006: ("Carrying too much", "The load is over the limit: jumps and flips are off."),
    0xF0031007: ("Legs not home", "The legs didn't get back to the folded position: put Beni on a flat floor."),
    0xF0040001: ("Battery over-voltage", "Unplug the charger."),
    0xF0040002: ("Battery very low", "Charge Beni soon."),
    0xF0040003: ("Battery over-current", "Too much power was drawn; check for a heavy load."),
    0xF0040004: ("Battery too hot", "Let Beni cool down before using it again."),
    0xF0040005: ("Battery cold", "Performance may be limited until the battery warms up."),
    0xF0040006: ("Battery protection tripped", "The battery's short-circuit protection triggered."),
    0xF0040007: ("Battery not talking", "Beni can't talk to its battery controller; restart it."),
    0xF0040008: ("Charger not talking", "Beni can't talk to its charging chip; restart it."),
    0xF0040009: ("Battery wearing out", "The battery's health is low; it will need replacing."),
    0xF004000A: ("Battery failed", "The battery reports a permanent failure: stop using it."),
    0xF0080001: ("Going too fast to avoid things well", "Obstacle avoidance works less well at this speed."),
    0xF0080002: ("Too dark", "Obstacle avoidance switches off in low light (under 10 lux) until it's brighter: turn a light on."),
    0xF0080003: ("Obstacle avoidance not working", "Restart Beni."),
    0xF0080004: ("Bump!", "Beni detected a collision: check it and its surroundings."),
    0xF0080005: ("Too dark for stairs", "Automatic stair climbing is off in low light."),
    0xF0080006: ("Obstacle camera problem", "Obstacle avoidance is off until the depth cameras recover."),
    0xF0080007: ("Leaning too far", "Obstacle avoidance is weaker while Beni leans forward or back."),
    0xF008000C: ("Driving limited", "Something like grass is confusing obstacle avoidance."),
    0xF0090001: ("Camera problem", "The main camera reported an error."),
    0xF0090002: ("Dirty lens", "The lens or its cover looks dirty or fogged: give it a wipe."),
    0xF00A0001: ("Firmware out of step", "Some parts of Beni are on different firmware versions."),
    0xF00A0002: ("Updating", "A firmware update is in progress; Beni won't move until it finishes."),
}


def full_code(module_id: int | None, fault_code: int) -> int:
    """Beni sends the code split (live 2026-11-17: moduleId 0xF008 + faultCode 3 = 0xF0080003)."""
    fault_code = int(fault_code or 0)
    if fault_code < 0x10000 and module_id and int(module_id) > 0xFF:
        return (int(module_id) << 16) | fault_code
    return fault_code


COLLISION = 0xF0080004
UPGRADE = 0xF00A0002     # firmware upgrade in progress; external motion control prohibited (SDK)
KIND_CLEAR = 2      # event kind: 1 asserted, 2 cleared, 3 updated [C: Mondo SDK protocol-reference /status/hms/event_broadcast]


def explain(code: int, severity: int | None = None) -> dict:
    title, detail = EXPLAIN.get(code, (None, None))
    module = MODULES.get((code >> 16) & 0xFF, "unknown")
    return {"code": "0x%08X" % code, "title": title or "%s fault" % module.capitalize(),
            "detail": detail or "Beni reported fault 0x%08X in its %s." % (code, module),
            "module": module, "severity": SEVERITY.get(severity, str(severity)) if severity is not None else None}


PROMPT_KEEP_MS = 60000


class Faults:
    def __init__(self, link):
        self.link = link
        self.active: list[dict] = []
        self.updated_ms = 0
        self._req = itertools.count(1)
        self._pending = False
        self._events: dict[tuple, dict] = {}      # (code, instance) -> explanation, from broadcasts
        self.prompts: list[dict] = []             # Beni's "I can't do that" prompts (hms/action_request)

    def on_snapshot(self, v: dict):
        codes = v.get("faultCodes") or []
        mods = v.get("moduleIds") or []
        sev = v.get("severities") or []
        insts = v.get("instanceIds") or []
        self._events = {(full_code(mods[i] if i < len(mods) else None, c), insts[i] if i < len(insts) else 0):
                        explain(full_code(mods[i] if i < len(mods) else None, c), sev[i] if i < len(sev) else None)
                        for i, c in enumerate(codes)}
        self.active = list(self._events.values())
        self.updated_ms = int(time.time() * 1000)

    def on_event(self, v: dict):
        """A fault changed. Apply it (assert/update adds, clear removes), then ask for the full active set,
        which replaces this when Beni answers (it didn't, live 2026-11-17, so the events are the fallback)."""
        import asyncio
        code = full_code(v.get("moduleId"), v.get("faultCode"))
        key = (code, v.get("instanceId") or 0)
        if v.get("kind") == KIND_CLEAR:
            self._events.pop(key, None)
        elif code:
            self._events[key] = explain(code, v.get("severity"))
            if code == COLLISION:                     # Beni's own collision detector: stop whatever is driving
                drive = getattr(self.link, "drive", None)
                if drive is not None:
                    drive.note_bump("Beni's collision detector")
        self.active = list(self._events.values())
        self.updated_ms = int(time.time() * 1000)
        if not self._pending:
            self._pending = True
            asyncio.get_running_loop().create_task(self.query())

    async def query(self):
        try:
            data = codec.encode_request("status/hms/query_active",
                                        {"filterKind": 0, "pad0": 0, "moduleId": 0, "requestId": next(self._req)}, None)
            await self.link.request("status/hms/query_active", data, 3000)
        except Exception:  # noqa: BLE001 - link down etc.: the next link-up asks again
            pass
        finally:
            self._pending = False

    def reset(self):
        """A new link session (Beni may have rebooted): faults from before don't carry over. 'Shutting down'
        from the last power-off is never cleared by Beni, so it stayed on the list (live 2026-11-18)."""
        self._events.clear()
        self.active = []
        self.updated_ms = int(time.time() * 1000)

    def on_action_request(self, d: dict) -> dict:
        """Beni asks the app to tell the person something (re_work/media/fw/BEHAVIOURS.md §5): action 1 = buzz the
        phone, 2 = a "temporarily unavailable" notice, for the fault in sourceFaultCode (e.g. no jump under 25 %
        battery, stand-up blocked). Kept for 60 s for the app and the brain; the link answers it."""
        e = explain(int(d.get("sourceFaultCode") or 0), d.get("sourceSeverity"))
        p = {**e, "action": {1: "vibrate", 2: "unavailable"}.get(d.get("actionId"), d.get("actionId")),
             "ts": int(time.time() * 1000)}
        self.prompts = [x for x in self.prompts if p["ts"] - x["ts"] < PROMPT_KEEP_MS][-9:] + [p]
        return p

    def recent_prompts(self) -> list[dict]:
        now = int(time.time() * 1000)
        return [{**x, "age_ms": now - x["ts"]} for x in self.prompts if now - x["ts"] < PROMPT_KEEP_MS]

    def drive_block(self) -> str | None:
        """Why the gateway refuses to drive right now because of an active fault, or None. The SDK states
        external motion control is prohibited during a firmware upgrade (0xF00A0002)."""
        if any(f.get("code") == "0x%08X" % UPGRADE for f in self.active):
            return "a firmware update is in progress: Beni won't move until it finishes"
        return None

    def status(self) -> dict:
        return {"active": self.active, "updated_ms": self.updated_ms, "prompts": self.recent_prompts()}

    def summary(self) -> str:
        said = "; ".join("Beni just refused something: %s (%s)" % (x["title"], x["detail"]) for x in self.recent_prompts())
        if not self.active:
            return "no active faults" + ("; " + said if said else "")
        return "; ".join("%s (%s)" % (f["title"], f["detail"]) for f in self.active) + ("; " + said if said else "")
