import asyncio
from types import SimpleNamespace as NS

from beni import games


def make(robot_state=3):
    streams = {
        "status/robot/status": NS(value={"robotState": robot_state}, ts=1),
        "status/scheduler/status": NS(value={"isLocked": 0, "currentMode": 1, "subMode": 0}, ts=1),
        "status/game/status": NS(value={}, ts=0),
    }
    g = games.Games(NS(state="ready", streams=streams, follow=NS(mode=None)))
    sent = []

    async def cmd(path, data, timeout_ms=5000):
        sent.append((path, dict(data)))
        if path == "mission/request":
            if data["missionId"] == 2:                # board goes to Preview after the game mission
                streams["status/game/status"] = NS(value={"gameType": data["subMode"], "state": 1, "sessionId": 0}, ts=2)
            return {"resultCode": 0, "currentMissionId": data["missionId"], "currentSubMode": data["subMode"]}
        if path == "game/control":
            if data["action"] == 1:
                streams["status/game/status"] = NS(value={"gameType": data["gameType"], "state": 2, "sessionId": 7}, ts=3)
            return {"retCode": 0, "gameType": data["gameType"], "action": data["action"], "sessionId": 7}
        return {}

    g._cmd = cmd
    return g, sent


def test_start_is_mission_then_control_and_exit_is_pause_then_manual():
    g, sent = make()
    st = asyncio.run(g.start(16))
    assert st["active"] == 16
    assert sent[0] == ("mission/request", {"version": 1, "missionId": 2, "subMode": 16, "modeParams": "00" * 9})
    assert sent[1] == ("game/control", {"timestampNs": 0, "version": 1, "gameType": 16, "action": 1, "flags": 0,
                                        "sessionId": 0, "paramHash": 0})
    asyncio.run(g.exit())
    assert sent[2][0] == "game/control" and sent[2][1]["action"] == 3 and sent[2][1]["sessionId"] == 7
    assert sent[3] == ("mission/request", {"version": 1, "missionId": 1, "subMode": 0, "modeParams": "00" * 9})
    assert g.active is None


def test_needs_standing():
    import pytest
    g, sent = make(robot_state=0)
    with pytest.raises(games.GameError, match="standing"):
        asyncio.run(g.start(18))
    assert sent == []


def test_phone_motion_feeds_the_tilt_games_only():
    import asyncio
    from beni import proto
    g, sent = make()
    out = []

    async def request(path, data, timeout_ms=None, envelope=None):
        out.append((path, proto.decode("GamePlayerInputData", data)))
        return "", b"", 1.0
    g.link.request = request
    assert asyncio.run(g.feed_input([0, 0, 1], [0, 0, 0], [0, 5, 0])) is False     # no game: nothing sent
    asyncio.run(g.start(17))
    assert asyncio.run(g.feed_input([0, 0, 1], [1, 2, 3], [2, -10, 90])) is True
    path, d = out[-1]
    assert path == "game/player_input" and d["gameType"] == 17 and d["sessionId"] == 7 and d["flags"] == 5
    assert d["attitudeDeg"] == [2.0, -10.0, 90.0] and d["source"] == 2 and d["playerSlot"] == 255
