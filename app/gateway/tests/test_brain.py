"""Brain tool loop with a fake Anthropic client (no network, no key)."""
import asyncio
import time
from types import SimpleNamespace as NS

import pytest

from beni import brain


class FakeDrive:
    state, owner, robot_state = "off", None, 0

    def disarm(self, why=""):
        self.state = "locked"


class FakeLink:
    state = "not-ready"                    # so the brain does not try to speak
    streams = {}
    drive = FakeDrive()

    async def snapshot(self, width, mode):
        return b"\xff\xd8jpeg\xff\xd9", {"age_ms": 5}


class FakeMessages:
    def __init__(self):
        self.calls = []

    async def create(self, **kw):
        self.calls.append(kw)
        if len(self.calls) == 1:           # first: ask to look
            return NS(stop_reason="tool_use", content=[NS(type="tool_use", id="t1", name="look", input={})])
        return NS(stop_reason="end_turn", content=[NS(type="text", text="I see a cosy room.")])


def test_ask_runs_tools_and_keeps_text_history():
    fm = FakeMessages()
    b = brain.Brain(FakeLink(), client=NS(messages=fm))
    out = asyncio.run(b.ask("What can you see?"))
    assert out["reply"] == "I see a cosy room." and out["actions"][0]["tool"] == "look"
    msgs = fm.calls[1]["messages"]               # same list object the brain kept appending to
    tool_result = next(m["content"][0] for m in msgs if m["role"] == "user" and isinstance(m["content"], list))
    assert tool_result["type"] == "tool_result" and tool_result["content"][0]["type"] == "image"
    assert fm.calls[0]["model"] == brain.MODEL and fm.calls[0]["output_config"] == {"effort": b.settings["effort"]}
    assert b.history == [{"role": "user", "content": "What can you see?"},
                         {"role": "assistant", "content": "I see a cosy room."}]


def test_no_key_is_reported():
    import os
    old = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        brain.KEY_FILE = "/nonexistent/key"
        assert brain.Brain(FakeLink()).status()["enabled"] is False
    finally:
        if old:
            os.environ["ANTHROPIC_API_KEY"] = old


def test_wake_word_matches_whisper_spellings():
    from beni import voice
    for t in ("Beni, what time is it", "Hey Binnie can you look", "Benny! come here", "OK Penny look",
              "Beany, drive over there", "Binny look", "Bonnie, come here", "Benji, hello", "Beanie?"):
        assert voice.WAKE_RE.search(t), t
    for t in ("put the bin in the kitchen", "being honest", "a bean salad", "Benin is a country", "Ben said"):
        assert not voice.WAKE_RE.search(t), t


def test_settings_validate_and_persist(tmp_path):
    import pytest
    b = brain.Brain(FakeLink(), client=NS(messages=FakeMessages()), data_dir=str(tmp_path))
    assert b.settings["voice"].startswith("b") and b.settings["speed"] == 1.0   # British, full speed
    b.update_settings({"voice": "bm_george", "effort": "high", "speed": 0.6, "gear": "medium"})
    for bad in ({"effort": "turbo"}, {"speed": 2}, {"gear": "warp"}, {"voice": "../etc"}):
        with pytest.raises(ValueError):
            b.update_settings(bad)
    again = brain.Brain(FakeLink(), data_dir=str(tmp_path))
    assert again.settings == {"voice": "bm_george", "effort": "high", "speed": 0.6, "gear": "medium",
                              "listening": False, "chimes": True, "personality": "cheeky", "mood_eyes": True,
                              "kws_mode": "beni", "kws_threshold": 0.7, "kws_gain": 4.0, "nav_look": True, "connect_hello": True}


class MoveDrive:
    """Drive controller stand-in: records inputs; Beni 'stands' at once."""
    def __init__(self):
        self.state, self.owner, self.robot_state, self.gear, self.cap = "off", None, 0, 0, 0.2
        self.inputs = []
        self.avoid_calls = []

    def set_avoidance(self, on):
        self.avoid_calls.append(bool(on))

    def engage(self):
        self.state = "locked"

    def arm(self, cap=None, owner=None):
        self.state, self.owner, self.cap, self.robot_state = "armed", owner, cap, 3

    def update(self, owner=None, **axes):
        self.inputs.append(axes)

    def set_gear(self, g):
        self.gear = {"low": 0, "medium": 1, "high": 2}[g]


class MoveLink(FakeLink):
    def __init__(self, flags=11, obstacle=0):
        self.drive = MoveDrive()
        self.streams = {"status/scheduler/status": NS(value={"obstacleAvoidanceFlags": flags}),
                        "status/robot/status": NS(value={"obstacleDis": obstacle, "velocity": 40, "tripOdomDis": 1.0})}


def test_move_nudge_pushes_with_avoidance_off_then_restores():
    link = MoveLink(flags=0)                           # avoidance not even requested
    out = asyncio.run(brain.Brain(link)._move({"forward": 0.8, "seconds": 0.3, "nudge": True}))
    # nudge bypasses the "avoidance on" refusal, drives gently forward, avoidance off then back on
    drove = [i.get("forward", 0) for i in link.drive.inputs if i.get("forward")]
    assert drove and max(abs(f) for f in drove) <= brain.NUDGE_FWD + 1e-9
    assert link.drive.avoid_calls == [False, True]     # off for the push, restored afterwards
    assert "nudge" in out.lower()


def test_move_runs_at_full_speed_and_reports_measurements():
    link = MoveLink()
    b = brain.Brain(link)
    link.drive.gear = 2                               # the person's gear is restored afterwards
    out = asyncio.run(b._move({"forward": 0.5, "seconds": 0.3}))
    assert link.drive.cap == 1.0 and link.drive.gear == 2
    assert any(i.get("forward") == 0.5 for i in link.drive.inputs) and link.drive.inputs[-1] == {}
    assert "You drove" in out and "top speed 40 cm/s" in out


def test_move_follows_beni_s_obstacle_avoidance_flags():
    import pytest
    with pytest.raises(RuntimeError, match="collision avoidance"):        # 0: not requested at all
        asyncio.run(brain.Brain(MoveLink(flags=0))._move({"forward": 0.5, "seconds": 0.3}))
    link = MoveLink(flags=9)                                               # requested, not effective (dark)
    link.streams["status/camera/status"] = NS(value={"curLux": 6})
    with pytest.raises(RuntimeError, match="too dark for Beni to see obstacles"):   # no blind drives
        asyncio.run(brain.Brain(link)._move({"forward": 0.9, "seconds": 0.3}))
    assert not any(i.get("forward", 0) for i in link.drive.inputs)
    out = asyncio.run(brain.Brain(link)._move({"forward": 0.9, "seconds": 0.3, "anyway": True}))   # the person said so
    assert max(i.get("forward", 0) for i in link.drive.inputs) == pytest.approx(brain.BLIND_FORWARD)
    assert "too dark: 6 lux" in out
    link = MoveLink(flags=15)                                              # Beni braking for something
    out = asyncio.run(brain.Brain(link)._move({"forward": 0.5, "seconds": 0.5}))
    assert "braked for something ahead" in out
    out = asyncio.run(brain.Brain(MoveLink(flags=15))._move({"turn": 0.5, "seconds": 0.3}))
    assert "You turned right on the spot" in out      # turning away is still allowed


def test_move_never_releases_an_estop_and_status_says_driving_is_available():
    import pytest
    link = MoveLink()
    link.drive.state, link.drive.owner = "paused", "brain"      # the person e-stopped the brain's drive
    with pytest.raises(RuntimeError, match="e-stopped"):
        asyncio.run(brain.Brain(link)._move({"forward": 0.5, "seconds": 0.3}))
    assert link.drive.state == "paused"
    idle = MoveLink()
    text = brain.Brain(idle)._status_text()
    assert "Driving: available" in text and "Collision avoidance: on" in text and "off" not in text.lower().split("avoidance")[0]


def test_move_distance_from_signed_velocity_and_picture_in_result():
    link = MoveLink()                                 # velocity 40 cm/s throughout
    b = brain.Brain(link)
    out = asyncio.run(b._move({"forward": 0.8, "seconds": 0.5}))
    metres = float(out.split("You drove ")[1].split(" m")[0])
    assert 0.4 <= metres <= 0.6 and "forward" in out          # 40 cm/s * (0.5 s + 0.8 s roll-on)
    content, err = asyncio.run(b._run_tool("move", {"forward": 0.5, "seconds": 0.3}))
    assert not err and content[0]["type"] == "text" and content[1]["type"] == "image"


def test_tool_budget_asks_for_a_spoken_wrap_up():
    class Looper:
        def __init__(self):
            self.calls = []

        async def create(self, **kw):
            self.calls.append(kw)
            return NS(stop_reason="tool_use", content=[NS(type="tool_use", id="t%d" % len(self.calls),
                                                          name="get_status", input={})])

    lp = Looper()
    b = brain.Brain(MoveLink(), client=NS(messages=lp))
    out = asyncio.run(b.ask("explore"))
    assert len(lp.calls) == brain.MAX_TOOL_ROUNDS and out["reply"]
    msgs = lp.calls[-1]["messages"]                   # the brain keeps appending to this same list
    nudges = [i for i, m in enumerate(msgs) if m["role"] == "user" and isinstance(m["content"], list)
              and any(c.get("type") == "text" and "last action" in c.get("text", "") for c in m["content"])]
    assert len(nudges) == 1 and nudges[0] == len(msgs) - 3     # sent with the final request


def test_move_distance_target_stops_early():
    import time as T
    link = MoveLink()                                 # 40 cm/s from the first tick
    b = brain.Brain(link)
    t0 = T.monotonic()
    out = asyncio.run(b._move({"forward": 0.8, "distance_m": 0.3}))
    assert T.monotonic() - t0 < 3.0                   # well short of the 6 s cap (incl. 0.6 s settle, 0.8 s roll-on)
    assert "target 0.30 m" in out
    out = asyncio.run(brain.Brain(MoveLink())._move({"distance_m": 0.2}))   # no speed given: default 0.6
    assert "forward 0.6" in out and "target 0.20 m" in out


def test_stunt_stands_up_pulses_and_reports():
    class StuntDrive(MoveDrive):
        def __init__(self):
            super().__init__()
            self.stunts = []

        def stunt(self, action, owner=None):
            self.stunts.append((action, owner))

    link = MoveLink()
    link.drive = StuntDrive()
    link.streams["status/robot/status"].value.update({"height": 160, "pitchAngle": 0})
    b = brain.Brain(link)
    out = asyncio.run(b._stunt("jump"))
    assert link.drive.stunts == [("jump", "brain")] and link.drive.state == "armed"
    assert "Sent jump" in out and "may not have done it" in out   # nothing changed in the fake: says so
    link.streams["status/robot/status"].value.update({"velocity": 406})   # airborne wheel spin (live jump)
    out = asyncio.run(b._stunt("jump"))
    assert "Beni did it." in out
    assert any(t["name"] == "stunt" for t in brain.TOOLS) and "No jumps" not in brain.SYSTEM


def test_ask_async_returns_at_once_and_exposes_the_turn():
    import pytest

    class SlowMessages(FakeMessages):
        async def create(self, **kw):
            await asyncio.sleep(0.3)
            return await super().create(**kw)

    b = brain.Brain(FakeLink(), client=NS(messages=SlowMessages()))

    async def run():
        out = b.ask_async("What can you see?")
        assert out["accepted"]
        await asyncio.sleep(0.05)
        st = b.status()
        assert st["turn"]["text"] == "What can you see?" and st["turn"]["phase"] in ("thinking", "acting")
        with pytest.raises(RuntimeError, match="busy"):
            b.ask_async("and now?")
        await b._turn_task
        return b.status()

    st = asyncio.run(run())
    assert st["turn"] is None and st["log"][-1]["text"] == "I see a cosy room."
    assert st["log"][-1]["actions"][0]["tool"] == "look" and "ear" in st


# ---- wake word (local spotter) -----------------------------------------------------------------

class FakeSpotter:
    def __init__(self, hits):
        self.hits = dict(hits)                   # frame index -> "wake" / "stop"
        self.n = 0

    def feed(self, pcm):
        self.n += 1
        return self.hits.get(self.n)

    def reset(self):
        pass


def _run_listen(frames, hits):
    """Run the listen loop over `frames` with a fake spotter; return the captured utterances (frames)."""
    import struct

    class Q:
        def __init__(self):
            self.items = list(frames)

        async def get(self):
            if not self.items:
                b.listening = False
                return struct.pack("<960h", *([0] * 960))
            item = self.items.pop(0)
            if item is None:                          # a pause in time (lets wall-clock windows expire)
                await asyncio.sleep(0.1)
                return struct.pack("<960h", *([0] * 960))
            return item

        def qsize(self):
            return 0

    class Audio:
        playing = None

        async def listen(self):
            return Q()

        def unlisten(self, q):
            pass

    link = FakeLink()
    link.audio = Audio()
    b = brain.Brain(link)
    b._spotter = FakeSpotter(hits)
    got = []

    async def fake_utterance(pcm48, info=None):
        got.append(len(pcm48) // 1920)

    async def no_chime(name):
        pass

    b._utterance = fake_utterance
    b._chime = no_chime
    b.listening = True

    async def run():
        await b._listen_loop()
        await asyncio.gather(*list(b._tasks))

    asyncio.run(run())
    return got, b


def _frame(amp):
    import struct
    return struct.pack("<960h", *([amp, -amp] * 480))


def test_nothing_reaches_whisper_without_the_wake_word():
    frames = [_frame(30)] * 20 + [_frame(12000)] * 40 + [_frame(30)] * 60
    got, b = _run_listen(frames, {})
    assert got == [] and b.stats["wakes"] == 0


def test_wake_word_then_speech_is_captured_once():
    frames = [_frame(30)] * 20 + [_frame(30)] * 10 + [_frame(12000)] * 40 + [_frame(30)] * 90
    got, b = _run_listen(frames, {20: "wake"})
    assert len(got) == 1 and got[0] >= 40 and b.stats["wakes"] == 1
    assert any(e["kind"] == "wake" for e in b.log)


def test_stop_hit_aborts_a_running_turn_and_wake_is_ignored_while_busy():
    b = brain.Brain(MoveLink())

    async def run():
        async with b.lock:
            await b._on_hit("wake")
            await b._on_hit("stop")

    asyncio.run(run())
    assert b._abort and b.stats["wakes"] == 0 and b._wake_pending and not b.overheard


def test_strip_wake():
    assert brain.strip_wake("Beni Beni, come here.") == "come here."
    assert brain.strip_wake("Benny, Benny what can you see?") == "what can you see?"
    assert brain.strip_wake("Hey Beni") == ""
    assert brain.strip_wake("Come here") == "Come here"



def test_real_spotter_on_recorded_phrases():
    """Vosk with the real model (skipped without it): "Beni Beni, come here" wakes, a normal sentence doesn't."""
    import os
    import pytest
    from beni import kws
    model = os.environ.get("BENI_KWS_MODEL", os.path.expanduser("~/.cache/vosk/vosk-model-small-en-us-0.15"))
    if not os.path.isdir(model):
        pytest.skip("no vosk model")
    data = os.path.join(os.path.dirname(__file__), "data")

    def hits(name):
        sp = kws.Spotter(model, rate=16000)
        pcm = open(os.path.join(data, name), "rb").read()
        return [h for i in range(0, len(pcm), 640) if (h := sp.feed(pcm[i:i + 640]))]

    assert hits("kws_beni_beni.s16") == ["wake"]
    assert hits("kws_negative.s16") == []


class FakeFollow:
    def __init__(self, tg):
        self.tg, self.mode, self.target, self.calls = tg, None, None, []

    def targets(self):
        return self.tg

    async def start(self, mode, target_id=None, **opts):
        self.calls.append((mode, target_id))
        self.opts = {"orbit": {"cw": 1, "ccw": 2}.get(opts.get("orbit"), 0), "dist_m": opts.get("dist_m", 0)}
        self.mode = mode
        self.target = target_id if target_id is not None else max(self.tg, key=lambda t: t["w"] * t["h"])["id"]
        return self.status()

    async def stop(self):
        self.calls.append(("stop", None))
        self.mode, self.target = None, None
        return self.status()

    def status(self):
        return {"mode": self.mode, "target": self.target, "tracking_id": self.target}


def test_track_person_watch_follow_and_stop():
    link = MoveLink()
    link.follow = FakeFollow([{"id": 3, "x": 0.5, "y": 0.5, "w": 0.4, "h": 0.6}, {"id": 5, "x": 0.9, "y": 0.5, "w": 0.1, "h": 0.2}])
    b = brain.Brain(link)
    text = b._targets_text()
    assert "#3 centre, close" in text and "#5 right" in text

    async def run():
        out = await b._track("watch", None)
        assert "watching #3" in out and link.follow.calls[-1] == ("spotlight", None)
        out = await b._track("follow", 5)
        assert "following #5" in out and link.drive.state == "armed" and b._follow_task is not None
        await asyncio.sleep(0.3)                     # keep-alive feeds the drive while following
        assert link.drive.inputs
        await b._on_hit("stop")                      # a spoken stop ends the follow, even with no turn running
        await asyncio.gather(*list(b._tasks))
        return link.follow.calls

    calls = asyncio.run(run())
    assert calls[-1] == ("stop", None) and link.follow.mode is None


def test_chat_log_survives_a_restart(tmp_path):
    b = brain.Brain(FakeLink(), data_dir=str(tmp_path))
    b._note("user", "hello Beni")
    b._note("beni", "Hello!")
    again = brain.Brain(FakeLink(), data_dir=str(tmp_path))
    assert [e["text"] for e in again.log][-2:] == ["hello Beni", "Hello!"]


def test_wake_chime_is_skipped_when_the_person_keeps_talking():
    import time as T
    b = brain.Brain(FakeLink())
    played = []

    async def chime(name):
        played.append(name)

    b._chime = chime

    async def run(hearing):
        b._hearing = hearing
        b._armed_until = T.monotonic() + 5
        await b._wake_chime()

    asyncio.run(run(True))
    asyncio.run(run(False))
    assert played == ["listen"]


def test_full_access_tools_with_guard_rails():
    import json as J
    sent = []

    class CmdLink(FakeLink):
        state = "ready"

        def __init__(self):
            self.streams = {"status/storage/status": NS(value={"sdStatus": 1, "_tags": {}})}

        async def request(self, path, data, timeout_ms=None):
            sent.append((path, data))
            return "", b"", 1.0

    b = brain.Brain(CmdLink())
    found = J.loads(b._find_commands("intercom audio"))
    assert any(c["path"] == "audio/op" for c in found) and all(not c["path"].startswith("nm/") for c in found)
    assert "No command matches" in b._find_commands("zzzz")
    out = asyncio.run(b._run_command("audio/op", {"operationType": 1}))
    assert "Sent audio/op" in out and sent[-1][0] == "audio/op"
    import pytest
    for p in ("system/factory_reset", "nm/wifi_scan", "storage/op", "security/core_board_sn"):
        with pytest.raises(RuntimeError, match="not available|unknown"):
            asyncio.run(b._run_command(p, {}))
    assert "sdStatus" in b._read_status("status/storage/status") and "status/storage/status" in b._read_status(None)



def test_sfx_tags_personalities_and_speech_order():
    from beni import sfx
    assert brain.shown("Ooh! [sfx:boing] Watch this. [sfx:nope]") == "Ooh! 🪀 Watch this."
    b = brain.Brain(FakeLink())
    b.update_settings({"personality": "tyrant"})
    assert "conqueror" in b._system() and "{PERSONA}" not in b._system() and "{SFX}" not in b._system()
    import pytest
    with pytest.raises(ValueError):
        b.update_settings({"personality": "nope"})
    for k, pm in brain.PERSONALITIES.items():                 # every voice effect names a real sfx constant
        assert not pm.get("fx") or isinstance(getattr(sfx, pm["fx"]), str), k
    played = []

    class Bridge:
        async def play_clip(self, pk, name):
            played.append(name)

    async def fake_tts(text, who=None, speed=None):
        return b"mp3:" + text.encode()

    async def fake_packets(sid):
        return [b"x"]

    b.link.audio = Bridge()
    b.update_settings({"personality": "cheeky"})
    orig_tts, orig_pk = brain.voice.tts, sfx.packets
    brain.voice.tts, sfx.packets = fake_tts, fake_packets
    import beni.audio as A
    orig_enc = A.encode_clip
    A.encode_clip = lambda argv, data, timeout=30.0: [b"o"]
    try:
        asyncio.run(b._speak("Hi there! [sfx:boing] Watch this. [sfx:dalek_ray]"))
    finally:
        brain.voice.tts, sfx.packets, A.encode_clip = orig_tts, orig_pk, orig_enc
    assert played == ["say", "boing", "say", "dalek_ray"]


def test_new_conversation_clears_and_archives_the_log(tmp_path):
    import os
    b = brain.Brain(FakeLink(), data_dir=str(tmp_path))
    b._note("user", "old chat")
    b.history = [{"role": "user", "content": "old chat"}]
    b.reset()
    assert [e["text"] for e in b.log] == ["new conversation"] and b.history == []
    again = brain.Brain(FakeLink(), data_dir=str(tmp_path))          # survives a restart as the new one
    assert [e["text"] for e in again.log] == ["new conversation"]
    assert any(f.startswith("brain_log-") for f in os.listdir(tmp_path))  # the old chat is archived


def test_wake_while_busy_is_not_logged_but_remembered():
    b = brain.Brain(FakeLink())

    async def run():
        await b.lock.acquire()                    # a turn is running
        try:
            await b._on_hit("wake")
        finally:
            b.lock.release()

    asyncio.run(run())
    assert b._wake_pending and list(b.overheard) == [] and b.stats["wakes"] == 0


def test_wake_test_counts_hits_and_saves_the_recording(tmp_path):
    import json as J
    import os
    import time as T
    b = brain.Brain(FakeLink(), data_dir=str(tmp_path))
    b.listening = True
    pings = []

    async def chime(name):
        pings.append(name)

    b._chime = chime
    st = b.start_wake_test(10)
    assert st["active"] and st["seconds"] == 10

    async def run():
        b._wake_test_feed(b"\x00\x01" * 960)
        await b._on_hit("wake")                       # counted + pinged, no conversation started
        await asyncio.gather(*list(b._tasks))
        b._wake_test["t0"] = T.monotonic() - 11       # time's up
        b._wake_test_feed(b"\x00\x01" * 960)

    asyncio.run(run())
    st = b.wake_test_status()
    assert not st["active"] and st["heard"] == 1 and pings == ["ready"] and b.stats["wakes"] == 0
    cap = os.path.join(str(tmp_path), "captures")
    files = sorted(os.listdir(cap))
    assert files[0].endswith(".json") and files[1].endswith(".s16")
    assert os.path.getsize(os.path.join(cap, files[1])) == 2 * 1920
    assert J.load(open(os.path.join(cap, files[0])))["hits"][0]["hit"] == "wake"


def test_quiet_speech_with_a_pause_is_one_phrase_and_keeps_its_start():
    # Beni's mic is quiet: speech at ~0.02 RMS (700/32768) must count, a 0.8 s pause between words must not
    # end the phrase, and the frames just before speech starts (pre-roll) belong to it.
    quiet, speech = _frame(30), _frame(700)
    frames = [quiet] * 60 + [quiet] * 5 + [speech] * 30 + [quiet] * 40 + [speech] * 30 + [quiet] * 80
    got, b = _run_listen(frames, {60: "wake"})
    assert len(got) == 1                               # one phrase, not cut at the 0.8 s pause
    assert got[0] >= 30 + 40 + 30 + 5                  # both halves + the pause + pre-roll


def test_wake_then_silence_says_so(monkeypatch):
    import time as T
    monkeypatch.setattr(brain, "WAKE_WINDOW_S", 0.05)  # the window is wall-clock; frames here run instantly
    frames = [_frame(30)] * 20 + [_frame(30)] * 20

    got, b = _run_listen(frames[:20] + [None] + frames[20:], {10: "wake"})
    assert got == [] and any("didn’t hear anything" in e["text"] for e in b.log)


def test_dance_refuses_without_collision_avoidance():
    import pytest
    link = MoveLink()
    link.streams["status/scheduler/status"].value["obstacleAvoidanceFlags"] = 0
    b = brain.Brain(link)
    with pytest.raises(RuntimeError, match="collision avoidance"):
        asyncio.run(b._dance("groove", 8))


def test_go_charge_requests_the_dock_mission_and_keeps_the_drive_alive():
    link = MoveLink()
    sent = []

    async def mission(mid, sub, timeout_ms=5000):
        sent.append((mid, sub))
        link.streams["status/scheduler/status"].value.update({"currentMode": mid, "subMode": sub})
        return {"resultCode": 0}

    link.games = NS(_mission=mission)
    b = brain.Brain(link)

    async def run():
        out = await b._go_charge()
        assert "charger" in out and sent == [(3, 2)]
        await asyncio.sleep(0.3)
        assert not b._dock_task.done()                # still docking: keep-alive running
        await b._on_hit("stop")                       # 'stop' cancels it
        await asyncio.gather(*list(b._tasks))
        return sent

    assert asyncio.run(run())[-1] == (1, 0)


def test_echo_of_beni_own_reply_is_ignored():
    import time as T
    b = brain.Brain(FakeLink())
    b._last_said = ("Ooh, a challenge! Watch this, I'll zoom over to the sofa.", T.monotonic())
    assert b._is_echo("watch this I'll zoom over to the sofa")
    assert not b._is_echo("can you go to the kitchen please")
    assert not b._is_echo("sofa")                      # too short to judge
    b._last_said = ("Watch this, zoom over to the sofa.", T.monotonic() - 60)
    assert not b._is_echo("watch this zoom over to the sofa")   # too long ago


def test_look_around_holds_each_head_angle_for_its_picture():
    link = MoveLink()
    link.streams["status/robot/status"] = NS(value={"gimbalAngle": 0, "robotState": 0})
    looks, at_snap, when = [], [], []

    class Drive:
        state, owner, robot_state = "off", None, 0

        def engage(self):
            self.state = "locked"

        def look(self, x):
            looks.append(x)
            when.append(time.monotonic())

    link.drive = Drive()

    async def snapshot(w, mode):
        at_snap.append(round(looks[-1] * 180))        # the angle being held when the picture is taken
        return b"\xff\xd8jpg", {"age_ms": 5}

    link.snapshot = snapshot
    link.follow = None
    b = brain.Brain(link)
    blocks = asyncio.run(b._look_around())
    texts = [x["text"] for x in blocks if x["type"] == "text"]
    assert "60 deg to your left" in texts[0] and "60 deg to your right" in texts[1] and "straight ahead" in texts[2]
    assert at_snap == [-60, 60, 0]
    # eased (~120 deg/s, 180 at the steepest), never a jump; rates from the real step times, which stretch
    # under load (the easing follows the clock)
    rates = [abs(b - a) * 180 / (t2 - t1) for a, b, t1, t2 in zip(looks, looks[1:], when, when[1:]) if t2 - t1 >= 0.02]
    assert rates and max(rates) < 300
    assert looks[-1] == 0.0 and sum(x["type"] == "image" for x in blocks) == 3
    looks.clear(), at_snap.clear(), when.clear()
    blocks = asyncio.run(b._look_around(wide=True))           # almost all round, with the head only
    assert at_snap == [-50, -105, 50, 105, 0] and sum(x["type"] == "image" for x in blocks) == 5
    assert "105 deg to your right" in [x["text"] for x in blocks if x["type"] == "text"][3]

def test_dance_runs_end_to_end_on_every_axis_and_ends_level(monkeypatch):
    from beni import dance as D
    from beni import drive as DR
    monkeypatch.setattr(D, "BEAT", 0.03)              # a fast-forward dance: 6 moves in ~1.5 s
    link = MoveLink()
    link.streams["status/robot/status"].value["gimbalAngle"] = 0
    d = DR.DriveController()
    d.robot_state = 3
    link.drive = d
    sent = []
    real_update = d.update

    def update(owner=None, **axes):
        sent.append(dict(axes))
        return real_update(owner=owner, **axes)

    d.update = update
    b = brain.Brain(link)

    async def no_music(seconds):
        return None

    b._dance_music = no_music
    out = asyncio.run(b._dance("party", 24, "bow"))
    assert out.startswith("You danced") and "finale: bow" in out and "headbang" in out
    for axis, least in (("forward", 0.03), ("turn", 0.5), ("head", 0.1), ("pitch_abs", 0.5), ("roll", 0.3)):
        assert max(abs(s.get(axis, 0.0)) for s in sent) > least, axis     # forward: tiny shuffles at 3 m/s
    last = sent[-2]                                   # the settle frame before the final centred one
    assert abs(last["roll"]) < 0.05 and abs(last["pitch_abs"]) < 0.05 and abs(last["head"]) < 0.01
    assert d.height == DR.HEIGHT_DEFAULT and d.cap == 1.0


class _TurnDrive:
    """Beni's body as measured: 90 deg/s x (|turn| - 0.27), nothing below; `k` = which way it really turns."""
    state, owner, gear, cap, robot_state = "armed", "brain", 0, 1.0, 3

    def __init__(self, k=1.0):
        self.k, self.heading, self.turns, self.moving = k, 10.0, [], 0.0

    def update(self, owner=None, **axes):
        from beni.drive import turn_stick
        t = turn_stick(axes.get("turn", 0.0) * self.cap)   # what the real drive sends on ch1
        self.turns.append(t)
        rate = 90 * max(0.0, abs(t) - 0.27) * (1 if t >= 0 else -1)
        if rate:
            self.moving = rate
        elif self.moving:                             # stick centred: it settles back ~2.5 deg (seen live)
            self.heading -= 2.5 * self.k * (1 if self.moving > 0 else -1)
            self.moving = 0.0
        self.heading += self.k * rate * 0.04

    def set_gear(self, g):
        self.gear = g


@pytest.mark.parametrize("k", [1.0, -1.0])
def test_turn_by_reaches_the_angle_even_if_the_turn_sign_is_backwards(k):
    link = MoveLink()
    link.drive = _TurnDrive(k)
    b = brain.Brain(link)
    link.drive.cap = 0.5                              # a capped drive must not fall into the dead zone
    turned, took = asyncio.run(b._turn_by(90))
    assert abs(turned - 90) <= 3, turned
    turned, _ = asyncio.run(b._turn_by(-13))          # a small correction still moves
    assert abs(turned + 13) <= 3, turned
    turned, _ = asyncio.run(b._turn_by(360))
    assert abs(turned - 360) <= 3, turned
    assert link.drive.cap == 0.5


def test_move_turn_deg_reports_the_turn():
    link = MoveLink()
    link.drive = _TurnDrive()
    b = brain.Brain(link)

    async def stand():
        return None

    b._stand = stand
    out = asyncio.run(b._move({"turn_deg": 180}))
    assert out.startswith("You turned 1") and "deg right (asked 180)" in out


def test_places_remember_and_go_back():
    import math as M
    from beni.odometry import Odometry
    link = MoveLink()
    odo = Odometry(None)
    odo.update(0, 0.0, True)
    link.odometry = odo
    b = brain.Brain(link)
    calls = []

    async def stand():
        return None

    async def turn_by(deg, **kw):                    # turn exactly (with a little error)
        calls.append(("turn", round(deg)))
        odo.heading = (odo.heading or 0.0) + deg * 0.97
        return deg * 0.97, 1.0

    async def move(args):                            # drive the distance along the heading (5 % short)
        calls.append(("move", round(args["distance_m"], 2)))
        dist = args["distance_m"] * 0.95
        h = M.radians(odo.heading)
        odo.x += dist * M.sin(h)
        odo.y += dist * M.cos(h)
        return "drove"

    b._stand, b._turn_by, b._move = stand, turn_by, move
    assert "Remembered" in asyncio.run(b._places("remember", "Sofa"))
    odo.x, odo.y, odo.heading = 1.5, 2.0, 200.0       # somewhere else, facing elsewhere
    out = asyncio.run(b._places("go", "sofa"))
    assert odo.target("sofa")["distance"] < 0.2, out
    assert abs(((odo.heading - 0.0) + 180) % 360 - 180) < 10      # faces the way it did at the sofa
    assert calls[0][0] == "turn" and any(c[0] == "move" for c in calls)
    import pytest as P
    with P.raises(RuntimeError, match="don't know"):
        asyncio.run(b._places("go", "kitchen"))
    assert "sofa" in asyncio.run(b._places("list", None))


def test_move_stops_and_backs_off_on_a_bump_and_drives_slowly_when_blind():
    link = MoveLink()
    d = link.drive
    d.bump = None
    d.clock = time.monotonic

    def bump_since(t):
        return d.bump if d.bump and d.bump["t"] >= t else None

    d.bump_since = bump_since
    real_update = d.update

    def update(owner=None, **axes):
        real_update(owner=owner, **axes)
        if axes.get("forward", 0) > 0 and len(d.inputs) == 10:     # hits the wall on the 10th frame
            d.bump = {"t": time.monotonic(), "speed_cms": 40, "source": "sudden stop at 40 cm/s"}

    d.update = update
    link.streams["status/scheduler/status"].value["obstacleAvoidanceFlags"] = 9   # avoidance off: drive slowly
    out = asyncio.run(brain.Brain(link)._move({"forward": 0.9, "seconds": 3, "anyway": True}))
    fwd = [i.get("forward", 0) for i in d.inputs]
    assert max(fwd) == pytest.approx(brain.BLIND_FORWARD)           # capped: nothing brakes for it
    assert min(fwd) < 0 and "BUMPED" in out and "drove slowly" in out
    assert sum(f > 0 for f in fwd) <= 11                            # stopped at the bump, not after 3 s


def test_photos_beni_took_are_kept_for_the_chat_and_sounds_become_chips(tmp_path):
    class Msgs(FakeMessages):
        async def create(self, **kw):
            self.calls.append(kw)
            if len(self.calls) == 1:
                return NS(stop_reason="tool_use", content=[NS(type="tool_use", id="t1", name="look", input={})])
            return NS(stop_reason="end_turn", content=[NS(type="text", text="A cosy room [sfx:laser] !")])

    b = brain.Brain(FakeLink(), client=NS(messages=Msgs()), data_dir=str(tmp_path))
    asyncio.run(b.ask("What can you see?"))
    entry = b.log[-1]
    url = entry["actions"][0]["images"][0]
    name = url.rsplit("/", 1)[1]
    assert url.startswith("/api/brain/shots/") and open(b.shot_path(name), "rb").read().startswith(b"\xff\xd8")
    assert b.shot_path("../brain_settings.json") is None
    assert entry["text"] == "A cosy room!" and entry["sounds"][0]["id"] == "laser"


def test_stop_cancels_a_turn_while_claude_is_thinking():
    class Slow(FakeMessages):
        async def create(self, **kw):
            self.calls.append(kw)
            await asyncio.sleep(30)                  # a long think

    b = brain.Brain(FakeLink(), client=NS(messages=Slow()))

    async def go():
        t = asyncio.ensure_future(b.ask("Think hard"))
        await asyncio.sleep(0.2)
        assert b.stop()["stopped"]
        return await asyncio.wait_for(t, 2)

    out = asyncio.run(go())
    assert "stopped" in out["reply"].lower() and b.log[-1].get("stopped") and b.turn is None


@pytest.mark.parametrize("text,lp,info,answered", [
    ("Come here.", -0.32, {"wake": False}, True),                 # a real follow-up
    ("I'm going to be.", -1.10, {"wake": False}, False),          # a phantom from room noise
    ("Turn left a bit", -0.85, {"wake": True}, True),             # after "Beni Beni": only drop the hopeless
    ("Thank you. Thank you.", -0.6, {"wake": False}, False),      # phantom phrases only
    ("Go to the sofa", -0.3, {"wake": False, "busy": True}, False),   # heard while Beni was busy
])
def test_overheard_speech_is_filtered(monkeypatch, text, lp, info, answered):
    from beni import voice
    b = brain.Brain(FakeLink(), client=NS(messages=FakeMessages()))
    asked = []

    async def stt(wav, already_wav16k=False, detail=False):
        return {"text": text, "logprob": lp}

    async def ask(t, source="text", speak=True):
        asked.append(t)

    async def chime(name):
        return None

    monkeypatch.setattr(voice, "stt", stt)
    monkeypatch.setattr(voice, "pcm_to_wav16k", lambda pcm: b"wav")
    b.ask, b._chime = ask, chime
    asyncio.run(b._utterance(b"\x00\x01" * 4800, info))
    assert bool(asked) == answered, (text, b.overheard)
    if not answered:
        assert b.overheard[-1]["text"] == text and b.overheard[-1]["why"]


@pytest.mark.parametrize("path", ["common/set_parameter", "mission/request", "real_rl/control_request", "pnl/mode_ctrl",
                                  "storage/op", "security/device_deactivate", "vt/reset_conn"])
def test_brain_cannot_send_risky_commands(path):
    from beni import catalog
    b = brain.Brain(FakeLink(), client=NS(messages=FakeMessages()))
    if catalog.command(path) is None:
        pytest.skip("%s not in this catalog" % path)
    with pytest.raises(RuntimeError, match="not available to me"):
        asyncio.run(b._run_command(path, {}))
    assert path not in b._find_commands(path.split("/")[0])
