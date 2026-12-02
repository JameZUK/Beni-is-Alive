"""Beni's own personality ("Ego", the official app's "Beni Interaction"): re_work/media/fw/FEATURES_GAP.md §3.1.

parameter/update {modeType 1, paramId 5, paramValue 0.0 ON | 2.0 OFF} (exactly those values; NOT the other way
round: checked live 2026-11-19, writing 0.0 turned status/scheduler/status.egoActive to 1 within 1.5 s, at 2.0 it
stayed 0 standing still in camera Manual, and Beni's gesture/touch reflexes ran all morning at 0.0), read back with
parameter/query {1, 5}; Beni persists it (md_function.camera.ego_enabled) and shows status/scheduler/status
.egoActive while it is doing something. Ego only runs standing still in camera Manual, not tracking or recording:
"Beni Beni" turns it towards you, gestures (thumb left/right = flips, open palm from afar = walks to you, V sign =
records 15 s), touch reactions, dancing to music it hears, idle breathing.

It moves the body by itself, so while the brain drives, dances or looks around the gateway switches it off and
puts the person's choice back afterwards (hold / release). The choice is kept in <data_dir>/ego.json too, because
Beni's own copy reads "off" while it is held.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Callable

from beni import codec

PARAM = 5
ON, OFF = 0.0, 2.0
WATCH_S = 5.0


class Ego:
    def __init__(self, link, data_dir: str | None = None):
        self.link = link
        self.path = os.path.join(data_dir, "ego.json") if data_dir else None
        self.desired: bool | None = None          # the person's choice
        self.applied: bool | None = None          # what Beni has now (as far as we know)
        self.holds: dict[str, Callable[[], bool]] = {}
        self.error: str | None = None
        self._lock = asyncio.Lock()
        self._watch: asyncio.Task | None = None
        self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                v = json.load(f).get("desired")
            self.desired = None if v is None else bool(v)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self):
        if not self.path:
            return
        try:
            with open(self.path + ".tmp", "w") as f:
                json.dump({"desired": self.desired, "saved": time.time()}, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass

    async def _call(self, path: str, data: dict) -> dict:
        _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), 3000)
        return codec.decode_reply(path, plain)

    async def query(self) -> bool | None:
        r = await self._call("parameter/query", {"modeType": 1, "paramId": PARAM})
        v = r.get("paramValue")
        self.applied = None if v is None else float(v) < 1.0
        return self.applied

    async def _write(self, on: bool):
        r = await self._call("parameter/update", {"modeType": 1, "paramId": PARAM, "paramValue": ON if on else OFF})
        if r.get("retCode", 0) not in (0, None):
            self.error = "Beni refused (retCode %s)" % r.get("retCode")
            raise RuntimeError(self.error)
        self.applied, self.error = on, None

    async def _apply(self, force: bool = False):
        """Bring Beni to what it should be now: the person's choice, unless something holds it off. Decided
        inside the lock, so interleaved hold() / release() / set() can't leave it the wrong way round.
        force: write even when Beni's state is unknown."""
        async with self._lock:
            want = bool(self.desired) and not self.holds
            if self.applied == want:
                return
            if self.applied is None and not force and not want and not self.desired:
                return                                 # unknown, and nobody wants it on: leave it
            await self._write(want)

    # ------------------------------------------------------------------ the person's switch
    async def set(self, on: bool) -> dict:
        self.desired = bool(on)
        self._save()
        await self._apply(force=True)
        return self.status()

    async def on_connect(self):
        """Once per Beni session: learn Beni's setting, or put the person's choice back if it differs (e.g. it
        was left off by a hold when the gateway restarted)."""
        self.holds.clear()
        try:
            beni = await self.query()
            if self.desired is None:
                self.desired = beni
                self._save()
            elif beni is not None and beni != self.desired:
                await self._apply(force=True)
        except Exception as e:  # noqa: BLE001
            self.error = "%s: %s" % (type(e).__name__, e)

    # ------------------------------------------------------------------ pausing it for the brain
    async def hold(self, who: str, alive: Callable[[], bool] | None = None):
        """Ego off while `who` is moving Beni (released by release(), or by the watcher once alive() is False)."""
        self.holds[who] = alive or (lambda: True)
        self._ensure_watch()
        try:
            await self._apply()
        except Exception as e:  # noqa: BLE001
            self.error = "%s: %s" % (type(e).__name__, e)

    async def release(self, who: str):
        self.holds.pop(who, None)
        try:
            await self._apply()
        except Exception as e:  # noqa: BLE001
            self.error = "%s: %s" % (type(e).__name__, e)

    def _ensure_watch(self):
        if self._watch is None or self._watch.done():
            try:
                self._watch = asyncio.get_running_loop().create_task(self._watcher(), name="beni-ego")
            except RuntimeError:
                pass

    async def _watcher(self):
        while self.holds:
            await asyncio.sleep(WATCH_S)
            for who, alive in list(self.holds.items()):
                try:
                    ok = alive()
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    await self.release(who)

    def status(self) -> dict:
        st = self.link.streams.get("status/scheduler/status") if hasattr(self.link, "streams") else None
        active = ((st.value if st else None) or {}).get("egoActive")
        return {"enabled": self.desired, "on_beni": self.applied, "active": bool(active) if active is not None else None,
                "paused_for": sorted(self.holds), "error": self.error}
