"""Live test helper (inside the gateway container): out-and-back drive to check the map against Beni's own pose.
Stand, face <heading>, drive <stick> for <metres>, stop, turn round, drive back, face <heading> again, sit.
Snapshots /tmp/ob_{start,out,end}.jpg. Usage: python live_outback.py <heading> <stick> <metres> [cap]"""
import json, math, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
target, stick, secs = float(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3])
cap = float(sys.argv[4]) if len(sys.argv) > 4 else 0.5
dr = {"x": 0.0, "y": 0.0, "t": None}          # our own plain dead reckoning, for comparison


def drive():
    return c.get(G + "/api/drive").json()


def robot():
    return c.get(G + "/api/state").json()["streams"]["status/robot/status"]["value"] or {}


def hold(seconds, axes=None):
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        r = c.post(G + "/api/drive/input", json=axes or {})
        if r.status_code != 200:
            raise RuntimeError("input refused: %s" % r.text)
        d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        time.sleep(0.04)


def wrap(d):
    return (d + 180) % 360 - 180


def turn_to(h_target, tol=4.0, max_s=10.0):
    t_end = time.monotonic() + max_s
    while time.monotonic() < t_end:
        err = wrap(h_target - drive()["heading"])
        if abs(err) < tol:
            break
        hold(0.08, {"turn": 0.5 if err > 0 else -0.5})
    hold(1.5, {})


def snap(name):
    open("/tmp/ob_%s.jpg" % name, "wb").write(c.get(G + "/api/snapshot.jpg", params={"width": 800}).content)


def mark(tag):
    d = drive()
    o = d["odometry"]
    print(json.dumps({"tag": tag, "heading": round(d["heading"], 1), "x": o["x"], "y": o["y"], "dist": o["distance"],
                      "tracking": {k: o["tracking"][k] for k in ("source", "age_s", "corrected_m", "disagreed", "sense")},
                      "avoid": d["avoidance"]["flags"], "bump": d.get("bump")}), flush=True)


def go(dist_m):
    """Drive ahead until Beni's own wheel speed adds up to dist_m (or 6 s), then stop and settle."""
    t_end, d, t_prev = time.monotonic() + 6.0, 0.0, time.monotonic()
    while time.monotonic() < t_end and d < dist_m:
        hold(0.1, {"forward": stick})
        now = time.monotonic()
        d += abs(robot().get("velocity") or 0) / 100.0 * (now - t_prev)
        t_prev = now
    hold(2.5, {})
    return d


try:
    c.post(G + "/api/drive/engage")
    time.sleep(0.4)
    print("arm", c.post(G + "/api/drive/arm", json={"confirm": "drive", "cap": cap}).json().get("state"), flush=True)
    t_end = time.monotonic() + 10
    while time.monotonic() < t_end and drive().get("robot_state") != 3:
        hold(0.2)
    hold(2.0)
    turn_to(target)
    snap("start"); mark("start")
    print("out", round(go(secs), 2)); mark("out"); snap("out")
    turn_to(target + 180); mark("turned")
    print("back", round(go(secs), 2)); mark("back")
    turn_to(target); hold(1.5); mark("end"); snap("end")
finally:
    c.post(G + "/api/drive/input", json={"forward": 0.0, "turn": 0.0})
    print("disarm", c.post(G + "/api/drive/disarm").json().get("state"), flush=True)
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end and drive().get("robot_state") not in (0,):
        c.post(G + "/api/drive/engage")
        time.sleep(0.3)
