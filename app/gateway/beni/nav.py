"""Getting to a place on the map without driving into things.

What Beni gives us (found in its black-box topic log, 2026-11-19; re_work/media/fw/NAVIGATION.md):
* /data/log/collision_detection_data, ~6 Hz while standing: the free distance straight ahead (front of the body
  to the nearest surface along two rays 3 cm either side of the centre line), from Beni's local map. It works
  when the firmware's own braking is off because the room is "too dark": on 2026-11-19 at 1 lux it counted
  0.50 m down to 0.03 m as Beni drove into a lamp.
* /data/log/local_mapping/surface, ~8 Hz while standing: the outline of what is in front of Beni (its local map's
  surface, as line segments on a 5 cm grid) in Beni's world frame, with Beni's own pose in that frame.
Both reach the gateway about a second late (the log is read every 0.5 s and written in bursts).

What the gateway does with them:
* NavSense (a bbpose.PoseTail consumer) keeps the newest distance ahead, and turns each outline into obstacle
  cells on the gateway's map (beni/odometry.py): body-relative from Beni's own pose in the record, then placed
  with the map's pose at that moment. The ray also clears cells it passes through, and Beni driving over a
  cell clears it. Bumps and brakes add marks too.
* plan() finds a route round the cells (A* on a 10 cm grid; closer than HARD_M to a cell is a collision,
  closer than CLEAR_M is allowed but avoided).
* beni/brain.py drives the route leg by leg: each leg only as far as the distance ahead says is free (measured
  while standing still, so the delay doesn't matter), stops early if the reading, corrected for how far Beni
  has gone since, says something is close, and on a block marks it, backs off, (optionally) has Claude look
  round with the head camera to pick a way past, and re-plans.
"""
from __future__ import annotations

import collections
import heapq
import math
import struct
import time

from beni import bbpose, geometry

# ------------------------------------------------------------------ tuning
# The spatial sizes are grounded in Beni's real dimensions (beni/geometry.py, from the Open-Beni model); the
# costs/times below them are tuning. The model confirmed the old guesses: ROBOT_RADIUS ≈ 0.133 m, so HARD_M
# stays 0.16 (enclosing circle + SAFETY_M), and FRONT_M is exactly the depth camera's +x offset.
SAFETY_M = 0.03          # margin beyond Beni's enclosing circle before a cell counts as a collision
CELL_M = 0.1             # planning grid
OBST_CELL_M = 0.05       # obstacle store (Beni's own local map is 5 cm)
HARD_M = round(geometry.ROBOT_RADIUS + SAFETY_M, 2)   # ≈ 0.16: closer than this (centre to obstacle) is a collision
CLEAR_M = 0.3            # closer than this is allowed but avoided
SOFT_COST = 4.0          # per-cell cost inside CLEAR_M
GOAL_SNAP_M = 0.6        # a goal inside an obstacle: aim for the nearest free spot this close to it
MARGIN_M = 2.0           # the planning area: start and goal plus this much round them
MAX_CELLS = 140 * 140
AHEAD_M = 0.25           # a bump with no distance reading: the obstacle is this far ahead of Beni's centre
FRONT_M = geometry.FOOT_FRONT   # 0.07: Beni's centre to the front of its body (raw ray distance minus distance)
STOP_M = 0.2             # stop when the free distance ahead is under this
BLOCKED_M = 0.3          # less than this free ahead before a leg: blocked that way
UNKNOWN_LEG_M = 0.8      # no distance reading (nothing in range, or none yet): legs at most this long
READING_MAX_AGE_S = 3.0  # an older distance reading is not used
SURFACE_EVERY_S = 0.4    # outlines processed at most this often (they overlap heavily)
RAY_EVERY_S = 0.5
SEEN_TTL_S = 30 * 60     # a cell Beni saw and never saw again is forgotten after this
MAX_OBSTACLES = 8000
ROBOT_RADIUS = geometry.ROBOT_RADIUS
FREE_TTL_S = 60 * 60     # a confirmed-free cell is forgotten after this (exploration)
MAX_FREE = 60000         # cap on the free-space store
FRONTIER_MIN = 4         # a frontier cluster smaller than this many cells is noise, not worth a trip
FRONTIER_REACH_M = 0.2   # a frontier nearer than this to where Beni is counts as already reached
FOOT_CLEAR_M = 0.1       # Beni drove over this: nothing is there
WALL_HOLD_S = 1.6        # map walls: hold still this long at each step (the outline reaches us ~1 s late)
MAX_TURN_DPS = 12.0      # outlines taken while Beni turns faster than this are skipped (the ~0.2 s timing error
                         # between its clock and ours would smear them round)

T_COLL = b"/data/log/collision_detection_data"
T_SURF = b"/data/log/local_mapping/surface"
TOPICS = (T_COLL, T_SURF)

# md_topic struct offsets (40-byte CommonHeader; u64 publish time at 16), solved from live records 2026-11-19
COLL_DIST = 288          # f32 distance_m, raw_distance_m, left_ray_distance_m, right_ray_distance_m (-1 = none)
SURF_COUNT = 46          # u8 segment_count
SURF_SRC_T = 72          # u64 source_timestamp_ns (boot clock)
SURF_REF = 88            # f64 reference_robot_world_xy[2], z, yaw (rad, counter-clockwise)
SURF_CELL = 136          # f64 cell_resolution_m
SURF_SEGS = 144          # segments: f64 start xy, f64 end xy, f32 confidence, u32 reserved (40 bytes)
SEG_SIZE = 40


def wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


# ------------------------------------------------------------------ records
def parse_collision(p: bytes) -> dict | None:
    if len(p) < COLL_DIST + 16:
        return None
    t = struct.unpack_from("<Q", p, 16)[0] / 1e9
    dist, raw, left, right = struct.unpack_from("<4f", p, COLL_DIST)
    ok = lambda v: round(v, 3) if v == v and 0.0 <= v < 50.0 else None    # -1 (and NaN) = no reading
    return {"t": t, "dist": ok(dist), "raw": ok(raw), "left": ok(left), "right": ok(right)}


def parse_surface(p: bytes) -> dict | None:
    if len(p) < SURF_SEGS:
        return None
    n = min(p[SURF_COUNT], (len(p) - SURF_SEGS) // SEG_SIZE)
    rx, ry, _z, yaw = struct.unpack_from("<4d", p, SURF_REF)
    segs = []
    for i in range(n):
        x1, y1, x2, y2, conf, _ = struct.unpack_from("<4dfI", p, SURF_SEGS + SEG_SIZE * i)
        if all(map(math.isfinite, (x1, y1, x2, y2))):
            segs.append((x1, y1, x2, y2, conf))
    return {"t": struct.unpack_from("<Q", p, 16)[0] / 1e9, "src_t": struct.unpack_from("<Q", p, SURF_SRC_T)[0] / 1e9,
            "ref": (rx, ry), "yaw": yaw, "cell": struct.unpack_from("<d", p, SURF_CELL)[0], "segs": segs}


def world_to_body(x: float, y: float, rx: float, ry: float, yaw: float) -> tuple[float, float]:
    """A point in Beni's world frame -> (ahead, left) of Beni's body at pose (rx, ry, yaw)."""
    dx, dy = x - rx, y - ry
    c, s = math.cos(yaw), math.sin(yaw)
    return dx * c + dy * s, -dx * s + dy * c


def body_to_map(ahead: float, left: float, x: float, y: float, heading_deg: float) -> tuple[float, float]:
    """(ahead, left) of Beni -> the gateway map (x right, y ahead at heading 0, heading + = clockwise)."""
    h = math.radians(heading_deg)
    return x + ahead * math.sin(h) - left * math.cos(h), y + ahead * math.cos(h) + left * math.sin(h)


def surface_points(rec: dict, pose: tuple[float, float, float], step: float = OBST_CELL_M,
                   max_range: float = 2.2) -> list[tuple[float, float]]:
    """The outline in `rec` as map points every `step` along each segment, placed with the map pose (x, y,
    heading) Beni had at the record's time. Only what is in front, within the depth camera's range."""
    rx, ry = rec["ref"]
    out = []
    for x1, y1, x2, y2, _c in rec["segs"]:
        a = world_to_body(x1, y1, rx, ry, rec["yaw"])
        b = world_to_body(x2, y2, rx, ry, rec["yaw"])
        n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / step))
        for i in range(n + 1):
            f, l = a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n
            if 0.0 < f <= max_range and math.hypot(f, l) <= max_range:
                out.append(body_to_map(f, l, *pose))
    return out


class NavSense:
    """bbpose.PoseTail consumer: Beni's distance ahead, and its obstacle outline onto the map."""

    def __init__(self, link, clock=time.monotonic):
        self.link, self.clock = link, clock
        self.ahead: dict | None = None
        self.recent: collections.deque = collections.deque(maxlen=40)   # the last few seconds of readings
        self.counts = {"distance": 0, "outlines": 0, "cells": 0, "cleared": 0}
        self.error: str | None = None
        self._log_path = None
        self._last = {T_COLL: -1.0, T_SURF: -1.0}
        self._t_surf = self._t_ray = -1e9

    def on_tail(self, buf: bytes, arrival: float, tail) -> None:
        try:
            self._on_tail(buf, tail)
        except Exception as e:  # noqa: BLE001 - kept for the status, never stops the pose reader
            self.error = "%s: %s" % (type(e).__name__, e)

    def _on_tail(self, buf: bytes, tail) -> None:
        path = getattr(tail, "_path", None)
        if path != self._log_path:                     # a new log (rolled over, or Beni restarted: its boot
            self._log_path, self._last = path, {T_COLL: -1.0, T_SURF: -1.0}   # clock starts again near 0)
            self._t_surf = self._t_ray = -1e9
        to_mono = getattr(tail, "boot_to_mono", None)
        drive = getattr(self.link, "drive", None)
        odo = getattr(self.link, "odometry", None)
        standing = getattr(drive, "robot_state", None) == 3
        newest = None
        for p in bbpose.iter_topic(buf, T_COLL):
            r = parse_collision(p)
            if r is None or r["t"] <= self._last[T_COLL]:
                continue
            self._last[T_COLL] = r["t"]
            self.counts["distance"] += 1
            newest = r
            tm = to_mono(r["t"]) if to_mono else None
            if tm is not None:
                self.recent.append({**r, "t_mono": tm})
            if r["t"] < self._t_ray:
                self._t_ray = -1e9
            if standing and odo is not None and to_mono and r["t"] - self._t_ray >= RAY_EVERY_S:
                tm = to_mono(r["t"])
                pose = odo.pose_at(tm) if tm is not None and hasattr(odo, "pose_at") else None
                if pose is not None:
                    self._t_ray = r["t"]
                    free = (r["dist"] - 0.08) if r["dist"] is not None else None
                    if free and free > 0.05:           # the ray saw nothing nearer than this: those cells are free
                        a = body_to_map(FRONT_M, 0.0, *pose)
                        b = body_to_map(FRONT_M + free, 0.0, *pose)
                        self.counts["cleared"] += odo.clear_line(a, b, width=0.04)
                        odo.add_free_line(a, b, width=0.12)   # those cells are confirmed free (exploration)
        if newest is not None:
            tm = to_mono(newest["t"]) if to_mono else None
            self.ahead = {**newest, "t_mono": tm if tm is not None else self.clock(), "standing": standing}
        if not standing or odo is None or not to_mono or not hasattr(odo, "pose_at"):
            return
        for p in bbpose.iter_topic(buf, T_SURF):
            r = parse_surface(p)
            if r is None or r["t"] <= self._last[T_SURF]:
                continue
            self._last[T_SURF] = r["t"]
            if r["t"] < self._t_surf:                  # Beni's clock went back (restart): start again
                self._t_surf = -1e9
            if r["t"] - self._t_surf < SURFACE_EVERY_S:
                continue
            tm = to_mono(r["src_t"] or r["t"])
            pose = odo.pose_at(tm) if tm is not None else None
            if pose is None:
                continue
            a, b = odo.pose_at(tm - 0.25), odo.pose_at(tm + 0.25)
            if a is not None and b is not None and abs(wrap(b[2] - a[2])) > MAX_TURN_DPS * 0.5:
                self.counts["skipped"] = self.counts.get("skipped", 0) + 1
                continue
            self._t_surf = r["t"]
            pts = surface_points(r, pose)
            self.counts["outlines"] += 1
            self.counts["cells"] += odo.add_obstacles(pts, "seen")

    def reading(self, max_age: float = READING_MAX_AGE_S) -> dict | None:
        """The newest distance ahead, if it is recent (None: no reading, or too old to use)."""
        a = self.ahead
        if a is None or self.clock() - a["t_mono"] > max_age:
            return None
        return {**a, "age_s": round(self.clock() - a["t_mono"], 2)}

    def status(self) -> dict:
        a = self.reading(10.0)
        return {"ahead_m": a["dist"] if a else None, "age_s": a["age_s"] if a else None, "counts": dict(self.counts),
                "error": self.error}


# ------------------------------------------------------------------ planning
class Grid:
    """Obstacle points rasterised onto the planning grid: hard cells (a collision) and soft ones (too close)."""

    def __init__(self, points: list, x0: float, y0: float, nx: int, ny: int, cell: float,
                 hard: float = HARD_M, clear: float = CLEAR_M):
        self.x0, self.y0, self.nx, self.ny, self.cell = x0, y0, nx, ny, cell
        self.hard, self.soft = set(), set()
        rh, rs = hard * hard, clear * clear
        k = int(math.ceil(clear / cell))
        for px, py in points:
            ci, cj = round((px - x0) / cell), round((py - y0) / cell)
            for i in range(ci - k, ci + k + 1):
                if not 0 <= i < nx:
                    continue
                dx2 = (x0 + i * cell - px) ** 2
                for j in range(cj - k, cj + k + 1):
                    if not 0 <= j < ny:
                        continue
                    d2 = dx2 + (y0 + j * cell - py) ** 2
                    if d2 < rh:
                        self.hard.add((i, j))
                    elif d2 < rs:
                        self.soft.add((i, j))

    def ij(self, x: float, y: float) -> tuple[int, int]:
        return (min(self.nx - 1, max(0, round((x - self.x0) / self.cell))),
                min(self.ny - 1, max(0, round((y - self.y0) / self.cell))))

    def xy(self, i: int, j: int) -> tuple[float, float]:
        return self.x0 + i * self.cell, self.y0 + j * self.cell

    def line_clear(self, a: tuple, b: tuple, soft: bool = False, skip: tuple = ()) -> bool:
        n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / (self.cell / 2)))
        for s in range(1, n + 1):
            c = self.ij(a[0] + (b[0] - a[0]) * s / n, a[1] + (b[1] - a[1]) * s / n)
            if c in skip:
                continue
            if c in self.hard or (soft and c in self.soft):
                return False
        return True


def plan(start: tuple, goal: tuple, points: list, hard: float = HARD_M, clear: float = CLEAR_M) -> list | None:
    """Waypoints from start to goal round the obstacle points (the goal last; start not included), or None if
    there is no way within the planning area. A straight line when nothing is near it. If the goal itself is
    inside an obstacle, the route ends at the nearest free spot within GOAL_SNAP_M of it."""
    near = [p for p in points if _near_box(p, start, goal, MARGIN_M)]
    x0, x1 = min(start[0], goal[0]) - MARGIN_M, max(start[0], goal[0]) + MARGIN_M
    y0, y1 = min(start[1], goal[1]) - MARGIN_M, max(start[1], goal[1]) + MARGIN_M
    cell = CELL_M
    if ((x1 - x0) / cell + 1) * ((y1 - y0) / cell + 1) > MAX_CELLS:      # very far: plan coarser
        cell *= math.sqrt(((x1 - x0) / cell + 1) * ((y1 - y0) / cell + 1) / MAX_CELLS)
    nx, ny = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
    g = Grid(near, x0, y0, nx, ny, cell, hard, clear)
    s, e = g.ij(*start), g.ij(*goal)
    start_zone = {c for c in g.hard | g.soft if math.dist(g.xy(*c), start) <= clear + cell}   # Beni may be in it
    if e in g.hard:                                    # the goal is in a thing: the nearest free spot by it
        cands = [(math.dist(g.xy(i, j), goal), (i, j)) for i in range(nx) for j in range(ny)
                 if (i, j) not in g.hard and math.dist(g.xy(i, j), goal) <= GOAL_SNAP_M]
        if not cands:
            return None
        e = min(cands)[1]
        goal = g.xy(*e)
    if g.line_clear(start, goal, soft=True, skip=start_zone):
        return [(round(goal[0], 3), round(goal[1], 3))]
    h = lambda c: math.hypot(c[0] - e[0], c[1] - e[1])
    openq, came, cost = [(h(s), 0.0, s)], {s: None}, {s: 0.0}
    steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]
    while openq:
        _, c, cur = heapq.heappop(openq)
        if cur == e:
            break
        if c > cost.get(cur, math.inf):
            continue
        for di, dj, w in steps:
            nb = (cur[0] + di, cur[1] + dj)
            if not (0 <= nb[0] < nx and 0 <= nb[1] < ny):
                continue
            if nb in g.hard and nb not in start_zone and nb != e:
                continue
            nc = c + w * (SOFT_COST if nb in g.soft or nb in g.hard else 1.0)
            if nc < cost.get(nb, math.inf):
                cost[nb], came[nb] = nc, cur
                heapq.heappush(openq, (nc + h(nb), nc, nb))
    if e not in came:
        return None
    cells, cur = [], e
    while cur is not None:
        cells.append(cur)
        cur = came[cur]
    pts = [start] + [g.xy(*c) for c in reversed(cells[1:-1])] + [goal] if len(cells) > 1 else [start, goal]
    # keep only the corners: skip points while the straight line stays clear (of soft cells too)
    out, i = [], 0
    while i < len(pts) - 1:
        j = len(pts) - 1
        while j > i + 1 and not g.line_clear(pts[i], pts[j], soft=True, skip=start_zone):
            j -= 1
        out.append(pts[j])
        i = j
    return [(round(x, 3), round(y, 3)) for x, y in out]


def _near_box(p: tuple, a: tuple, b: tuple, m: float) -> bool:
    return (min(a[0], b[0]) - m - CLEAR_M <= p[0] <= max(a[0], b[0]) + m + CLEAR_M
            and min(a[1], b[1]) - m - CLEAR_M <= p[1] <= max(a[1], b[1]) + m + CLEAR_M)


def route_length(start: tuple, route: list) -> float:
    pts = [start] + list(route)
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def mark_points(x: float, y: float, heading_deg: float, ahead: float, width: float = 0.24) -> list:
    """Points across Beni's width `ahead` metres in front of its centre (where it braked for / hit something)."""
    n = 5
    return [body_to_map(ahead, -width / 2 + width * k / (n - 1), x, y, heading_deg) for k in range(n)]


# ------------------------------------------------------------------ exploration
def frontiers(free: set, obstacles: set, here: tuple | None = None,
              min_cluster: int = FRONTIER_MIN) -> list[dict]:
    """Frontiers on the map: the boundary between confirmed-free space and the never-seen beyond. A frontier cell
    is a free cell (from odometry.free_cells) with a 4-neighbour that is neither free nor an obstacle (i.e. unknown).
    Adjacent frontier cells cluster (8-connected); each cluster of at least `min_cluster` cells becomes one goal at
    its centroid. Returned newest-useful first: biggest clusters, then nearest to `here` (map metres). Driving to
    these one by one, mapping as Beni goes, fills the map in — when none remain, the reachable area is mapped."""
    obstacles = obstacles if isinstance(obstacles, (set, frozenset)) else set(obstacles)
    edge = set()
    for (i, j) in free:
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nb = (i + di, j + dj)
            if nb not in free and nb not in obstacles:
                edge.add((i, j))
                break
    seen, out = set(), []
    for cell in edge:
        if cell in seen:
            continue
        stack, cluster = [cell], []
        seen.add(cell)
        while stack:
            c = stack.pop()
            cluster.append(c)
            ci, cj = c
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    nb = (ci + di, cj + dj)
                    if nb in edge and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
        if len(cluster) < min_cluster:
            continue
        pts = [(c[0] * OBST_CELL_M, c[1] * OBST_CELL_M) for c in cluster]
        if here is None:                               # no vantage: the cluster's centroid
            tx = sum(p[0] for p in pts) / len(pts)
            ty = sum(p[1] for p in pts) / len(pts)
            d = 0.0
        else:                                          # drive to the far edge of the frontier, into the unknown
            tx, ty = max(pts, key=lambda p: math.dist(here, p))
            d = math.dist(here, (tx, ty))
        out.append({"x": round(tx, 3), "y": round(ty, 3), "size": len(cluster), "dist": round(d, 3)})
    out = [f for f in out if here is None or f["dist"] >= FRONTIER_REACH_M]
    out.sort(key=lambda f: (-f["size"], f["dist"]))
    return out
