"""Beni's dances: beat-timed poses on every axis the RC heartbeat reaches (re_work/media/fw/MOTION.md).

  wheels    forward  m/s    ch0, x top speed (parameter 1)
  body yaw  turn     deg/s  ch1, x max yaw rate (parameter 2, default 90 deg/s); + = right
  head      head     deg    ch2 is the head angle relative to the body (drive axis head = angle/180; MOTION.md
                            §5.1); + = right. Sent directly, no feedback needed
  pitch     pitch    deg    ch3 as an ABSOLUTE angle (drive axis pitch_abs, bit 60 = 0): stick x -11 deg with
                            obstacle avoidance on; + = nose up [I: the look stick's "up" is +]
  roll      roll     deg    the roll field (drive axis roll): stick x 20 deg; + = lean right [I]
  height    height   m      the heartbeat stand height, 0.08..0.15 m

Every move is a smooth function of the beat (120 BPM, the dance_beat clip) and fades in and out of the
neutral pose over its first and last half beat, so moves join without jerks: Beni hopped by itself when
the camera axes were slammed around (re_work/media/RC_DRIVE.md §8.2). Speeds stay inside what the joints
do comfortably: the head under ~150 deg/s (the drive slews it at 360 at most), pitch under the drive's
66 deg/s slew, roll within +-12 deg.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


BPM = 120.0
BEAT = 60.0 / BPM
MOVE_BEATS = 8                  # every move is two bars (4 s); the music loop is 6 bars = 3 moves
H_MID, H_MIN, H_MAX = 0.111, 0.086, 0.146
PITCH_RANGE = 11.0              # deg per stick unit of pitch_abs (nav_flag 1: obstacle avoidance on)
ROLL_RANGE = 20.0               # deg per stick unit of roll
TURN_GAIN = 1 - 0.27            # the drive lifts turns past Beni's 0.27 yaw dead zone (drive.turn_stick), so a
                                # turn command v gives ~yawmax x 0.73 x v
HEAD_MAX = 60.0                 # deg: the dance keeps the head within this (the joint does +-135 here)


@dataclass
class Pose:
    forward: float = 0.0        # m/s
    turn: float = 0.0           # deg/s, + = right
    head: float = 0.0           # deg from straight ahead, + = right
    pitch: float = 0.0          # deg, + = nose up
    roll: float = 0.0           # deg, + = lean right
    height: float = H_MID       # m
    eyes: str = "party"         # light show: party, rainbow, scanner, computer


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _dip(b: float) -> float:
    """1 on every beat, 0 halfway between: for 'down on the beat'."""
    return 0.5 + 0.5 * math.cos(2 * math.pi * b)


def _keys(b: float, keys: list[tuple[float, float]]) -> float:
    """Smoothstep between keyframes (beat, value)."""
    if b <= keys[0][0]:
        return keys[0][1]
    for (b0, v0), (b1, v1) in zip(keys, keys[1:]):
        if b <= b1:
            return v0 + (v1 - v0) * _smooth((b - b0) / (b1 - b0))
    return keys[-1][1]


def _pops(b: float, values: list[float], width: float = 0.4) -> float:
    """Robot pops: hold values[i] during beat i, snapping (eased over `width` beats) on each beat."""
    i = min(int(b), len(values) - 1)
    prev = values[i - 1] if i > 0 else values[0]
    return prev + (values[i] - prev) * _smooth((b - i) / width)


# ---------------------------------------------------------------------------------------------- moves
# Each takes b = beats since the move started (0..MOVE_BEATS) and returns the full pose.
def sway(b):
    """Lean left and right (two beats each), looking the other way, dipping on every beat."""
    x = math.sin(math.pi * b / 2)
    return Pose(roll=10 * x, head=-30 * x, height=0.124 - 0.012 * _dip(b))


def bounce(b):
    """Down on every beat with a little nod; the head flicks left and right every two beats."""
    d = _dip(b)
    flick = math.tanh(2 * math.sin(math.pi * b / 2)) / math.tanh(2)
    return Pose(height=0.140 - 0.042 * d, pitch=-4 * d, head=22 * flick)


def hula(b):
    """The body circles (roll and pitch a quarter cycle apart), once every two beats."""
    a = math.pi * b
    return Pose(roll=9 * math.sin(a), pitch=6 * math.cos(a), head=12 * math.sin(a), height=0.126, eyes="rainbow")


def twist(b):
    """The body twists left and right on the beat while the head holds still in the room."""
    a = math.pi * b
    yaw = 12 * math.sin(a)                           # body angle, deg
    rate = 12 * math.pi / BEAT * math.cos(a)        # its derivative, deg/s (75 at most)
    return Pose(turn=rate, head=-yaw, roll=-4 * math.sin(a), height=0.104 + 0.010 * _dip(b))


def nod(b):
    """A nod on every beat while the head turns slowly across the room and back."""
    d = _dip(b)
    return Pose(pitch=-6 * d, height=0.118 - 0.012 * d, head=35 * math.sin(math.pi * b / 4))


def look(b):
    """Big, curious head turns with holds: left, right, back; the body leans into each look."""
    h = _keys(b, [(0, 0), (2, -50), (3, -50), (5, 50), (6, 50), (8, 0)])
    return Pose(head=h, roll=h / 50 * 7, pitch=3, height=0.130, eyes="scanner")


def robot(b):
    """Stiff robot pops: a new pose on every beat."""
    return Pose(head=_pops(b, [0, 20, 20, 0, -20, -20, 0, 0]),
                roll=_pops(b, [0, 0, 8, 8, 0, -8, -8, 0]),
                pitch=_pops(b, [0, 0, 0, -5, -5, 0, 4, 0]),
                height=_pops(b, [H_MID, H_MID, 0.135, 0.135, 0.095, 0.095, 0.120, H_MID]), eyes="computer")


def spin(b):
    """Most of a half turn right and back, banking into it, head lagging behind, rising up."""
    half = 4.0
    k = 1.0 if b < half else -1.0
    u = b if b < half else b - half
    r = _smooth(u / 0.6) * _smooth((half - u) / 0.6)    # trapezoid rate profile
    return Pose(turn=100 * k * r, roll=8 * k * r, head=-22 * k * r, height=0.138, eyes="rainbow")


def shimmy(b):
    """Little forward-back shuffles with a side wiggle on every beat."""
    return Pose(forward=0.15 * math.sin(math.pi * b), roll=5 * math.sin(2 * math.pi * b),
                head=15 * math.sin(math.pi * b / 2), height=0.116 - 0.010 * _dip(b))


def headbang(b):
    """Party: a big nod on every beat and a head shake every two beats."""
    d = _dip(b)
    return Pose(pitch=-9 * d, height=0.126 - 0.020 * d, head=18 * math.sin(math.pi * b))


def rise(b):
    """Sink right down with a bow, then rise up tall looking up, with a shiver at the top."""
    shiver = 3 * math.sin(2 * math.pi * b) * _smooth((b - 5) / 0.5) * _smooth((7.5 - b) / 0.5)
    return Pose(height=_keys(b, [(0, H_MID), (3, H_MIN), (4, H_MIN), (7, H_MAX), (8, H_MAX)]),
                pitch=_keys(b, [(0, 0), (3, -6), (4, -6), (7, 5), (8, 5)]), roll=shiver)


def bow(b):
    """The finale: crouch and bow forward, hold, and come back up (4 beats)."""
    return Pose(height=_keys(b, [(0, H_MID), (1.5, H_MIN), (2.5, H_MIN), (4, H_MID)]),
                pitch=_keys(b, [(0, 0), (1.5, -9), (2.5, -9), (4, 0)]), eyes="rainbow")


MOVES = {f.__name__: f for f in (sway, bounce, hula, twist, nod, look, robot, spin, shimmy, headbang, rise)}
MOVE_HINTS = {k: (f.__doc__ or "").strip() for k, f in MOVES.items()}
STYLES = {
    "groove": ["sway", "bounce", "hula", "twist", "nod", "look", "shimmy", "sway", "rise"],
    "robot": ["robot", "look", "robot", "nod", "spin", "robot", "rise", "robot", "look"],
    "party": ["bounce", "headbang", "hula", "spin", "shimmy", "twist", "headbang", "bounce", "rise"],
}


def plan(style: str = "groove", seconds: float = 24, moves: list[str] | None = None) -> list[str]:
    """The routine: the given moves (or the style's), repeated to fill `seconds`, rounded to whole music
    loops (3 moves = 12 s), at least one loop and at most three."""
    seq = [m for m in (moves or []) if m in MOVES] or STYLES.get(style, STYLES["groove"])
    loops = max(1, min(3, round(seconds / (3 * MOVE_BEATS * BEAT))))
    n = loops * 3
    return [seq[i % len(seq)] for i in range(n)]


def duration(routine: list[str]) -> float:
    return len(routine) * MOVE_BEATS * BEAT


def _faded(p: Pose, e: float) -> Pose:
    return Pose(forward=p.forward * e, turn=p.turn * e, head=p.head * e, pitch=p.pitch * e, roll=p.roll * e,
                height=H_MID + (p.height - H_MID) * e, eyes=p.eyes)


def pose_at(routine: list[str], t: float) -> tuple[Pose, str | None]:
    """The pose `t` seconds into the routine (neutral after the end) and the move's name."""
    b = t / BEAT
    i = int(b // MOVE_BEATS)
    if t < 0 or i >= len(routine):
        return Pose(), None
    u = b - i * MOVE_BEATS
    e = min(_smooth(u / 0.5), _smooth((MOVE_BEATS - u) / 0.5))
    p = _faded(MOVES[routine[i]](u), e)
    p.head = max(-HEAD_MAX, min(HEAD_MAX, p.head))
    return p, routine[i]


def bow_at(t: float) -> Pose | None:
    b = t / BEAT
    return bow(b) if 0 <= b <= 4 else None


def axes(p: Pose, vmax_mps: float, yawmax_dps: float) -> dict:
    """Pose -> drive axes."""
    r = p.turn / (max(30.0, yawmax_dps) * TURN_GAIN)
    turn = max(-1.0, min(1.0, r))
    return {"forward": p.forward / max(0.5, vmax_mps), "turn": turn,
            "head": p.head / 180.0, "pitch_abs": p.pitch / PITCH_RANGE, "roll": p.roll / ROLL_RANGE}


def describe(routine: list[str]) -> str:
    out, last, n = [], None, 0
    for m in routine + [None]:
        if m == last:
            n += 1
            continue
        if last is not None:
            out.append(last + (" x%d" % n if n > 1 else ""))
        last, n = m, 1
    return ", ".join(out)

