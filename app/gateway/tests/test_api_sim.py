"""API contract tests against the built-in simulator (no Beni needed)."""
import time

from fastapi.testclient import TestClient

from server.app import create_app
from server.config import Config


def _client():
    cfg = Config()
    cfg.mode, cfg.web_dist = "sim", "/nonexistent"
    return TestClient(create_app(cfg))


def _wait_ready(c, secs=5):
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        if c.get("/api/link").json()["state"] == "ready" and c.get("/api/device").json().get("firmware"):
            return
        time.sleep(0.1)
    raise AssertionError("sim never became ready")


def test_health_link_device():
    with _client() as c:
        h = c.get("/api/health").json()
        assert h["ok"] and h["mode"] == "sim"
        _wait_ready(c)
        d = c.get("/api/device").json()
        assert d["firmware"] == "26.10.28.4"          # live Beni: get_version field 6 = 1a 0a 1c 04
        assert d["hardware"] == "0x3001"
        assert d["core_board_sn"] == "MZHXDXXXXXXXXXXX"
        assert d["activated"] is True
        assert d["crypto"]["batch_id"] == "lz100-PRE-20260601-001"
        res = {(m["resolution"], m["fps"]) for m in d["capabilities"]["video_modes"]}
        assert ("4K", 60) in res and ("3K", 30) in res


def test_commands_and_cmd():
    with _client() as c:
        _wait_ready(c)
        cmds = c.get("/api/commands").json()
        assert len(cmds) == 81                     # 79 native + led/ctrl_oneway + md_gateway/mqtt_endpoint_update
        by = {x["path"]: x for x in cmds}
        assert by["md_gateway/mqtt_endpoint_update"]["danger"] == "destructive"
        assert by["nm/wifi_connect"]["req_message"] == "NmWifiConnectReqData" and by["nm/wifi_connect"]["fields"]
        named = c.post("/api/cmd/common/get_version", json={}).json()["response"]
        assert named["retCode"] == 0 and named["firmwareVersion"] == "1a0a1c04"   # decoded by field name
        assert by["system/factory_reset"]["danger"] == "destructive"
        assert by["common/get_version"]["danger"] == "read"
        assert by["camera/record"]["danger"] == "control"
        r = c.post("/api/cmd/common/get_version", json={}).json()
        assert r["ok"] and r["response"]["_tags"]["6"] == "1a0a1c04"
        assert c.post("/api/cmd/system/factory_reset", json={}).status_code == 409
        ok = c.post("/api/cmd/system/factory_reset", json={"confirm": "system/factory_reset"}).json()
        assert ok["ok"]
        assert c.post("/api/cmd/nope/none", json={}).status_code == 404
        raw = c.post("/api/cmd/camera/pre_record_get", json={"data": {"1": 1}}).json()
        assert raw["ok"]


def test_state_events_messages_bundle():
    with _client() as c:
        _wait_ready(c)
        time.sleep(1.3)
        st = c.get("/api/state").json()["streams"]
        assert len(st) == 31
        assert st["status/pmu/osd_status"]["value"]["soc"] > 0          # Beni's real field name
        assert c.get("/api/state/status/pmu/osd_status").json()["count"] >= 1
        assert any(e["source"] == "link" for e in c.get("/api/events").json())
        assert c.get("/api/messages?limit=5").json()
        z = c.get("/api/debug/bundle")
        assert z.status_code == 200 and z.content[:2] == b"PK"
        cfgj = c.get("/api/config").json()
        assert "pair_file" not in cfgj


def test_websocket():
    with _client() as c:
        _wait_ready(c)
        with c.websocket_connect("/api/ws") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["mode"] == "sim"
            ws.send_json({"type": "subscribe", "channels": ["state"]})
            seen = set()
            for _ in range(80):
                m = ws.receive_json()
                seen.add(m["type"])
                if "state" in seen:
                    break
            assert "state" in seen
            ws.send_json({"type": "cmd", "id": "c1", "path": "common/get_version", "data": {}})
            for _ in range(200):
                m = ws.receive_json()
                if m["type"] == "cmd_result" and m["id"] == "c1":
                    assert m["data"]["ok"]
                    break
            else:
                raise AssertionError("no cmd_result")
            ws.send_json({"type": "cmd", "id": "c2", "path": "system/factory_reset", "data": {}})
            for _ in range(200):
                m = ws.receive_json()
                if m["type"] == "cmd_result" and m["id"] == "c2":
                    assert not m["data"]["ok"]
                    break


def test_drive_api_safety():
    with _client() as client:
        _wait_ready(client)
        st = client.get("/api/drive").json()
        assert st["state"] == "off"
        assert client.post("/api/drive/arm", json={}).status_code == 409          # no confirm
        client.post("/api/drive/engage")
        assert client.get("/api/drive").json()["state"] == "locked"
        assert client.post("/api/drive/input", json={"forward": 1}).status_code == 409   # not armed
        r = client.post("/api/drive/arm", json={"confirm": "drive", "cap": 0.2})
        assert st["mapping_confirmed"] and r.json()["state"] == "armed"
        assert client.post("/api/drive/input", json={"forward": 1}).json()["state"] == "armed"
        assert client.post("/api/drive/estop").json()["state"] == "paused"
        assert client.post("/api/drive/input", json={"forward": 1}).status_code == 409
        assert client.post("/api/drive/disarm").json()["state"] == "locked"
        assert client.post("/api/drive/stop").json()["state"] == "off"


def test_drive_gear_and_stunt_api():
    with _client() as client:
        _wait_ready(client)
        assert client.post("/api/drive/gear", json={"gear": "medium"}).json()["gear"] == 1
        assert client.post("/api/drive/gear", json={"gear": 9}).status_code == 400
        assert client.post("/api/drive/stunt", json={"action": "jump"}).status_code == 409   # no confirm
        r = client.post("/api/drive/stunt", json={"action": "jump", "confirm": "stunt"})
        assert r.status_code == 409                    # not standing
        client.post("/api/drive/stop")


def test_cross_site_requests_are_refused():
    import pytest
    from starlette.websockets import WebSocketDisconnect
    with _client() as c:
        assert c.post("/api/senses/test", json={"key": "t201"}, headers={"origin": "https://evil.int.example"}).status_code == 403
        assert c.post("/api/senses/test", json={"key": "t201"}, headers={"origin": "http://testserver"}).status_code == 200
        assert c.post("/api/senses/test", json={"key": "t201"}, headers={"origin": "http://localhost:5173"}).status_code == 200
        assert c.post("/api/senses/test", json={"key": "t201"}).status_code == 200        # not a browser
        assert c.get("/api/senses", headers={"origin": "https://evil.int.example"}).status_code == 200   # reads ok
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws", headers={"origin": "https://evil.int.example"}) as ws:
                ws.receive_json()
        with c.websocket_connect("/api/ws", headers={"origin": "http://testserver"}) as ws:
            assert ws.receive_json()["type"] == "hello"


def test_ws_pings_when_quiet(monkeypatch):
    import server.app as A
    monkeypatch.setattr(A, "WS_PING_S", 0.2)
    with _client() as c:
        with c.websocket_connect("/api/ws") as ws:
            assert ws.receive_json()["type"] == "hello"
            ws.send_json({"type": "unsubscribe", "channels": ["link", "events", "device"]})
            kinds = {ws.receive_json()["type"] for _ in range(4)}
            assert "ping" in kinds


def test_person_sit_ends_what_holds_beni_up():
    """The person's Sit stops the brain's turn and leaves a game / pet mission, or Beni can ignore the fold
    (left standing after a chat or a game, user report 2026-11-22)."""
    calls = []

    class FakeBrain:
        def stop(self, why):
            calls.append(("brain.stop", why))
            return {"stopped": True}

    class FakeGames:
        active = 17

        async def exit(self):
            calls.append(("games.exit",))

        async def _mission(self, mid, sub, timeout_ms=5000):
            calls.append(("mission", mid, sub))

    cfg = Config()
    cfg.mode, cfg.web_dist = "sim", "/nonexistent"
    app = create_app(cfg)
    with TestClient(app) as c:
        _wait_ready(c)
        link = app.state.link
        link.brain, link.games = FakeBrain(), FakeGames()
        assert c.post("/api/drive/disarm").json()["state"] == "locked"
        for _ in range(20):                       # the mission is left in the background
            if ("games.exit",) in calls:
                break
            time.sleep(0.05)
        assert ("brain.stop", "Sit pressed") in calls and ("games.exit",) in calls
        calls.clear()
        link.games.active = None                  # Beni's own pet mission (the dock run): back to camera Manual
        link.streams["status/scheduler/status"].value = {"currentMode": 3, "subMode": 2}
        c.post("/api/drive/disarm")
        for _ in range(20):
            if ("mission", 1, 0) in calls:
                break
            time.sleep(0.05)
        assert ("mission", 1, 0) in calls


def test_reconnect_lease_one_phone_at_a_time():
    """'Reconnect Beni with this phone': only one phone at a time; the same phone may claim again."""
    cfg = Config()
    cfg.mode, cfg.web_dist = "sim", "/nonexistent"
    app = create_app(cfg)
    with TestClient(app) as c:
        link = app.state.link
        link.state = "connecting"                  # Beni away (the lease ends by itself once it's back)
        assert c.get("/api/onboard/reconnect").json() == {"busy": False}
        assert c.post("/api/onboard/reconnect/claim", json={}).status_code == 400
        assert c.post("/api/onboard/reconnect/claim", json={"client": "a", "name": "Pixel"}).status_code == 200
        r = c.post("/api/onboard/reconnect/claim", json={"client": "b", "name": "iPhone"})
        assert r.status_code == 409 and "Pixel" in r.json()["detail"]
        assert c.post("/api/onboard/reconnect/claim", json={"client": "a"}).status_code == 200   # same phone: fine
        st = c.get("/api/onboard/reconnect").json()
        assert st["busy"] and st["name"] == "Pixel" and 0 < st["left_s"] <= 120   # a re-claim keeps the name
        c.post("/api/onboard/reconnect/release", json={"client": "b"})   # not theirs: no effect
        assert c.get("/api/onboard/reconnect").json()["busy"]
        c.post("/api/onboard/reconnect/release", json={"client": "a"})
        assert c.get("/api/onboard/reconnect").json() == {"busy": False}
        c.post("/api/onboard/reconnect/claim", json={"client": "b", "name": "iPhone"})
        link.state = "ready"                       # Beni is back: the lease is over
        assert c.get("/api/onboard/reconnect").json() == {"busy": False}


def test_faults_answer_in_the_simulator():
    """The web app polls /api/faults; the simulator had no fault tracker (a 500 every poll in demo mode)."""
    with _client() as c:
        r = c.get("/api/faults")
        assert r.status_code == 200
