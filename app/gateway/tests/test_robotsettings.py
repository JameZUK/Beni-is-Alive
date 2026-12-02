"""The allow-listed system settings (beni/robotsettings.py)."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from beni import robotsettings as R


def make():
    store = {(4, 3): (3, "0000"), (3, 1): (2, "02"), (4, 1): (2, "01"), (1, 2): (12, "")}
    sent = []
    rs = R.RobotSettings(NS())

    async def call(path, data):
        sent.append((path, data))
        key = (data["category"], data["parameterId"])
        if path == "common/set_parameter":
            store[key] = (data["type"], data["value"])
            return {"returnCode": 0}
        t, v = store.get(key, (0, ""))
        return {"returnCode": 0, "type": t, "len": len(v) // 2, "value": v}
    rs._call = call
    return rs, store, sent


def test_volume_is_millibels_and_only_ever_quieter():
    rs, store, sent = make()
    assert asyncio.run(rs.set("robot_volume_db", -12)) == -12.0
    assert store[(4, 3)] == (3, "50fb")                  # -1200 mB = 0xfb50, int16 little-endian
    with pytest.raises(R.SettingsError):
        asyncio.run(rs.set("robot_volume_db", 3))          # never louder than Beni's own 0 dB
    with pytest.raises(R.SettingsError):
        asyncio.run(rs.set("activate_state", 0))           # not on the list


def test_language_name_and_switches():
    rs, store, sent = make()
    assert asyncio.run(rs.get("voice_language")) == "english"
    assert asyncio.run(rs.set("voice_language", "chinese")) == "chinese" and store[(3, 1)] == (2, "01")
    assert asyncio.run(rs.set("noise_reduction", False)) is False
    assert asyncio.run(rs.set("name", "Beni")) == "Beni"
    with pytest.raises(R.SettingsError):
        asyncio.run(rs.set("name", "x" * 40))


def test_mute_layers_reasons_and_restores_the_volume():
    rs, store, sent = make()
    asyncio.run(rs.set("robot_volume_db", -6))                     # the user's chosen volume
    assert asyncio.run(rs.mute("drive", True)) is True and rs.muted()
    assert asyncio.run(rs.get("robot_volume_db")) == R.QUIET_DB    # muted to the floor
    asyncio.run(rs.mute("manual", True))                          # a second reason stacks
    assert asyncio.run(rs.mute("drive", False)) is True           # one unmute: manual still holds it quiet
    assert asyncio.run(rs.get("robot_volume_db")) == R.QUIET_DB
    assert asyncio.run(rs.mute("manual", False)) is False and not rs.muted()
    assert asyncio.run(rs.get("robot_volume_db")) == -6.0         # last unmute restores the user's volume
