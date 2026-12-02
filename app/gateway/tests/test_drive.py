"""Drive controller safety behaviour (no robot needed). Semantics: re_work/media/RC_DRIVE.md."""
import pytest

from beni import drive
from beni.media import idle_locked


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def ctl(**kw):
    c = Clock()
    return c, drive.DriveController(clock=c, **kw)


def test_off_by_default_sends_no_rc_heartbeat():
    _, d = ctl()
    assert d.payload() is None and d.keepalive_s() == 0.1


def test_engaged_locked_frame_is_the_apps_idle_frame():
    _, d = ctl()
    d.engage()
    assert d.frame().to_u64() == idle_locked().to_u64() == 0x1A020FBEFA1F43E8
    assert d.keepalive_s() == drive.HB_PERIOD_S


def test_mapping_from_static_re():
    assert drive.AXES["forward"] == (0, 1) and drive.AXES["turn"] == (1, 1)
    assert drive.AXES["pan"] == (2, 1) and drive.AXES["pitch"] == (3, 1)


def test_arm_refused_without_mapping():
    _, d = ctl(axes={})
    with pytest.raises(drive.DriveError):
        d.arm()


def test_update_refused_unless_armed():
    _, d = ctl()
    with pytest.raises(drive.DriveError):
        d.update(forward=1)


def test_armed_frame_is_the_safe_standing_frame():
    _, d = ctl()
    d.engage()
    d.arm(cap=0.3)
    f = d.frame()
    assert (f.islock, f.ispause, f.nav_flag, f.max_speed, f.min_turn_mode) == (0, 0, 1, 0, 1)
    assert (f.ch0, f.ch1, f.ch2, f.ch3, f.roll, f.height) == (1000, 1000, 1000, 31, 31, 16)
    assert f.jump_cmd == f.flip_cmd == f.jump_mode == f.third_person_mode == f.no_liveview == 0


def test_nudge_mode_drives_with_avoidance_off_and_resets_on_sit():
    _, d = ctl()
    d.engage()
    d.arm(owner="b")
    d.update(owner="b", forward=0.8)
    assert d.frame().nav_flag == 1                # avoidance on by default
    d.set_avoidance(False)
    assert d.avoid is False and d.avoidance["want"] is False
    d.update(owner="b", forward=0.8)
    assert d.frame().nav_flag == 0                # nudge mode: drives with avoidance off
    d.disarm()
    assert d.avoid is True                        # never carries past a sit


def test_cap_scales_and_is_clamped():
    _, d = ctl()
    d.arm(cap=5.0)                                # asks for more than allowed
    assert d.cap == drive.MAX_CAP
    d.update(forward=1.0, turn=-1.0, jump=1)      # unknown axis ignored
    f = d.frame()
    assert f.ch0 == round(drive.MAX_CAP * 1000 + 1000) and f.ch1 == round(-drive.MAX_CAP * 1000 + 1000)
    assert f.jump_cmd == f.flip_cmd == f.max_speed == 0 and f.nav_flag == 1


def test_deadman_centres_but_keeps_standing():
    c, d = ctl()
    d.arm(cap=0.3)
    d.update(forward=1.0)
    assert d.frame().ch0 == 1300
    c.t += drive.DEADMAN_S + 0.01
    f = d.frame()
    assert (f.ch0, f.ch1, f.islock) == (1000, 1000, 0) and d.state == "armed"


def test_no_client_folds_then_stops():
    c, d = ctl()
    d.arm()
    c.t += drive.AUTOFOLD_S + 0.1
    assert d.frame().islock == 1 and d.state == "locked"
    c.t += drive.LINGER_S
    assert d.frame() is None and d.state == "off"


def test_estop_and_resume():
    c, d = ctl()
    d.arm(cap=0.3)
    d.update(forward=1.0)
    d.estop()
    f = d.frame()
    assert (f.islock, f.ispause, f.ch0) == (0, 1, 1000) and d.state == "paused"
    with pytest.raises(drive.DriveError):
        d.update(forward=1.0)
    d.arm(cap=0.3)
    assert d.state == "armed" and d.frame().ispause == 0


def test_robot_authority_after_window():
    c, d = ctl()
    d.arm()
    d.observe_robot(1, 0)                          # robot still folded right after our stand-up: ignore
    assert d.state == "armed"
    c.t += drive.ROBOT_AUTHORITY_S + 0.1
    d.update(forward=0)                            # keep the client alive
    d.observe_robot(0, 1)
    assert d.state == "paused"
    c.t += drive.ROBOT_AUTHORITY_S + 0.1
    d.engage()
    d.observe_robot(1, 0)
    assert d.state == "locked"


def test_nan_and_garbage_input_is_zero():
    _, d = ctl()
    d.arm(cap=0.5)
    d.update(forward=float("nan"), turn="x")
    f = d.frame()
    assert (f.ch0, f.ch1) == (1000, 1000)


def test_first_byte_never_collides_with_zenoh_or_ack_marker():
    _, d = ctl()
    d.arm(cap=drive.MAX_CAP)
    for v in [x / 1000 for x in range(-1000, 1001)]:
        d.update(forward=v)
        assert d.payload()[0] not in (0xA7, 0xAE)


def test_engaged_without_activity_stops():
    c, d = ctl()
    d.engage()
    c.t += drive.LINGER_S - 1
    d.engage()
    c.t += drive.LINGER_S - 1
    assert d.frame() is not None
    c.t += 2
    assert d.frame() is None and d.state == "off"


def test_only_the_arming_client_drives():
    """A forgotten second tab sending a centred stick made Beni wobble (live 2026-11-17)."""
    _, d = ctl()
    d.arm(cap=0.3, owner="phone")
    d.update(owner="phone", forward=1.0)
    with pytest.raises(drive.DriveError):
        d.update(owner="other-tab", forward=0.0)
    with pytest.raises(drive.DriveError):
        d.update(forward=0.0)                      # anonymous input refused while a client owns it
    assert d.frame().ch0 == 1300
    with pytest.raises(drive.DriveError):
        d.arm(owner="other-tab")


def test_anonymous_arm_accepts_anonymous_input():
    _, d = ctl()
    d.arm(cap=0.3)
    d.update(forward=1.0)
    assert d.frame().ch0 == 1300


def test_gears():
    _, d = ctl()
    d.arm()
    assert d.frame().max_speed == 0
    d.set_gear("high")
    assert d.frame().max_speed == 2
    d.set_gear(1)
    assert d.frame().max_speed == 1
    with pytest.raises(drive.DriveError):
        d.set_gear(3)
    d.disarm()
    assert d.frame().max_speed == 0                # never while folded


def test_stunt_is_a_short_pulse_and_needs_standing():
    _, d = ctl()
    d.arm(owner="me")
    with pytest.raises(drive.DriveError):
        d.stunt("jump", owner="me")                # robot not standing yet
    d.record({"robotState": 3}, {})
    with pytest.raises(drive.DriveError):
        d.stunt("jump", owner="someone-else")
    d.stunt("flip_left", owner="me")
    flips = [d.frame().flip_cmd for _ in range(drive.PULSE_FRAMES + 3)]
    assert flips == [3] * drive.PULSE_FRAMES + [0, 0, 0]
    d.stunt("jump", owner="me")
    jumps = [d.frame().jump_cmd for _ in range(drive.PULSE_FRAMES + 2)]
    assert jumps == [1] * drive.PULSE_FRAMES + [0, 0]
    with pytest.raises(drive.DriveError):
        d.stunt("backflip_into_pool", owner="me")


def test_stunt_cancelled_by_estop():
    _, d = ctl()
    d.arm()
    d.record({"robotState": 3}, {})
    d.stunt("jump")
    assert d.frame().jump_cmd == 1
    d.estop()
    f = d.frame()
    assert f.jump_cmd == 0 and f.ispause == 1 and d.pulse is None


def test_takeover_after_estop():
    _, d = ctl()
    d.arm(owner="old-page")
    d.estop("driving client disconnected")
    d.arm(owner="reloaded-page")                   # halted robot: a new page may take over
    assert d.state == "armed" and d.owner == "reloaded-page"


def test_camera_stick_uses_the_apps_curves_and_ignores_the_speed_cap():
    _, d = ctl()
    d.arm(cap=0.2)
    d.update(pitch=0.25)                           # inside the app's 0.3 deadzone
    assert d.frame().ch3 == 31
    d.update(pitch=0.5)                            # app: 0.8*0.125 + 0.1 = 0.2 -> 31 + 6
    assert d.frame().ch3 == 37
    d.update(pitch=1.0)                            # full stick still reaches the end, cap ignored
    assert d.frame().ch3 == 62
    d.update(pan=0.5)                              # expo 0.5: 0.0625 + 0.25 = 0.3125 -> 1312.5 -> 1312
    first = d.frame().ch2
    assert 1000 < first <= 1000 + 1000 * drive.HEAD_SLEW * 0.02 + 1     # the head eases there, no whip
    for _ in range(20):
        d.update(pan=0.5)
        f = d.frame()
    assert f.ch2 == 1312
    d.update(forward=0.5)                          # driving unchanged: linear x cap
    assert d.frame().ch0 == 1100


def test_stand_height_maps_and_reaches_the_heartbeat():
    from beni import drive as D
    assert D.height_m(16) == 0.111 and D.height_m(4) == 0.08 and D.height_m(31) == 0.15
    _, d = ctl()
    d.engage()
    d.arm(owner="t")
    assert d.frame().height == 16
    assert d.set_height(meters=0.15) == 31 and d.frame().height == 31
    assert d.set_height(meters=0.05) == 4 and d.set_height(raw=99) == 31
    d.disarm()
    assert d.height == 16 and d.frame().height == 16       # folding resets it


def test_head_can_pan_while_folded_and_nothing_else_moves():
    """Folded, ch2 is a head RATE (~88 deg/s at full stick): look() steers the head with the head IMU."""
    c, d = ctl()
    d.engage()
    head = {"deg": 0.0}                                # the real head, deg right of the body
    gimbal0 = 1545                                     # head IMU world yaw, 0.1 deg, counter-clockwise

    def step(look=None):
        if look is not None:
            d.look(look)
        f = d.frame()
        stick = (f.ch2 - 1000) / 1000.0
        head["deg"] += stick * drive.FOLDED_HEAD_DPS * 0.05
        c.t += 0.05
        d.record({"robotState": 0, "gimbalAngle": round(gimbal0 - head["deg"] * 10)}, None)
        return f
    step()
    h0 = d.heading
    for _ in range(80):                                # 4 s holding "90 deg right"
        f = step(0.5)
    assert f.islock == 1 and abs(head["deg"] - 90) < 3
    assert abs(d.head_angle() - 90) < 3
    assert (f.ch0, f.ch1, f.ch3, f.max_speed) == (1000, 1000, 31, 0)
    assert d.heading == pytest.approx(h0)              # the body can't turn while folded: heading held
    for _ in range(80):                                # look input stops: the head comes back to centre
        step()
    assert abs(head["deg"]) < 2 and d.frame().ch2 == 1000
    for _ in range(120):                               # all the way round to look behind
        step(1.0)
    assert abs(head["deg"] - 180) < 3
    d.arm(owner="t")
    with pytest.raises(drive.DriveError):
        d.look(0.5)                                   # standing: use the head axis instead


def test_body_heading_follows_beni_s_own_body_yaw():
    c, d = ctl()
    d.robot_state = 3
    for k in range(20):                               # standing still; head IMU drifting 1 deg/s
        c.t += 0.1
        d.record({"robotState": 3, "gimbalAngle": -k}, None)
    drifted = d.heading
    recent = d._h_hist[-1][1] - next(v for t, v in reversed(d._h_hist) if t <= c.t - 0.5 + 1e-9)
    for k in range(20):
        d.heading_fix(c.t - 0.5, 0.0)                  # Beni's body yaw (0.5 s ago) says it hasn't turned
    assert abs(drifted) > 1.0
    assert d.heading == pytest.approx(recent, abs=0.15)   # only the last half second is still unconfirmed


def test_takeover_hands_the_drive_to_the_person():
    _, d = ctl()
    d.engage()
    d.arm(owner="brain")
    assert d.takeover("pwa-1") == "brain" and d.owner == "pwa-1" and d.state == "armed"
    with pytest.raises(drive.DriveError):
        d.update(owner="brain", forward=0.5)          # the brain's next step fails: it stops
    d.update(owner="pwa-1", forward=0.2)
    d.disarm()
    with pytest.raises(drive.DriveError):
        d.takeover("pwa-1")                           # folded: nothing to take over



def test_head_axis_is_an_angle_slewed_and_clamped():
    _, d = ctl()
    d.engage()
    d.arm(owner="b")
    out = []
    for _ in range(60):
        d.update(owner="b", head=45 / 180)            # 45 deg right
        out.append(d.frame().ch2)
    assert out[-1] == 1250
    assert max(b - a for a, b in zip(out, out[1:])) <= 1000 * drive.HEAD_SLEW * 0.02 + 1
    for _ in range(80):
        d.update(owner="b", head=-1.0)
        f = d.frame()
    assert f.ch2 == 1000 - round(1000 * drive.HEAD_LIMIT)


def test_body_heading_from_head_heading_minus_head_angle():
    c, d = ctl()
    d.engage()
    d.arm(owner="b")
    d.record({"gimbalAngle": 1000, "robotState": 3}, None)        # head facing 100 deg (CCW), centred
    assert d.heading == -100.0
    for _ in range(40):                                            # head to 45 deg right; body still
        d.update(owner="b", head=0.25)
        d.frame()
        c.t += 0.02
    d.record({"gimbalAngle": 1000 - 450, "robotState": 3}, None)  # the head's heading moved 45 deg clockwise
    assert abs(d.heading - -100.0) < 1.0                           # ...but the body didn't turn
    for g in (1700, -1700, -1000, 0, 1000):                        # the body spins once to the left
        d.record({"gimbalAngle": g - 450, "robotState": 3}, None)
    assert abs(d.heading - (-100.0 - 360.0)) < 1.0                 # unwrapped: a full turn left = -360
    assert d.status()["heading"] == round(d.heading, 1)


def test_turns_are_lifted_past_the_yaw_dead_zone_after_the_cap():
    _, d = ctl()
    d.engage()
    d.arm(cap=0.5, owner="b")
    d.update(owner="b", turn=0.2)                     # 0.1 after the cap: would be nothing on Beni
    assert d.sticks()[1] == pytest.approx(drive.TURN_DEADBAND + (1 - drive.TURN_DEADBAND) * 0.1)
    d.update(owner="b", turn=-1.0)
    assert d.sticks()[1] == pytest.approx(-(drive.TURN_DEADBAND + (1 - drive.TURN_DEADBAND) * 0.5))
    d.update(owner="b", turn=0.01)                    # stick noise stays still
    assert d.sticks()[1] == 0.0
    d.update(owner="b", pan=0.5, head=-0.25)          # a held head angle wins over the spring-back pan
    assert d.sticks()[2] == pytest.approx(-0.25)


def test_bump_is_a_sudden_stop_while_still_driving():
    c, d = ctl()
    d.engage()
    d.arm(owner="b")
    assert d.status()["avoidance"]["known"] is False
    for v in (5, 25, 48, 55):                         # speeding up under a forward command
        c.t += 0.1
        d.update(owner="b", forward=0.8)
        d.record({"velocity": v, "obstacleDis": 0}, None)
    assert d.bump is None
    c.t += 0.1
    d.update(owner="b", forward=0.8)
    d.record({"velocity": 1, "obstacleDis": 0}, None)  # ...and then nothing: it hit something
    assert d.bump and "55" in d.bump["source"] and d.status()["bump"]["speed_cms"] == 55
    c2, d2 = ctl()
    d2.engage()
    d2.arm(owner="b")
    for v, f in ((40, 0.8), (45, 0.8), (20, 0.0), (1, 0.0)):   # an ordinary stop: the stick was released
        c2.t += 0.1
        d2.update(owner="b", forward=f)
        d2.record({"velocity": v}, {"obstacleAvoidanceFlags": 11})
    assert d2.bump is None and d2.avoidance["on"]


def test_slow_pulsing_crawl_is_not_a_bump():
    c, d = ctl()
    d.engage()
    d.arm(owner="b")
    for v in (0, -11, -16, -7, 5, 5, 2, 9, 6, 3, 0, 2, 6, 16, 17, 18, 15, 7, 4, 1, 0, 0, 1):   # seen live at 0.35
        c.t += 0.1
        d.update(owner="b", forward=0.35)
        d.record({"velocity": v, "obstacleDis": 0}, None)
    assert d.bump is None



def test_beni_braking_for_an_obstacle_is_not_a_bump():
    c, d = ctl()
    d.engage()
    d.arm(owner="b")
    for v, f in ((30, 11), (45, 11), (50, 15), (2, 15)):      # avoidance braking (bit 2), then stopped
        c.t += 0.1
        d.update(owner="b", forward=0.8)
        d.record({"velocity": v}, {"obstacleAvoidanceFlags": f})
    assert d.bump is None and d.braked and d.avoidance["braking"]
    d.record({"velocity": 0}, {"obstacleAvoidanceFlags": 9})
    assert d.avoidance == {"flags": 9, "known": True, "requested": True, "on": False, "braking": False, "want": True}


def test_sit_works_when_nothing_here_is_standing_beni():
    """Beni up on its own (a reconnect stopped the session, a mission held it up): Sit used to do nothing.
    Now: a moment held still, then the fold, as if it had been stood up here and then sat (user report)."""
    c, d = ctl()
    d.record({"robotState": 3}, None)              # Beni reports it is standing
    assert d.state == "off" and d.payload() is None
    d.disarm()
    f = d.frame()
    assert d.state == "paused" and (f.islock, f.ispause, f.ch0, f.ch1) == (0, 1, 1000, 1000)
    c.t += drive.SIT_PRIME_S + 0.01
    f = d.frame()
    assert d.state == "locked" and f.islock == 1


def test_sit_never_unlocks_a_beni_that_may_be_folded():
    c, d = ctl()
    d.record({"robotState": 3}, None)
    c.t += drive.ROBOT_FRESH_S + 1                  # that report is stale (the link dropped since)
    d.disarm()
    assert d.state == "locked" and d.frame().islock == 1
    _, d2 = ctl()
    d2.record({"robotState": 0}, None)             # folded: Sit just (re)sends the fold
    d2.disarm()
    assert d2.state == "locked" and d2.frame().islock == 1


def test_estop_during_the_sit_keeps_beni_standing():
    c, d = ctl()
    d.record({"robotState": 3}, None)
    d.disarm()
    d.estop()                                      # changed their mind: STOP wins, no fold afterwards
    c.t += drive.SIT_PRIME_S + 0.01
    assert d.state == "paused" and d.frame().islock == 0


def test_sit_from_armed_folds_at_once():
    _, d = ctl()
    d.record({"robotState": 3}, None)
    d.arm(owner="brain")
    d.disarm()
    assert d.state == "locked" and d.frame().islock == 1
