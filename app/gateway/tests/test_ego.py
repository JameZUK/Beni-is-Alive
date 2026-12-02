"""Beni's own personality switch (beni/ego.py): the person's choice, paused while the brain moves Beni."""
import asyncio
from types import SimpleNamespace as NS

from beni import drive as DR
from beni import ego as E


def make(tmp_path, on_beni=2.0):
    link = NS(streams={"status/scheduler/status": NS(value={"egoActive": 0})})
    e = E.Ego(link, str(tmp_path))
    beni = {"v": on_beni}
    sent = []

    async def call(path, data):
        sent.append((path, dict(data)))
        if path == "parameter/query":
            return {"modeType": 1, "paramId": 5, "retCode": 0, "paramValue": beni["v"]}
        beni["v"] = data["paramValue"]
        return {"retCode": 0}
    e._call = call
    return e, beni, sent


def test_learns_beni_s_setting_then_keeps_the_person_s_choice(tmp_path):
    e, beni, sent = make(tmp_path, on_beni=2.0)
    asyncio.run(e.on_connect())
    assert e.desired is False and e.applied is False
    asyncio.run(e.set(True))
    assert beni["v"] == 0.0 and sent[-1] == ("parameter/update", {"modeType": 1, "paramId": 5, "paramValue": 0.0})
    e2, beni2, _ = make(tmp_path, on_beni=2.0)        # a gateway restart while a hold had it off
    asyncio.run(e2.on_connect())
    assert e2.desired is True and beni2["v"] == 0.0   # the person's choice is put back


def test_paused_while_the_brain_moves_and_restored_after(tmp_path):
    e, beni, _ = make(tmp_path, on_beni=0.0)

    async def run():
        await e.on_connect()
        await e.hold("brain")
        assert beni["v"] == 2.0 and e.status()["paused_for"] == ["brain"]
        await e.set(True)                              # switching it on while held waits for the release
        assert beni["v"] == 2.0
        await e.release("brain")
        assert beni["v"] == 0.0
    asyncio.run(run())


def test_a_forgotten_hold_is_released_by_the_watcher(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "WATCH_S", 2.01)
    e, beni, _ = make(tmp_path, on_beni=0.0)

    async def run():
        await e.on_connect()
        busy = {"v": True}
        await e.hold("brain", lambda: busy["v"])
        assert beni["v"] == 2.0
        busy["v"] = False                              # the turn ended without releasing (an error, say)
        await asyncio.sleep(2.05)
        assert beni["v"] == 0.0 and not e.holds
    asyncio.run(run())


def test_off_stays_off(tmp_path):
    e, beni, sent = make(tmp_path, on_beni=2.0)

    async def run():
        await e.on_connect()
        await e.hold("brain")
        await e.release("brain")
    asyncio.run(run())
    assert [p for p, _ in sent] == ["parameter/query"]   # nothing to pause, nothing to restore


def test_stand_hold_keeps_beni_standing_without_a_client():
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    c = Clock()
    d = DR.DriveController(clock=c)
    d.engage()
    d.arm(owner="ego")
    d.stand_hold(60)
    c.t += DR.AUTOFOLD_S + 5
    d.frame()
    assert d.state == "armed" and 0 < d.stand_hold_left() <= 60
    c.t += 60
    d.frame()
    assert d.state == "locked"                         # time's up: the usual auto-fold
    d.arm(owner="ego")
    d.stand_hold(600)
    d.disarm()
    assert d.stand_hold_left() == 0
