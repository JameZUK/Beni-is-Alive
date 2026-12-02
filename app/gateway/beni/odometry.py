"""Where Beni is in the room: dead reckoning from its wheel speed and body heading.

Inputs, 10 times a second (status/robot/status via DriveController.record):
  velocity  cm/s, signed, along the body (the same value the brain's distance_m moves integrate)
  heading   deg, + = turned right, from beni/drive.py (head IMU world yaw minus the head angle we command)

  x += v dt sin(heading), y += v dt cos(heading)   (metres; y = straight ahead at heading 0, x = to its right)

Balancing sway reads +-1..3 cm/s while Beni stands still, so speeds under DEADBAND_CMS count as zero. The
estimate drifts slowly with distance (heading errors of a few degrees: ~5 cm per metre), so places can be
re-anchored ("you're at the sofa"). There is no absolute reference: the heading's zero is the head IMU's and
changes when Beni restarts, so a long gap in status reports (Beni off, rebooting or carried) starts a new map.
The pose and places are saved to <data_dir>/odometry.json so a gateway restart (a deploy) keeps them.

Obstacles (beni/nav.py) live on the same map: cells of OBST_CELL_M where Beni's depth camera saw a surface
("seen": walls, furniture), braked ("brake") or bumped ("bump"). Seen cells are forgotten after SEEN_TTL_S unless
seen again; Beni driving over a cell, or its distance ray passing through it, clears it; a new map clears all.

Beni's own estimate (beni/bbpose.py, read from its black-box log about a second late) corrects the track:
correct(t1, t2, dx, dy) swaps what dead reckoning made of [t1, t2] for what Beni measured over that span, so the
map stays instant but follows Beni's camera tracking (or wheel odometry), slips and pushes included.
"""
from __future__ import annotations

import collections
import json
import math
import os
import time

from beni import nav

DEADBAND_CMS = 1.5
MAX_DT = 0.3
TRAIL_STEP_M = 0.05
TRAIL_N = 600
STALE_GAP_S = 45.0
SAVE_EVERY_S = 5.0
START = "start"
HIST_N = 400               # ~40 s of 10 Hz track for corrections
MAX_CORR_M = 1.0           # a bigger correction in one step is a glitch, not a measurement
PUSH_M = 0.02              # Beni moved this much more than its wheels said: count it as distance
MERGE_M = 1.0              # a thing seen again (same name) within this distance is the same thing
OBST_SRC = ("seen", "brake", "bump")


def wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


class Odometry:
    def __init__(self, path: str | None = None, clock=time.monotonic, wall=time.time):
        self.path, self.clock, self.wall = path, clock, wall
        self.x = self.y = 0.0
        self.heading: float | None = None
        self.distance = 0.0
        self.places: dict[str, dict] = {}
        self.trail: collections.deque = collections.deque(maxlen=TRAIL_N)
        self.started = wall()
        self.notice: str | None = None
        self._t: float | None = None
        self._w_last: float | None = None
        self._saved = 0.0
        self._dirty = False
        self._hist: collections.deque = collections.deque(maxlen=HIST_N)    # (t, x, y) of the track
        self._hh: collections.deque = collections.deque(maxlen=HIST_N)      # (t, heading) of the track
        self.obstacles: dict[tuple[int, int], list] = {}   # cell -> [x, y, src, ts, n] (beni/nav.py)
        self.free: dict[tuple[int, int], float] = {}       # cell -> last wall time seen free (for exploration)
        self.obstacles_rev = 0
        self.tracker = None                       # beni/bbpose.PoseTail: Beni's own estimate, if available
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self):
        if not self.path or not os.path.exists(self.path):
            self._fresh(None)
            return
        try:
            with open(self.path) as f:
                d = json.load(f)
            if self.wall() - float(d.get("saved", 0)) > STALE_GAP_S:
                self._fresh("Beni's position was reset: the last one is too old to trust")
                return
            self.x, self.y = float(d["x"]), float(d["y"])
            self.distance = float(d.get("distance", 0.0))
            self.places = {k: dict(v) for k, v in (d.get("places") or {}).items()}
            self.trail.extend(tuple(p) for p in d.get("trail") or [])
            self.started = float(d.get("started", self.wall()))
            self._w_last = float(d.get("saved"))
            for o in d.get("obstacles") or []:
                x, y, src, ts, n = o
                if src in OBST_SRC:
                    self.obstacles[self._cell(x, y)] = [float(x), float(y), src, float(ts), int(n)]
            cut = self.wall() - nav.FREE_TTL_S
            for c in d.get("free") or []:
                i, j, ts = c
                if float(ts) >= cut:
                    self.free[(int(i), int(j))] = float(ts)
        except (OSError, ValueError, KeyError, TypeError):
            self._fresh(None)

    def save(self, force: bool = False):
        if not self.path or not (self._dirty or force):
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump({"x": self.x, "y": self.y, "distance": self.distance, "places": self.places,
                           "trail": list(self.trail)[-200:], "started": self.started, "saved": self.wall(),
                           "obstacles": list(self.obstacles.values()),
                           "free": [[i, j, round(t, 1)] for (i, j), t in self.free.items()]}, f)
            os.replace(tmp, self.path)
            self._dirty, self._saved = False, self.clock()
        except OSError:
            pass

    def _fresh(self, why: str | None):
        self.x = self.y = self.distance = 0.0
        self.trail.clear()
        self._hist.clear()
        self._hh.clear()
        self.obstacles.clear()
        self.free.clear()
        self.obstacles_rev += 1
        self.places = {START: {"x": 0.0, "y": 0.0, "heading": self.heading, "ts": self.wall()}}
        self.started = self.wall()
        self.notice = why
        self._dirty = True

    # ------------------------------------------------------------------ input
    def update(self, velocity_cms, heading_deg, standing: bool):
        now, w = self.clock(), self.wall()
        if self._w_last is not None and w - self._w_last > STALE_GAP_S:
            self._fresh("Beni's position was reset: it was out of touch for %.0f s (restarted or carried?)"
                        % (w - self._w_last))
            self._t = None
        self._w_last = w
        if heading_deg is None:
            return
        if self.places.get(START, {}).get("heading") is None and START in self.places:
            self.places[START]["heading"] = heading_deg
        self.heading = float(heading_deg)
        dt = 0.0 if self._t is None else max(0.0, min(MAX_DT, now - self._t))
        self._t = now
        v = float(velocity_cms or 0) / 100.0
        if not standing or abs(velocity_cms or 0) < DEADBAND_CMS:
            v = 0.0
        if v and dt:
            h = math.radians(self.heading)
            self.x += v * dt * math.sin(h)
            self.y += v * dt * math.cos(h)
            self.distance += abs(v * dt)
            self._dirty = True
        self._hist.append((now, self.x, self.y))
        self._hh.append((now, self.heading))
        if v and dt and self.obstacles:                # Beni is here now: nothing is under it
            self.clear_near(self.x, self.y, nav.FOOT_CLEAR_M)
        if not self.trail or math.hypot(self.x - self.trail[-1][0], self.y - self.trail[-1][1]) >= TRAIL_STEP_M:
            self.trail.append((round(self.x, 3), round(self.y, 3)))
        if self._dirty and now - self._saved >= SAVE_EVERY_S:
            self.save()

    def _at(self, t: float):
        h = self._hist
        if not h or t < h[0][0]:
            return None
        if t >= h[-1][0]:
            return h[-1][1], h[-1][2]
        lo, hi = 0, len(h) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if h[mid][0] <= t:
                lo = mid
            else:
                hi = mid
        (ta, xa, ya), (tb, xb, yb) = h[lo], h[hi]
        f = (t - ta) / (tb - ta) if tb > ta else 0.0
        return xa + f * (xb - xa), ya + f * (yb - ya)

    def pose_at(self, t: float) -> tuple[float, float, float] | None:
        """The map pose (x, y, heading) at time t (this clock), from the recent track; None if t is older."""
        xy = self._at(t)
        if xy is None or not self._hh:
            return None
        hh = self._hh
        lo, hi = 0, len(hh) - 1
        if t >= hh[-1][0]:
            h = hh[-1][1]
        elif t <= hh[0][0]:
            h = hh[0][1]
        else:
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if hh[mid][0] <= t:
                    lo = mid
                else:
                    hi = mid
            (ta, ha), (tb, hb) = hh[lo], hh[hi]
            f = (t - ta) / (tb - ta) if tb > ta else 0.0
            h = ha + f * wrap(hb - ha)
        return xy[0], xy[1], h

    # ------------------------------------------------------------------ obstacles (beni/nav.py)
    @staticmethod
    def _cell(x: float, y: float) -> tuple[int, int]:
        return round(x / nav.OBST_CELL_M), round(y / nav.OBST_CELL_M)

    def add_obstacles(self, points, src: str) -> int:
        """Mark obstacle points (map metres). Returns how many cells were new."""
        if src not in OBST_SRC:
            raise ValueError(src)
        now, new = self.wall(), 0
        rank = OBST_SRC.index
        for x, y in points:
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            c = self._cell(x, y)
            o = self.obstacles.get(c)
            if o is None:
                self.obstacles[c] = [round(x, 3), round(y, 3), src, now, 1]
                new += 1
            else:
                o[3], o[4] = now, min(o[4] + 1, 999)
                if rank(src) > rank(o[2]):             # a bump outranks a sighting
                    o[2] = src
        if len(self.obstacles) > nav.MAX_OBSTACLES:    # the oldest go first
            for c, _ in sorted(self.obstacles.items(), key=lambda kv: kv[1][3])[:len(self.obstacles) - nav.MAX_OBSTACLES]:
                del self.obstacles[c]
        if points:
            self.obstacles_rev += 1
            self._dirty = True
        return new

    def clear_near(self, x: float, y: float, r: float, srcs=OBST_SRC) -> int:
        k = int(math.ceil(r / nav.OBST_CELL_M))
        ci, cj = self._cell(x, y)
        gone = 0
        for i in range(ci - k, ci + k + 1):
            for j in range(cj - k, cj + k + 1):
                o = self.obstacles.get((i, j))
                if o is not None and o[2] in srcs and math.hypot(o[0] - x, o[1] - y) <= r:
                    del self.obstacles[(i, j)]
                    gone += 1
        if gone:
            self.obstacles_rev += 1
            self._dirty = True
        return gone

    def clear_line(self, a: tuple, b: tuple, width: float = 0.04, srcs=("seen", "brake")) -> int:
        """Beni's distance ray found nothing between a and b: clear what it passed through (not bumps: they
        can be lower than the camera sees)."""
        n = max(1, int(math.dist(a, b) / (nav.OBST_CELL_M / 2)))
        return sum(self.clear_near(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n, width, srcs)
                   for i in range(n + 1))

    def clear_obstacles(self) -> int:
        n = len(self.obstacles)
        self.obstacles.clear()
        self.free.clear()
        self.obstacles_rev += 1
        self.save(force=True)
        return n

    def obstacle_points(self) -> list[tuple[float, float]]:
        """Every obstacle that still counts (old sightings forgotten)."""
        cut = self.wall() - nav.SEEN_TTL_S
        old = [c for c, o in self.obstacles.items() if o[2] == "seen" and o[3] < cut]
        for c in old:
            del self.obstacles[c]
        if old:
            self.obstacles_rev += 1
        return [(o[0], o[1]) for o in self.obstacles.values()]

    # ------------------------------------------------------------------ free space (for exploration)
    def add_free_line(self, a: tuple, b: tuple, width: float = 0.10) -> int:
        """Beni's distance ray saw nothing between a and b: those cells are confirmed free. Mark them (and a
        halo `width` wide) so beni/nav.frontiers can tell explored-free from never-seen. Returns cells touched."""
        now = self.wall()
        n = max(1, int(math.dist(a, b) / (nav.OBST_CELL_M / 2)))
        k = max(0, round(width / 2 / nav.OBST_CELL_M))
        touched = 0
        for s in range(n + 1):
            px = a[0] + (b[0] - a[0]) * s / n
            py = a[1] + (b[1] - a[1]) * s / n
            ci, cj = self._cell(px, py)
            for di in range(-k, k + 1):
                for dj in range(-k, k + 1):
                    self.free[(ci + di, cj + dj)] = now
                    touched += 1
        if len(self.free) > nav.MAX_FREE:              # the oldest go first
            for c, _ in sorted(self.free.items(), key=lambda kv: kv[1])[:len(self.free) - nav.MAX_FREE]:
                del self.free[c]
        if touched:
            self._dirty = True
        return touched

    def free_cells(self) -> set:
        """The set of grid cells (i, j) Beni has confirmed free: the depth-ray halos (not too old) plus where it
        has driven (its trail and where it stands), minus any cell now held by an obstacle."""
        cut = self.wall() - nav.FREE_TTL_S
        cells = {c for c, t in self.free.items() if t >= cut}
        r = max(1, round(nav.ROBOT_RADIUS / nav.OBST_CELL_M))   # Beni's footprint is free where it has been
        for x, y in list(self.trail) + [(self.x, self.y)]:
            ci, cj = self._cell(x, y)
            for di in range(-r, r + 1):
                for dj in range(-r, r + 1):
                    cells.add((ci + di, cj + dj))
        cells.difference_update(self.obstacles.keys())
        return cells

    def obstacles_view(self, cell: float = 0.1, limit: int = 4000) -> list:
        """The obstacles for the app's map: merged to `cell`, [x, y, src], the strongest source per cell."""
        self.obstacle_points()
        rank = OBST_SRC.index
        out: dict = {}
        for o in self.obstacles.values():
            c = (round(o[0] / cell), round(o[1] / cell))
            if c not in out or rank(o[2]) > rank(out[c][2]):
                out[c] = [round(c[0] * cell, 2), round(c[1] * cell, 2), o[2]]
        return list(out.values())[:limit]

    def correct(self, t1: float, t2: float, dx: float, dy: float) -> float:
        """Beni measured (dx, dy) metres (map frame) between t1 and t2 (this clock): replace what dead reckoning
        made of that span. Returns the size of the correction (0 if the span is outside the recent track or
        the correction is implausibly large)."""
        a, b = self._at(t1), self._at(t2)
        if a is None or b is None or t2 <= t1:
            return 0.0
        drx, dry = b[0] - a[0], b[1] - a[1]
        cx, cy = dx - drx, dy - dry
        m = math.hypot(cx, cy)
        if m < 1e-4 or m > MAX_CORR_M:
            return 0.0
        self.x += cx
        self.y += cy
        for i in range(len(self._hist) - 1, -1, -1):  # later spans compare like with like
            t, x, y = self._hist[i]
            if t <= t1:
                break
            f = 1.0 if t >= t2 else (t - t1) / (t2 - t1)
            self._hist[i] = (t, x + f * cx, y + f * cy)
        extra = math.hypot(dx, dy) - math.hypot(drx, dry)
        if extra > PUSH_M:
            self.distance += extra
        self._dirty = True
        return m

    # ------------------------------------------------------------------ places
    def remember(self, name: str) -> dict:
        name = (name or "").strip().lower()[:40]
        if not name:
            raise ValueError("a place needs a name")
        self.places[name] = {"x": round(self.x, 3), "y": round(self.y, 3), "heading": self.heading, "ts": self.wall()}
        self.save(force=True)
        return self.places[name]

    def add_seen(self, name: str, x: float, y: float, meta: dict | None = None) -> str:
        """Something Beni saw (beni/scan.py). The same name within MERGE_M of an earlier sighting refines it
        (averaged); further away it gets a numbered name. Named places the person made are never overwritten."""
        base = (name or "thing").strip().lower()[:40] or "thing"
        n, cand = 1, base
        while cand in self.places:
            p = self.places[cand]
            if p.get("kind") == "seen" and math.hypot(p["x"] - x, p["y"] - y) <= MERGE_M:
                k = int(p.get("sightings", 1))
                p["x"] = round((p["x"] * k + x) / (k + 1), 3)
                p["y"] = round((p["y"] * k + y) / (k + 1), 3)
                p["sightings"], p["ts"] = k + 1, self.wall()
                p.update(meta or {})
                self.save(force=True)
                return cand
            n += 1
            cand = "%s %d" % (base, n)
        self.places[cand] = {"x": round(x, 3), "y": round(y, 3), "heading": None, "ts": self.wall(), "kind": "seen",
                             "sightings": 1, **(meta or {})}
        self.save(force=True)
        return cand

    def clear_seen(self) -> int:
        gone = [k for k, v in self.places.items() if v.get("kind") == "seen"]
        for k in gone:
            self.places.pop(k)
        self.save(force=True)
        return len(gone)

    def point_target(self, x: float, y: float) -> dict:
        """Distance and bearing (+ = right of where Beni faces) to a map point."""
        dx, dy = x - self.x, y - self.y
        dist = math.hypot(dx, dy)
        h = self.heading or 0.0
        return {"distance": dist, "bearing": wrap(math.degrees(math.atan2(dx, dy)) - h) if dist > 1e-6 else 0.0,
                "face": None}

    def forget(self, name: str) -> bool:
        gone = self.places.pop((name or "").strip().lower(), None) is not None
        self.save(force=True)
        return gone

    def here_is(self, name: str) -> float:
        """The person says Beni is at `name`: move the estimate there (drift correction). Returns the size of
        the correction in metres."""
        p = self.places.get((name or "").strip().lower())
        if p is None:
            raise KeyError(name)
        dx, dy = p["x"] - self.x, p["y"] - self.y
        off = math.hypot(dx, dy)
        self.x, self.y = p["x"], p["y"]
        # the whole recent track moves with it: otherwise Beni's own pose (Odometry.correct) saw the jump as
        # dead-reckoning error over the next span and undid it
        self._hist = collections.deque(((t, x + dx, y + dy) for t, x, y in self._hist), maxlen=self._hist.maxlen)
        self.trail.append((round(self.x, 3), round(self.y, 3)))
        self.save(force=True)
        return off

    def reset(self):
        self._fresh(None)
        self.save(force=True)

    def target(self, name: str) -> dict:
        """Distance (m) and bearing (deg, + = to the right of where Beni faces now) to a place, and the turn
        that would leave Beni facing the way it faced there."""
        p = self.places.get((name or "").strip().lower())
        if p is None:
            raise KeyError(name)
        dx, dy = p["x"] - self.x, p["y"] - self.y
        dist = math.hypot(dx, dy)
        h = self.heading or 0.0
        bearing = wrap(math.degrees(math.atan2(dx, dy)) - h) if dist > 1e-6 else 0.0
        face = wrap(p["heading"] - h) if p.get("heading") is not None else None
        return {"name": name, "distance": dist, "bearing": bearing, "face": face, "kind": p.get("kind", "place")}

    # ------------------------------------------------------------------ reporting
    def status(self, trail_points: int = 200, since_rev: int | None = None) -> dict:
        """trail_points 0: just the pose and places (the drive status, ~1/s). since_rev: the app already has
        that obstacles_rev, so the (up to 4000) cells are left out unless they changed."""
        tr = list(self.trail) if trail_points > 0 else []
        if trail_points > 0:
            self.obstacle_points()                    # forget old sightings first (bumps obstacles_rev)
        same = since_rev is not None and since_rev == self.obstacles_rev
        if trail_points > 0 and len(tr) > trail_points:
            step = len(tr) / trail_points
            tr = [tr[int(i * step)] for i in range(trail_points)] + [tr[-1]]
        places = []
        for name in self.places:
            t = self.target(name)
            places.append({"name": name, "x": self.places[name]["x"], "y": self.places[name]["y"],
                           "distance": round(t["distance"], 2), "bearing": round(t["bearing"]),
                           "kind": self.places[name].get("kind", "place")})
        return {"x": round(self.x, 3), "y": round(self.y, 3),
                "heading": round(self.heading, 1) if self.heading is not None else None,
                "distance": round(self.distance, 2), "places": places, "trail": tr, "notice": self.notice,
                "obstacles": None if same else (self.obstacles_view() if trail_points > 0 else []),
                "obstacles_unchanged": same, "obstacles_rev": self.obstacles_rev,
                "tracking": self.tracker.status() if self.tracker is not None else None}

    def summary(self) -> str:
        if self.heading is None:
            return "unknown (no heading yet)"
        parts = []
        for p in self.status(0)["places"]:
            if p["distance"] < 0.15:
                parts.append("%s: here" % p["name"])
            else:
                b = p["bearing"]
                way = "ahead" if abs(b) < 15 else "behind" if abs(b) > 165 else "%d deg %s" % (abs(b), "right" if b > 0 else "left")
                parts.append("%s%s: %.1f m, %s" % (p["name"], " (seen)" if p.get("kind") == "seen" else "",
                                                     p["distance"], way))
        src = (self.tracker.status().get("source") if self.tracker is not None else None)
        how = {"camera": "Beni's own camera tracking", "wheels": "Beni's wheel odometry"}.get(src, "dead reckoning")
        return "%.1f m driven since the map started (position from %s); places: %s" % (
            self.distance, how, "; ".join(parts) or "none")
