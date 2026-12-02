"""Gestures and touches from Beni's black-box topic log (beni/senses.py), offline."""
import asyncio
import json
import struct
from types import SimpleNamespace as NS

import pytest

from beni import bbpose, brain, senses as S

# a live /cmd/motion/play_cmd record (sortie 0062 head, 2026-11-18): motion 451, an HMS light, from md_control
LIVE_PLAY = bytes.fromhex("01020110280700000100000040000000846db586020000002bf12ac91339e9182bf12ac91339e918"
                          "01000000c301000001000000000000000000000000000000")


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Tail:
    """Just what Senses.on_tail uses of bbpose.PoseTail: Beni's boot clock = ours - 500 s."""
    _path = "/files/log/sortie_0062/topic/topic_0001.log"
    polls, error = 1, None

    def boot_to_mono(self, t_boot):
        return t_boot + 500.0


def rig(tmp_path=None):
    clock = Clock()
    s = S.Senses(NS(state="ready", pose=Tail()), str(tmp_path) if tmp_path else None, clock=clock)
    got = []
    s.listeners.append(got.append)
    return s, clock, got


def gesture_rec(t_boot, **vals):
    lay = S.GESTURE_LAYOUTS[0]
    return bbpose.topic_record(S.T_GESTURE, S.build(lay, t_boot, **vals))


def cands_rec(t_boot, hands):
    lay = next(lay for lay in S.CANDS_LAYOUTS if lay.tag == "n5B")
    return bbpose.topic_record(S.T_CANDS, S.build(
        lay, t_boot, count=len(hands), tracking_ids=[h[0] for h in hands], raw=[h[1] for h in hands],
        stable=[h[1] for h in hands], conf=[h[2] for h in hands]))


# ------------------------------------------------------------------ records
def test_live_play_record_decodes():
    d = S.parse_play(LIVE_PLAY)
    assert d["motion_id"] == 451 and d["action"] == 1 and d["trigger_id"] == 0 and d["src"] == 0x728
    assert d["t"] == pytest.approx(10.84997, abs=1e-4)
    assert S.motion_text(451) == "health light"


def test_play_record_round_trip_through_the_log_framing():
    buf = b"junk" + S.play_record(201, 12.5) + bbpose.pose_record(99, 12.6, 0, 0, 0) + S.play_record(131, 13.0, 7, 240.0)
    recs = [S.parse_play(p) for p in bbpose.iter_topic(buf, S.T_PLAY)]
    assert [r["motion_id"] for r in recs] == [201, 131]
    assert recs[1]["trigger_id"] == 7 and recs[1]["distance_m"] == 2.4


def test_layouts_are_the_live_ones():
    k3 = S.GESTURE_LAYOUTS[0]
    off = {n: o for n, _, _, o in k3.fields}
    assert k3.tag == "k3" and k3.size == 656                            # 21 x 3 hand points, bytes for flags
    assert (off["detection_ns"], off["motion_id"], off["confidence"], off["bbox"], off["left_roi"], off["left_kp"],
            off["observation_state"], off["raw_motion_id"], off["producer"]) == (48, 60, 64, 68, 92, 124, 628, 632, 648)
    n5 = S.CANDS_LAYOUTS[0]
    off = {n: o for n, _, _, o in n5.fields}
    assert n5.tag == "n5B" and n5.size == 312
    assert (off["count"], off["tracking_ids"], off["raw"], off["conf"], off["bbox"], off["producers"]) == (57, 60, 88, 128, 148, 272)


def test_live_records_decode():
    import os
    live = json.load(open(os.path.join(os.path.dirname(__file__), "data", "gesture_records.json")))
    ev = S.parse_gesture(bytes.fromhex(live["gesture_event_104"]))
    assert ev["layout"] == "k3" and ev["event_valid"] == 1 and ev["motion_valid"] == 1 and ev["motion_id"] == 104
    assert ev["raw_motion_id"] == ev["stable_motion_id"] == 104 and ev["confidence"] > 0.9
    q = S.parse_gesture(bytes.fromhex(live["gesture_hands_no_event"]))
    assert q["event_valid"] == 0 and q["left_hand"] == 1 and q["left_roi"][2] > 0
    c = S.parse_candidates(bytes.fromhex(live["candidates_thumbs_up"]))
    assert c["layout"] == "n5B" and any(h["raw"] == 102 for h in c["hands"])
    assert S.parse_candidates(bytes.fromhex(live["candidates_no_hand"]))["hands"] == []
    assert S.vote_key(104) == "g104" and S.vote_key(105) == "g105" and S.vote_key(1090) == "g101"   # no swap


def test_a_recovery_right_after_a_flip_is_its_landing():
    s, clock, got = rig()
    s.on_tail(S.play_record(104, 499.0) + S.play_record(206, 501.0), clock.t, s.link.pose)
    assert [(e["key"], e["kind"]) for e in got] == [("g104", "gesture"), ("m206", "motion")]
    assert got[1]["name"] == "landed the flip"
    s.on_tail(S.play_record(206, 499.9 + 1.0 + 8.0), clock.t + 9, s.link.pose)   # much later: a real fall
    assert got[-1]["key"] == "t206"


def test_gesture_record_needs_a_sane_layout():
    cache = {}
    p = S.build(S.GESTURE_LAYOUTS[0], 20.0, tracking_id=3, motion_valid=1, motion_id=102, confidence=0.91,
                event_valid=1, raw_motion_id=102, stable_motion_id=102)
    d = S.parse_gesture(p, cache)
    assert d["layout"] == "k3" and d["motion_id"] == 102 and d["tracking_id"] == 3 and cache[656].tag == "k3"
    assert d["confidence"] == pytest.approx(0.91)
    bad = S.build(S.GESTURE_LAYOUTS[0], 20.0, confidence=7.0, raw_motion_id=999)
    assert S.parse_gesture(bad) is None
    assert S.parse_gesture(b"\0" * 300) is None                         # no layout that long


def test_candidates_record():
    p = next(bbpose.iter_topic(cands_rec(30.0, [(4, 118, 0.8), (5, 0, 0.0)]), S.T_CANDS))
    d = S.parse_candidates(p)
    assert d["layout"] == "n5B" and [h["raw"] for h in d["hands"]] == [118, 0] and d["hands"][0]["tracking_id"] == 4


# ------------------------------------------------------------------ events
def test_touch_becomes_an_event_once_and_old_records_are_history():
    s, clock, got = rig()
    clock.t = 1000.0                     # boot t 500 = now
    buf = S.play_record(204, 480.0)                                      # 20 s old: history
    buf += S.play_record(203, 499.0)
    s.on_tail(buf, clock.t, s.link.pose)
    s.on_tail(buf, clock.t, s.link.pose)                               # the overlap: read again
    assert [e["key"] for e in got] == ["t203"]
    ev = got[0]
    assert ev["kind"] == "touch" and ev["name"] == "Pressed down" and ev["action"] == "brain" and not ev["sim"]
    assert s.status()["events"][-1]["key"] == "t203"


def test_a_new_log_starts_the_dedupe_again():
    s, clock, got = rig()
    s.on_tail(S.play_record(201, 499.0), clock.t, s.link.pose)
    s.link.pose._path = "/files/log/sortie_0063/topic/topic_0000.log"
    s.on_tail(S.play_record(202, 3.0), clock.t, NS(_path=s.link.pose._path, boot_to_mono=lambda t: 999.0))
    assert [e["key"] for e in got] == ["t201", "t202"]


def test_gesture_event_and_its_motion_merge_into_one():
    s, clock, got = rig()
    buf = gesture_rec(499.0, tracking_id=3, motion_valid=1, motion_id=102, confidence=0.9, event_valid=1,
                      raw_motion_id=102, stable_motion_id=102)
    buf += S.play_record(102, 499.4, 102)
    s.on_tail(buf, clock.t, s.link.pose)
    assert len(got) == 1 and got[0]["key"] == "g102" and got[0]["sources"] == ["gesture", "motion"]
    assert got[0]["tracking_id"] == 3                                   # from the gesture record, not play_cmd


def test_far_palm():
    s, clock, got = rig()
    s.on_tail(S.play_record(131, 499.0, 2, 260.0), clock.t, s.link.pose)
    assert got[0]["key"] == "g101" and got[0]["far"] and got[0]["distance_m"] == 2.6
    assert "from across the room" in s.describe(got[0])


def test_other_motions_go_to_the_feed_only():
    s, clock, got = rig()
    s.on_tail(S.play_record(451, 499.0), clock.t, s.link.pose)
    assert got[0]["kind"] == "motion" and got[0]["name"] == "health light"
    assert s.recent() == []


def _frames(s, clock, raw, n, t0=499.0, dt=0.1, conf=0.8):
    for i in range(n):
        clock.t = 1000.0 + (t0 - 499.0) + i * dt
        s.on_tail(cands_rec(t0 + i * dt, [(4, raw, conf)]), clock.t, s.link.pose)
    return t0 + n * dt


def test_custom_gesture_needs_a_name_then_one_held_hand_is_one_event():
    s, clock, got = rig()
    _frames(s, clock, 118, 12)
    assert got == [] and s.raw_stats[118]["frames"] == 12             # seen, but nameless: no event
    s.set_label(118, "fist")
    t = _frames(s, clock, 118, 12, t0=501.5)
    assert [e["key"] for e in got] == ["r118"] and got[0]["name"] == "fist" and got[0]["tracking_id"] == 4
    t = _frames(s, clock, 118, 15, t0=t)                                # still holding it: nothing new
    assert len(got) == 1
    t = _frames(s, clock, 0, 12, t0=t)                                  # hand down for > 1 s
    _frames(s, clock, 118, 12, t0=t)
    assert len(got) == 2


def test_benis_own_gestures_come_from_beni_not_our_vote():
    s, clock, got = rig()
    with pytest.raises(ValueError):
        s.set_label(0, "nothing")
    with pytest.raises(ValueError):
        s.set_label(105, "mine")                                        # Beni's own thumb: keeps its name
    t = _frames(s, clock, 102, 16)                                      # a thumbs-up held: Beni decides, not us
    assert got == []
    clock.t += 0.5
    s.on_tail(S.play_record(102, clock.t - 500.0, 102), clock.t, s.link.pose)   # Beni's own event
    assert [(e["key"], e["sources"]) for e in got] == [("g102", ["motion"])]


def test_bindings_validate_and_persist(tmp_path):
    s, _, _ = rig(tmp_path)
    assert s.binding("g102") == {"action": "brain", "arg": None} and s.binding("r118")["action"] == "none"
    s.update({"react": False}, {"t201": {"action": "eyes", "arg": "rainbow"}, "r118": "stop"})
    with pytest.raises(ValueError):
        s.update(bindings={"t201": {"action": "sound", "arg": "no-such-sound"}})
    with pytest.raises(ValueError):
        s.update(bindings={"g999": "stop"})
    with pytest.raises(ValueError):
        s.update({"bogus": True})
    s.set_label(118, "fist")
    again = S.Senses(NS(state="ready", pose=Tail()), str(tmp_path))
    assert again.settings["react"] is False and again.binding("t201") == {"action": "eyes", "arg": "rainbow"}
    assert again.binding("r118")["action"] == "stop" and again.labels == {118: "fist"}
    saved = json.loads((tmp_path / "senses.json").read_text())
    assert saved["labels"] == {"118": "fist"}


def test_gesture_lab_names_the_class_it_sees_most():
    s, clock, _ = rig()
    s.start_capture("fist", 2)
    t = _frames(s, clock, 118, 14)
    _frames(s, clock, 120, 3, t0=t)
    clock.t += 3
    cap = s.capture_status()
    assert cap["state"] == "done" and cap["result"]["raw"] == 118 and s.labels[118] == "fist"
    s.start_capture("thumb", 1)
    _frames(s, clock, 102, 10, t0=499.0 + clock.t - 1000.0, dt=0.05)   # within its 1 s
    clock.t += 2
    assert s.capture_status()["state"] == "known"                     # Beni already knows that one
    s.start_capture("nothing", 1)
    clock.t += 2
    assert s.capture_status()["state"] == "failed"


def test_simulate_and_wait_for():
    s, clock, got = rig()

    async def go():
        w = asyncio.ensure_future(s.wait_for(2, ["t201"]))
        await asyncio.sleep(0)
        s.simulate("g102")                                              # not what it waits for
        s.simulate("t201")
        return await w
    ev = asyncio.run(go())
    assert ev["key"] == "t201" and ev["sim"] and ev["claimed"]
    assert [e["key"] for e in got] == ["g102", "t201"] and not got[0]["claimed"]
    with pytest.raises(ValueError):
        s.simulate("t999")


def test_unparsed_records_are_kept_for_fixing_the_layout():
    s, clock, _ = rig()
    s.on_tail(bbpose.topic_record(S.T_GESTURE, b"\x01\x02" + b"\0" * 298), clock.t, s.link.pose)
    assert s.unparsed["/data/target/gesture"]["len"] == 300 and s.status()["unparsed"]


# ------------------------------------------------------------------ the brain
class BrainLink:
    state = "ready"
    streams = {}
    drive = NS(state="off", owner=None, robot_state=0)
    games = NS(active=None)
    ego = NS(applied=True, holds=set())

    def __init__(self):
        self.senses = S.Senses(self, None)


def test_brain_notes_a_sense_when_it_cannot_react():
    link = BrainLink()
    b = brain.Brain(link)                                               # no API key: can't react
    link.senses.listeners.append(lambda ev: b.on_sense(ev))
    link.senses.simulate("t201")
    entry = b.log[-1]
    assert entry["kind"] == "sense" and entry["text"] == "Head stroked" and entry["sense"]["key"] == "t201"
    link.senses.update({"notes": False})
    link.senses.simulate("t202")
    assert b.log[-1]["sense"]["key"] == "t201"                          # notes off: nothing more


def test_brain_reacts_to_a_sense_in_one_turn():
    link = BrainLink()
    calls = []

    class Msgs:
        async def create(self, **kw):
            calls.append(kw)
            return NS(stop_reason="end_turn", content=[NS(type="text", text="Aww, that's nice.")])
    b = brain.Brain(link, client=NS(messages=Msgs()))
    link.senses.listeners.append(lambda ev: b.on_sense(ev))

    async def go():
        b._speak = lambda reply: asyncio.sleep(0)
        link.senses._emit("t201", link.senses.clock(), "motion")        # a real one: Beni's body reacts too
        await b._turn_task
        link.senses._emit("t203", link.senses.clock(), "motion")        # within the cooldown: noted only
    asyncio.run(go())
    said = next(m["content"] for m in reversed(calls[0]["messages"]) if m["role"] == "user")
    assert said.startswith("[Sensed: someone stroked or wiggled your head.") and "happy hums" in said
    assert "thumbs-up" in calls[0]["system"][0]["text"]                 # the gestures it can see
    assert [t["name"] for t in calls[0]["tools"]] == ["play_sound"]     # words (and a sound) only: no moves
    kinds = [(e["kind"], e["text"]) for e in b.log]
    assert kinds == [("sense", "Head stroked"), ("beni", "Aww, that's nice."), ("sense", "Pressed down")]


def test_senses_tool_waits_for_a_named_gesture():
    link = BrainLink()
    b = brain.Brain(link)

    async def go():
        t = asyncio.ensure_future(b._senses_tool({"action": "wait", "seconds": 2, "only": ["thumbs-up"]}))
        await asyncio.sleep(0.01)
        link.senses.simulate("g102")
        return await t
    assert asyncio.run(go()) == "Just now: Thumbs-up (a test from the app)."
    assert "don't know" in asyncio.run(b._senses_tool({"action": "wait", "only": ["moonwalk"]}))
    assert asyncio.run(b._senses_tool({"action": "recent"})).startswith("Felt and seen lately: Thumbs-up")


def test_actions(monkeypatch):
    shows = []
    link = NS(state="ready", eyes=NS(set_manual=lambda n, seconds=0: shows.append(n)), brain=None, follow=None)
    link.senses = S.Senses(link, None)
    link.senses.update(bindings={"t201": {"action": "eyes", "arg": "party"}})
    ev = link.senses.simulate("t201")
    assert asyncio.run(S.run_action(link, ev)) == "eyes: party" and shows == ["party"]
    assert asyncio.run(S.run_action(link, link.senses.simulate("t202"))) is None      # brain: not an action


# ------------------------------------------------------------------ API (simulator)
def test_api_sim():
    from fastapi.testclient import TestClient
    from server.app import create_app
    from server.config import Config
    cfg = Config()
    cfg.mode, cfg.web_dist, cfg.data_dir = "sim", "/nonexistent", None
    with TestClient(create_app(cfg)) as c:
        st = c.get("/api/senses").json()
        assert [g["key"] for g in st["gestures"]] == ["g101", "g102", "g103", "g104", "g105", "g107"]
        assert len(st["touches"]) == 6 and len(st["custom"]) == 17 and "brain" in st["actions"]
        ev = c.post("/api/senses/test", json={"key": "g107"}).json()
        assert ev["name"] == "V sign" and ev["sim"]
        assert c.get("/api/senses").json()["events"][-1]["key"] == "g107"
        assert c.post("/api/senses/test", json={"key": "nope"}).status_code == 400
        r = c.post("/api/senses/settings", json={"bindings": {"g102": {"action": "dance"}}})
        assert r.status_code == 200 and r.json()["gestures"][1]["binding"]["action"] == "dance"
        assert c.post("/api/senses/settings", json={"bindings": {"g102": {"action": "explode"}}}).status_code == 400
        assert c.post("/api/senses/label", json={"raw": 118, "name": "fist"}).json()["labels"] == {"118": "fist"}
        assert c.post("/api/senses/capture", json={"name": ""}).status_code == 400
        assert c.post("/api/senses/capture", json={"name": "rock", "seconds": 2}).json()["state"] == "recording"


def test_an_empty_candidates_record_does_not_fix_the_layout():
    """704 B fits n13B and n10I; a record with no hands reads sanely in both, so it must not decide."""
    nb = next(x for x in S.CANDS_LAYOUTS if x.tag == "n13B")
    ni = next(x for x in S.CANDS_LAYOUTS if x.tag == "n10I")
    assert nb.size == ni.size == 704
    cache = {}
    assert S.parse_candidates(S.build(ni, 1.0, count=0), cache)["hands"] == [] and cache == {}
    d = S.parse_candidates(S.build(ni, 1.1, count=1, tracking_ids=[3], raw=[118], stable=[118], conf=[0.9]), cache)
    assert d["layout"] == "n10I" and d["hands"][0]["raw"] == 118 and cache[704] is ni


def test_two_hands_are_one_frame():
    s, clock, got = rig()
    s.set_label(118, "fist")
    for i in range(4):                                                  # two hands showing it: 4 frames, not 8
        clock.t = 1000.0 + i * 0.1
        s.on_tail(cands_rec(499.0 + i * 0.1, [(4, 118, 0.8), (5, 118, 0.9)]), clock.t, s.link.pose)
    assert len(s._obs) == 4 and got == [] and s.raw_stats[118]["frames"] == 8   # the lab still counts both
    clock.t += 0.1
    s.on_tail(cands_rec(499.4, [(4, 118, 0.8), (5, 0, 0.0)]), clock.t, s.link.pose)
    assert [e["key"] for e in got] == ["r118"]                          # the 5th frame


def test_a_flickering_named_shape_still_counts_but_a_mix_does_not():
    s, clock, got = rig()
    s.set_label(130, "fist")
    seq = [130, 0, 130, 130, 0, 115, 130, 0, 0, 0]                      # live: 0s between a fist's frames
    for i, c in enumerate(seq):
        clock.t = 1000.0 + i * 0.1
        s.on_tail(cands_rec(499.0 + i * 0.1, [(4, c, 0.9)] if c else []), clock.t, s.link.pose)
    assert got == []                                                    # 4 fists so far
    clock.t += 0.1
    s.on_tail(cands_rec(500.0, [(4, 130, 0.9)]), clock.t, s.link.pose)
    assert [e["key"] for e in got] == ["r130"]                          # 5 of the 6 gesture frames
    s2, clock2, got2 = rig()
    s2.set_label(130, "fist")
    for i, c in enumerate([130, 115, 130, 115, 130, 115, 130, 115, 130, 115]):    # a mix: 50 % only
        clock2.t = 1000.0 + i * 0.1
        s2.on_tail(cands_rec(499.0 + i * 0.1, [(4, c, 0.9)]), clock2.t, s2.link.pose)
    assert got2 == []


def test_event_ids_keep_increasing_after_a_restart():
    s1, _, _ = rig()
    a = s1.simulate("t201")["id"]
    s2, _, _ = rig()
    assert s2.simulate("t201")["id"] > a - 1000 and a > 1e12


class FramesTail:
    """The bits of bbpose.PoseTail that Senses.poll_frames uses, serving a growing gesture_frames log."""
    sortie = "sortie_0065"

    def __init__(self):
        self.log = bytearray()
        self.ranges = []

    def boot_to_mono(self, t_boot):
        return t_boot + 500.0

    def add(self, ts_ms, left=(-1, 0.0), right=(-1, 0.0)):
        self.log += (json.dumps({"frame": ts_ms, "ts_ms": ts_ms, "track": 0, "rgb_cls_left": list(left),
                                 "rgb_cls_right": list(right), "motion_id": 0}) + "\n").encode()

    async def _get(self, path, params=None, headers=None):
        if path == "/list":
            return NS(status_code=200, json=lambda: {"files": [{"name": "gesture_frames_1.jsonl"}, {"name": "triggers.jsonl"}]})
        rng = headers["range"][6:]
        self.ranges.append(rng)
        a, _, b = rng.partition("-")
        start = max(0, len(self.log) - int(b)) if a == "" else int(a)
        stop = min(len(self.log), int(b) + 1) if a and b else len(self.log)
        if start >= len(self.log):
            return NS(status_code=416, headers={"content-range": "bytes */%d" % len(self.log)}, content=b"")
        return NS(status_code=206, headers={"content-range": "bytes %d-%d/%d" % (start, stop - 1, len(self.log))},
                  content=bytes(self.log[start:stop]))


def test_frame_log_classes_feed_votes_custom_gestures_and_the_lab():
    clock = Clock(1000.0)
    link = NS(state="ready", pose=Tail(), drive=NS(robot_state=3))
    s = S.Senses(link, None, clock=clock)
    got = []
    s.listeners.append(got.append)
    tail = FramesTail()
    tail.add(499000)                                    # before we started reading: skipped (mid-line start)

    def frames(cls, n, t0):
        for i in range(n):
            tail.add(t0 + i * 100, right=(cls, 0.99))
        clock.t = 1000.0 + (t0 + n * 100) / 1000.0 - 499.0
        asyncio.run(s.poll_frames(tail))

    asyncio.run(s.poll_frames(tail))                    # the first read: the newest part
    frames(105, 14, 499100)                             # classifier 105 = Beni's 104 (its flip): Beni decides
    assert got == [] and s.status()["live"]["event"] == "g104"
    frames(0, 30, 500600)
    s.set_label(121, "two fingers")                      # a class no config lists
    frames(121, 12, 503700)
    assert [e["key"] for e in got] == ["r121"] and got[0]["name"] == "two fingers"
    assert any(c["code"] == 121 and c["named"] for c in s.status()["custom"])
    s.start_capture("fist", 1.5)
    frames(130, 10, 505000)
    clock.t += 2
    cap = s.capture_status()
    assert cap["state"] == "done" and cap["result"]["raw"] == 130 and s.labels[130] == "fist"
    assert s.counts["gesture frames"] == 66 and s.raw_stats[130]["frames"] == 10
    assert tail.ranges[0] == "-%d" % S.FRAMES_FIRST_BYTES and all("-" in r for r in tail.ranges[1:])


def test_frames_are_not_read_while_folded():
    link = NS(state="ready", pose=Tail(), drive=NS(robot_state=0))
    s = S.Senses(link, None)
    tail = FramesTail()
    tail.add(1000, right=(105, 0.9))
    asyncio.run(s.poll_frames(tail))
    assert tail.ranges == []


def test_benis_gestures_can_be_renamed(tmp_path):
    s, _, _ = rig(tmp_path)
    s.set_name("g102", "OK sign")
    assert s.key_info("g102")["name"] == "OK sign" and s.simulate("g102")["name"] == "OK sign"
    assert "OK sign" in s.known_names()
    with pytest.raises(ValueError):
        s.set_name("t201", "pat")
    again = S.Senses(NS(state="ready", pose=Tail()), str(tmp_path))
    assert again.key_info("g102")["name"] == "OK sign"
    s.set_name("g102", "")
    assert s.key_info("g102")["name"] == "Thumbs-up"


def test_claude_hears_whether_benis_body_reacted():
    """Beni sends a gesture's motion record with its personality on or off; it only plays it when on."""
    calls = []

    class Msgs:
        async def create(self, **kw):
            calls.append(kw)
            return NS(stop_reason="end_turn", content=[NS(type="text", text="Nice.")])

    async def turn(applied):
        link = BrainLink()
        link.ego = NS(applied=applied, holds=set())
        b = brain.Brain(link, client=NS(messages=Msgs()))
        b._speak = lambda reply: asyncio.sleep(0)
        link.senses.listeners.append(lambda ev: b.on_sense(ev))
        link.senses._emit("g104", link.senses.clock(), "motion")
        await b._turn_task
        return next(m["content"] for m in reversed(calls[-1]["messages"]) if m["role"] == "user")
    assert "already reacted by itself (a flip)" in asyncio.run(turn(True))
    assert "personality is off, so your body didn't react" in asyncio.run(turn(False))
