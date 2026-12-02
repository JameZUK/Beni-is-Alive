"""Live test helper (inside the gateway container): with Beni folded, step the head out to +-180 deg and read
how far it really went (head IMU world yaw, gimbalAngle, 0.1 deg CCW). Snapshots /tmp/head_<deg>.jpg."""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
steps = [float(x) for x in (sys.argv[1:] or "90 135 165 180 0 -90 -135 -165 -180 0".split())]


def gimbal():
    return (c.get(G + "/api/state").json()["streams"]["status/robot/status"]["value"] or {}).get("gimbalAngle")


def hold(deg, seconds):
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        r = c.post(G + "/api/drive/look", json={"head_deg": deg})
        if r.status_code != 200:
            raise RuntimeError(r.text)
        time.sleep(0.1)


c.post(G + "/api/drive/engage")
hold(0, 1.5)
g0 = gimbal()
for deg in steps:
    hold(deg, 2.0)
    g = gimbal()
    turned = -((g - g0 + 1800) % 3600 - 1800) / 10.0
    if abs(deg) >= 165:
        open("/tmp/head_%d.jpg" % deg, "wb").write(c.get(G + "/api/snapshot.jpg", params={"width": 640}).content)
    print(json.dumps({"asked": deg, "head_turned": round(turned, 1), "gimbal": g}), flush=True)
hold(0, 1.0)
