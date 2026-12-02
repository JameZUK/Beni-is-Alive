"""Live check (inside the gateway container): stand, start a game the app's way, watch the board, exit, sit.
Usage: python live_game.py [game_type]"""
import json, sys, time
import httpx

G = "http://127.0.0.1:8770"
c = httpx.Client(timeout=15)
game = int(sys.argv[1]) if len(sys.argv) > 1 else 16


def drive():
    return c.get(G + "/api/drive").json()


def sched():
    s = c.get(G + "/api/state").json()["streams"]
    return {"sched": {k: (s["status/scheduler/status"]["value"] or {}).get(k) for k in ("currentMode", "subMode")},
            "board": {k: (s.get("status/game/status", {}).get("value") or {}).get(k) for k in ("gameType", "state", "sessionId")}}


def hold(seconds):
    t_end = time.monotonic() + seconds
    while time.monotonic() < t_end:
        c.post(G + "/api/drive/input", json={})
        time.sleep(0.1)


try:
    c.post(G + "/api/drive/engage")
    time.sleep(0.4)
    print("arm", c.post(G + "/api/drive/arm", json={"confirm": "drive", "cap": 0.5}).json().get("state"), flush=True)
    t_end = time.monotonic() + 10
    while time.monotonic() < t_end and drive().get("robot_state") != 3:
        hold(0.2)
    hold(1.5)
    print("before", sched(), flush=True)
    r = c.post(G + "/api/games/start", json={"game": game})
    print("start", r.status_code, json.dumps(r.json())[:300], flush=True)
    for _ in range(6):
        hold(1.0)
        print("  ", sched(), flush=True)
    r = c.post(G + "/api/games/exit", json={})
    print("exit", r.status_code, json.dumps(r.json())[:200], flush=True)
    hold(2.0)
    print("after", sched(), flush=True)
finally:
    print("disarm", c.post(G + "/api/drive/disarm").json().get("state"), flush=True)
    t_end = time.monotonic() + 8
    while time.monotonic() < t_end and drive().get("robot_state") not in (0,):
        c.post(G + "/api/drive/engage")
        time.sleep(0.3)
