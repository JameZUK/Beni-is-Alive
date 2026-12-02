"""Beni's voice language is kept on the chosen one (English by default) on every connect (beni/robotsettings.py)."""
import asyncio

from beni import robotsettings as R


class FakeRS(R.RobotSettings):
    def __init__(self, data_dir, have):
        super().__init__(None, data_dir)
        self.have, self.sent = have, []

    async def _call(self, path, data):
        if path == "common/set_parameter":
            self.sent.append(data["value"])
            self.have = {"01": "chinese", "02": "english"}[data["value"]]
            return {"returnCode": 0}
        return {"returnCode": 0, "value": {"chinese": "01", "english": "02"}[self.have]}


def test_puts_english_back_and_keeps_a_chosen_chinese(tmp_path):
    rs = FakeRS(str(tmp_path), "chinese")
    assert "set it back to english" in asyncio.run(rs.keep_language()) and rs.sent == ["02"]
    assert asyncio.run(rs.keep_language()) is None                       # already English: nothing sent
    asyncio.run(rs.set("voice_language", "chinese"))                     # the person picks Chinese
    rs2 = FakeRS(str(tmp_path), "chinese")                               # after a gateway restart
    assert rs2.prefs["voice_language"] == "chinese" and asyncio.run(rs2.keep_language()) is None


def test_record_sound_goes_through_mic_source_select(tmp_path):
    import asyncio

    class RS(R.RobotSettings):
        def __init__(self):
            super().__init__(None, str(tmp_path))
            self.on, self.calls = 0, []

        async def _call(self, path, data):
            self.calls.append((path, data))
            if path == "mic/source_select":
                self.on = 1 if data["kind"] == 1 else 0
                return {"retCode": 0}
            assert (data["category"], data["parameterId"]) == (2, 17)
            return {"returnCode": 0, "value": (self.on).to_bytes(4, "little").hex()}
    rs = RS()
    assert asyncio.run(rs.get("record_sound")) is False
    assert asyncio.run(rs.set("record_sound", True)) is True
    assert rs.calls[1] == ("mic/source_select", {"kind": 1, "mac": "000000000000"})
