"""Games, started the way the official app does it (re_work/media/GAMES.md, static RE 2026-11-17).

Beni ignores game/control while it is in camera mode: the app always switches the scheduler into the
game mission first, waits for the game board to report "Preview", and only then starts the round.

Start (Beni standing, not tracking):
  1. mission/request {version 1, missionId 2 (game), subMode = gameType, modeParams 9 x 00}
     -> resultCode 0, currentMissionId 2, currentSubMode = gameType
  2. except Tug of War: wait <= 3 s for status/game/status {gameType G, state 1 (preview)} newer than before
  3. game/control {timestampNs 0, version 1, gameType G, action 1 (start), flags 0, sessionId 0, paramHash 0}
     -> retCode 0 and the new sessionId
Exit (what the app does): game/control pause (action 3) with the current session, then
mission/request {1, 1 (camera), 0 (Manual), 9 x 00}; a 2 s timeout on the mission counts as left.
Most games are played with the Motion Tracker (its game key); the board takes it from there.
"""
from __future__ import annotations

import asyncio
import time

from beni import codec

GAMES = {16: "Treasure hunt", 17: "Motion sense", 18: "Tug of war", 19: "AR racing", 20: "Camera battle",
         21: "Hold your ground"}
NO_PREVIEW = {18}                                     # tug of war: the app sends only the mission on entry
ACTIONS = {"start": 1, "stop": 2, "pause": 3, "resume": 4, "reset": 5, "restart": 6}
RET = {1: "invalid parameter", 2: "game mismatch", 3: "not possible in this phase", 4: "busy", 255: "unknown error"}
SUBRET = {1404: "Beni has to be standing", 1403: "Beni's position isn't available"}
ZERO9 = "00" * 9


class GameError(RuntimeError):
    pass


TILT_GAMES = (17, 21)              # Motion Sense, Hold Ground: played by tilting the phone


class Games:
    def __init__(self, link):
        self.link = link
        self.active: int | None = None
        self.last: dict = {}

    def _stream(self, key: str) -> dict:
        st = self.link.streams.get(key)
        return (st.value if st else None) or {}

    def _stream_ts(self, key: str) -> float:
        st = self.link.streams.get(key)
        return getattr(st, "ts", 0) or 0

    async def _cmd(self, path: str, data: dict, timeout_ms: int = 5000) -> dict:
        try:
            _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), timeout_ms)
        except TimeoutError as e:
            raise GameError("Beni didn't answer %s" % path) from e
        if not plain:
            return {}
        return {k: v for k, v in codec.decode_reply(path, plain).items() if not k.startswith("_")}

    async def _mission(self, mission_id: int, sub_mode: int, timeout_ms: int = 5000) -> dict:
        r = await self._cmd("mission/request", {"version": 1, "missionId": mission_id, "subMode": sub_mode,
                                                "modeParams": ZERO9}, timeout_ms)
        f = getattr(self.link, "follow", None)
        if f is not None and hasattr(f, "omni"):
            f.omni = False                             # any other mission, or Manual with the omni flag clear
            if getattr(self.link, "drive", None) is not None:
                self.link.drive.omni = False
        return r

    async def feed_input(self, acc, gyro, att, period_us: int = 20000) -> bool:
        """Phone motion for Motion Sense (17) and Hold Ground (21): game/player_input, ~50 Hz, stale after
        300-400 ms (re_work/media/fw/BEHAVIOURS.md §4): {timestampNs, version 2, gameType, playerSlot 255,
        source 2 (phone), flags 0x05 (sensor ready, foreground), profileId 0, sessionId, seq, samplePeriodUs,
        accG[3] (g), gyroDps[3], attitudeDeg[3] [roll, pitch, yaw]}. Returns False if no tilt game is on."""
        g = self._stream("status/game/status")
        game = self.active or g.get("gameType")
        if game not in TILT_GAMES or self.link.state != "ready":
            return False
        clip = lambda v, lim: [max(-lim, min(lim, float(x))) for x in (list(v) + [0, 0, 0])[:3]]   # noqa: E731
        self.input_seq = (getattr(self, "input_seq", 0) + 1) & 0xFFFFFFFF
        data = codec.encode_request("game/player_input", {
            "timestampNs": time.time_ns(), "version": 2, "gameType": game, "playerSlot": 255, "source": 2,
            "flags": 0x05, "profileId": 0, "sessionId": int(g.get("sessionId") or 0), "seq": self.input_seq,
            "samplePeriodUs": max(1000, min(200000, int(period_us))), "accG": clip(acc, 16.0),
            "gyroDps": clip(gyro, 4000.0), "attitudeDeg": clip(att, 360.0)}, None)
        await self.link.request("game/player_input", data)
        self.inputs = getattr(self, "inputs", 0) + 1
        return True

    def status(self) -> dict:
        g = self._stream("status/game/status")
        s = self._stream("status/scheduler/status")
        return {"active": self.active, "label": GAMES.get(self.active) if self.active else None,
                "board": {"gameType": g.get("gameType"), "state": g.get("state"), "subState": g.get("subState"),
                          "sessionId": g.get("sessionId"), "players": g.get("playerCount")} if g else None,
                "scheduler": {"mission": s.get("currentMode"), "sub_mode": s.get("subMode")},
                "games": [{"id": k, "label": v} for k, v in GAMES.items()], "last": self.last,
                "tilt_game": (self.active or g.get("gameType")) in TILT_GAMES, "inputs": getattr(self, "inputs", 0)}

    async def start(self, game: int) -> dict:
        game = int(game)
        if game not in GAMES:
            raise GameError("unknown game %s" % game)
        if self.link.state != "ready":
            raise GameError("Beni is not connected")
        f = getattr(self.link, "follow", None)
        if f is not None and f.mode:
            raise GameError("stop tracking first")
        rs = self._stream("status/robot/status").get("robotState")
        sch = self._stream("status/scheduler/status")
        if rs != 3 or sch.get("isLocked") == 1:
            raise GameError("Beni has to be standing to play (stand it up first)")
        before = self._stream_ts("status/game/status")
        ack = await self._mission(2, game)
        if ack.get("resultCode", 1) != 0:
            raise GameError("Beni refused game mode (resultCode %s)" % ack.get("resultCode"))
        if game not in NO_PREVIEW:                    # wait for the board's Preview, as the app does
            t_end = time.monotonic() + 3.0
            while time.monotonic() < t_end:
                g = self._stream("status/game/status")
                if self._stream_ts("status/game/status") > before and g.get("gameType") == game and g.get("state") == 1:
                    break
                await asyncio.sleep(0.1)
        r = await self._cmd("game/control", {"timestampNs": 0, "version": 1, "gameType": game, "action": 1,
                                             "flags": 0, "sessionId": 0, "paramHash": 0})
        self.last = {"action": "start", "game": game, "reply": r, "ts": int(time.time() * 1000)}
        if r and r.get("retCode", 0) != 0:
            why = SUBRET.get(r.get("subRetCode")) or RET.get(r.get("retCode"), "retCode %s" % r.get("retCode"))
            raise GameError("Beni couldn't start %s: %s" % (GAMES[game], why))
        self.active = game
        return self.status()

    async def action(self, name: str) -> dict:
        if name not in ACTIONS:
            raise GameError("action must be one of %s" % ", ".join(ACTIONS))
        g = self._stream("status/game/status")
        game, session = self.active or g.get("gameType"), g.get("sessionId")
        if not game or not session:
            raise GameError("no game is running")
        r = await self._cmd("game/control", {"timestampNs": 0, "version": 1, "gameType": game, "action": ACTIONS[name],
                                             "flags": 0, "sessionId": session, "paramHash": 0})
        self.last = {"action": name, "game": game, "reply": r, "ts": int(time.time() * 1000)}
        if r and r.get("retCode", 0) != 0:
            raise GameError("Beni refused %s: %s" % (name, RET.get(r.get("retCode"), r.get("retCode"))))
        return self.status()

    async def exit(self) -> dict:
        """Leave the game as the app does: pause the round (if any), then back to the camera mission."""
        g = self._stream("status/game/status")
        if g.get("sessionId") and (self.active or g.get("gameType")):
            try:
                await self.action("pause")
            except Exception:  # noqa: BLE001 - leaving matters more than the pause
                pass
        try:
            await self._mission(1, 0, timeout_ms=2000)
        except GameError:
            pass                                      # the app treats a timeout here as "left anyway"
        self.active = None
        return self.status()
