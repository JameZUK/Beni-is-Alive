"""Beni's senses: the hand gestures it sees and the touches it feels, read live from its black-box topic log
(re_work/media/fw/SENSING.md) and turned into events for the brain, the chat and the app.

Three topics, read from the pose tail's reads (beni/bbpose.py: no extra requests to Beni):
  /cmd/motion/play_cmd      every motion Beni's own reflexes start: md_control's touch detectors (201 head
                            stroked .. 206 back up after a fall), the gesture reactions (101 palm .. 107 V sign,
                            131 = a palm from far away), HMS lights, voice commands. 64 B, layout checked against
                            a live record (sortie 0062: motion 451, an HMS light).
  /data/target/gesture      the gesture service's result per frame for the person it looks at: the raw class,
                            the voted class, confidence, an event flag.
  /data/gesture/candidates  the same for every hand in view.
Records are md_topic structs: a 40-byte CommonHeader (u64 publish time, ns since Beni booted, at 16), a u32 at
40, then the data fields in .proto order, naturally aligned, repeated fields as fixed arrays. The gesture
layouts follow that rule but are not yet checked live: each is solved from the record's length and checked for
sane values; a record that fits none is kept (`unparsed`) so the layout can be fixed from it.

The classifier knows 26 classes and Beni acts on 6. The other 17 ("custom" gestures, once named in the gesture
lab) are voted on here, N of M frames as Beni does, so they can be given an action too. Each kind of event has a
binding (what the gateway does: nothing, Claude reacts, a sound, the eyes, stop, follow, dance); Beni's own
reaction (its personality) happens as well, independently.
"""
from __future__ import annotations

import asyncio
import collections
import json
import math
import os
import struct
import time

from beni import bbpose

T_PLAY = b"/cmd/motion/play_cmd"
T_GESTURE = b"/data/target/gesture"
T_CANDS = b"/data/gesture/candidates"
TOPICS = (T_PLAY, T_GESTURE, T_CANDS)
HDR = 40

MAX_AGE_S = 8.0          # read later than this (gateway restart, catching up): history, not news
FLIP_LANDING_S = 6.0     # a 206 (recovered) this soon after a flip gesture is the flip's landing
MERGE_S = 3.0            # the same gesture twice within this (Beni's event + its motion, or our vote) = one event
EVENTS_KEEP = 200
LIVE_S = 1.5             # "what Beni sees now" fades after this
REACT_COOLDOWN_S = 6.0   # Claude reacts at most this often
# our vote for the gestures Beni doesn't act on (Beni's own: 8 of 10 frames, 12 of 16 for thumbs, conf >= 0.6)
VOTE_WINDOW_S = 1.5      # named shapes: frames this recent (~10 Hz) ...
VOTE_MIN = 5             # ... at least this many of the shape ...
VOTE_SHARE = 0.6         # ... and this share of the frames that show any gesture
VOTE_CONF = 0.6
VOTE_GAP_S = 1.0         # the hand must change or go away this long before the same gesture counts again
GESTURE_COOLDOWN_S = 3.0  # md_pose_estimate episode_event_cooldown_ms
FRAMES_FRESH_S = 3.0     # the gesture frame log read this recently: it feeds the vote, not the records
FRAMES_LIST_S = 20.0
FRAMES_FIRST_BYTES = 64 * 1024
FRAMES_READ_MAX = 512 * 1024
CAPTURE_MIN = 5          # gesture lab: frames of one class needed to name it
CAPTURE_SHARE = 0.5

# Beni's gesture events (md_pose_estimate gesture_output_map): code -> (name, icon, what Beni itself does)
GESTURES = {
    101: ("Open palm", "palm", "greets you; from over 1.5 m away it waves and comes over (\"come here\")"),
    102: ("Thumbs-up", "thumbs-up", "celebration jumps"),
    103: ("OK sign", "ok", "a cheerful nod"),
    # Beni's own config: 104 = thumb on the camera picture's right = pointing to YOUR left as you face Beni
    # (raw 105 -> 104), 105 = the other way (live: a thumb to the person's left fired 104)
    104: ("Thumb to your left", "thumb-left", "a flip"),
    105: ("Thumb to your right", "thumb-right", "a flip the other way"),
    107: ("V sign", "peace", "records a 15 s video"),
}
GESTURE_PHRASES = {101: "raised an open palm at you", 102: "gave you a thumbs-up",
                   103: "made an OK sign at you", 104: "pointed a thumb to their left",
                   105: "pointed a thumb to their right", 107: "made a V sign at you"}
GESTURE_MOTIONS = {101: 101, 131: 101, 102: 102, 103: 103, 104: 104, 105: 105, 107: 107}
RAW_TO_EVENT = {1090: 101, 1091: 101, 117: 101, 102: 102, 103: 103, 105: 104, 104: 105, 107: 107}
RAW_IDS = (0, 102, 103, 104, 105, 107, 110, *range(112, 121), 122, *range(124, 131), 1090, 1091)
RAW_SET = frozenset(RAW_IDS)
# md_control's touch reflexes: code -> (name, icon, what Beni itself does, how Claude hears it)
TOUCHES = {
    201: ("Head stroked", "head", "happy hums", "someone stroked or wiggled your head"),
    202: ("Head turned", "head-turn", "a head shake", "someone turned your head by hand"),
    203: ("Pressed down", "press", "a charge jump", "someone pressed down on your back"),
    204: ("Picked up", "lift", "looks round, a bit startled", "someone picked you up"),
    205: ("Pushed", "push", "nothing (switched off in Beni)", "someone pushed you"),
    206: ("Back up after a fall", "fall", "a dizzy head shake", "you fell over and got back up by yourself"),
}
# names people may want for the 17 unmapped classes (HaGRID, the set the hand models were trained on)
SUGGESTED_NAMES = ("fist", "point", "call me", "rock", "stop", "dislike", "mute", "one", "two up", "three",
                   "four", "heart", "two-hand heart", "take picture", "timeout", "cross", "grip", "grab",
                   "little finger", "peace inverted", "stop inverted", "thumb and index", "three gun")

ACTIONS = {
    "none": "Nothing (just note it)",
    "brain": "Claude reacts",
    "sound": "Play a sound",
    "eyes": "Light show on the eyes",
    "stop": "Stop everything",
    "follow": "Follow the person",
    "dance": "Dance",
}
EYE_SHOWS = ("rainbow", "party", "police", "scanner", "breathe", "pirate", "computer")
DEFAULT_SETTINGS = {"react": True, "notes": True, "custom": True}


def event_of(raw: int) -> int | None:
    """Beni's gesture event for a class id in the gesture records. Live (2026-11-19) the records already carry
    the event ids (a thumb to the person's right is 104 in play_cmd, the gesture record and the candidates), so
    those map to themselves; the classifier's own ids from the config (1090/1091/117 palm) map as configured."""
    if raw in GESTURES:
        return raw
    return {1090: 101, 1091: 101, 117: 101}.get(raw)


def vote_key(raw: int) -> str:
    """The event a class id in a GESTURE RECORD votes for (event ids): g<event> for Beni's gestures, r<id> else."""
    e = event_of(raw)
    return "g%d" % e if e is not None else "r%d" % raw


def class_key(c: int) -> str:
    """The event a CLASSIFIER class (Beni's gesture frame log, rgb_cls) votes for: through Beni's own output map
    (raw 105 -> 104 matched every flip live), r<class> for the classes Beni doesn't use."""
    return "g%d" % RAW_TO_EVENT[c] if c in RAW_TO_EVENT else "r%d" % c


def custom_ok(c) -> bool:
    """A classifier class that can be named in the gesture lab: any class Beni doesn't use (live 2026-11-19 the
    classifier also reported 121, which no config lists)."""
    return isinstance(c, int) and 0 < c < 10000 and c not in RAW_TO_EVENT and c not in GESTURES


# what Beni's config comments say some of the classifier's other classes are (md_pose_estimate_config.json)
CLASS_HINTS = {115: "probably thumbs-down", 117: "grab (counts towards palm)", 1090: "palm", 1091: "stop (palm)"}


def motion_text(code: int) -> str:
    if code in TOUCHES:
        return TOUCHES[code][0]
    if code in GESTURE_MOTIONS:
        return "reaction to %s" % GESTURES[GESTURE_MOTIONS[code]][0].lower()
    for lo, hi, what in ((401, 405, "pairing light"), (406, 406, "game-mode light"), (407, 407, "e-stop pause light"),
                         (408, 408, "tracking breath"), (410, 410, "pairing failed"), (413, 413, "pairing failed"),
                         (433, 433, "pairing failed"), (411, 412, "upgrade light"), (431, 432, "upgrade light"),
                         (434, 434, "network lost"), (450, 457, "health light"), (500, 504, "game feedback"),
                         (901, 902, "e-stop")):
        if lo <= code <= hi:
            return what
    return "motion %d" % code


# ---------------------------------------------------------------------------------------------- records
def header(p: bytes) -> tuple[float, int] | None:
    """(publish time in s since Beni booted, source id) of an md_topic struct."""
    if len(p) < HDR + 4:
        return None
    return struct.unpack_from("<Q", p, 16)[0] / 1e9, struct.unpack_from("<I", p, 4)[0]


def parse_play(p: bytes) -> dict | None:
    """/cmd/motion/play_cmd: u32 at 40, motion_id, action, trigger_id, f32 trigger_distance_cm (64 B)."""
    h = header(p)
    if h is None or len(p) < 60:
        return None
    _flag, mid, action, trig, dist = struct.unpack_from("<IIIIf", p, 40)
    if not 0 < mid < 100000:
        return None
    return {"t": h[0], "src": h[1], "motion_id": mid, "action": action, "trigger_id": trig,
            "distance_m": round(dist / 100.0, 2) if math.isfinite(dist) and 0 < dist < 10000 else None}


class Layout:
    """An md_topic struct's data fields at their offsets: [(name, struct char, count)], after the header."""

    def __init__(self, tag: str, fields: list, aligned: bool = True):
        self.tag, self.fields, off = tag, [], HDR
        for name, ch, n in fields:
            sz = struct.calcsize("<" + ch)
            if aligned:
                off = -(-off // sz) * sz
            self.fields.append((name, ch, n, off))
            off += sz * n
        self.size = -(-off // 8) * 8 if aligned else off

    def read(self, p: bytes) -> dict:
        out = {}
        for name, ch, n, off in self.fields:
            v = struct.unpack_from("<%d%s" % (n, ch), p, off)
            out[name] = v[0] if n == 1 else list(v)
        return out


def _gesture_fields(k: int) -> list:
    # firmware 26.10.28.4 (checked live 2026-11-19, 656 B with k = 3): the small proto uint32 fields are bytes
    return [("flag", "I", 1), ("detection_ns", "Q", 1), ("state", "B", 1), ("tracking_id", "B", 1),
            ("target_type", "B", 1), ("motion_valid", "B", 1), ("motion_id", "I", 1), ("confidence", "f", 1),
            ("bbox", "f", 4), ("iou", "f", 1), ("left_hand", "B", 1), ("right_hand", "B", 1),
            ("left_hand21", "B", 1), ("right_hand21", "B", 1), ("left_roi", "f", 4), ("right_roi", "f", 4),
            ("left_kp", "f", 21 * k), ("right_kp", "f", 21 * k), ("observation_state", "B", 1),
            ("episode_state", "B", 1), ("gesture_source", "B", 1), ("event_valid", "B", 1),
            ("raw_motion_id", "I", 1), ("stable_motion_id", "I", 1), ("event_seq", "I", 1),
            ("session_seq", "I", 1), ("producer", "Q", 1)]


def _cands_fields(n: int, w: str) -> list:
    # firmware 26.10.28.4 (checked live 2026-11-19, 312 B with n = 5): bytes for the small fields, 0xff = no hand
    return [("flag", "I", 1), ("detection_ns", "Q", 1), ("state", "B", 1), ("count", "B", 1),
            ("target_type", "B", 1), ("reserved", "B", 1), ("tracking_ids", w, n), ("motion_valid", w, n),
            ("event_valid", w, n), ("observation_states", w, n), ("episode_states", w, n), ("raw", "I", n),
            ("stable", "I", n), ("conf", "f", n), ("bbox", "f", 4 * n), ("event_seqs", "I", n),
            ("session_seqs", "I", n), ("producers", "Q", n)]


# the live layouts first (k3 = 656 B, n5B = 312 B); the others are kept for other firmware
GESTURE_LAYOUTS = [Layout("k%d%s" % (k, "" if a else "p"), _gesture_fields(k), a) for k in (3, 2, 1, 4) for a in (True, False)]
CANDS_LAYOUTS = [Layout("n%d%s%s" % (n, w, "" if a else "p"), _cands_fields(n, w), a)
                 for w in ("B", "I") for a in (True, False) for n in [5] + [x for x in range(1, 33) if x != 5]]


def _class_ok(v) -> bool:
    return isinstance(v, int) and (v in RAW_SET or v in GESTURES)


def _conf_ok(c) -> bool:
    return isinstance(c, float) and (c == 0.0 or (math.isfinite(c) and 0.0 <= c <= 1.001))


def _gesture_sane(d: dict) -> bool:
    return (_conf_ok(d["confidence"]) and _class_ok(d["raw_motion_id"]) and _class_ok(d["stable_motion_id"])
            and d["event_valid"] <= 1 and d["motion_valid"] <= 1 and (d["motion_id"] == 0 or _class_ok(d["motion_id"])))


def _cands_sane(d: dict, n: int) -> bool:
    k = d["count"]
    if not 0 <= k <= n:
        return False
    return all(_class_ok(d["raw"][i]) and _class_ok(d["stable"][i]) and _conf_ok(d["conf"][i]) for i in range(k))


def _layouts_for(p: bytes, cache: dict | None, every: list) -> list:
    """The cached layout for this length first, then every other one of that length."""
    lay = cache.get(len(p)) if cache else None
    rest = [x for x in every if x.size == len(p) and x is not lay]
    return ([lay] if lay is not None else []) + rest


def parse_gesture(p: bytes, cache: dict | None = None) -> dict | None:
    """/data/target/gesture -> its fields (+ "layout"), or None if no layout fits sanely. A layout is cached for
    the record length only from a record with something in it (an empty one fits several layouts)."""
    h = header(p)
    if h is None:
        return None
    for lay in _layouts_for(p, cache, GESTURE_LAYOUTS):
        d = lay.read(p)
        if _gesture_sane(d):
            if cache is not None and (d["raw_motion_id"] or d["motion_id"] or d["confidence"]):
                cache[len(p)] = lay
            d.update(t=h[0], src=h[1], layout=lay.tag)
            return d
    return None


def parse_candidates(p: bytes, cache: dict | None = None) -> dict | None:
    """/data/gesture/candidates -> {"t", "hands": [{tracking_id, raw, stable, conf, event_valid}], "layout"}.
    Several layouts share some lengths, and a record can read sanely in more than one: the reading with the
    most hands showing a class with a confidence wins. A layout is cached for the length only when it is the
    clear winner on a record with hands (an empty one fits them all)."""
    h = header(p)
    if h is None:
        return None
    cached = cache.get(len(p)) if cache else None
    best, best_score, tie = None, -1, False
    for lay in _layouts_for(p, cache, CANDS_LAYOUTS):
        n = next(c for name, _, c, _ in lay.fields if name == "raw")
        d = lay.read(p)
        if not _cands_sane(d, n):
            continue
        if lay is cached:                              # the known layout still reads it: done
            best, tie = (lay, d), False
            break
        score = sum(1 for i in range(d["count"]) if d["raw"][i] and d["conf"][i] > 0)
        if score > best_score:
            best, best_score, tie = (lay, d), score, False
        elif score == best_score:
            tie = True
    if best is None:
        return None
    lay, d = best
    if cache is not None and lay is not cached and not tie and best_score > 0:
        cache[len(p)] = lay
    hands = [{"tracking_id": d["tracking_ids"][i], "raw": d["raw"][i], "stable": d["stable"][i],
              "conf": round(d["conf"][i], 3), "event_valid": d["event_valid"][i]} for i in range(d["count"])]
    return {"t": h[0], "src": h[1], "hands": hands, "layout": lay.tag}


def play_record(motion_id: int, t_s: float, trigger_id: int = 0, distance_cm: float = 0.0, src: int = 0x728) -> bytes:
    """A /cmd/motion/play_cmd topic-log record as Beni writes it (tests, the simulator)."""
    p = struct.pack("<BBBBIII", 1, 2, 1, 0x10, src, 1, 64) + struct.pack("<QQQ", int(t_s * 1e9), 0, 0)
    p += struct.pack("<IIIIf", 1, motion_id, 1, trigger_id, distance_cm) + b"\0" * 4
    return bbpose.topic_record(T_PLAY, p)


def build(lay: Layout, t_s: float, **vals) -> bytes:
    """An md_topic struct in `lay` with the given field values (tests): unnamed fields are zero."""
    p = bytearray(lay.size)
    struct.pack_into("<BBBBIII", p, 0, 1, 2, 1, 0x10, 0x5e, 1, lay.size)
    struct.pack_into("<Q", p, 16, int(t_s * 1e9))
    for name, ch, n, off in lay.fields:
        if name in vals:
            v = vals[name]
            v = list(v) + [0] * (n - len(v)) if isinstance(v, (list, tuple)) else [v]
            struct.pack_into("<%d%s" % (n, ch), p, off, *v)
    return bytes(p)


# ---------------------------------------------------------------------------------------------- senses
class Senses:
    def __init__(self, link, data_dir: str | None = None, clock=time.monotonic):
        self.link, self.clock = link, clock
        self.path = os.path.join(data_dir, "senses.json") if data_dir else None
        self.settings = dict(DEFAULT_SETTINGS)
        self.labels: dict[int, str] = {}                  # raw class -> the name people gave it
        self.names: dict[str, str] = {}                   # g<event> -> a better name for one of Beni's gestures
        self.bindings: dict[str, dict] = {}               # event key -> {"action", "arg"}
        self._load()
        self.events: collections.deque = collections.deque(maxlen=EVENTS_KEEP)
        self.listeners: list = []                         # f(event) for every new event (the app, the brain)
        self._seq = int(time.time() * 1000)               # event ids: still increasing after a gateway restart
        self._last_t: dict[bytes, float] = {}             # per topic: the newest record already handled
        self._log_path = None
        self._layouts: dict[bytes, dict] = {T_GESTURE: {}, T_CANDS: {}}
        self.unparsed: dict[str, dict] = {}               # topic -> a record no layout fits (to fix the layout)
        self.counts = collections.Counter()               # records seen, per topic / outcome
        self.live: dict | None = None                     # the newest observation
        self.raw_stats: dict[int, dict] = {}              # raw class -> frames, last seen, best confidence
        self._obs: collections.deque = collections.deque(maxlen=64)   # (t, raw, conf, tracking_id)
        self._cands_t = -1e9                              # candidates decoded lately: vote on those only
        self._frames_t = -1e9                             # Beni's gesture frame log read lately: vote on that
        self._last_gesture_t = -1e9                       # the last gesture event (any source): cooldown
        self._fr_path: str | None = None                  # .../gesture/gesture_frames_*.jsonl
        self._fr_off: int | None = None
        self._fr_rest = b""                               # a line not yet complete
        self._fr_listed = -1e9
        self._fr_last_ts = -1
        self._fr_seen = -1e9                              # Beni last standing (the gesture service runs then)
        self.frames_error: str | None = None
        self._armed: dict[str, bool] = {}                 # vote key -> may fire (False from firing until it goes)
        self._seen_raw: dict[str, float] = {}             # vote key -> last time seen (for VOTE_GAP_S)
        self._react_t = -1e9
        self.capture: dict | None = None                  # the gesture lab's recording
        self._waiters: list = []                          # (future, keys) of the brain's wait_for
        self.error: str | None = None

    # ------------------------------------------------------------------ settings
    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return
        for k in DEFAULT_SETTINGS:
            if isinstance(d.get("settings", {}).get(k), bool):
                self.settings[k] = d["settings"][k]
        for k, v in (d.get("labels") or {}).items():
            try:
                if custom_ok(int(k)) and isinstance(v, str) and v.strip():
                    self.labels[int(k)] = v.strip()[:32]
            except ValueError:
                pass
        for k, v in (d.get("names") or {}).items():
            if k in ["g%d" % c for c in GESTURES] and isinstance(v, str) and v.strip():
                self.names[k] = v.strip()[:32]
        for k, v in (d.get("bindings") or {}).items():
            try:
                self.bindings[k] = self._valid_binding(k, v)
            except ValueError:
                pass

    def _save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"settings": self.settings, "labels": {str(k): v for k, v in self.labels.items()},
                       "names": self.names, "bindings": self.bindings}, f)
        os.replace(tmp, self.path)

    @staticmethod
    def keys() -> list[str]:
        return ["g%d" % c for c in GESTURES] + ["t%d" % c for c in TOUCHES]

    def _key_ok(self, key: str) -> bool:
        if key in self.keys():
            return True
        try:
            return key[0] == "r" and custom_ok(int(key[1:]))
        except ValueError:
            return False

    def _valid_binding(self, key: str, v) -> dict:
        if not self._key_ok(key):
            raise ValueError("unknown gesture or touch %r" % key)
        v = {"action": v} if isinstance(v, str) else dict(v or {})
        a = str(v.get("action", ""))
        if a not in ACTIONS:
            raise ValueError("action must be one of %s" % ", ".join(ACTIONS))
        arg = v.get("arg")
        if a == "sound":
            from beni import sfx
            if str(arg) not in sfx.SOUNDS:
                raise ValueError("unknown sound %r" % arg)
        elif a == "eyes":
            if str(arg) not in EYE_SHOWS:
                raise ValueError("eyes must be one of %s" % ", ".join(EYE_SHOWS))
        else:
            arg = None
        return {"action": a, "arg": None if arg is None else str(arg)}

    def binding(self, key: str) -> dict:
        if key in self.bindings:
            return self.bindings[key]
        return {"action": "none" if key.startswith("r") else "brain", "arg": None}

    def update(self, settings: dict | None = None, bindings: dict | None = None) -> dict:
        new_s = dict(self.settings)
        for k, v in (settings or {}).items():
            if k not in DEFAULT_SETTINGS:
                raise ValueError("unknown setting %r" % k)
            new_s[k] = bool(v)
        new_b = {k: self._valid_binding(k, v) for k, v in (bindings or {}).items()}
        self.settings = new_s
        self.bindings.update(new_b)
        self._save()
        return self.status()

    def set_name(self, key: str, name: str | None) -> dict:
        """Rename one of Beni's own gestures (g<event>): which hand shape triggers which id was a guess from the
        firmware, and live the OK sign came as 102 (2026-11-19). "" puts the default name back."""
        if key not in ["g%d" % c for c in GESTURES]:
            raise ValueError("not one of Beni's gestures: %r" % key)
        name = (name or "").strip()[:32]
        if name:
            self.names[key] = name
        else:
            self.names.pop(key, None)
        self._save()
        return self.status()

    def set_label(self, raw: int, name: str | None) -> dict:
        raw = int(raw)
        if raw in RAW_TO_EVENT:
            raise ValueError("class %d is Beni's own %s" % (raw, GESTURES[RAW_TO_EVENT[raw]][0]))
        if not custom_ok(raw):
            raise ValueError("not a gesture class: %s" % raw)
        name = (name or "").strip()[:32]
        if name:
            self.labels[raw] = name
        else:
            self.labels.pop(raw, None)
        self._save()
        return self.status()

    # ------------------------------------------------------------------ names
    def raw_name(self, raw: int) -> str:
        if raw == 0:
            return "no gesture"
        if event_of(raw) is not None:
            return self.key_info("g%d" % event_of(raw))["name"]
        if raw in self.labels:
            return self.labels[raw]
        return "gesture #%d" % raw

    def key_info(self, key: str) -> dict:
        kind, code = key[0], int(key[1:])
        if kind == "g":
            name, icon, own = GESTURES[code]
            return {"key": key, "kind": "gesture", "code": code, "name": self.names.get(key, name), "default_name": name,
                    "icon": icon, "beni_does": own}
        if kind == "t":
            name, icon, own, _ = TOUCHES[code]
            return {"key": key, "kind": "touch", "code": code, "name": name, "icon": icon, "beni_does": own}
        return {"key": key, "kind": "custom", "code": code, "name": self.raw_name(code), "icon": "hand",
                "beni_does": None, "named": code in self.labels, "hint": CLASS_HINTS.get(code)}

    def known_names(self) -> list[str]:
        """Beni's gestures and the named custom ones (the brain's prompt)."""
        named = [self.labels[r] for r in sorted(self.labels) if r not in RAW_TO_EVENT]
        return list(dict.fromkeys([self.key_info("g%d" % c)["name"] for c in GESTURES] + named))

    def describe(self, ev: dict) -> str:
        """How Claude hears it."""
        if ev["kind"] == "touch":
            return TOUCHES[ev["code"]][3]
        far = " from across the room" if ev.get("far") else ""
        if ev["kind"] == "gesture":
            what = GESTURE_PHRASES.get(ev["code"], "made a %s gesture at you" % ev["name"])
            return "the person %s%s" % (what, far)
        return "the person made a hand gesture you know as \"%s\"%s" % (ev["name"], far)

    # ------------------------------------------------------------------ reading the log
    def on_tail(self, buf: bytes, arrival: float, tail) -> None:
        """bbpose.PoseTail consumer: every chunk of the topic log it reads."""
        try:
            path = getattr(tail, "_path", None)
            if path != self._log_path:                    # a new log (Beni restarted, or it rolled over)
                self._log_path, self._last_t = path, {}
            to_mono = getattr(tail, "boot_to_mono", None)
            recs = []
            for topic in TOPICS:
                last = self._last_t.get(topic, -1.0)
                for p in bbpose.iter_topic(buf, topic):
                    h = header(p)
                    if h is None or h[0] <= last:
                        continue
                    last = h[0]
                    recs.append((h[0], topic, p))
                self._last_t[topic] = last
            for tb, topic, p in sorted(recs, key=lambda r: r[0]):     # all three topics, in time order
                t = to_mono(tb) if to_mono else None
                t = arrival if t is None else min(t, arrival)
                self._record(topic, p, t, arrival - t <= MAX_AGE_S)
            self._finish_capture()
            self.error = None
        except Exception as e:  # noqa: BLE001 - never stop the pose tail
            self.error = "%s: %s" % (type(e).__name__, e)

    def _record(self, topic: bytes, p: bytes, t: float, fresh: bool):
        name = topic.decode()
        if topic == T_PLAY:
            d = parse_play(p)
            self.counts["play" if d else "play_bad"] += 1
            if d is None:
                self._keep_unparsed(name, p)
            elif fresh:
                self._on_motion(d, t)
            return
        d = (parse_gesture if topic == T_GESTURE else parse_candidates)(p, self._layouts[topic])
        if d is None:
            self.counts[name + " unparsed"] += 1
            self._keep_unparsed(name, p)
            return
        self.counts[name] += 1
        frames = t - self._frames_t <= FRAMES_FRESH_S     # the frame log has every class: it feeds the vote then
        if topic == T_CANDS:
            self._cands_t = t
            if not frames:
                for hnd in d["hands"]:
                    self._count(hnd["raw"], hnd["conf"])
                # one frame = one observation: the surest hand showing a gesture (else no gesture)
                shown = [hnd for hnd in d["hands"] if hnd["raw"]]
                best = max(shown, key=lambda x: x["conf"]) if shown else None
                if best is not None:
                    self._observe(t, vote_key(best["raw"]), best["raw"], best["conf"], best["tracking_id"], fresh)
                else:
                    self._observe(t, None, 0, 0.0, None, fresh)
        else:
            if t - self._cands_t > 2.0 and not frames:    # the candidates topic is the fuller one when present
                raw = d["raw_motion_id"]
                self._observe(t, vote_key(raw) if raw else None, raw, float(d["confidence"]), d["tracking_id"], fresh)
            if fresh and d["event_valid"] == 1 and d["motion_valid"] == 1 and d["motion_id"] in GESTURES:
                self._emit("g%d" % d["motion_id"], t, "gesture", tracking_id=d["tracking_id"] or None,
                           confidence=round(float(d["confidence"]), 2))

    def _keep_unparsed(self, name: str, p: bytes):
        self.unparsed[name] = {"len": len(p), "hex": p[:768].hex(), "ts": int(time.time() * 1000)}

    def _on_motion(self, d: dict, t: float):
        code = d["motion_id"]
        if code == 206 and any(e["key"] in ("g104", "g105") and 0 <= t - e["_t"] <= FLIP_LANDING_S for e in self.events):
            # (with the personality off Beni still sends both records without flipping; feed only either way)
            self._emit_motion(code, t, "landed the flip")     # Beni's recovery after its own flip: feed only
        elif code in TOUCHES:
            self._emit("t%d" % code, t, "motion")
        elif code in GESTURE_MOTIONS:
            far = code == 131                          # (trigger_id is the gesture id here, not a tracking id)
            self._emit("g%d" % GESTURE_MOTIONS[code], t, "motion", far=far or None,
                       distance_m=d["distance_m"] if far else None)
        else:
            self._emit_motion(code, t)

    def _count(self, raw: int, conf: float):
        """The gesture lab's per-class statistics (every hand)."""
        if raw and conf >= 0.3:
            s = self.raw_stats.setdefault(raw, {"frames": 0, "last_ms": 0, "best": 0.0})
            s["frames"] += 1
            s["last_ms"] = int(time.time() * 1000)
            s["best"] = round(max(s["best"], conf), 3)

    def _observe(self, t: float, key: str | None, cls: int, conf: float, tid, fresh: bool):
        """One frame: what Beni sees (key: g<event> / r<class>, None = no gesture) for the vote, the live read-out
        and the gesture lab (which names classes, `cls`)."""
        if key:
            self._seen_raw[key] = t
        for k in [k for k, on in self._armed.items() if not on]:     # gone for VOTE_GAP_S: may count again
            if t - self._seen_raw.get(k, -1e9) >= VOTE_GAP_S:
                self._armed[k] = True
        self.live = {"t": t, "key": key, "raw": cls if key else 0, "conf": round(conf, 3), "tracking_id": tid}
        cap = self.capture
        if cap and cap["state"] == "recording" and key and conf >= 0.5 and fresh:
            cap["counts"][cls] = cap["counts"].get(cls, 0) + 1
            cap["keys"][cls] = key
            cap["frames"] += 1
        if not fresh:
            return
        self._obs.append((t, key, conf, tid))
        self._vote(t)

    # ------------------------------------------------------------------ Beni's gesture frame log
    async def poll_frames(self, tail) -> None:
        """bbpose.PoseTail extra: read on in log/<sortie>/gesture/gesture_frames_*.jsonl, the gesture service's
        own per-frame log. Unlike the gesture records it has the classifier's raw class for each hand
        (rgb_cls_left / rgb_cls_right: [class, confidence], -1 = none), including the classes Beni doesn't act
        on, so the gesture lab can name them (live 2026-11-19). Only while Beni stands (the service runs then)."""
        drive = getattr(self.link, "drive", None)
        standing = getattr(drive, "robot_state", None) in (1, 3)
        now = self.clock()
        if not standing and now - self._fr_seen > 15.0:
            return
        if standing:
            self._fr_seen = now
        try:
            await self._read_frames(tail, now)
            self.frames_error = None
        except Exception as e:  # noqa: BLE001 - never stop the pose tail
            self.frames_error = "%s: %s" % (type(e).__name__, e)

    async def _read_frames(self, tail, now: float):
        sid = getattr(tail, "sortie", None)
        if not sid:
            return
        if self._fr_path is None or now - self._fr_listed > FRAMES_LIST_S:
            self._fr_listed = now
            r = await tail._get("/list", params={"path": "log/%s/gesture" % sid})
            if r.status_code != 200:
                return
            names = sorted(f["name"] for f in r.json().get("files") or []
                           if f.get("name", "").startswith("gesture_frames_") and f["name"].endswith(".jsonl"))
            path = "/files/log/%s/gesture/%s" % (sid, names[-1]) if names else None
            if path != self._fr_path:
                self._fr_path, self._fr_off, self._fr_rest = path, None, b""
        if not self._fr_path:
            return
        first = self._fr_off is None
        rng = "bytes=-%d" % FRAMES_FIRST_BYTES if first else "bytes=%d-%d" % (self._fr_off, self._fr_off + FRAMES_READ_MAX - 1)
        r = await tail._get(self._fr_path, headers={"range": rng})
        if r.status_code == 416:                       # nothing new; or the file shrank (start over)
            _a, _b, total = bbpose._content_range((r.headers.get("content-range") or "").replace("*", "0-0"), 0)
            if total is not None and self._fr_off is not None and total < self._fr_off:
                self._fr_off, self._fr_rest = None, b""
            return
        if r.status_code not in (200, 206):
            return
        _a, end, _total = bbpose._content_range(r.headers.get("content-range"), len(r.content))
        self._fr_off = (end + 1) if end is not None else None
        data = r.content
        if first:                                      # started mid-line: from the next one
            data = data[data.find(b"\n") + 1:]
        data = self._fr_rest + data
        lines = data.split(b"\n")
        self._fr_rest = lines.pop()[-65536:]
        arrival = self.clock()
        to_mono = getattr(tail, "boot_to_mono", None)
        for line in lines:
            if not line.strip():
                continue
            try:
                f = json.loads(line)
                ts = int(f["ts_ms"])
            except (ValueError, KeyError, TypeError):
                continue
            if ts <= self._fr_last_ts:
                continue
            self._fr_last_ts = ts
            self.counts["gesture frames"] += 1
            t = to_mono(ts / 1000.0) if to_mono else None
            t = arrival if t is None else min(t, arrival)
            best = None
            for side in ("rgb_cls_left", "rgb_cls_right"):
                v = f.get(side) or [-1, 0.0]
                try:
                    c, p = int(v[0]), float(v[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if c > 0:
                    self._count(c, p)
                    if p >= VOTE_CONF * 0.5 and (best is None or p > best[1]):
                        best = (c, p)
            self._frames_t = t
            if best is None:
                self._observe(t, None, 0, 0.0, f.get("track"), arrival - t <= MAX_AGE_S)
            else:
                self._observe(t, class_key(best[0]), best[0], best[1], f.get("track"), arrival - t <= MAX_AGE_S)
        self._finish_capture()

    def _vote(self, now: float):
        """Our vote for the hand shapes named in the gesture lab: at least VOTE_MIN frames of it (conf >= 0.6)
        in the last VOTE_WINDOW_S, and VOTE_SHARE of the frames showing any gesture; one held hand = one event,
        3 s after any gesture. Tuned on the live log of 2026-11-19: the classifier flickers to "no gesture"
        between a fist's frames, so Beni's own 8-of-10 never matched it; this fired for exactly the two fists.

        Beni's own gestures are never voted here: Beni sends their events itself (with its personality on or
        off), and a looser vote of ours made thumb events Beni never did (live 2026-11-19)."""
        win = [o for o in self._obs if now - o[0] <= VOTE_WINDOW_S]
        top = collections.Counter(o[1] for o in win if o[2] >= VOTE_CONF and o[1]).most_common(1)
        if not top:
            return
        key, n = top[0]
        shown = sum(1 for o in win if o[1])
        if key[0] != "r" or n < VOTE_MIN or n < VOTE_SHARE * shown:
            return
        if int(key[1:]) not in self.labels or not self.settings.get("custom", True):
            return
        if not self._armed.get(key, True):            # still the same held hand: one hand = one event
            return
        if now - self._last_gesture_t < GESTURE_COOLDOWN_S:   # Beni pauses after a gesture too (3 s)
            return
        self._armed[key] = False
        mine = [o for o in win if o[1] == key]
        tid = collections.Counter(o[3] for o in mine).most_common(1)[0][0]
        self._emit(key, now, "vote", tracking_id=tid or None, confidence=round(max(o[2] for o in mine), 2))

    # ------------------------------------------------------------------ events
    def _emit(self, key: str, t: float, source: str, sim: bool = False, **extra):
        info = self.key_info(key)
        for ev in reversed(self.events):
            if t - ev["_t"] > MERGE_S:
                break
            if ev["key"] == key and abs(ev["_t"] - t) <= MERGE_S and not ev.get("sim"):
                if source not in ev["sources"]:
                    ev["sources"].append(source)
                for k, v in extra.items():
                    if v is not None and ev.get(k) is None:
                        ev[k] = v
                return None
        self._seq += 1
        if key[0] in "gr":
            self._last_gesture_t = max(self._last_gesture_t, t)
        ev = {"id": self._seq, "ts": int((time.time() - (self.clock() - t)) * 1000), "_t": t,
              "key": key, "kind": info["kind"], "code": info["code"], "name": info["name"], "icon": info["icon"],
              "beni_does": info.get("beni_does"), "sources": [source], "sim": sim,
              **{k: v for k, v in extra.items() if v is not None}}
        b = self.binding(key)
        ev["action"] = b["action"]
        self.events.append(ev)
        claimed = False
        for fut, keys in list(self._waiters):
            if not fut.done() and (not keys or key in keys):
                fut.set_result(ev)
                claimed = True
        ev["claimed"] = claimed
        self._notify(ev)
        return ev

    def _emit_motion(self, code: int, t: float, name: str | None = None):
        """Other motions Beni plays by itself (health lights, voice commands): the feed only."""
        self._seq += 1
        ev = {"id": self._seq, "ts": int((time.time() - (self.clock() - t)) * 1000), "_t": t, "key": "m%d" % code,
              "kind": "motion", "code": code, "name": name or motion_text(code), "icon": "motion", "sources": ["motion"],
              "sim": False, "action": "none", "claimed": False}
        self.events.append(ev)
        self._notify(ev)

    def _notify(self, ev: dict):
        for f in list(self.listeners):
            try:
                f(ev)
            except Exception as e:  # noqa: BLE001 - one broken listener mustn't hide the event from the others
                self.error = "listener: %s: %s" % (type(e).__name__, e)

    @staticmethod
    def public(ev: dict) -> dict:
        return {k: v for k, v in ev.items() if not k.startswith("_")}

    def simulate(self, key: str) -> dict:
        """A pretend gesture or touch (the Test buttons): goes through the bindings like a real one."""
        if not self._key_ok(key):
            raise ValueError("unknown gesture or touch %r" % key)
        ev = self._emit(key, self.clock(), "test", sim=True)
        return self.public(ev) if ev else {}

    async def wait_for(self, seconds: float, keys: list[str] | None = None) -> dict | None:
        """The next gesture or touch (any, or one of `keys`) within `seconds`, or None."""
        fut = asyncio.get_running_loop().create_future()
        entry = (fut, set(keys or []))
        self._waiters.append(entry)
        try:
            return await asyncio.wait_for(fut, seconds)
        except asyncio.TimeoutError:
            return None
        finally:
            self._waiters.remove(entry)

    def recent(self, seconds: float = 60.0, kinds=("gesture", "touch", "custom")) -> list[dict]:
        now = self.clock()
        return [self.public(e) for e in self.events if now - e["_t"] <= seconds and e["kind"] in kinds]

    def summary(self, seconds: float = 120.0) -> str:
        r = self.recent(seconds)
        if not r:
            return "nothing in the last %d minutes" % max(1, round(seconds / 60))
        now = time.time() * 1000
        return "; ".join("%s %ds ago%s" % (e["name"], (now - e["ts"]) / 1000, " (test)" if e.get("sim") else "")
                         for e in r[-6:])

    def react_ok(self) -> bool:
        """Claude may react now (rate limit), and marks it."""
        now = self.clock()
        if now - self._react_t < REACT_COOLDOWN_S:
            return False
        self._react_t = now
        return True

    # ------------------------------------------------------------------ gesture lab
    def start_capture(self, name: str, seconds: float = 3.0) -> dict:
        name = (name or "").strip()[:32]
        if not name:
            raise ValueError("give the gesture a name first")
        seconds = max(1.0, min(8.0, float(seconds)))
        self.capture = {"name": name, "state": "recording", "until": self.clock() + seconds, "seconds": seconds,
                        "counts": {}, "keys": {}, "frames": 0, "started_ms": int(time.time() * 1000), "result": None}
        return self.capture_status()

    def _finish_capture(self):
        cap = self.capture
        if not cap or cap["state"] != "recording" or self.clock() < cap["until"]:
            return
        top = sorted(cap["counts"].items(), key=lambda kv: -kv[1])
        if top and top[0][1] >= CAPTURE_MIN and top[0][1] >= CAPTURE_SHARE * cap["frames"]:
            raw, n = top[0]
            key = cap.get("keys", {}).get(raw) or class_key(raw)
            if key[0] == "g":                          # one of Beni's own gestures
                cap.update(state="known", result={"raw": raw, "frames": n, "is": GESTURES[int(key[1:])][0]})
            else:
                cap.update(state="done", result={"raw": raw, "frames": n, "of": cap["frames"]})
                self.labels[raw] = cap["name"]
                self._save()
        else:
            cap.update(state="failed", result={"frames": cap["frames"], "top": top[:3]})

    def capture_status(self) -> dict | None:
        self._finish_capture()
        cap = self.capture
        if cap is None:
            return None
        left = max(0.0, cap["until"] - self.clock())
        return {"name": cap["name"], "state": cap["state"], "seconds": cap["seconds"], "left_s": round(left, 1),
                "frames": cap["frames"], "counts": {str(k): v for k, v in cap["counts"].items()},
                "result": cap["result"]}

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        now = self.clock()
        live = None
        if self.live and now - self.live["t"] <= LIVE_S:
            lv = self.live
            k = lv.get("key")
            live = {"raw": lv["raw"], "name": self.key_info(k)["name"] if k else "no gesture", "conf": lv["conf"],
                    "tracking_id": lv["tracking_id"], "age_s": round(now - lv["t"], 1), "event": k}
        # the classes Beni doesn't use: the configured ones and any the classifier has reported
        ids = sorted({r for r in RAW_IDS if custom_ok(r)} | {r for r in self.raw_stats if custom_ok(r)} |
                     {r for r in self.labels if custom_ok(r)})
        custom = [self.key_info("r%d" % r) for r in ids]
        tail = getattr(self.link, "pose", None)
        return {
            "reading": bool(tail is not None and getattr(tail, "polls", 0) and not getattr(tail, "error", None)),
            "error": self.error or getattr(tail, "error", None) or self.frames_error,
            "frames_log": self._fr_path.rsplit("/", 1)[-1] if self._fr_path else None,
            "settings": dict(self.settings),
            "events": [self.public(e) for e in list(self.events)[-60:]],
            "live": live,
            "gestures": [{**self.key_info(k), "binding": self.binding(k)} for k in self.keys() if k[0] == "g"],
            "touches": [{**self.key_info(k), "binding": self.binding(k)} for k in self.keys() if k[0] == "t"],
            "custom": [{**c, "binding": self.binding(c["key"]),
                        "stats": self.raw_stats.get(c["code"])} for c in custom],
            "raw_stats": {str(k): v for k, v in sorted(self.raw_stats.items())},
            "labels": {str(k): v for k, v in self.labels.items()},
            "actions": ACTIONS, "eye_shows": list(EYE_SHOWS), "suggested_names": list(SUGGESTED_NAMES),
            "capture": self.capture_status(),
            "counts": dict(self.counts), "unparsed": {k: {"len": v["len"], "ts": v["ts"]} for k, v in self.unparsed.items()},
            "layouts": {k.decode(): sorted({lay.tag for lay in v.values() if lay}) for k, v in self._layouts.items()},
        }


# ---------------------------------------------------------------------------------------------- actions
async def run_action(link, ev: dict) -> str | None:
    """Do what the event's binding says (not "brain": the brain handles that itself). Returns what was done."""
    senses = getattr(link, "senses", None)
    b = senses.binding(ev["key"]) if senses else {"action": "none", "arg": None}
    a, arg = b["action"], b.get("arg")
    if a in ("none", "brain"):
        return None
    if getattr(link, "state", None) != "ready":
        return "not done: Beni isn't connected"
    brain = getattr(link, "brain", None)
    if a == "sound":
        from beni import sfx
        try:
            await sfx.play(link.audio, arg, link)
            return "played %s" % arg
        except Exception as e:  # noqa: BLE001
            return "couldn't play %s (%s)" % (arg, e)
    if a == "eyes":
        link.eyes.set_manual(arg, seconds=5)
        return "eyes: %s" % arg
    if a == "stop":
        if brain is not None:
            brain.stop("%s: stop" % ev["name"])
        try:
            link.drive.stop()
        except Exception:  # noqa: BLE001
            pass
        f = getattr(link, "follow", None)
        if f is not None and f.mode:
            await f.stop()
        return "stopped"
    if a == "follow":
        f = getattr(link, "follow", None)
        if f is None:
            return None
        try:
            await f.start("tail", ev.get("tracking_id"))
            return "following"
        except Exception as e:  # noqa: BLE001 - FollowError: not standing, nobody in view
            return "couldn't follow (%s)" % e
    if a == "dance":
        if brain is None or brain.lock.locked():
            return "not now: busy"
        async with brain.lock:
            brain._abort = False
            try:
                await brain._dance("party", 15, "bow", None)
                return "danced"
            except RuntimeError as e:
                return "couldn't dance (%s)" % e
    return None
