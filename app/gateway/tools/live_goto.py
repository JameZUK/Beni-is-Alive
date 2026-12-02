"""Live helper (inside the gateway container): stand, picture ahead, drive <metres> straight ahead (measured by
Beni's wheel speed, stick <stick>), then look left and right with the head (standing: absolute angle) and sit.
Pictures /tmp/go_{ahead,there,left,right}.jpg. Usage: python live_goto.py <metres> [stick] [cap] [turn_first_deg]"""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
dist = float(sys.argv[1])
stick = float(sys.argv[2]) if len(sys.argv) > 2 else 0.85
cap = float(sys.argv[3]) if len(sys.argv) > 3 else 0.6
turn_first = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0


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
        time.sleep(0.04)


def snap(name):
    open("/tmp/go_%s.jpg" % name, "wb").write(c.get(G + "/api/snapshot.jpg", params={"width": 800}).content)


def mark(tag, **kw):
    d = drive()
    o = d["odometry"]
    print(json.dumps({"tag": tag, "heading": round(d["heading"], 1), "x": o["x"], "y": o["y"],
                      "source": o["tracking"]["source"], "avoid": d["avoidance"]["flags"], "bump": d.get("bump"), **kw}), flush=True)


try:
    c.post(G + "/api/drive/engage")
    time.sleep(0.4)
    print("arm", c.post(G + "/api/drive/arm", json={"confirm": "drive", "cap": cap}).json().get("state"), flush=True)
    t_end = time.monotonic() + 10
    while time.monotonic() < t_end and drive().get("robot_state") != 3:
        hold(0.2)
    hold(2.5)
    if turn_first:
        want = drive()["heading"] + turn_first
        t_end = time.monotonic() + 10
        while time.monotonic() < t_end:
            err = (want - drive()["heading"] + 180) % 360 - 180
            if abs(err) < 4:
                break
            hold(0.08, {"turn": 0.5 if err > 0 else -0.5})
        hold(1.5)
    snap("ahead"); mark("start")
    t_end, d, t_prev, vmax, braked = time.monotonic() + 8.0, 0.0, time.monotonic(), 0, False
    while time.monotonic() < t_end and d < dist:
        hold(0.1, {"forward": stick})
        now = time.monotonic()
        r = robot()
        v = r.get("velocity") or 0
        d += abs(v) / 100.0 * (now - t_prev)
        t_prev, vmax = now, max(vmax, abs(v))
        if drive()["avoidance"]["braking"]:
            braked = True
            break
    hold(2.5)
    mark("there", driven=round(d, 2), top_cms=vmax, braked=braked)
    snap("there")
    for name, deg in (("left", -75), ("right", 75)):
        hold(1.2, {"head": deg / 180.0})
        snap(name)
    hold(1.0, {"head": 0.0})
    mark("end")
finally:
    c.post(G + "/api/drive/input", json={"forward": 0.0, "turn": 0.0, "head": 0.0})
    print("disarm", c.post(G + "/api/drive/disarm").json().get("state"), flush=True)
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end and drive().get("robot_state") not in (0,):
        c.post(G + "/api/drive/engage")
        time.sleep(0.3)
