"""Beni's own position estimate, read live from its black-box topic log (re_work/media/fw/LOCAL_SERVICES.md §2.1).

md_blackbox (HTTPS :8080, the app's static media token, beni/gallery.py) serves
/blackbox/log/<sortie>/topic/topic_*.log while Beni writes it: varint length + protobuf {1: topic, 2: payload}.
/data/robot/pose_worldframe (152 B: 48-byte header, byte 4 = source, u64 at 16 = ns since boot, then 13
doubles: quaternion x y z w, position x y z in metres, ...) carries two estimates:
  source 101 (~27 Hz): camera + IMU tracking (6-DoF, z up). Its heading holds still at rest, but it
                       re-initialises (back to ~0) or jumps when tracking is lost.
  source 99  (~6.5 Hz): wheel odometry (planar). Never resets, but its heading creeps ~0.1 deg/s at rest.
Both agree on distance and on turns while driving (sortie_0062, 2026-11-18: 8.5 vs 8.6 m, turns within 2 deg).

Every POLL_S we read on from where the last read ended (the first read of a log takes its newest TAIL_BYTES;
12-17 ms on the LAN), hand the chunk to the consumers (beni/senses.py: gestures and touches), take each source's
newest pose and turn the movement since the previous read into the gateway map's frame
(beni/odometry.py: x right, y ahead, heading + = clockwise). Each source's frame is tied to ours by an offset
c = heading + yaw (deg; Beni's yaw is counter-clockwise) that is measured while Beni holds still, so the ~1 s
log delay doesn't matter. The camera's offset is set once (its heading doesn't creep) and from then on its yaw
also corrects the body heading (DriveController.heading_fix): a head that turns by itself, or a head IMU glitch,
can't rotate the map. The wheels' offset keeps following our heading, since their yaw creeps. That movement then corrects the dead-reckoned track over the same span
(Odometry.correct): the map stays instant but takes Beni's own measurement of how far and which way it went,
sideways slips and pushes included. Read-only: GET with Range, nothing else.
"""
from __future__ import annotations

import asyncio
import collections
import math
import re
import struct
import time

import httpx

from beni import gallery

PORT = 8080
POLL_S = 0.5
POLL_FOLDED_S = 1.0       # folded: still often enough for touches and gestures (beni/senses.py)
TAIL_BYTES = 96 * 1024     # the first read of a log: its newest part
OVERLAP_BYTES = 8 * 1024   # later reads start a little before the last end (records are re-found, then de-duplicated)
READ_MAX_BYTES = 1024 * 1024          # at most this much per read (catching up takes a few polls)
MAX_CATCHUP_BYTES = 3 * 1024 * 1024   # further behind than this: skip ahead to the newest part
LIST_EVERY_S = 20.0
STALL_S = 4.0              # the log stopped growing this long: look for a newer one
MAX_SPEED = 2.5            # m/s implied between two poses of one source: more = a jump / re-initialisation
MAX_YAW_DPS = 720.0        # deg/s between two poses: more = a heading jump (Beni turns at most ~180, flips aside)
STILL_DEG = 1.0            # heading change that still counts as holding still (ours and the source's)
MIN_SPAN_S = 0.3           # ... over at least this long
ANCHOR_GAIN = 0.2
OFFSET_WINDOW_S = 60.0
SENSE_TURN_DEG = 20.0      # a turn this big between two still moments tells which way a source's yaw turns
AGREE_MS = 0.3             # the two sources' speeds may differ this much (or by half) before we trust neither
SOURCES = {101: "camera", 99: "wheels"}      # in order of preference
CAMERA = 101
TOPIC = b"/data/robot/pose_worldframe"
_PAT = re.compile(re.escape(bytes([0x0a, len(TOPIC)]) + TOPIC + b"\x12\x98\x01"))


def wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def yaw_deg(qx: float, qy: float, qz: float, qw: float) -> float:
    return math.degrees(math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz)))


def parse_poses(buf: bytes) -> dict[int, list[tuple[float, float, float, float]]]:
    """{source: [(t_boot_s, x, y, yaw_deg), ...]} in log order, from any slice of a topic log."""
    out: dict[int, list] = {}
    for m in _PAT.finditer(buf):
        p = buf[m.end():m.end() + 152]
        if len(p) < 152 or p[4] not in SOURCES:
            continue
        t = struct.unpack_from("<Q", p, 16)[0] / 1e9
        qx, qy, qz, qw, x, y, _z = struct.unpack_from("<7d", p, 48)
        if not all(math.isfinite(v) for v in (qx, qy, qz, qw, x, y)) or abs(x) > 1e4 or abs(y) > 1e4:
            continue
        out.setdefault(p[4], []).append((t, x, y, yaw_deg(qx, qy, qz, qw)))
    return out


def _content_range(h: str | None, n: int) -> tuple[int | None, int | None, int | None]:
    """'bytes a-b/total' -> (a, b, total)."""
    try:
        span, total = (h or "").split(" ", 1)[1].split("/")
        a, b = span.split("-")
        return int(a), int(b), (int(total) if total != "*" else None)
    except (IndexError, ValueError):
        return None, None, None


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = sh = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << sh
        sh += 7
        if not c & 0x80 or sh > 35:
            return v, i


def iter_topic(buf: bytes, topic: bytes):
    """Every complete record of `topic` in a slice of the topic log: yields its payload (the raw md_topic struct)."""
    head = bytes([0x0a, len(topic)]) + topic + b"\x12"
    i = buf.find(head)
    while i >= 0:
        try:
            n, j = _varint(buf, i + len(head))
        except IndexError:
            return
        if j + n <= len(buf):
            yield buf[j:j + n]
        i = buf.find(head, i + len(head))


def record_t_boot(payload: bytes) -> float | None:
    """The md_topic header's publish time, seconds since Beni booted (u64 ns at offset 16)."""
    return struct.unpack_from("<Q", payload, 16)[0] / 1e9 if len(payload) >= 24 else None


def topic_record(topic: bytes, payload: bytes) -> bytes:
    """One topic-log record as Beni writes it (for tests and the simulator)."""
    body = bytes([0x0a, len(topic)]) + topic + b"\x12"
    n, enc = len(payload), b""
    while True:
        enc += bytes([(n & 0x7F) | (0x80 if n > 0x7F else 0)])
        n >>= 7
        if not n:
            break
    body += enc + payload
    return bytes([len(body) & 0x7F | 0x80, len(body) >> 7]) + body


def pose_record(source: int, t_s: float, x: float, y: float, yaw: float, z: float = 0.0) -> bytes:
    """One topic-log record as Beni writes it (for tests and the simulator)."""
    h = math.radians(yaw) / 2
    head = bytearray(48)
    head[4] = source
    struct.pack_into("<Q", head, 16, int(t_s * 1e9))
    payload = bytes(head) + struct.pack("<13d", 0.0, 0.0, math.sin(h), math.cos(h), x, y, z, *([0.0] * 6))
    body = bytes([0x0a, len(TOPIC)]) + TOPIC + b"\x12\x98\x01" + payload
    return bytes([len(body) & 0x7F | 0x80, len(body) >> 7]) + body


class _Track:
    def __init__(self):
        self.last: tuple | None = None            # (t_boot, x, y, yaw)
        self.c: float | None = None               # map heading + s * source yaw (deg)
        self.s = 1                                # +1: the source's yaw is counter-clockwise (z up), -1: clockwise
        self.votes: list[int] = []
        self.still_ref: tuple | None = None       # (our heading, source yaw) the last time both held still
        self.glitches = 0


class PoseTail:
    def __init__(self, link, sn: str, transport: httpx.AsyncBaseTransport | None = None, clock=time.monotonic):
        self.link, self.sn, self.clock = link, sn, clock
        self.host = "%s.lz100.mondorobotics.internal" % sn
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._ip: str | None = None
        self._path: str | None = None
        self._offset: int | None = None           # where the last read of _path ended
        self._total: int | None = None             # the log's size at the last read
        self._grew = 0.0                           # ... and when it last grew
        self._listed = -1e9
        self.consumers: list = []                 # f(buf, arrival, tail) for every chunk read (beni/senses.py)
        self.extras: list = []                    # async f(tail) after every read: other logs (gesture frames)
        self.sortie: str | None = None            # the current sortie (log/<sortie>/...)
        self.tracks = {s: _Track() for s in SOURCES}
        self._offs: collections.deque = collections.deque()      # (arrival, arrival - t_boot)
        self._head_prev: tuple | None = None                      # (arrival, our heading) at the last read
        self._cam_glitch = False
        self._t_boot: float | None = None
        self.used: str | None = None
        self.t_used: float | None = None
        self.error: str | None = None
        self.corrected_m = 0.0
        self.disagreed = 0
        self.polls = 0
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ http (read-only)
    def _client_now(self) -> httpx.AsyncClient:
        ip = (getattr(self.link, "target", None) or {}).get("ip")
        if not ip:
            raise RuntimeError("Beni's address is unknown")
        if self._client is None or ip != self._ip:
            self._ip = ip
            kw = gallery.https_kw(self._transport, 2)
            self._client = httpx.AsyncClient(
                base_url="https://%s:%d" % (ip, PORT), timeout=httpx.Timeout(5, read=10),
                headers={"authorization": "Bearer " + gallery.APP_LOCAL_BEARER, "host": self.host},
                limits=httpx.Limits(max_connections=2), **kw)
        return self._client

    async def _get(self, path: str, **kw) -> httpx.Response:
        return await self._client_now().get(path, extensions={"sni_hostname": self.host}, **kw)

    async def _find_log(self) -> str | None:
        r = await self._get("/sorties")
        r.raise_for_status()
        sorties = r.json().get("sorties") or []
        if not sorties:
            return None
        sid = max(s["sortie_id"] for s in sorties)
        self.sortie = sid
        r = await self._get("/list", params={"path": "log/%s/topic" % sid})
        r.raise_for_status()
        logs = sorted(f["name"] for f in r.json().get("files") or [] if f.get("name", "").startswith("topic_"))
        return "/files/log/%s/topic/%s" % (sid, logs[-1]) if logs else None

    async def poll(self):
        if self._path is None or self.clock() - self._listed > LIST_EVERY_S:
            self._listed = self.clock()
            path = await self._find_log()
            if path != self._path:
                self._path, self._offset = path, None   # a new log: rolled over, or Beni restarted
        if self._path is None:
            raise RuntimeError("no topic log yet")
        if self._offset is None:
            rng = "bytes=-%d" % TAIL_BYTES
        else:
            start = max(0, self._offset - OVERLAP_BYTES)
            rng = "bytes=%d-%d" % (start, start + READ_MAX_BYTES - 1)
        r = await self._get(self._path, headers={"range": rng})
        if r.status_code == 416:                       # the overlap means it can only have shrunk: start over
            self._offset = None
            return
        if r.status_code == 404:
            self._path = self._offset = None
            raise RuntimeError("topic log gone (HTTP 404)")
        r.raise_for_status()
        _start, end, total = _content_range(r.headers.get("content-range"), len(r.content))
        if self._offset is not None and total is not None and end is not None and total - (end + 1) > MAX_CATCHUP_BYTES:
            self._offset = None                        # fell far behind (Beni was busy, we were paused): skip on
            return
        now = self.clock()
        if total is not None and total != self._total:
            self._total, self._grew = total, now
        elif now - self._grew > STALL_S and now - self._listed > STALL_S:
            self._listed = -1e9                        # not growing: Beni may have moved on to a new log file
        self._offset = end + 1 if end is not None else None
        self.polls += 1
        arrival = self.clock()
        buf = r.content
        self.feed(parse_poses(buf), arrival)
        for c in list(self.consumers):
            try:
                c(buf, arrival, self)
            except Exception:  # noqa: BLE001 - a consumer must not stop the pose (they keep their own errors)
                pass
        for f in list(self.extras):
            try:
                await f(self)
            except Exception:  # noqa: BLE001 - nor an extra log
                pass

    def boot_to_mono(self, t_boot: float) -> float | None:
        """Beni's boot clock (s) on ours (time.monotonic), or None before the first read."""
        return t_boot + self._now_boot(0.0) if self._offs else None

    # ------------------------------------------------------------------ the estimate
    def _now_boot(self, arrival: float) -> float:
        """Map Beni's boot clock to ours: the smallest arrival - t_boot seen recently (the log's least delay)."""
        return min(o for _, o in self._offs)

    def feed(self, recs: dict[int, list], arrival: float):
        newest = max((s[-1][0] for s in recs.values() if s), default=None)
        if newest is None:
            return
        if self._t_boot is not None and newest < self._t_boot - 5.0:        # Beni restarted: new frames
            self.tracks = {s: _Track() for s in SOURCES}
            self._offs.clear()
        self._t_boot = max(newest, self._t_boot or newest)
        self._offs.append((arrival, arrival - newest))
        while self._offs and arrival - self._offs[0][0] > OFFSET_WINDOW_S:
            self._offs.popleft()
        off = self._now_boot(arrival)
        drive = getattr(self.link, "drive", None)
        head = getattr(drive, "heading", None)
        standing = getattr(drive, "robot_state", None) == 3
        # "Still" = no turning since the previous read, for us and for the source. The source's window lags
        # ours by the log delay, so together they cover the whole delay: the offset can't be skewed by a turn.
        prev_h, self._head_prev = self._head_prev, (arrival, head) if head is not None else None
        still = (head is not None and prev_h is not None and arrival - prev_h[0] >= MIN_SPAN_S
                 and abs(wrap(head - prev_h[1])) < STILL_DEG)
        moves = {}
        for src, samples in recs.items():
            tr = self.tracks[src]
            samples = [s for s in samples if tr.last is None or s[0] > tr.last[0]]
            if not samples:
                continue
            glitch, prev = False, tr.last
            for s in samples:
                if prev is not None:
                    dt = max(1e-3, s[0] - prev[0])
                    if math.hypot(s[1] - prev[1], s[2] - prev[2]) / dt > MAX_SPEED or (s[1] == s[2] == 0.0 != prev[1]):
                        glitch = True
                    elif dt < 1.0 and abs(wrap(s[3] - prev[3])) / dt > MAX_YAW_DPS:   # a yaw-only re-init
                        glitch = True
                prev = s
            new = samples[-1]
            yaws = [s[3] for s in samples] + ([tr.last[3]] if tr.last is not None else [])
            src_still = (not glitch and tr.last is not None and new[0] - tr.last[0] >= MIN_SPAN_S
                         and max(abs(wrap(y - new[3])) for y in yaws) < STILL_DEG)
            if glitch:                                 # re-initialised: its frame is new, re-anchor when still
                tr.glitches += 1
                tr.c, tr.still_ref = None, None
            elif tr.last is not None and tr.c is not None:
                dx, dy = new[1] - tr.last[1], new[2] - tr.last[2]
                d = math.hypot(dx, dy)
                h = math.radians(tr.c - tr.s * math.degrees(math.atan2(dy, dx))) if d > 0 else 0.0
                moves[src] = (tr.last[0] + off, new[0] + off, d * math.sin(h), d * math.cos(h))
            if still and src_still:
                self._learn_sense(tr, head, new[3])
                est = wrap(head + tr.s * new[3])
                if tr.c is None:
                    tr.c = est
                elif src != CAMERA:                    # the camera's heading holds; the wheels' creeps
                    tr.c = wrap(tr.c + ANCHOR_GAIN * wrap(est - tr.c))
            cam = self.tracks[CAMERA]
            use = src == CAMERA or (cam.c is None or self._cam_glitch)   # wheels only while the camera can't
            if src == CAMERA:
                self._cam_glitch = glitch
            if use and not glitch and tr.c is not None and hasattr(drive, "heading_fix"):
                drive.heading_fix(new[0] + off, tr.c - tr.s * new[3])   # the body heading, from the chassis
            tr.last = new
        if len(moves) == 2:                            # both moved: they must roughly agree on the speed
            v = [math.hypot(m[2], m[3]) / max(1e-3, m[1] - m[0]) for m in moves.values()]
            if abs(v[0] - v[1]) > max(AGREE_MS, 0.5 * max(v)):
                self.disagreed += 1
                moves = {}
        odo = getattr(self.link, "odometry", None)
        for src in SOURCES:
            if src in moves:
                t1, t2, dx, dy = moves[src]
                self.used, self.t_used = SOURCES[src], arrival
                if standing and odo is not None and hasattr(odo, "correct"):
                    self.corrected_m += odo.correct(t1, t2, dx, dy)
                break

    @staticmethod
    def _learn_sense(tr: _Track, head: float, yaw: float):
        """Which way the source's yaw turns, from a turn between two still moments: ours is clockwise, so a
        counter-clockwise source changes the other way. Two agreeing turns are needed to change our mind."""
        if tr.still_ref is not None:
            dh, dy = wrap(head - tr.still_ref[0]), wrap(yaw - tr.still_ref[1])
            if abs(dh) > SENSE_TURN_DEG and 0.75 < abs(dy) / abs(dh) < 1.33:
                tr.votes = (tr.votes + [1 if dh * dy < 0 else -1])[-3:]
                if len(tr.votes) >= 2 and tr.votes[-1] == tr.votes[-2] != tr.s:
                    tr.s, tr.c = tr.votes[-1], None
        tr.still_ref = (head, yaw)

    # ------------------------------------------------------------------ lifecycle
    async def run(self):
        while True:
            try:
                if getattr(self.link, "state", None) == "ready":
                    await self.poll()
                    self.error = None
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.error = "%s: %s" % (type(e).__name__, e)
                self._path = self._offset = None
                await asyncio.sleep(5.0)
            standing = getattr(getattr(self.link, "drive", None), "robot_state", None) == 3
            await asyncio.sleep(POLL_S if standing else POLL_FOLDED_S)

    def start(self):
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self.run(), name="beni-pose")

    def status(self) -> dict:
        age = None if self.t_used is None else round(self.clock() - self.t_used, 1)
        live = age is not None and age < 5.0
        return {"source": self.used if live else None, "age_s": age, "error": self.error,
                "anchored": {SOURCES[s]: t.c is not None for s, t in self.tracks.items()},
                "sense": {SOURCES[s]: t.s for s, t in self.tracks.items()},
                "corrected_m": round(self.corrected_m, 2), "disagreed": self.disagreed}
