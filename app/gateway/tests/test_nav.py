"""Navigation (beni/nav.py): Beni's distance ahead and obstacle outline from its black-box log, the obstacle
store on the map (beni/odometry.py), the planner, and the brain's map drives round obstacles (beni/brain.py)."""
import asyncio
import json
import math
import os
from types import SimpleNamespace as NS

import pytest

from beni import bbpose, brain, nav
from beni.odometry import Odometry

DATA = json.load(open(os.path.join(os.path.dirname(__file__), "data", "nav_records.json")))


# ------------------------------------------------------------------ Beni's records (live, 2026-11-19)
def test_collision_records_count_down_into_the_lamp():
    recs = [nav.parse_collision(bytes.fromhex(h)) for h in DATA["collision"]]
    driving = [r for r in recs if r["dist"] is not None]
    assert len(driving) > 5
    assert driving[0]["dist"] > 0.3 and driving[-1]["dist"] < 0.1           # 0.45 m ... 0.03 m at the bump
    assert all(abs(r["raw"] - r["dist"] - nav.FRONT_M) < 0.005 for r in driving)   # raw = from Beni's centre
    assert any(r["dist"] is None for r in recs)                               # -1 = no reading


def test_surface_records_are_the_outline_in_front_of_beni():
    for h in DATA["surface"]:
        r = nav.parse_surface(bytes.fromhex(h))
        assert r["cell"] == pytest.approx(0.05) and len(r["segs"]) > 20
        body = [nav.world_to_body(x, y, *r["ref"], r["yaw"]) for x, y, *_ in r["segs"]]
        ahead = [f for f, l in body if abs(l) < 0.12]
        assert ahead and 0.2 < min(ahead) < 0.6                                # the wall Beni faced, ~0.4 m off
        pts = nav.surface_points(r, (1.0, 2.0, 90.0))                         # on the map facing +x (right)
        assert pts and all(x > 1.0 for x, _ in pts)


def test_body_and_map_frames():
    assert nav.body_to_map(1.0, 0.0, 0, 0, 0) == pytest.approx((0.0, 1.0))      # ahead at heading 0 = +y
    assert nav.body_to_map(1.0, 0.0, 0, 0, 90) == pytest.approx((1.0, 0.0))     # heading 90 = facing right
    assert nav.body_to_map(0.0, 1.0, 0, 0, 0) == pytest.approx((-1.0, 0.0))     # left = -x
    assert nav.world_to_body(1.0, 1.0, 0, 0, math.pi / 2) == pytest.approx((1.0, -1.0))


class Tail:
    def __init__(self, offset=0.0):
        self._path, self.offset = "log/sortie_1/topic/a.log", offset

    def boot_to_mono(self, t):
        return t + self.offset


def test_navsense_reads_the_distance_and_puts_the_outline_on_the_map():
    odo = Odometry(None, clock=lambda: 0.0)
    t0 = nav.parse_surface(bytes.fromhex(DATA["surface"][0]))["src_t"]
    for k in range(-30, 30):                                  # standing still at (0, 0), facing ahead
        odo._hist.append((t0 + k * 0.1, 0.0, 0.0))
        odo._hh.append((t0 + k * 0.1, 0.0))
    odo.heading = 0.0
    link = NS(drive=NS(robot_state=3), odometry=odo)
    ns = nav.NavSense(link, clock=lambda: t0 + 0.5)
    buf = b"".join(bbpose.topic_record(nav.T_SURF, bytes.fromhex(h)) for h in DATA["surface"])
    buf += b"".join(bbpose.topic_record(nav.T_COLL, bytes.fromhex(h)) for h in DATA["collision"][:3])
    ns.on_tail(buf, 0.0, Tail())
    assert ns.error is None and ns.counts["outlines"] >= 1 and len(odo.obstacles) > 10
    ys = [o[1] for o in odo.obstacles.values()]
    assert 0.2 < min(ys) < 0.7                                # the wall, a little way ahead on the map
    assert ns.ahead["dist"] is not None and len(ns.recent) == 3
    view = odo.obstacles_view()
    assert view and all(v[2] == "seen" for v in view)
    folded = nav.NavSense(NS(drive=NS(robot_state=1), odometry=Odometry(None)))
    folded.on_tail(buf, 0.0, Tail())
    assert folded.counts["outlines"] == 0                     # nothing mapped while folded or carried


def test_obstacles_persist_expire_and_clear(tmp_path):
    path = str(tmp_path / "odo.json")
    wall = [1000.0]
    odo = Odometry(path, wall=lambda: wall[0])
    odo.update(0, 0.0, True)
    assert odo.add_obstacles([(0.0, 1.0), (0.01, 1.01), (0.5, 1.0)], "seen") == 2   # 5 cm cells
    odo.add_obstacles([(0.0, 1.0)], "bump")
    assert odo.obstacles[odo._cell(0.0, 1.0)][2] == "bump"     # a bump outranks a sighting
    odo.save(force=True)
    again = Odometry(path, wall=lambda: wall[0])
    assert len(again.obstacles) == 2
    wall[0] += nav.SEEN_TTL_S + 1
    assert again.obstacle_points() == [(0.0, 1.0)]              # the old sighting is forgotten, the bump stays
    assert again.clear_line((0.0, 0.0), (0.0, 2.0)) == 0        # the ray never clears a bump
    again.add_obstacles([(0.0, 0.5)], "seen")
    assert again.clear_line((0.0, 0.0), (0.0, 0.9)) == 1
    assert again.clear_obstacles() == 1 and not again.obstacles
    again.add_obstacles([(0.0, 0.05)], "seen")
    again.update(40, 0.0, True)                                 # Beni drives over it
    again.update(40, 0.0, True)
    assert not again.obstacles


def test_pose_at_interpolates_position_and_heading():
    clock = [0.0]
    odo = Odometry(None, clock=lambda: clock[0])
    for k in range(11):
        clock[0] = k * 0.1
        odo.update(100, k * 10.0, True)                          # 1 m/s, turning 100 deg/s
    x, y, h = odo.pose_at(0.55)
    assert h == pytest.approx(55.0, abs=0.1) and 0 < x < 1 and 0 < y < 1
    assert odo.pose_at(-5) is None


# ------------------------------------------------------------------ planning
def wall(x0, x1, y, step=0.05):
    return [(x0 + i * step, y) for i in range(int((x1 - x0) / step) + 1)]


def test_plan_is_straight_when_clear_and_goes_round_a_wall():
    assert nav.plan((0, 0), (0, 3), []) == [(0, 3)]
    w = wall(-0.6, 0.6, 1.5)
    route = nav.plan((0, 0), (0, 3), w)
    assert route and route[-1] == (0, 3) and len(route) >= 2
    pts = [(0, 0)] + route
    for a, b in zip(pts, pts[1:]):                               # no leg passes through the wall
        for k in range(21):
            px, py = a[0] + (b[0] - a[0]) * k / 20, a[1] + (b[1] - a[1]) * k / 20
            assert min(math.dist((px, py), q) for q in w) >= nav.HARD_M - 0.03
    assert nav.route_length((0, 0), route) > 3.0


def test_plan_gives_up_when_boxed_in_and_snaps_a_goal_inside_a_thing():
    box = wall(-1.0, 1.0, 1.0) + wall(-1.0, 1.0, -1.0) + [(-1.0, -1.0 + i * 0.05) for i in range(41)] + \
          [(1.0, -1.0 + i * 0.05) for i in range(41)]
    assert nav.plan((0, 0), (0, 3), box) is None
    sofa = [(x / 20, 2.0 + y / 20) for x in range(-8, 9) for y in range(0, 10)]    # a solid 0.8 x 0.5 m block
    route = nav.plan((0, 0), (0, 2.2), sofa)
    assert route and route[-1][1] < 2.0 and math.dist(route[-1], (0, 2.2)) <= nav.GOAL_SNAP_M + 0.05


# ------------------------------------------------------------------ the brain's drive
class NavLink:
    """A Beni on a map with a wall across its way; the brain's moves are simulated on the odometry."""

    def __init__(self, obstacles=(), dark=False):
        self.odometry = Odometry(None)
        self.odometry.update(0, 0.0, True)
        self.odometry.add_obstacles(list(obstacles), "seen")
        flags = 9 if dark else 11
        self.streams = {"status/scheduler/status": NS(value={"obstacleAvoidanceFlags": flags}),
                        "status/camera/status": NS(value={"curLux": 3 if dark else 120}),
                        "status/robot/status": NS(value={"robotState": 3})}
        self.drive = NS(state="armed", owner=brain.OWNER, cap=1.0, gear="low", heading=0.0)
        self.state = "ready"


def make_brain(link, client=None):
    b = brain.Brain(link, client=client)
    odo, calls = link.odometry, []

    async def nothing(*a, **k):
        return None

    async def turn_by(deg, **kw):
        calls.append(("turn", round(deg)))
        odo.heading = (odo.heading or 0.0) + deg
        return deg, 0.5

    async def move(args):
        fwd, dist = args.get("forward", 0), args.get("distance_m", 0)
        calls.append(("move", round(fwd, 2), round(dist, 2)))
        b._last_move_bumped = b._last_move_blocked = None
        if fwd > 0:
            b.check_dark(bool(args.get("anyway")) or b._nav_anyway)
        h = math.radians(odo.heading)
        step, sgn = 0.02, (1 if fwd >= 0 else -1)
        for _ in range(int(dist / step)):
            nx, ny = odo.x + sgn * step * math.sin(h), odo.y + sgn * step * math.cos(h)
            if any(math.dist((nx, ny), (o[0], o[1])) < 0.12 for o in odo.obstacles.values()):
                b._last_move_bumped = "sudden stop at 30 cm/s"
                break
            odo.x, odo.y = nx, ny
        return "drove"

    b._stand = b._pause_ego = b._pose_catch_up = nothing
    b._turn_by, b._move = turn_by, move
    return b, calls


def test_go_drives_round_a_wall_it_knows_about():
    link = NavLink(wall(-0.6, 0.6, 1.2))
    b, calls = make_brain(link)
    out = asyncio.run(b._go_to_point(0.0, 2.6))
    assert link.odometry.point_target(0.0, 2.6)["distance"] < 0.25, out
    assert not b.nav_state["active"] and b.nav_state["result"] == out
    assert sum(c[0] == "turn" for c in calls) >= 2               # it went round, not straight through
    assert all(math.dist((link.odometry.x, link.odometry.y), (o[0], o[1])) > 0.1 for o in link.odometry.obstacles.values())


def test_a_bump_on_the_way_is_marked_and_driven_round():
    link = NavLink()
    b, calls = make_brain(link)
    hidden = wall(-0.5, 0.5, 1.0)                                  # not on the map: Beni finds it by bumping

    async def move(args, _orig=b._move):
        before = len(link.odometry.obstacles)
        link.odometry.obstacles.update({("h", i): [x, y, "seen", 0, 1] for i, (x, y) in enumerate(hidden)})
        try:
            return await _orig(args)
        finally:
            for i in range(len(hidden)):
                link.odometry.obstacles.pop(("h", i), None)
            assert len(link.odometry.obstacles) >= before
    b._move = move
    out = asyncio.run(b._go_to_point(0.0, 2.0))
    assert any(o[2] == "bump" for o in link.odometry.obstacles.values()), out
    assert "got round" in out or link.odometry.point_target(0.0, 2.0)["distance"] < 0.3, out


def test_no_blind_drives_unless_the_person_says_so():
    link = NavLink(dark=True)
    b, calls = make_brain(link)
    with pytest.raises(RuntimeError, match="too dark for Beni to see obstacles"):
        asyncio.run(b._go_to_point(0.0, 1.0))
    assert not calls
    assert "too dark" in b.nav_status()["dark"]
    out = asyncio.run(b._go_to_point(0.0, 1.0, anyway=True))
    assert link.odometry.point_target(0.0, 1.0)["distance"] < 0.25, out


def test_the_brain_looks_and_picks_the_way_when_blocked():
    class Msgs:
        def __init__(self):
            self.calls = []

        async def create(self, **kw):
            self.calls.append(kw)
            return NS(stop_reason="tool_use", content=[NS(type="tool_use", id="w1", name="choose_way", input={
                "way": "left", "turn_deg": 60, "distance_m": 0.6, "why": "a chair on the right",
                "say": "Chair! Going round the left."})])

    msgs = Msgs()
    link = NavLink()
    b, calls = make_brain(link, client=NS(messages=msgs))
    looked = []

    async def look_around(wide=False):
        looked.append(1)
        return [{"type": "text", "text": "Head turned left:"}]

    spoken = []

    async def speak(text):
        spoken.append(text)
    b._look_around, b._speak = look_around, speak
    way = asyncio.run(b._get_past("Beni braked for something", (0.0, 2.0), "the spot you picked", bumped=False))
    assert way is None and looked and msgs.calls[0]["tool_choice"] == {"type": "tool", "name": "choose_way"}
    assert "personality" in msgs.calls[0]["system"][0]["text"].lower() or msgs.calls[0]["system"]
    assert ("turn", -60) in calls                                 # left = negative
    assert any(c[0] == "move" and c[1] > 0 for c in calls)
    assert any(o[2] == "brake" for o in link.odometry.obstacles.values())
    entry = b.log[-1]
    assert entry["kind"] == "beni" and "Chair" in entry["text"] and "chair on the right" in entry["actions"][0]["result"]
    b.settings["nav_look"] = False                                # off: the map alone
    msgs.calls.clear()
    asyncio.run(b._get_past("Beni braked for something", (0.0, 2.0), "x", bumped=False))
    assert not msgs.calls


def test_map_walls_turns_all_the_way_round(monkeypatch):
    monkeypatch.setattr(nav, "WALL_HOLD_S", 0.0)
    link = NavLink()
    link.nav = NS(counts={"outlines": 0, "cells": 0}, reading=lambda *a: None, status=lambda: {}, recent=[])
    b, calls = make_brain(link)

    async def turn_by(deg, **kw):
        calls.append(("turn", deg))
        link.nav.counts["outlines"] += 3
        link.nav.counts["cells"] += 40
    b._turn_by = turn_by
    out = asyncio.run(b._map_walls())
    assert sum(c[1] for c in calls) == 360 and "320 new obstacle cells" in out
    assert not b.nav_state["active"]


# ------------------------------------------------------------------ exploration (frontiers, free space)
def test_frontiers_point_to_the_unexplored_edge():
    # An open-ended free corridor (11 cells of x, 5 of y) has a frontier out at the far end; a fully walled
    # region has none.
    free = {(i, j) for i in range(0, 11) for j in range(0, 5)}
    fr = nav.frontiers(free, set(), here=(0.0, 0.0))
    assert fr, "an open-ended free region has a frontier"
    assert fr[0]["x"] > 0.3 and fr[0]["dist"] > 0.3            # the far end, well away from where Beni stands
    walls = ({(i, j) for i in range(-1, 12) for j in (-1, 5)}
             | {(i, j) for i in (-1, 11) for j in range(-1, 6)})
    assert nav.frontiers(free, walls, here=(0.0, 0.0)) == []   # boxed in: nowhere new to go


def test_frontier_ignores_tiny_clusters_and_obstacle_cells():
    free = {(0, 0), (0, 1), (1, 0)}                            # 3 cells < FRONTIER_MIN (4)
    assert nav.frontiers(free, set(), here=(0.0, 0.0)) == []
    # a cell held by an obstacle is never a frontier (free_cells drops it; here we just feed disjoint sets)
    free = {(i, j) for i in range(0, 11) for j in range(0, 5)}
    obst = {(i, j) for i in range(0, 11) for j in (-1,)}       # wall only along the bottom
    fr = nav.frontiers(free, obst, here=(0.0, 0.0))
    assert fr and all(f["y"] >= 0 for f in fr)                 # no frontier points into the wall


def test_free_space_layer_persists_and_excludes_obstacles(tmp_path):
    path = str(tmp_path / "odo.json")
    wall = [1000.0]
    odo = Odometry(path, clock=lambda: 0.0, wall=lambda: wall[0])
    odo.add_free_line((0.0, 0.0), (0.5, 0.0), width=0.1)       # a ray swept straight ahead
    assert (5, 0) in odo.free                                  # 0.25 m / 0.05 m = cell 5 along x
    odo.add_obstacles([(0.25, 0.0)], "seen")                   # something later seen right on a free cell
    assert (5, 0) not in odo.free_cells()                      # free_cells never reports an obstacle cell
    odo.save(force=True)
    odo2 = Odometry(path, clock=lambda: 0.0, wall=lambda: wall[0])
    assert (5, 0) in odo2.free                                 # the free layer survives a restart
    wall[0] = 1000.0 + nav.FREE_TTL_S + 1                      # ... but not past its TTL
    odo3 = Odometry(path, clock=lambda: 0.0, wall=lambda: wall[0])
    assert (5, 0) not in odo3.free


def test_explore_visits_each_reachable_frontier_then_stops(monkeypatch):
    # The loop should drive to each frontier in turn and stop cleanly once none are left — with the real
    # scan/drive mocked out and a scripted sequence of frontiers.
    link = NavLink()
    link.nav = NS()                                           # _explore only needs this to be present
    b, calls = make_brain(link)
    odo = link.odometry
    odo.heading = 0.0
    scans, drives = [], []

    async def scan(steps=8):
        scans.append(1)

    async def drive_to(target, goal, label, stop_short, face_it, anyway=False):
        drives.append(goal)
        odo.x, odo.y = goal[0], goal[1]                       # Beni arrives
        return "drove to %s" % label
    b._scan_around, b._drive_to = scan, drive_to

    seq = [[{"x": 1.0, "y": 0.0, "size": 10, "dist": 1.0}],
           [{"x": 2.0, "y": 0.0, "size": 10, "dist": 1.0}],
           []]
    monkeypatch.setattr(brain.nav, "frontiers", lambda free, obst, here=None, **k: seq.pop(0) if seq else [])
    monkeypatch.setattr(brain.nav, "plan", lambda a, g, pts, **k: [g])

    out = asyncio.run(b._explore(max_areas=5))
    assert drives == [(1.0, 0.0), (2.0, 0.0)]                 # drove to both, in order
    assert len(scans) >= 3                                    # scanned at the start and after each area
    assert "Explored 2 new areas" in out and "mapped everywhere" in out
    assert not b.nav_state["active"] and b.nav_state["kind"] == "explore"


def test_explore_honours_the_trip_limit(monkeypatch):
    link = NavLink()
    link.nav = NS()
    b, _ = make_brain(link)
    odo = link.odometry
    odo.heading = 0.0

    async def scan(steps=8):
        return None

    async def drive_to(target, goal, label, stop_short, face_it, anyway=False):
        odo.x, odo.y = odo.x + 1.0, 0.0                       # always somewhere new
        return "drove"
    b._scan_around, b._drive_to = scan, drive_to
    # an endless supply of fresh frontiers, each well past the last
    n = [0]

    def frontiers(free, obst, here=None, **k):
        n[0] += 1
        return [{"x": float(n[0] * 2), "y": 0.0, "size": 10, "dist": 2.0}]
    monkeypatch.setattr(brain.nav, "frontiers", frontiers)
    monkeypatch.setattr(brain.nav, "plan", lambda a, g, pts, **k: [g])

    out = asyncio.run(b._explore(max_areas=3))
    assert "Explored 3 new areas" in out and "trip limit" in out
