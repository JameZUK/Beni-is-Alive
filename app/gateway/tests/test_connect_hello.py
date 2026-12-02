"""The connect hello (chime + eye flash, rate-limited, switchable) and the clock left alone when it's close."""
import asyncio
import time

from beni import eyes as E
from beni import link as L



def _link_cls():
    return next(v for v in vars(L).values() if isinstance(v, type) and hasattr(v, "_hello") and hasattr(v, "_clock_skew"))


def test_hello_plays_both_sounds_flashes_and_is_rate_limited(monkeypatch):
    cls = _link_cls()
    played = []

    async def fake_play(link, path, seconds=2.0):
        played.append(path)
        return {}

    from beni import sfx
    monkeypatch.setattr(sfx, "play_device", fake_play)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(L.asyncio, "sleep", lambda s: real_sleep(0))
    o = cls.__new__(cls)
    o._hello_at, o.brain, o._event = -1e9, None, lambda *a: None
    o.eyes = E.Eyes(o)
    asyncio.run(o._hello())
    assert played == list(L.HELLO_SOUNDS) and o.eyes.current()[0] == "hello"
    asyncio.run(o._hello())                                    # straight after: not again
    assert len(played) == 2


def test_hello_switch_off(monkeypatch):
    cls = _link_cls()
    o = cls.__new__(cls)
    o._hello_at, o._event = -1e9, lambda *a: None
    o.brain = type("B", (), {"settings": {"connect_hello": False}})()
    o.eyes = E.Eyes(o)
    asyncio.run(o._hello())
    assert o.eyes._flash is None


def test_hello_flash_fades_out():
    f = E.p_hello()
    assert max(f(0.1)) > 0 and f(0.3) == [0] * E.N and sum(f(E.HELLO_S)) == 0


def test_clock_skew_from_the_black_box_date(monkeypatch):
    cls = _link_cls()
    import email.utils

    class R:
        headers = {"date": email.utils.formatdate(time.time() + 1.2, usegmt=True)}

    class Pose:
        async def _get(self, path):
            return R()
    o = cls.__new__(cls)
    o.pose = Pose()
    s = asyncio.run(o._clock_skew())
    assert 0.5 < s < 2.5 and abs(s) < L.CLOCK_FIX_S
