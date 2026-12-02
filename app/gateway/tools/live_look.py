"""Live test helper (run inside the gateway container): stand up, turn on the spot in steps taking a snapshot at
each, then sit. Usage: python live_look.py <step_deg> <steps> [cap]. Snapshots: /tmp/look_<k>.jpg"""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
step, steps = float(sys.argv[1]), int(sys.argv[2])
cap = float(sys.argv[3]) if len(sys.argv) > 3 else 0.4


def drive():
    return c.get(G + "/api/drive").json()


def hold(seconds, axes=None):
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        r = c.post(G + "/api/drive/input", json=axes or {})
        if r.status_code != 200:
            raise RuntimeError("input refused: %s" % r.text)
        time.sleep(0.04)


def wrap(d):
    return (d + 180) % 360 - 180


def turn_to(target, tol=4.0, max_s=8.0):
    t_end = time.monotonic() + max_s
    while time.monotonic() < t_end:
        h = drive()["heading"]
        err = wrap(target - h)
        if abs(err) < tol:
            break
        hold(0.08, {"turn": 0.5 if err > 0 else -0.5})
    hold(1.2, {})
    return drive()["heading"]


try:
    c.post(G + "/api/drive/engage")
    time.sleep(0.4)
    r = c.post(G + "/api/drive/arm", json={"confirm": "drive", "cap": cap})
    print("arm", r.status_code, r.json().get("state"), flush=True)
    t_end = time.monotonic() + 10
    while time.monotonic() < t_end and drive().get("robot_state") != 3:
        hold(0.2)
    hold(2.0)
    h0 = drive()["heading"]
    for k in range(steps + 1):
        h = turn_to(h0 + k * step) if k else h0
        img = c.get(G + "/api/snapshot.jpg", params={"width": 800}).content
        open("/tmp/look_%d.jpg" % k, "wb").write(img)
        d = drive()
        print(json.dumps({"k": k, "heading": h, "odo": {kk: d["odometry"][kk] for kk in ("x", "y")},
                          "tracking": d["odometry"].get("tracking"), "avoid": d.get("avoidance")}), flush=True)
finally:
    c.post(G + "/api/drive/input", json={"forward": 0.0, "turn": 0.0})
    print("disarm", c.post(G + "/api/drive/disarm").json().get("state"), flush=True)
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end and drive().get("robot_state") not in (0,):
        c.post(G + "/api/drive/engage")
        time.sleep(0.3)
