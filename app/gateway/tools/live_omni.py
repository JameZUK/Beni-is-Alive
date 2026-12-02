"""Live test helper (inside the gateway container): omni drive. Stand, omni on, push <axis>=<value> for <s>
seconds, stop, omni off, sit; logs head IMU yaw (gimbalAngle), heading and speed. Pictures /tmp/om_{a,b,c}.jpg.
Usage: python live_omni.py <axis> <value> <seconds> [cap]"""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
axis, val, secs = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
cap = float(sys.argv[4]) if len(sys.argv) > 4 else 0.5


def drive():
    return c.get(G + "/api/drive").json()


def robot():
    return c.get(G + "/api/state").json()["streams"]["status/robot/status"]["value"] or {}


def sched():
    return c.get(G + "/api/state").json()["streams"]["status/scheduler/status"]["value"] or {}


def hold(seconds, axes=None, log=False):
    t_end = time.monotonic() + seconds
    k = 0
    while time.monotonic() < t_end:
        r = c.post(G + "/api/drive/input", json=axes or {})
        if r.status_code != 200:
            raise RuntimeError("input refused: %s" % r.text)
        k += 1
        if log and k % 3 == 0:
            rb = robot()
            print(json.dumps({"t": round(time.monotonic() - T0, 2), "gimbal": rb.get("gimbalAngle"), "v": rb.get("velocity"),
                              "heading": drive()["heading"]}), flush=True)
        time.sleep(0.04)


def snap(n):
    open("/tmp/om_%s.jpg" % n, "wb").write(c.get(G + "/api/snapshot.jpg", params={"width": 640}).content)


T0 = time.monotonic()
try:
    c.post(G + "/api/drive/engage")
    time.sleep(0.4)
    print("arm", c.post(G + "/api/drive/arm", json={"confirm": "drive", "cap": cap}).json().get("state"), flush=True)
    t_end = time.monotonic() + 10
    while time.monotonic() < t_end and drive().get("robot_state") != 3:
        hold(0.2)
    hold(2.0)
    snap("a")
    r = c.post(G + "/api/drive/omni", json={"on": True})
    print("omni on", r.status_code, r.json(), "sched sub", sched().get("subModeState"), flush=True)
    hold(1.5)
    hold(secs, {axis: val}, log=True)
    hold(2.0, {}, log=True)
    snap("b")
    r = c.post(G + "/api/drive/omni", json={"on": False})
    print("omni off", r.status_code, r.json(), flush=True)
    hold(3.0, {}, log=True)
    snap("c")
finally:
    c.post(G + "/api/drive/input", json={})
    try:
        c.post(G + "/api/drive/omni", json={"on": False})
    except Exception:
        pass
    print("disarm", c.post(G + "/api/drive/disarm").json().get("state"), flush=True)
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end and drive().get("robot_state") not in (0,):
        c.post(G + "/api/drive/engage")
        time.sleep(0.3)
