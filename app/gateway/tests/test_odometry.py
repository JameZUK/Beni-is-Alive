import math
import time

import pytest

from beni import odometry as O


class Clock:
    def __init__(self):
        self.t, self.w = 100.0, 1_000_000.0

    def mono(self):
        return self.t

    def wall(self):
        return self.w

    def tick(self, dt):
        self.t += dt
        self.w += dt


def run(odo, c, v_cms, heading, seconds, standing=True):
    for _ in range(int(seconds * 10)):
        c.tick(0.1)
        odo.update(v_cms, heading, standing)


def test_dead_reckoning_square_and_places(tmp_path):
    c = Clock()
    odo = O.Odometry(str(tmp_path / "odo.json"), clock=c.mono, wall=c.wall)
    run(odo, c, 0, 30.0, 1)                           # heading 30: 'start' faces 30
    assert odo.places["start"]["heading"] == 30.0
    run(odo, c, 50, 30.0, 2)                          # 1 m at heading 30
    assert (odo.x, odo.y) == (pytest.approx(0.5, abs=0.03), pytest.approx(math.sqrt(3) / 2, abs=0.03))
    odo.remember("Sofa")
    run(odo, c, 50, 120.0, 2)                         # 1 m to the right of that
    t = odo.target("sofa")
    assert t["distance"] == pytest.approx(1.0, abs=0.05) and abs(abs(t["bearing"]) - 180) < 3
    assert t["face"] == pytest.approx(-90, abs=1)     # turn left 90 to face the way it faced at the sofa
    t0 = odo.target("start")
    assert t0["distance"] == pytest.approx(math.sqrt(2), abs=0.05)


def test_sway_and_folded_do_not_move_it():
    c = Clock()
    odo = O.Odometry(None, clock=c.mono, wall=c.wall)
    for v in (2, -1, 1, -2, 1):                       # balancing sway, under the deadband or cancelling
        run(odo, c, v if abs(v) < O.DEADBAND_CMS else 0, 0.0, 1)
    run(odo, c, 40, 0.0, 2, standing=False)           # carried/folded: not driving
    assert math.hypot(odo.x, odo.y) < 0.01


def test_here_is_corrects_drift_and_a_long_gap_starts_a_new_map(tmp_path):
    c = Clock()
    path = str(tmp_path / "odo.json")
    odo = O.Odometry(path, clock=c.mono, wall=c.wall)
    run(odo, c, 0, 0.0, 1)
    odo.remember("door")
    run(odo, c, 30, 0.0, 2)
    assert odo.here_is("door") == pytest.approx(0.6, abs=0.04) and (odo.x, odo.y) == (0.0, 0.0)
    odo.save(force=True)
    again = O.Odometry(path, clock=c.mono, wall=c.wall)          # a gateway restart keeps the map
    assert "door" in again.places
    c.tick(O.STALE_GAP_S + 5)                                    # Beni out of touch: restarted or carried
    again.update(0, 10.0, True)
    assert set(again.places) == {"start"} and "reset" in again.notice


def test_here_is_survives_the_next_pose_correction(tmp_path):
    """A re-anchor moves the recent track too, so Beni's own (unmoved) pose over that span doesn't undo it."""
    from beni import odometry as O
    o = O.Odometry(str(tmp_path / "odo.json"))
    o.places["sofa"] = {"x": 0.6, "y": 0.0}
    t0 = time.monotonic()
    o._hist.extend([(t0 - 1.0, 0.0, 0.0), (t0 - 0.5, 0.0, 0.0)])
    o.here_is("sofa")
    o._hist.append((t0, o.x, o.y))
    o.correct(t0 - 1.0, t0, 0.0, 0.0)                      # Beni: didn't move over that second
    assert abs(o.x - 0.6) < 1e-6 and abs(o.y) < 1e-6
