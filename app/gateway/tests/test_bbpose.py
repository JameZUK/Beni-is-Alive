"""Beni's own pose from its black-box log (beni/bbpose.py) correcting the dead-reckoned map (beni/odometry.py)."""
import math
from types import SimpleNamespace as NS

import pytest

from beni import bbpose
from beni.odometry import Odometry


def test_records_round_trip():
    buf = b"junk" + bbpose.pose_record(101, 12.5, 1.0, -2.0, 30.0) + bbpose.pose_record(99, 12.6, 0.5, 0.25, -45.0)
    recs = bbpose.parse_poses(buf[3:])           # any slice of the log
    assert recs[101][0] == pytest.approx((12.5, 1.0, -2.0, 30.0))
    assert recs[99][0] == pytest.approx((12.6, 0.5, 0.25, -45.0))
    assert bbpose.parse_poses(bbpose.pose_record(7, 1, 0, 0, 0)) == {}        # other sources ignored


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def rig(heading=30.0):
    clk = Clock()
    odo = Odometry(None, clock=clk, wall=clk)
    drive = NS(heading=heading, robot_state=3)
    link = NS(drive=drive, odometry=odo, state="ready")
    tail = bbpose.PoseTail(link, "SN", clock=clk)
    odo.tracker = tail
    return clk, odo, drive, tail


def run(clk, odo, drive, tail, seconds, pose_at, wheel_cms=0.0, latency=0.4):
    """Beni's clock = ours - 100; poses reach us `latency` late, read every 0.5 s; our dead reckoning updates
    at 10 Hz from the wheel speed."""
    pending = {101: [], 99: []}
    t_end = clk.t + seconds
    k = 0
    while clk.t < t_end - 1e-9:
        clk.t = round(clk.t + 0.05, 4)
        k += 1
        boot = clk.t - 100.0
        for src in (101, 99):
            if src == 101 or k % 3 == 0:
                x, y, yaw = pose_at(src, boot)
                pending[src].append((boot, x, y, yaw))
        if k % 2 == 0:
            odo.update(wheel_cms, drive.heading, True)
        if k % 10 == 0:                          # a read: what was logged up to `latency` ago
            ready = {s: [p for p in v if p[0] <= boot - latency] for s, v in pending.items()}
            pending = {s: [p for p in v if p[0] > boot - latency] for s, v in pending.items()}
            tail.feed({s: v for s, v in ready.items() if v}, clk.t)


FRAMES = {101: (60.0, (0.3, -0.2)), 99: (-20.0, (5.0, 1.0))}     # each source's yaw and origin at rest


def still(src, boot):
    yaw, (x, y) = FRAMES[src]
    return x, y, yaw


def forward(v, t0):
    """Beni drives straight ahead at v m/s from boot time t0 (each source sees it in its own frame)."""
    def at(src, boot):
        yaw, (x, y) = FRAMES[src]
        d = v * max(0.0, boot - t0)
        return x + d * math.cos(math.radians(yaw)), y + d * math.sin(math.radians(yaw)), yaw
    return at


def test_anchors_while_still_then_corrects_a_push_the_wheels_missed():
    clk, odo, drive, tail = rig(heading=30.0)
    run(clk, odo, drive, tail, 4.0, still)
    assert tail.tracks[101].c == pytest.approx(90.0, abs=0.01)    # 30 (ours, clockwise) + 60 (Beni's, ccw)
    assert tail.tracks[99].c == pytest.approx(10.0, abs=0.01)
    t0 = clk.t - 100.0
    run(clk, odo, drive, tail, 6.0, forward(0.5, t0))             # pushed 0.5 m/s; the wheels say 0
    moved = 0.5 * (clk.t - 100.0 - t0 - 0.4)                      # what has reached us so far
    assert math.hypot(odo.x, odo.y) == pytest.approx(moved, abs=0.12)
    assert math.degrees(math.atan2(odo.x, odo.y)) == pytest.approx(30.0, abs=1.0)   # along our heading 30
    assert tail.status()["source"] == "camera"
    assert odo.status()["tracking"]["source"] == "camera"


def test_dead_reckoning_that_overshoots_is_pulled_back():
    clk, odo, drive, tail = rig(heading=0.0)
    run(clk, odo, drive, tail, 4.0, still)
    t0 = clk.t - 100.0
    run(clk, odo, drive, tail, 4.0, forward(0.25, t0), wheel_cms=50.0)    # wheels claim twice the speed
    run(clk, odo, drive, tail, 2.0, forward(0.25, t0))                    # then stop; let the log catch up
    true = 0.25 * (clk.t - 100.0 - t0 - 0.4)
    assert odo.y == pytest.approx(true, abs=0.12)
    assert abs(odo.x) < 0.05


def test_a_camera_reset_falls_back_to_the_wheels():
    clk, odo, drive, tail = rig(heading=0.0)
    run(clk, odo, drive, tail, 4.0, still)
    t0 = clk.t - 100.0
    fwd = forward(0.5, t0)

    def lost(src, boot):
        x, y, yaw = fwd(src, boot)
        if src == 101 and boot > t0 + 1.0:      # tracking re-initialised at the origin, then tracks again
            d = 0.5 * (boot - t0 - 1.0)
            return d, 0.0, 0.0
        return x, y, yaw
    run(clk, odo, drive, tail, 4.0, lost)
    assert tail.tracks[101].glitches >= 1
    # driving straight doesn't turn, so the new camera frame is re-anchored on the move (heading 0 + yaw 0)
    assert tail.tracks[101].c == pytest.approx(0.0, abs=0.5)
    assert odo.y == pytest.approx(0.5 * (clk.t - 100.0 - t0 - 0.4), abs=0.15)   # the push, via the wheels meanwhile


def test_no_corrections_while_folded_and_restart_resets_frames():
    clk, odo, drive, tail = rig()
    drive.robot_state = 0
    run(clk, odo, drive, tail, 4.0, still)
    t0 = clk.t - 100.0
    run(clk, odo, drive, tail, 3.0, forward(0.5, t0))
    assert odo.x == odo.y == 0.0
    tail.feed({101: [(1.0, 0, 0, 0)]}, clk.t + 0.5)                   # Beni's clock went back: rebooted
    assert tail.tracks[99].last is None and tail.tracks[99].c is None and tail.tracks[101].last[0] == 1.0


def test_correct_only_inside_the_recent_track():
    clk = Clock()
    odo = Odometry(None, clock=clk, wall=clk)
    for _ in range(20):
        clk.t += 0.1
        odo.update(100, 0.0, True)               # 1 m/s ahead
    assert odo.correct(50.0, 60.0, 1.0, 0.0) == 0.0                     # before the track: no
    m = odo.correct(clk.t - 1.0, clk.t, 0.0, 0.8)                      # Beni says 0.8 m, we had 1.0
    assert m == pytest.approx(0.2, abs=0.02) and odo.y == pytest.approx(1.7, abs=0.03)
    assert odo.correct(clk.t - 1.0, clk.t, 5.0, 0.0) == 0.0            # implausible: ignored


def test_learns_a_clockwise_source_from_turns():
    clk, odo, drive, tail = rig(heading=0.0)
    yaw99 = {"v": -20.0}

    def frames(src, boot):
        if src == 99:
            return 5.0, 1.0, yaw99["v"]
        return still(src, boot)
    for turn in (40.0, -60.0):                   # we turn right 40, then left 60; wheel yaw turns the SAME way
        run(clk, odo, drive, tail, 4.0, frames)
        drive.heading = bbpose.wrap(drive.heading + turn)
        yaw99["v"] = bbpose.wrap(yaw99["v"] + turn)
    run(clk, odo, drive, tail, 4.0, frames)
    assert tail.tracks[99].s == -1 and tail.tracks[101].s == 1


def test_sources_that_disagree_are_not_trusted():
    clk, odo, drive, tail = rig(heading=0.0)
    run(clk, odo, drive, tail, 4.0, still)
    t0 = clk.t - 100.0
    fwd = forward(0.5, t0)

    def split(src, boot):
        return fwd(src, boot) if src == 99 else still(src, boot)      # wheels turn, camera says still
    run(clk, odo, drive, tail, 3.0, split)
    assert tail.disagreed >= 3 and odo.x == odo.y == 0.0


def test_anchors_from_sparse_reads_while_folded():
    clk, odo, drive, tail = rig(heading=-150.0)
    drive.robot_state = 0
    for k in range(3):                           # one read every 3 s, each holding ~0.3 s of log
        clk.t += 3.0
        boot = clk.t - 100.6
        tail.feed({101: [(boot - 0.3, 0.1, 0.2, 47.0), (boot, 0.1, 0.2, 47.0)],
                   99: [(boot - 0.2, 1.1, -4.3, -95.0), (boot, 1.1, -4.3, -95.1)]}, clk.t)
    assert tail.tracks[101].c == pytest.approx(-103.0, abs=0.01)
    assert tail.tracks[99].c == pytest.approx(115.0, abs=0.2)


def test_camera_yaw_corrects_a_heading_that_jumped():
    from beni import drive as DR
    clk = Clock()
    d = DR.DriveController(clock=clk)
    odo = Odometry(None, clock=clk, wall=clk)
    link = NS(drive=d, odometry=odo, state="ready")
    tail = bbpose.PoseTail(link, "SN", clock=clk)
    g = {"v": 300}

    def tick(seconds):
        t_end = clk.t + seconds
        k = 0
        while clk.t < t_end:
            clk.t = round(clk.t + 0.1, 4)
            k += 1
            d.record({"robotState": 3, "gimbalAngle": g["v"]}, None)
            if k % 5 == 0:
                boot = clk.t - 100.6
                tail.feed({101: [(boot - 0.2, 0.0, 0.0, 40.0), (boot, 0.0, 0.0, 40.0)]}, clk.t)
    tick(4.0)
    h0 = d.heading
    assert tail.tracks[101].c is not None
    g["v"] -= 600                                     # the head IMU jumps 60 deg; the body hasn't moved
    tick(0.2)
    assert abs(d.heading - h0) > 30
    tick(6.0)
    assert d.heading == pytest.approx(h0, abs=2.0)   # Beni's chassis camera says it never turned


def test_poll_reads_on_from_where_it_left_off_and_hands_chunks_to_consumers():
    """Range reads: the newest TAIL_BYTES first, then from the last end (minus an overlap); a log that stops
    growing is listed again; consumers get every chunk."""
    import asyncio
    import httpx
    from types import SimpleNamespace as NS
    from beni import bbpose as B

    log = bytearray(B.pose_record(99, 1.0, 0, 0, 0) * 2000)
    ranges, lists = [], []

    def handler(req):
        if req.url.path == "/sorties":
            lists.append(1)
            return httpx.Response(200, json={"sorties": [{"sortie_id": "sortie_0062"}]})
        if req.url.path == "/list":
            return httpx.Response(200, json={"files": [{"name": "topic_0001.log"}]})
        rng = req.headers["range"]
        ranges.append(rng)
        a, _, b = rng[6:].partition("-")
        start = max(0, len(log) - int(b)) if a == "" else int(a)
        stop = min(len(log), int(b) + 1) if a != "" and b else len(log)
        if start >= len(log):
            return httpx.Response(416, headers={"content-range": "bytes */%d" % len(log)})
        body = bytes(log[start:stop])
        return httpx.Response(206, content=body, headers={"content-range": "bytes %d-%d/%d" % (start, stop - 1, len(log))})

    clock = [100.0]
    link = NS(target={"ip": "192.0.2.1"}, state="ready", drive=NS(robot_state=0, heading=None), odometry=None)
    t = B.PoseTail(link, "SN", transport=httpx.MockTransport(handler), clock=lambda: clock[0])
    got = []
    t.consumers.append(lambda buf, arrival, tail: got.append(len(buf)))

    async def go():
        await t.poll()
        end = len(log)
        log.extend(B.pose_record(99, 2.0, 0.1, 0, 0) * 10)
        clock[0] += 0.5
        await t.poll()
        start = end - B.OVERLAP_BYTES
        assert ranges[1] == "bytes=%d-%d" % (start, start + B.READ_MAX_BYTES - 1)
        for _ in range(12):                    # no growth for > STALL_S: the log is listed again
            clock[0] += 0.5
            await t.poll()
    asyncio.run(go())
    assert ranges[0] == "bytes=-%d" % B.TAIL_BYTES and got[0] == B.TAIL_BYTES
    assert got[1] == B.OVERLAP_BYTES + 10 * len(B.pose_record(99, 2.0, 0.1, 0, 0))
    assert len(lists) >= 2

    async def shrink():                         # the same file, now shorter: a 416, then the tail again
        del log[1000:]
        clock[0] += 0.5
        await t.poll()
        assert t._offset is None
        clock[0] += 0.5
        await t.poll()
        assert ranges[-1] == "bytes=-%d" % B.TAIL_BYTES and t._offset == len(log)
    asyncio.run(shrink())
