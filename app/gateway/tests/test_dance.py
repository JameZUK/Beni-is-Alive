import pytest

from beni import dance as D
from beni import drive
from beni.media import RcHeartbeat


def _samples(routine, dt=0.02):
    t, out = 0.0, []
    while t <= D.duration(routine) + 0.1:
        out.append(D.pose_at(routine, t)[0])
        t += dt
    return out


@pytest.mark.parametrize("style", sorted(D.STYLES))
def test_routines_are_whole_music_loops_and_use_every_axis(style):
    r = D.plan(style, 24)
    assert len(r) == 6 and D.duration(r) == 24.0
    ps = _samples(r)
    used = {a for a in ("turn", "head", "pitch", "roll") if max(abs(getattr(p, a)) for p in ps) > 3}
    assert used == {"turn", "head", "pitch", "roll"}, style
    assert max(p.height for p in ps) - min(p.height for p in ps) > 0.02, style


@pytest.mark.parametrize("move", sorted(D.MOVES))
def test_every_move_is_smooth_safe_and_starts_and_ends_neutral(move):
    r = [move]
    ps = _samples(r)
    for a, b in zip(ps, ps[1:]):
        assert abs(b.head - a.head) / 0.02 < 160, move           # head under ~160 deg/s
        assert abs(b.pitch - a.pitch) / 0.02 < 60, move          # inside the drive's pitch slew (66 deg/s)
        assert abs(b.roll - a.roll) / 0.02 < 90, move
        assert abs(b.height - a.height) / 0.02 < 0.35, move      # m/s
    for p in ps:
        assert abs(p.roll) <= 12 and abs(p.pitch) <= 0.9 * D.PITCH_RANGE and D.H_MIN <= p.height <= D.H_MAX
        assert abs(p.forward) <= 0.15 and abs(p.turn) <= 100 and abs(p.head) <= D.HEAD_MAX
    for p in (ps[0], D.pose_at(r, D.duration(r) - 0.001)[0]):
        assert abs(p.head) < 1 and abs(p.pitch) < 0.5 and abs(p.roll) < 0.5 and abs(p.height - D.H_MID) < 0.002


def test_body_ends_about_where_it_started():
    for style in D.STYLES:
        r = D.plan(style, 36)
        ps = _samples(r)
        assert abs(sum(p.turn for p in ps) * 0.02) < 20, style    # net body yaw, deg
        assert abs(sum(p.forward for p in ps) * 0.02) < 0.05, style   # net distance, m


def test_custom_moves_and_rounding():
    assert D.plan("groove", 12, ["hula", "spin", "nope"]) == ["hula", "spin", "hula"]
    assert len(D.plan("party", 100)) == 9 and len(D.plan("party", 1)) == 3
    assert D.describe(["robot", "robot", "look"]) == "robot x2, look"


def test_axes_scaling():
    ax = D.axes(D.Pose(forward=0.15, turn=45, head=-45, pitch=5.5, roll=10), vmax_mps=1.5, yawmax_dps=90)
    assert ax == pytest.approx({"forward": 0.1, "turn": 0.5 / D.TURN_GAIN, "head": -0.25, "pitch_abs": 0.5,
                                "roll": 0.5})
    assert D.axes(D.Pose(turn=-200), 1.5, 90)["turn"] == -1.0 and D.axes(D.Pose(), 1.5, 90)["turn"] == 0.0


def test_drive_roll_and_absolute_pitch_reach_the_heartbeat():
    clock = [0.0]
    d = drive.DriveController(clock=lambda: clock[0])
    d.engage()
    d.arm(owner="b")
    d.update(owner="b", roll=0.5, pitch_abs=0.6)
    frames = []
    for _ in range(20):                               # 0.4 s at 50 Hz
        clock[0] += 0.02
        d.update(owner="b", roll=0.5, pitch_abs=0.6)
        frames.append(d.frame())
    f = frames[-1]
    assert f.roll == RcHeartbeat(roll=0).roll + round(0.5 * 31 + 31) and f.min_turn_mode == 0   # bit 60 = 0: angle
    assert f.ch3 == round(0.6 * 31 + 31)
    assert frames[0].ch3 < f.ch3                      # slewed, not slammed
    d.update(owner="b", roll=1.0)
    assert d.frame().roll == round(drive.ROLL_LIMIT * 31 + 31)    # clamped to the dance lean limit
    # input stops: back to level, then rate mode
    for _ in range(int(drive.PITCH_ABS_GRACE_S / 0.02) + 10):
        clock[0] += 0.02
        f = d.frame()
    assert f.ch3 == 31 and f.min_turn_mode == 1 and f.roll == 31
