"""Drive mode: client input -> the app's 8-byte RC heartbeat, sent as the payload of the gateway's UCP
hb+BAK segments every ~20 ms. Wire format: re_work/media/NOTES.md §5. Meaning, unlock flow and the
app's own interlocks: re_work/media/RC_DRIVE.md (static RE of the official app, 2026-11-17).

IMPORTANT physical semantics (RC_DRIVE.md §4-5): islock=1 means Beni is FOLDED/stowed, islock=0 means it
STANDS UP and balances. Arming therefore makes Beni stand; disarming makes it fold/sit. ispause=1 is the
app's emergency stop.

States
  off     no RC heartbeat at all (the gateway's hb segments carry the 0xae no-data marker, as before)
  locked  the app's idle frame (islock=1, sticks centred, nav as saved) - Beni folded
  armed   islock=0 (standing), sticks from the latest input scaled by the speed cap, nav_flag 1
  paused  e-stop: islock=0, ispause=1, sticks centred; leave it with arm() (resume) or disarm() (fold)

Safety (enforced here whatever the client does; mirrors RC_DRIVE.md §6-7)
  - folded by default; arming needs an explicit call (the API also needs confirm='drive') and a mapping
  - dead-man: input older than DEADMAN_S -> sticks centred (Beni stops, keeps standing, like the app)
  - no client activity for AUTOFOLD_S -> fold (the app's seed-timeout fallback is lock + pause)
  - robot authority: if Beni reports locked/paused >= ROBOT_AUTHORITY_S after our last change, adopt it
  - optional speed cap (fraction of full stick; default 100 %, i.e. none); speed gear low by default (set_gear); nav_flag 1 (obstacle avoidance), never
    2 (stair auto-jump) while armed; jump/flip only as explicit one-shot stunts while standing; jump_mode,
    third-person never set; bit60 = 1 always, so
    ch3 is a pitch RATE, never an absolute pitch target
  - locked frames stop (state off) LINGER_S after the last client activity
"""
from __future__ import annotations

import collections
import math
import time
from typing import Callable

from beni.media import RcHeartbeat, heartbeat_from_controls

DEADMAN_S = 0.3          # no input for this long -> centre. The app's own stick is local (RC_DRIVE.md §7.5
                         # says <= 100 ms); ours crosses phone Wi-Fi + proxy, and 100 ms made Beni
                         # stop-start ("wobbles on the spot", live 2026-11-17). Release sends an explicit 0.
AUTOFOLD_S = 10.0        # no client activity at all (engage/arm/input) -> fold
RECENTRE_S = 4.0           # after a folded look(): the head is steered back to centre this long
MAX_STAND_HOLD_S = 3600.0  # stand_hold(): at most an hour standing with nobody driving
SIT_PRIME_S = 0.4        # Sit while nothing here is standing Beni: this long held still (paused), then fold
ROBOT_FRESH_S = 2.0      # a robotState report counts as current for this long
LINGER_S = 15.0          # locked frames continue this long after the last client activity, then stop
ROBOT_AUTHORITY_S = 4.0  # app's OSD reconcile window (0x3d0900 us, RC_DRIVE.md §4.3)
MAX_CAP = 1.0            # full stick allowed (user request 2026-11-17); the gear stays low (max_speed 0)
DEFAULT_CAP = 1.0        # no default cap (user 2026-11-17: 'serves no purpose'): the gear sets top speed
HB_PERIOD_S = 0.02       # the app's heartbeat tick (50 Hz)
HEIGHT_MIN, HEIGHT_DEFAULT, HEIGHT_MAX = 4, 16, 31   # heartbeat height field (5 bits), as the app clamps it


def height_m(raw: int) -> float:
    return round(max(0.08, 0.07 + 0.08 * raw / 31), 3)


GEARS = {"low": 0, "medium": 1, "high": 2}           # max_speed field (enum oEb, RC_DRIVE.md §5)
STUNTS = {"jump": ("jump", 0), "flip_forward": ("flip", 1), "flip_backward": ("flip", 2),
          "flip_left": ("flip", 3), "flip_right": ("flip", 4)}   # flip values [I] (RC_DRIVE.md §5)
PULSE_FRAMES = 10        # the app holds jump/flip for 10 ticks (~200 ms), then clears it (RC_DRIVE.md §3.3)
IDLE_NAV_FLAG = 2        # this robot's saved nav mode, as in the app's idle frame 0x1a020fbefa1f43e8
DRIVE_NAV_FLAG = 1       # obstacle avoidance (app default); 2 = stair auto-jump, never while driving

# Named axis -> (stick index 0..4 -> ch0, ch1, ch2, ch3, roll; sign). RC_DRIVE.md §2 [C routing]:
#   stick0 = drive-stick Y (up = +1) -> forward/back      stick1 = drive-stick X (right = +1) -> turn
#   stick2 = look-stick X (gimbal yaw) -> camera pan      stick3 = look-stick Y (up = +1) -> camera pitch rate
# Physical directions of turn/pan/pitch on the robot are not yet observed.
# Two more, from md_function_v2's manual mapper 0xe453c (re_work/media/fw/MOTION.md §1.1):
#   roll      the heartbeat roll field: an absolute body ROLL target, stick x 0.349 rad (+-20 deg; 0xe47a4..
#             0xe4844, constants 0x3d2ba0). The app only writes it from a gamepad.
#   pitch_abs ch3 as an absolute body PITCH target (bit 60 = 0): stick x -20 deg, -11 deg with nav_flag 1/2
#             (0xe46e8..0xe4714). Slew-limited here, and eased back to level when it stops (PITCH_ABS_GRACE_S).
#   head      ch2 as what it really is: an ABSOLUTE head angle relative to the body, head = -pi x ch2 rad
#             (gimbal_yaw, gimbal_yaw_mode 1; re_work/media/fw/MOTION.md §5.1). In stick units, head = angle/180,
#             + = right (seen live 2026-11-18: measured = 0.84 x 180 x ch2, r 0.96). "pan" is the same channel
#             through the app's look-stick curve, so a held camera stick is a held angle and release recentres.
AXES: dict[str, tuple[int, int]] = {"forward": (0, 1), "turn": (1, 1), "pan": (2, 1), "pitch": (3, 1),
                                    "roll": (4, 1), "pitch_abs": (3, 1), "head": (2, 1)}
HEAD_LIMIT = 1.0           # +-180 deg: ch2 is the head angle relative to the body, the full circle
HEAD_LAG_S = 0.1           # gimbalAngle trails the ch2 we send by ~100 ms (live 2026-11-18, r 0.96 at that lag)
# Folded (locked) the same ch2 is a head yaw RATE, not an angle: ~88 deg/s at full stick, and the head turns
# without limit (it went past 560 deg and back; live 2026-11-18, k = 0.49 /s per "degree" asked). So a folded
# look is a closed loop on the head IMU: rate = gain x (target - head angle since we folded).
FOLDED_HEAD_DPS = 88.0
FOLDED_HEAD_GAIN = 2.5     # 1/s
FOLDED_HEAD_MAX_DPS = 80.0
# The body can't turn while folded or standing up, but the head can: hold the body heading then, and for a
# moment after standing (the head re-centres on the body). Beni's own body yaw (chassis camera tracking,
# beni/bbpose.py) corrects what's left, about a second late: heading_fix().
HEADING_SETTLE_S = 0.6
HEADING_FIX_GAIN = 0.3
BUMP_FROM_CMS, BUMP_TO_CMS, BUMP_WINDOW_S = 30, 3, 0.3   # >= 30 cm/s, then <= 3 within 0.3 s, still driving.
# Not lower: at slow commands Beni crawls in pulses (rolls back, 16-18 cm/s, ~0, again; live 2026-11-18), and a
# 15 cm/s rule called every pulse a bump. Slow bumps are caught as "stuck" (no progress) by the brain's moves.
TURN_DEADBAND = 0.27       # Beni's body yaw is ~90 deg/s x (|ch1 stick| - 0.27), nothing below (live 2026-11-18):
                           # every turn command (person, brain, dance) is lifted past it, so small ones turn
HEAD_SLEW = 2.0            # ch2 units per second (360 deg/s): the gimbal itself jumps at 573 deg/s, and those
                           # whips rock the whole body (the 'hops' of RC_DRIVE.md §8.2)
ROLL_LIMIT = 0.75          # +-15 deg: a dance lean, not a fall
PITCH_ABS_LIMIT = 0.9      # of +-11 deg (driving has obstacle avoidance on, nav_flag 1)
PITCH_ABS_SLEW = 6.0       # stick units per second (66 deg/s at nav_flag 1)
PITCH_ABS_GRACE_S = 1.5    # after the last pitch_abs input: ease back to level, then rate mode again

# Look-stick shaping, as the official app (RC_DRIVE.md §2.2): the camera axes move Beni's BODY (pitch tilts
# the whole robot at a rate, pan slews the head fast enough to rock it). Sent raw, half stick was 2.5x the
# app's command and fast flicks made Beni lurch/hop ("he jumps by himself", 2026-11-17).
PITCH_DEADZONE = 0.3     # |pitch| <= 0.3 -> 0, then 0.8*v^3 + 0.2*v (0x724238)
PAN_EXPO = 0.5           # c*x^3 + (1-c)*x, the app's JoystickCurveSetting family (default c unknown)
CAMERA_AXES = ("pan", "pitch", "roll", "pitch_abs", "head")   # pose axes: not scaled by the drive speed cap
TAKEOVER_DEADZONE = 0.15  # |forward| or |turn| past this = someone is driving: Follow ends (follow.py)


def shape(axis: str, v: float) -> float:
    if axis == "pitch":
        return 0.0 if abs(v) <= PITCH_DEADZONE else 0.8 * v ** 3 + 0.2 * v
    if axis == "pan":
        return PAN_EXPO * v ** 3 + (1 - PAN_EXPO) * v
    return v


# The app routes hb bodies starting with a7 (zenoh) / ae (ack) elsewhere; byte 0 is ch0's low byte.
_RESERVED_FIRST_BYTE = (0xA7, 0xAE)


def turn_stick(v: float) -> float:
    """A turn command (-1..1, after the speed cap) -> the ch1 stick: past Beni's yaw dead zone, so the yaw
    rate is ~90 deg/s x 0.73 x v (66 deg/s at full) instead of nothing for |v| < 0.27."""
    if abs(v) < 0.02:
        return 0.0
    return math.copysign(min(1.0, TURN_DEADBAND + (1 - TURN_DEADBAND) * abs(v)), v)


def _clamp(x, lo: float = -1.0, hi: float = 1.0) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 0.0
    if x != x:                                   # NaN
        return 0.0
    return max(lo, min(hi, x))


class DriveError(RuntimeError):
    pass


class DriveController:
    def __init__(self, clock: Callable[[], float] = time.monotonic, axes: dict | None = None):
        self.clock = clock
        self.axes = dict(AXES if axes is None else axes)
        self.state = "off"
        self.cap = DEFAULT_CAP
        self.input: dict[str, float] = {}
        now = clock()
        self.t_input = self.t_state = self.t_activity = now
        self.frames = 0
        self.last_frame: RcHeartbeat | None = None
        self.reason = "not engaged"
        self.owner: str | None = None              # client that armed; others' stick input is refused
        self.gear = 0                              # max_speed while standing: 0 low, 1 medium, 2 high
        self.height = HEIGHT_DEFAULT               # heartbeat stand height, raw 4..31 (16 = 0.111 m)
        self.look_pan, self.t_look = 0.0, -1e9     # head pan while folded (look())
        self.pitch_out, self.t_pitch_abs, self.t_pitch_frame = 0.0, -1e9, None   # absolute pitch (slewed)
        self.ch2_out, self.t_ch2 = 0.0, None       # the head angle actually sent (slewed)
        self.t_hold_until = 0.0                    # stand_hold(): no auto-fold until then
        self._ch2_hist: collections.deque = collections.deque(maxlen=50)   # (t, ch2) for the heading estimate
        # Body heading, deg, + = turned right (clockwise from above), unwrapped (spins add up), arbitrary zero.
        # Beni reports only the head's heading (gimbalAngle = the head IMU's world yaw, CCW-positive); the head
        # sits at the angle we command relative to the body, so body = head heading - head angle.
        self.heading: float | None = None
        # Safety. status/robot/status.obstacleDis is a dead field (md_control never fills it in; always 0,
        # re_work/media/fw/OBSTACLE.md). Beni's obstacle avoidance state is status/scheduler/status
        # .obstacleAvoidanceFlags: bit3 valid, bit0 requested (nav_flag != 0), bit1 effective, bit2 braking now.
        # 9 = requested but NOT effective (it won't brake; e.g. too dark), 11 = on, 15 = braking. Bumps are
        # spotted from the wheel speed, unless Beni itself was braking.
        self.avoid_flags: int | None = None
        self.avoid = True                          # drive with obstacle avoidance (nav_flag 1); off = nudge mode
        self.braked: dict | None = None           # {"t"}: Beni's avoidance braking (flags bit2)
        self.bump: dict | None = None             # {"t", "speed_cms", "source"}
        self._vel: collections.deque = collections.deque(maxlen=8)   # (t, velocity cm/s)
        self._g_prev: float | None = None
        self._g_unwrapped = 0.0
        self._h_fast: float | None = None          # heading from the head IMU (held while folded / standing up)
        self._h_off = 0.0
        self._h_corr = 0.0                          # correction from Beni's body yaw (heading_fix)
        self._h_hist: collections.deque = collections.deque(maxlen=60)    # (t, fast heading), ~6 s
        self._t_stood: float | None = None
        self._fold_g: float | None = None           # head IMU yaw when Beni folded (head assumed centred)
        self.head_rel_folded: float | None = None   # folded: head angle right of the body, deg, from the IMU
        self.ready = None                           # () -> bool: the link is up (arm() refuses otherwise)
        self.blocked = None                         # () -> str | None: why driving is refused (a firmware install)
        self.head_locked = False                    # Watch / Follow: the head stays on a person (scheduler)
        self.omni = False                           # omni drive: the head holds its world heading, so it says
                                                    # nothing about the body (beni/follow.py set_omni)
        self.pulse: tuple[str, int, int] | None = None   # (kind, value, frames left) for jump / flip
        self.robot_state: int | None = None        # status/robot/status.robotState (3 = standing)
        self.t_robot = -1e9                        # when robotState was last reported
        self._sit_at: float | None = None          # disarm() from a Beni standing on its own: fold at this time
        self._sit_why = ""
        self.robot: dict = {}                    # latest isLocked / isPaused reported by Beni
        self.trace: collections.deque = collections.deque(maxlen=6000)   # ~10 min of robot/status at 10 Hz
        self.t0 = clock()
        # Hooks (wired by the link to beni/follow.py): the drive stick moved past the dead zone, and STOP/Sit.
        self.on_drive: Callable[[], None] | None = None
        self.on_halt: Callable[[str], None] | None = None
        self.status_extra: Callable[[], dict] | None = None   # extra fields for status() (follow state)
        # input timing diagnostics: gaps between client inputs, and ticks the dead-man centred live input
        self.stats = {"inputs": 0, "max_gap_ms": 0, "gaps_over_deadman": 0, "deadman_ticks": 0}

    # ---------------------------------------------------------------- control
    def _touch(self):
        self.t_activity = self.clock()

    @staticmethod
    def _hook(fn, *args):
        if fn is not None:
            try:
                fn(*args)
            except Exception:  # noqa: BLE001 - a hook must never stop a STOP or a drive frame
                pass

    def engage(self):
        """Control screen open: start (or keep) sending the idle frame. Clients repeat it ~1/s."""
        self._touch()
        if self.state == "off":
            self._set("locked", "engaged")

    def arm(self, cap: float | None = None, owner: str | None = None):
        """Stand up (or resume from e-stop) and accept stick input from `owner` only. Two clients sending
        input at once (a forgotten second browser tab sending a centred stick) alternated go/stop frames and
        made Beni wobble on the spot (live 2026-11-17)."""
        if self.ready is not None and not self.ready():
            raise DriveError("Beni is not connected")
        why = self.blocked() if self.blocked is not None else None
        if why:
            raise DriveError(why)
        if self.state == "armed" and self.owner and owner != self.owner:
            raise DriveError("another client is driving Beni")
        # From "paused" (e-stopped, halted) anyone may take over: e.g. the driving page reloaded, which
        # e-stopped Beni and left it owned by a page that no longer exists (live 2026-11-17).
        if not self.axes:
            raise DriveError("stick mapping not confirmed; driving disabled")
        self.owner = owner
        self.pulse = None
        self._sit_at = None
        if owner != "ego":
            self.t_hold_until = 0.0                    # Beni's free time ends when someone else drives
        self.cap = _clamp(DEFAULT_CAP if cap is None else cap, 0.0, MAX_CAP)
        self.input, self.t_input = {}, self.clock()
        self.stats = {"inputs": 0, "max_gap_ms": 0, "gaps_over_deadman": 0, "deadman_ticks": 0}
        self._touch()
        self._set("armed", "%s (cap %.2f)" % ("resumed" if self.state == "paused" else "armed: standing up", self.cap))

    def set_avoidance(self, on: bool) -> bool:
        """Turn Beni's obstacle avoidance on/off for driving. Off (nudge mode) drives with nav_flag 0, so Beni
        won't brake for things and can gently push them (a ball). It resets to on when Beni sits or the session
        stops, so it's always a deliberate per-session choice. Beni's bump detection still works."""
        self.avoid = bool(on)
        self._touch()
        return self.avoid

    def stand_hold(self, seconds: float):
        """Keep Beni standing with no client for up to `seconds` (sticks centred): for Beni's own personality
        (Ego), which only acts while it stands. STOP, Sit or a new session end it; otherwise auto-fold."""
        if self.state != "armed":
            raise DriveError("Beni must be standing (armed) to stay standing")
        self.t_hold_until = self.clock() + max(0.0, min(MAX_STAND_HOLD_S, float(seconds)))
        self._touch()

    def stand_hold_left(self) -> float:
        return max(0.0, self.t_hold_until - self.clock())

    def estop(self, why: str = "e-stop"):
        """ispause=1, sticks centred, still standing. Resume with arm(), fold with disarm()."""
        self.t_hold_until = 0.0
        self._sit_at = None
        self.input = {}
        self._touch()
        if self.state in ("armed", "paused"):
            self._set("paused", why)
        self._hook(self.on_halt, "STOP")

    def disarm(self, why: str = "disarmed: folding"):
        """Fold/sit (islock=1). Use only where it is safe for Beni to sit down.

        Works whatever this controller's state. Beni can be up with nothing here standing it: the session
        was stopped by a reconnect, or an auto-fold's sit frames ran out while a mission held Beni up. Sit
        used to do nothing then, and the only way down was holding Stand up, then Sit (user report
        2026-11-22). Now it does that sequence itself: a moment of held-still (paused, sticks centred)
        frames, then the fold. It only does this while Beni's report that it is up is current, so a
        folded Beni never gets an unlocked frame."""
        self.t_hold_until = 0.0
        self.input = {}
        self.avoid = True                          # nudge mode never carries past a sit
        self.height = HEIGHT_DEFAULT                # the next stand-up starts at the normal height
        self._touch()
        up = self.robot_state in (1, 3) and self.clock() - self.t_robot < ROBOT_FRESH_S
        if self.state in ("armed", "paused") or not up:
            self._sit_at = None
            self._set("locked", why)               # from "off" too: (re)send the fold for LINGER_S
        else:
            self._set("paused", "sitting down")
            self._sit_at, self._sit_why = self.clock() + SIT_PRIME_S, why
        self._hook(self.on_halt, "Sit")

    def stop(self):
        self.input = {}
        self.t_hold_until = 0.0
        self._sit_at = None
        self.avoid = True                          # nudge mode never carries past a full stop
        self.ch2_out = 0.0                          # not sending: Beni's head is back at centre
        self._set("off", "stopped")

    def update(self, owner: str | None = None, **axes):
        """Latest stick input, each axis -1..1 (unknown names are ignored). Refreshes the dead-man.
        Only the client that armed may drive (owner None = scripts/MCP, which arm without an owner)."""
        if self.state != "armed":
            raise DriveError("not armed" if self.state != "paused" else "e-stopped: re-arm to resume")
        if self.owner is not None and owner != self.owner:
            raise DriveError("another client is driving Beni")
        now = self.clock()
        gap = now - self.t_input
        if self.input and gap < 2.0:                 # a continuous stream: record the gap
            self.stats["max_gap_ms"] = max(self.stats["max_gap_ms"], round(gap * 1000))
            if gap > DEADMAN_S:
                self.stats["gaps_over_deadman"] += 1
        self.stats["inputs"] += 1
        self.input = {k: _clamp(v) for k, v in axes.items() if k in self.axes}
        self.t_input = now
        self._touch()
        if any(abs(self.input.get(k, 0.0)) > TAKEOVER_DEADZONE for k in ("forward", "turn")):
            self._hook(self.on_drive)

    def takeover(self, owner: str):
        """The person takes the drive (from the brain, the MCP or another device). Beni keeps standing; the
        previous owner's next update() fails ('another client is driving'), so its move/follow just stops."""
        if self.state not in ("armed", "paused"):
            raise DriveError("Beni isn't standing: stand it up instead")
        prev = self.owner
        self.owner, self.input = owner, {}
        if owner != "ego":
            self.t_hold_until = 0.0
        self._touch()
        self._set(self.state, "taken over from %s" % (prev or "a script"))
        return prev

    def look(self, head: float):
        """Turn the camera head while Beni is folded: the app passes ch2 through even when locked
        (re_work/media/RC_DRIVE.md §6), so only the head moves. `head` is the angle relative to the body in
        stick units (angle / 180, + = right). Re-send it to hold; after the dead-man time it recentres."""
        if self.state != "locked":
            raise DriveError("look() is for a folded Beni; when standing, drive the head axis")
        why = self.blocked() if self.blocked is not None else None
        if why:                                         # e.g. a firmware install flashing the head motor
            raise DriveError(why)
        self.look_pan, self.t_look = _clamp(head, -HEAD_LIMIT, HEAD_LIMIT), self.clock()
        self._touch()

    def set_height(self, raw: int | None = None, meters: float | None = None) -> int:
        """Stand height. md_function_v2's manual mapper (re_work/media/fw/MOTION.md): height m =
        max(0.08, 0.07 + 0.08 * raw / 31), so raw 4..31 = 0.080..0.150 m and 16 = 0.111 m (the app clamps
        to 4..31 and resets to 16). Not rate-limited on the robot: callers should step gradually."""
        if meters is not None:
            raw = round((float(meters) - 0.07) / 0.08 * 31)
        self.height = max(HEIGHT_MIN, min(HEIGHT_MAX, int(raw if raw is not None else HEIGHT_DEFAULT)))
        return self.height

    def set_gear(self, gear) -> int:
        g = GEARS.get(gear, gear) if isinstance(gear, str) else gear
        if g not in (0, 1, 2):
            raise DriveError("gear must be low/medium/high (0/1/2)")
        self.gear = int(g)
        return self.gear

    def stunt(self, action: str, owner: str | None = None):
        """One-shot jump / flip, as the app sends it: the field held for PULSE_FRAMES ticks, then cleared.
        Only while armed and Beni reports it is standing (robotState 3)."""
        if action not in STUNTS:
            raise DriveError("unknown stunt %r (one of %s)" % (action, ", ".join(STUNTS)))
        if self.state != "armed":
            raise DriveError("Beni must be standing and armed")
        if self.owner is not None and owner != self.owner:
            raise DriveError("another client is driving Beni")
        if self.robot_state != 3:
            raise DriveError("Beni is not standing yet (robotState %s)" % self.robot_state)
        if self.pulse is not None:
            raise DriveError("a stunt is already in progress")
        kind, value = STUNTS[action]
        self.pulse = (kind, value, PULSE_FRAMES)
        self._touch()

    def observe_robot(self, is_locked, is_paused):
        """status/scheduler/status from Beni. The robot is the authority (app's OSD reconcile)."""
        self.robot = {"isLocked": is_locked, "isPaused": is_paused}
        if self.state not in ("armed", "paused") or self.clock() - self.t_state < ROBOT_AUTHORITY_S:
            return
        if is_locked == 1:
            self.input = {}
            self._set("locked", "Beni reports locked: adopted")
        elif is_paused == 1 and self.state == "armed":
            self.input = {}
            self._set("paused", "Beni reports e-stop: adopted")

    _ROBOT = ("robotState", "velocity", "pitchAngle", "rollAngle", "gimbalAngle", "height", "obstacleDis",
              "tripOdomDis", "sportMode", "abnormalFlags")
    _SCHED = ("currentMode", "subMode", "requestSource", "isLocked", "isPaused", "obstacleAvoidanceFlags",
              "egoActive", "subModeState")

    def record(self, robot: dict, sched: dict | None):
        """One trace sample per status/robot/status report while drive is engaged: what Beni says next to
        the frame we were sending at that moment (GET /api/drive/trace)."""
        if robot.get("robotState") is not None:
            self.robot_state = robot.get("robotState")
            self.t_robot = self.clock()
        if sched:
            self.head_locked = sched.get("currentMode") in (1, None) and sched.get("subMode") in (1, 2)
        self._update_heading(robot.get("gimbalAngle"))
        if sched and sched.get("obstacleAvoidanceFlags") is not None:
            self.avoid_flags = int(sched["obstacleAvoidanceFlags"])
            if self.avoid_flags & 4:
                self.braked = {"t": self.clock()}
        self._watch_safety(robot)
        if self.state == "off":
            return
        f = self.last_frame
        self.trace.append({
            "t": round(self.clock() - self.t0, 3), "state": self.state,
            "sent": {"ch0": f.ch0, "ch1": f.ch1, "ch2": f.ch2, "ch3": f.ch3, "lock": f.islock,
                     "pause": f.ispause, "nav": f.nav_flag, "gear": f.max_speed, "jump": f.jump_cmd,
                     "flip": f.flip_cmd, "roll": f.roll, "height": f.height,
                     "pitch_abs": int(not f.min_turn_mode)} if f else None,
            "input": dict(self.input),
            "heading": round(self.heading, 1) if self.heading is not None else None,
            "robot": {k: robot.get(k) for k in self._ROBOT},
            "sched": {k: (sched or {}).get(k) for k in self._SCHED}})

    # ---------------------------------------------------------------- frame source (called ~every 20 ms)
    def _set(self, st: str, why: str):
        if st != "armed":
            self.pulse = None                          # a jump/flip never waits for the next stand-up
            self.t_hold_until = 0.0                    # nor does a stand hold outlive the standing it was for
        self.state, self.reason, self.t_state = st, why, self.clock()

    def _tick_state(self):
        if self._sit_at is not None and self.clock() >= self._sit_at:
            self._sit_at = None
            if self.state == "paused":
                self._set("locked", self._sit_why)
        idle = self.clock() - self.t_activity
        if self.state == "armed" and self.t_hold_until:
            if self.clock() < self.t_hold_until:
                self._touch()                          # standing on purpose (stand_hold): no auto-fold yet
                return
            self.t_hold_until = 0.0
            if self.owner == "ego":                    # the personality's free time is over: sit down
                self.disarm("free time over: folding")
                return
        if self.state in ("armed", "paused") and idle > AUTOFOLD_S:
            self.input = {}
            self.t_hold_until = 0.0
            self._set("locked", "auto-fold: no client for %.0f s" % AUTOFOLD_S)
        elif self.state == "locked" and idle > LINGER_S:
            self._set("off", "no client activity for %.0f s" % LINGER_S)

    def sticks(self) -> list[float]:
        s = [0.0] * 5
        if self.state != "armed":
            return s
        if self.clock() - self.t_input > DEADMAN_S:
            if any(self.input.values()):
                self.stats["deadman_ticks"] += 1
            return s
        for name, v in self.input.items():
            if name == "pitch_abs":
                continue                              # frame() sends it, slewed (_pitch_abs)
            if name == "pan" and "head" in self.input:
                continue                              # a held head angle wins over the spring-back stick
            idx, sign = self.axes[name]
            scale = 1.0 if name in CAMERA_AXES else self.cap
            s[idx] = _clamp(sign * shape(name, v) * scale)
            if name == "turn":
                s[idx] = turn_stick(s[idx])
            elif name == "roll":
                s[idx] = _clamp(s[idx], -ROLL_LIMIT, ROLL_LIMIT)
            elif name == "head":
                s[idx] = _clamp(s[idx], -HEAD_LIMIT, HEAD_LIMIT)
        return s

    def _ch2(self, want: float) -> float:
        """The head angle to send, slew-limited (HEAD_SLEW) from the last one sent."""
        now = self.clock()
        dt = 0.02 if self.t_ch2 is None else max(0.02, min(0.1, now - self.t_ch2))
        self.t_ch2 = now
        step = HEAD_SLEW * dt
        self.ch2_out += max(-step, min(step, want - self.ch2_out))
        self._ch2_hist.append((now, self.ch2_out))
        return self.ch2_out

    @property
    def avoidance(self) -> dict:
        f = self.avoid_flags
        if f is None:
            return {"flags": None, "known": False, "requested": False, "on": False, "braking": False, "want": self.avoid}
        return {"flags": f, "known": bool(f & 8), "requested": bool(f & 1), "on": (f & 0xB) == 0xB,
                "braking": bool(f & 4), "want": self.avoid}

    def _watch_safety(self, robot: dict):
        v = robot.get("velocity")
        if v is None:
            return
        now = self.clock()
        self._vel.append((now, float(v)))
        fwd = self.input.get("forward", 0.0) if self.state == "armed" and now - self.t_input <= DEADMAN_S else 0.0
        if abs(fwd) < 0.15:
            return
        recent = [x for t, x in self._vel if now - t <= BUMP_WINDOW_S + 0.05]
        same = [x for x in recent if x * fwd > 0]
        if self.braked and now - self.braked["t"] < 1.0:
            return                                  # Beni stopping itself for an obstacle, not a bump
        if same and max(abs(x) for x in same) >= BUMP_FROM_CMS and abs(v) <= BUMP_TO_CMS:
            if not self.bump or now - self.bump["t"] > 1.5:
                self.note_bump("sudden stop at %d cm/s" % max(abs(x) for x in same), max(abs(x) for x in same))

    def note_bump(self, source: str, speed_cms: float | None = None):
        """A collision: from the wheel speed (above) or Beni's own collision detector (HMS 0xF0080004)."""
        self.bump = {"t": self.clock(), "speed_cms": speed_cms, "source": source}

    def bump_since(self, t: float) -> dict | None:
        return self.bump if self.bump and self.bump["t"] >= t else None

    def _head_right_at(self, t: float) -> float:
        """Degrees right of the body the head was commanded to at time t (0 when we aren't sending)."""
        if self.state == "off" or not self._ch2_hist:
            return 0.0
        for ts, v in reversed(self._ch2_hist):
            if ts <= t:
                return v * 180.0
        return self._ch2_hist[0][1] * 180.0

    def _update_heading(self, gimbal_deg10):
        if gimbal_deg10 is None:
            return
        g = float(gimbal_deg10) / 10.0
        if self._g_prev is None:
            self._g_unwrapped = g
        else:
            dg = (g - self._g_prev + 180.0) % 360.0 - 180.0
            self._g_unwrapped += dg
        self._g_prev = g
        now = self.clock()
        raw = -(self._g_unwrapped + self._head_right_at(now - HEAD_LAG_S))
        standing = self.robot_state == 3
        if not standing:
            self._t_stood = None
        elif self._t_stood is None:
            self._t_stood = now
        # the head angle says the body's heading only while we steer the head: not in omni, nor while Watch or
        # Follow keep it on a person (then the body turns under a still head; bbpose's camera corrects it)
        live = standing and now - self._t_stood >= HEADING_SETTLE_S and not self.omni and not self.head_locked
        if self._h_fast is not None and not live:
            self._h_off = self._h_fast - raw           # held: only the head can be moving
        self._h_fast = raw + self._h_off
        self._h_hist.append((now, self._h_fast))
        self.heading = self._h_fast + self._h_corr
        if standing:
            self._fold_g, self.head_rel_folded = None, None
        else:
            if self._fold_g is None:
                self._fold_g = self._g_unwrapped
            self.head_rel_folded = -(self._g_unwrapped - self._fold_g)

    def heading_fix(self, t: float, body_heading: float):
        """Beni's own body heading at time t (this clock), from its chassis camera tracking: pull our heading
        towards it. A head that moved by itself (Watch, Ego) or a head IMU glitch can't turn the map then."""
        if not self._h_hist or t < self._h_hist[0][0]:
            return
        f = self._h_hist[-1][1]
        for ts, v in reversed(self._h_hist):
            if ts <= t:
                f = v
                break
        fix = (body_heading - f + 180.0) % 360.0 - 180.0
        self._h_corr += HEADING_FIX_GAIN * ((fix - self._h_corr + 180.0) % 360.0 - 180.0)
        if self._h_fast is not None:
            self.heading = self._h_fast + self._h_corr

    def head_angle(self) -> float:
        """Where the head points now, deg right of the body: folded from the head IMU, standing the angle sent."""
        if self.robot_state != 3 and self.head_rel_folded is not None:
            return self.head_rel_folded
        return self.ch2_out * 180.0

    def _folded_head_rate(self, target_deg: float) -> float:
        """ch2 for a folded Beni (a head rate): steer the head to target_deg right of the body."""
        rel = self.head_rel_folded
        if rel is None:
            return 0.0
        err = target_deg - rel
        if abs(err) < 1.0:
            return 0.0
        rate = max(-FOLDED_HEAD_MAX_DPS, min(FOLDED_HEAD_MAX_DPS, FOLDED_HEAD_GAIN * err))
        return rate / FOLDED_HEAD_DPS

    def _pitch_abs(self) -> float | None:
        """The absolute pitch to send this frame, or None for the normal rate mode. Follows the pitch_abs
        input at PITCH_ABS_SLEW; when that input stops (dead-man, e-stop, a dance ending) it eases back to
        level for PITCH_ABS_GRACE_S before handing back to rate mode, so Beni is never left leaning."""
        now = self.clock()
        dt = 0.02 if self.t_pitch_frame is None else max(0.0, min(0.1, now - self.t_pitch_frame))
        self.t_pitch_frame = now
        if ("pitch_abs" in self.input and self.state == "armed" and now - self.t_input <= DEADMAN_S):
            want = _clamp(self.input["pitch_abs"], -PITCH_ABS_LIMIT, PITCH_ABS_LIMIT)
            self.t_pitch_abs = now
        elif now - self.t_pitch_abs < PITCH_ABS_GRACE_S and self.state in ("armed", "paused"):
            want = 0.0
        else:
            self.pitch_out = 0.0
            return None
        step = PITCH_ABS_SLEW * dt
        self.pitch_out += max(-step, min(step, want - self.pitch_out))
        return self.pitch_out

    def frame(self) -> RcHeartbeat | None:
        self._tick_state()
        if self.state == "off":
            return None
        if self.state == "locked":
            since = self.clock() - self.t_look
            if since < DEADMAN_S:                      # a look() in progress: steer the head there
                ch2 = self._folded_head_rate(self.look_pan * 180.0)
            elif since < DEADMAN_S + RECENTRE_S:       # just after one: bring the head back
                ch2 = self._folded_head_rate(0.0)
            else:                                      # otherwise leave the head to Beni (wake turn, Spotlight)
                ch2 = 0.0
            self.ch2_out = 0.0                         # standing up re-centres the head: start from centre
            hb = heartbeat_from_controls((0.0, 0.0, ch2), locked=True, nav_flag=IDLE_NAV_FLAG, min_turn=True,
                                         video_enabled=True, ch2_live_when_locked=abs(ch2) > 1e-6)
        else:
            jump, flip = False, 0
            if self.pulse is not None:
                kind, value, left = self.pulse
                if self.state == "armed":
                    jump, flip = kind == "jump", (value if kind == "flip" else 0)
                self.pulse = (kind, value, left - 1) if left > 1 and self.state == "armed" else None
            sticks, pitch_abs = self.sticks(), self._pitch_abs()
            sticks[2] = self._ch2(sticks[2])         # the head angle, slewed
            if pitch_abs is not None:
                sticks[3] = pitch_abs                 # bit 60 = 0 below: ch3 is an angle, not a rate
            hb = heartbeat_from_controls(sticks, locked=False, paused=self.state == "paused",
                                         max_speed=self.gear, nav_flag=DRIVE_NAV_FLAG if self.avoid else 0,
                                         min_turn=pitch_abs is None,
                                         video_enabled=True, jump=jump, flip=flip, height=self.height)
        if hb.pack()[0] in _RESERVED_FIRST_BYTE:
            hb.ch0 += 1 if hb.ch0 < 2000 else -1
        self.last_frame = hb
        self.frames += 1
        return hb

    def payload(self) -> bytes | None:
        """UcpEndpoint.hb_payload hook."""
        hb = self.frame()
        return hb.pack() if hb is not None else None

    def keepalive_s(self) -> float:
        return HB_PERIOD_S if self.state != "off" else 0.1

    def status(self) -> dict:
        f = self.last_frame if self.state != "off" else None
        return {"state": self.state, "reason": self.reason, "cap": self.cap, "max_cap": MAX_CAP,
                "owner": self.owner, "gear": self.gear, "robot_state": self.robot_state,
                "heading": round(self.heading, 1) if self.heading is not None else None,
                "head_deg": round(self.head_angle(), 1),
                "stay_standing_s": round(self.stand_hold_left()),
                "avoidance": self.avoidance,
                "bump": ({"age_ms": int((self.clock() - self.bump["t"]) * 1000), "speed_cms": self.bump["speed_cms"],
                          "source": self.bump["source"]} if self.bump else None),
                "height": self.height, "height_m": height_m(self.height),
                "stunt": self.pulse[0] if self.pulse else None,
                "mapping_confirmed": bool(self.axes), "axes": sorted(self.axes),
                "input": self.input,
                "input_age_ms": round((self.clock() - self.t_input) * 1000) if self.input else None,
                "deadman_ms": int(DEADMAN_S * 1000), "autofold_ms": int(AUTOFOLD_S * 1000),
                "robot": self.robot, "frames": self.frames, "input_stats": self.stats,
                "frame_hex": f.log_hex() if f else None, "frame": vars(f) if f else None,
                **self._extra()}

    def _extra(self) -> dict:
        try:
            return self.status_extra() if self.status_extra else {}
        except Exception:  # noqa: BLE001
            return {}
