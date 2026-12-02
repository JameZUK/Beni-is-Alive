"""Live check (inside the gateway container, Beni folded): closed-loop folded head look to each angle, holding
3 s; prints the head angle (IMU), body heading and saves /tmp/h2_<deg>.jpg."""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=10)
targets = [float(x) for x in (sys.argv[1:] or "90 180 -90 0".split())]
c.post(G + "/api/drive/engage")
for deg in targets:
    t_end = time.monotonic() + 3.5
    while time.monotonic() < t_end:
        d = c.post(G + "/api/drive/look", json={"head_deg": deg}).json()
        time.sleep(0.1)
    open("/tmp/h2_%d.jpg" % deg, "wb").write(c.get(G + "/api/snapshot.jpg", params={"width": 640}).content)
    print(json.dumps({"target": deg, "head_deg": d.get("head_deg"), "heading": d.get("heading"),
                      "tracking": d["odometry"]["tracking"]["source"]}), flush=True)
