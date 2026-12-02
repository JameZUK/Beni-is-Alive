"""Live test helper (inside the gateway container, Beni folded): ramp the head slowly 0 -> +max -> 0 -> -max -> 0
(deg/s given) and log asked angle vs gimbalAngle (head IMU world yaw) and our body heading at 10 Hz."""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
vmax = float(sys.argv[1]) if len(sys.argv) > 1 else 180.0
rate = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0


def state():
    r = c.get(G + "/api/state").json()["streams"]["status/robot/status"]["value"] or {}
    return r.get("gimbalAngle")


def path():
    for a, b in ((0, vmax), (vmax, 0), (0, -vmax), (-vmax, 0)):
        n = max(1, int(abs(b - a) / rate / 0.1))
        for i in range(n + 1):
            yield a + (b - a) * i / n


c.post(G + "/api/drive/engage")
for _ in range(10):
    c.post(G + "/api/drive/look", json={"head_deg": 0}); time.sleep(0.1)
g0, h0 = state(), c.get(G + "/api/drive").json()["heading"]
print(json.dumps({"start_gimbal": g0, "start_heading": h0}))
for k, deg in enumerate(path()):
    c.post(G + "/api/drive/look", json={"head_deg": deg})
    time.sleep(0.1)
    if k % 5 == 0:
        g = state()
        print(json.dumps({"asked": round(deg), "gimbal": g, "head_by_imu": round(-((g - g0 + 1800) % 3600 - 1800) / 10, 1),
                          "heading": c.get(G + "/api/drive").json()["heading"]}), flush=True)
for _ in range(15):
    c.post(G + "/api/drive/look", json={"head_deg": 0}); time.sleep(0.1)
print(json.dumps({"end_gimbal": state(), "end_heading": c.get(G + "/api/drive").json()["heading"]}))
