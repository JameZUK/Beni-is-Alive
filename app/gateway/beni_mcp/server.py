"""beni-mcp: Model Context Protocol server for the Beni robot, built on the gateway API.

It never talks to Beni directly — every call goes through beni-gateway (docs/api_contract.md), so
the gateway's safety rules apply (destructive commands need `confirm` = the command path).

Run (stdio, for Claude Code on dev):   python -m beni_mcp
Run (Streamable HTTP on the LAN):       python -m beni_mcp --http --host 127.0.0.1 --port 8771
Gateway URL: BENI_GATEWAY_URL (default http://127.0.0.1:8770).

Tools are added as each Beni capability is reverse-engineered (look/listen/say/move come later);
only working tools are exposed.
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import time
from typing import Any

import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations

GATEWAY = os.environ.get("BENI_GATEWAY_URL", "http://127.0.0.1:8770").rstrip("/")
KEY_STREAMS = ["status/pmu/osd_status", "status/robot/status", "status/camera/status",
               "status/storage/status", "status/tracking/status", "status/rc/fsm_state"]

INSTRUCTIONS = """\
You are connected to Beni, a small camera robot (Mondo Robotics), through a local gateway.
- Start with beni_status to see whether the link is up and what Beni is doing.
- beni_device_info gives firmware, serials and the camera's video modes.
- beni_look returns a photo from Beni's camera (the newest video frame) — use it to see the scene.
- beni_record / beni_track / beni_horn / beni_pre_record / beni_intercom are purpose-built controls;
  their replies include a `meaning` (ok, or the app's own error text). Their values come from static
  analysis of the official app and have not all been confirmed on the robot yet — check the reply.
- beni_list_commands shows all 81 commands with their danger level (read / control / destructive).
- Use beni_query for read-only commands; it refuses anything else.
- beni_command runs any command. Destructive ones (factory reset, OTA, Wi-Fi changes, deactivation,
  storage operations) are refused by the gateway unless `confirm` equals the command path — only
  send that after the human has explicitly agreed in this conversation.
- Beni silently drops requests it cannot parse; a timeout usually means the request layout is wrong.
- Command data can be given by field name (once the schema is known) or by protobuf tag number
  ({"1": 5, "2": "hex:00ff"}), or as raw_hex.
"""

RO = ToolAnnotations(title=None, read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                     open_world_hint=False)

server = MCPServer("beni", title="Beni robot", instructions=INSTRUCTIONS, version="0.1.0")


async def _get(path: str, **params) -> Any:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(GATEWAY + path, params=params or None)
        r.raise_for_status()
        return r.json()


async def _post(path: str, body: dict) -> Any:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(GATEWAY + path, json=body)
        if r.status_code in (400, 404, 409, 503):
            return {"ok": False, "error": r.json().get("detail", r.text), "status": r.status_code}
        r.raise_for_status()
        return r.json()


def _summ(value: Any) -> Any:
    """Drop the raw tag tree when named fields exist, to keep tool output compact."""
    if isinstance(value, dict) and any(not k.startswith("_") for k in value):
        return {k: v for k, v in value.items() if k != "_tags"}
    return value


@server.tool(name="beni_status", annotations=RO,
             description="Link state to Beni plus the latest battery, robot, camera, storage, tracking and "
                         "remote-control status. Call this first.")
async def beni_status() -> dict:
    link = await _get("/api/link")
    state = (await _get("/api/state"))["streams"]
    return {
        "link": {k: link.get(k) for k in ("state", "since", "target", "error")},
        "rates_kbps": {k: link.get("ucp", {}).get(k) for k in ("rx_kbps", "tx_kbps", "video_kbps")},
        "streams": {k: {"value": _summ(state[k]["value"]), "age_ms": None if not state[k]["ts"] else int(time.time() * 1000) - state[k]["ts"],
                        "count": state[k]["count"]} for k in KEY_STREAMS if k in state},
    }


@server.tool(name="beni_look", annotations=RO,
             description="Take a photo with Beni's camera: the newest frame of its live video, as a JPEG. "
                         "width (160-1920, default 1024) bounds the size and token cost; mode 'latest' (default) "
                         "or 'key' (cheaper, up to ~1 s old). Fails if Beni isn't streaming video.")
async def beni_look(width: int = 1024, mode: str = "latest") -> list:
    width = max(160, min(int(width), 1920))
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(GATEWAY + "/api/snapshot.jpg", params={"width": width, "mode": mode})
    if r.status_code != 200:
        detail = r.json().get("detail", r.text) if r.headers.get("content-type", "").startswith("application/json") else r.text
        return ["No frame available: %s" % detail]
    caption = "Frame from Beni's camera (mode=%s, age %s ms%s)." % (
        r.headers.get("X-Beni-Mode"), r.headers.get("X-Beni-Age-Ms"),
        ", SIMULATOR test card - not a real camera" if r.headers.get("X-Beni-Mode") == "sim" else "")
    return [Image(data=r.content, format="jpeg"), caption]


@server.tool(name="beni_device_info", annotations=RO,
             description="Beni's dossier: serial numbers, firmware/hardware versions, activation state, "
                         "network address and the camera's video modes (resolution, fps, orientation).")
async def beni_device_info() -> dict:
    d = await _get("/api/device")
    return {k: v for k, v in d.items() if k != "raw"}


@server.tool(name="beni_list_commands", annotations=RO,
             description="List Beni's commands with reply topic, timeout, danger level and known request fields. "
                         "Optional filters: group (e.g. 'camera', 'tracking', 'nm') and danger "
                         "('read', 'control', 'destructive').")
async def beni_list_commands(group: str | None = None, danger: str | None = None) -> list[dict]:
    cmds = await _get("/api/commands")
    out = []
    for c in cmds:
        if group and not c["path"].startswith(group + "/"):
            continue
        if danger and c["danger"] != danger:
            continue
        out.append({k: c.get(k) for k in ("path", "danger", "timeout_ms", "req_message", "rsp_message", "fields")})
    return out


@server.tool(name="beni_query", annotations=RO,
             description="Run a READ-ONLY Beni command (danger level 'read', e.g. common/get_version, "
                         "security/device_activation_state, capability/hardware_snapshot) and return the "
                         "decoded reply. Refuses control or destructive commands.")
async def beni_query(path: str, data: dict | None = None) -> dict:
    cmds = {c["path"]: c for c in await _get("/api/commands")}
    c = cmds.get(path)
    if c is None:
        return {"ok": False, "error": "unknown command %s" % path}
    if c["danger"] != "read":
        return {"ok": False, "error": "%s is a %s command; use beni_command" % (path, c["danger"])}
    g, n = path.split("/", 1)
    res = await _post("/api/cmd/%s/%s" % (g, n), {"data": data or {}})
    if res.get("ok"):
        res["response"] = _summ(res.get("response"))
        res.pop("response_raw_hex", None)
    return res


@server.tool(name="beni_command",
             annotations=ToolAnnotations(title=None, read_only_hint=False, destructive_hint=True,
                                         idempotent_hint=False, open_world_hint=False),
             description="Run ANY Beni command (control or destructive). data: fields by name or by protobuf "
                         "tag number; raw_hex: exact request bytes instead. Destructive commands need "
                         "confirm=<path> and must only be sent after the human explicitly agreed.")
async def beni_command(path: str, data: dict | None = None, raw_hex: str | None = None,
                       confirm: str | None = None, timeout_ms: int | None = None) -> dict:
    if "/" not in path:
        return {"ok": False, "error": "path must be group/name"}
    g, n = path.split("/", 1)
    body: dict = {"data": data or {}}
    if raw_hex:
        body["raw_hex"] = raw_hex
    if confirm:
        body["confirm"] = confirm
    if timeout_ms:
        body["timeout_ms"] = timeout_ms
    res = await _post("/api/cmd/%s/%s" % (g, n), body)
    if res.get("ok"):
        res["response"] = _summ(res.get("response"))
    return res


# ---------------------------------------------------------------- purpose-built tools
# Values from the app's own code (docs/command_semantics.md) — static analysis, not yet tested live.
CTRL = ToolAnnotations(title=None, read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                       open_world_hint=False)
_rid = itertools.count()


async def _run(path: str, data: dict) -> dict:
    g, n = path.split("/", 1)
    res = await _post("/api/cmd/%s/%s" % (g, n), {"data": data})
    if not res.get("ok"):
        return {"ok": False, "command": path, "sent": data, "error": res.get("error")}
    rsp = res.get("response") or {}
    named = {k: v for k, v in rsp.items() if not k.startswith("_")}
    meaning = rsp.get("_meaning") or {}
    return {"ok": meaning.get("status", "ok") == "ok", "command": path, "sent": data, "reply": named,
            "meaning": meaning, "latency_ms": res.get("latency_ms")}


@server.tool(name="beni_record", annotations=CTRL,
             description="Start or stop video recording on Beni (camera/record: action 1 start / 2 stop). "
                         "Check beni_status first: storage and current recording state. The reply's meaning "
                         "explains failures such as no storage space or camera busy.")
async def beni_record(action: str) -> dict:
    a = {"start": 1, "stop": 2}.get(action.lower())
    if a is None:
        return {"ok": False, "error": "action must be 'start' or 'stop'"}
    rid = ((time.time_ns() // 1000) << 4) | (next(_rid) & 0xF)        # app: native time << 4 | counter
    return await _run("camera/record", {"action": a, "requestId": rid})


@server.tool(name="beni_track", annotations=CTRL,
             description="Follow-me, the official app's way. action 'start' with mode 'spotlight' (the head locks "
                         "on the target, Beni stays put), 'tail' or 'parallel' (Beni drives after the target; it "
                         "must be standing: beni_body('stand') first). target_id from "
                         "beni_stream('data/tracking/target_data') targets[].id; omit it to use the current or the "
                         "largest target. action 'stop' ends following and cancels tracking.")
async def beni_track(action: str, mode: str = "spotlight", target_id: int | None = None) -> dict:
    a = action.lower()
    if a == "stop":
        return await _post("/api/follow/stop", {})
    if a != "start":
        return {"ok": False, "error": "action must be 'start' or 'stop'"}
    body = {"mode": mode}
    if target_id is not None:
        body["target_id"] = int(target_id)
    return await _post("/api/follow/start", body)


@server.tool(name="beni_horn", annotations=CTRL,
             description="Play Beni's horn sound (speaker/play soundEffectId 0 — the only effect the app uses).")
async def beni_horn() -> dict:
    return await _run("speaker/play", {"soundEffectId": 0})


@server.tool(name="beni_pre_record", annotations=CTRL,
             description="Turn pre-recording on/off (camera/pre_record_set): Beni keeps the last duration_s "
                         "seconds (1..300) before a recording starts.")
async def beni_pre_record(enabled: bool, duration_s: int = 15) -> dict:
    if not 1 <= duration_s <= 300:
        return {"ok": False, "error": "duration_s must be 1..300"}
    return await _run("camera/pre_record_set", {"enabled": 1 if enabled else 0, "durationS": duration_s})


@server.tool(name="beni_intercom", annotations=CTRL,
             description="Start or stop Beni's intercom/talk-back audio session (audio/op operationType 0 start, "
                         "1 stop). Starting it makes Beni stream its microphone audio (Opus 48 kHz mono; "
                         "confirmed live 2026-11-17).")
async def beni_intercom(action: str) -> dict:
    op = {"start": 0, "stop": 1}.get(action.lower())
    if op is None:
        return {"ok": False, "error": "action must be 'start' or 'stop'"}
    return await _run("audio/op", {"operationType": op})


MCP_CLIENT = "mcp"          # drive-session owner id: the gateway refuses other clients' stick input


async def _robot_now() -> dict | None:
    try:
        r = (await _get("/api/state/status/robot/status")).get("value") or {}
        sch = (await _get("/api/state/status/scheduler/status")).get("value") or {}
    except httpx.HTTPError:
        return None
    return {**{k: r.get(k) for k in ("robotState", "velocity", "tripOdomDis", "obstacleDis", "height")},
            **{k: sch.get(k) for k in ("isLocked", "isPaused", "currentMode")}}


@server.tool(name="beni_body",
             annotations=ToolAnnotations(title=None, read_only_hint=False, destructive_hint=True,
                                         idempotent_hint=False, open_world_hint=True),
             description="Beni's body: 'stand' (stand up and accept driving), 'sit' (fold down), 'estop' "
                         "(emergency stop: halt, stay standing), 'resume' (leave e-stop). 'stand' and 'resume' "
                         "make Beni physically move: only after the human has agreed in this conversation and "
                         "said someone is watching and Beni is off the charger with space around it; pass "
                         "confirm='drive'. gear: low/medium/high (speed gear while standing). Beni folds by itself "
                         "10 s after the last drive command.")
async def beni_body(action: str, cap: float = 1.0, gear: str = "low", confirm: str = "") -> dict:
    action = action.lower()
    if action in ("stand", "resume"):
        if confirm != "drive":
            return {"ok": False, "error": "Beni will stand up / move: ask the human, then pass confirm='drive'"}
        g = await _post("/api/drive/gear", {"gear": gear})
        if g.get("ok") is False:
            return g
        r = await _post("/api/drive/engage", {})
        if r.get("ok") is False:
            return r
        r = await _post("/api/drive/arm", {"confirm": "drive", "cap": cap, "client": MCP_CLIENT})
        if r.get("ok") is False:
            return r
        for _ in range(30):                                 # robotState 3 = active (standing) [I]
            await asyncio.sleep(0.2)
            await _post("/api/drive/input", {"client": MCP_CLIENT})   # keep the auto-fold timer happy
            rob = await _robot_now()
            if rob and rob.get("robotState") == 3:
                break
        return {"ok": True, "drive": (await _get("/api/drive"))["state"], "robot": await _robot_now()}
    if action == "sit":
        await _post("/api/drive/disarm", {})
    elif action == "estop":
        await _post("/api/drive/estop", {})
    else:
        return {"ok": False, "error": "action must be stand, sit, estop or resume"}
    await asyncio.sleep(1.0)
    return {"ok": True, "drive": (await _get("/api/drive"))["state"], "robot": await _robot_now()}


@server.tool(name="beni_stunt",
             annotations=ToolAnnotations(title=None, read_only_hint=False, destructive_hint=True,
                                         idempotent_hint=False, open_world_hint=True),
             description="Make a STANDING Beni jump or flip: action 'jump', 'flip_forward', 'flip_backward', "
                         "'flip_left' or 'flip_right' (flip directions follow the app's enum order and are not yet "
                         "seen live). Needs beni_body('stand') first and plenty of clear space; only after the "
                         "human has agreed in this conversation. Pass confirm='stunt'.")
async def beni_stunt(action: str, confirm: str = "") -> dict:
    if confirm != "stunt":
        return {"ok": False, "error": "Beni will jump/flip: ask the human, then pass confirm='stunt'"}
    r = await _post("/api/drive/stunt", {"action": action, "confirm": "stunt", "client": MCP_CLIENT})
    if r.get("ok") is False:
        return r
    await asyncio.sleep(1.5)
    return {"ok": True, "action": action, "robot": await _robot_now()}


@server.tool(name="beni_drive",
             annotations=ToolAnnotations(title=None, read_only_hint=False, destructive_hint=True,
                                         idempotent_hint=False, open_world_hint=True),
             description="PHYSICALLY MOVE Beni for a short burst, then centre the sticks (it stops and keeps "
                         "standing). Needs beni_body('stand') first. forward/turn/pan/pitch are -1..1 as a "
                         "fraction of full stick (top speed is the gear); seconds 0.1..2.0. forward = drive stick Y, "
                         "turn = drive stick X, pan/pitch = camera. Turn/pan/pitch directions are not yet "
                         "verified on the robot. Look first (beni_look) and check obstacleDis. Pass confirm='drive'.")
async def beni_drive(forward: float = 0.0, turn: float = 0.0, pan: float = 0.0, pitch: float = 0.0,
                     seconds: float = 0.5, confirm: str = "") -> dict:
    if confirm != "drive":
        return {"ok": False, "error": "Beni will move: ask the human, then pass confirm='drive'"}
    st = await _get("/api/drive")
    if st["state"] != "armed":
        return {"ok": False, "error": "not standing/armed (state %s): call beni_body('stand') first" % st["state"]}
    if st.get("owner") != MCP_CLIENT:
        return {"ok": False, "error": "someone else is driving Beni (owner %s)" % st.get("owner")}
    seconds = max(0.1, min(2.0, float(seconds)))
    axes = {k: max(-1.0, min(1.0, float(v))) for k, v in
            (("forward", forward), ("turn", turn), ("pan", pan), ("pitch", pitch))}
    before = await _robot_now()
    try:
        loop = asyncio.get_running_loop()
        t_end = loop.time() + seconds
        async with httpx.AsyncClient(timeout=1) as c:
            while loop.time() < t_end:                      # 25 Hz, inside the gateway's 100 ms dead-man
                r = await c.post(GATEWAY + "/api/drive/input", json={"client": MCP_CLIENT, **axes})
                if r.status_code != 200:
                    return {"ok": False, "error": r.json().get("detail"), "robot": await _robot_now()}
                await asyncio.sleep(0.04)
    finally:
        await _post("/api/drive/input", {"client": MCP_CLIENT, "forward": 0.0, "turn": 0.0, "pan": 0.0,
                                         "pitch": 0.0})
    await asyncio.sleep(0.5)
    return {"ok": True, "sent": {**axes, "seconds": seconds, "cap": st.get("cap")},
            "robot_before": before, "robot_after": await _robot_now()}


@server.tool(name="beni_sound", annotations=CTRL,
             description="Make Beni make a sound. effect 0 = horn, 1 = Beni's second built-in effect "
                         "(speaker/play; those are the only two it has), or name = one of happy, sad, curious, "
                         "hello, excited, alert, sleepy, uh-oh (synthesized on the gateway and played through "
                         "Beni's speaker via the talk-back path).")
async def beni_sound(name: str = "", effect: int | None = None) -> dict:
    body = {"effect": int(effect)} if effect is not None else {"name": name}
    return await _post("/api/audio/sound", body)


@server.tool(name="beni_stream", annotations=RO,
             description="Latest value of one of Beni's status/data streams, e.g. 'status/pmu/osd_status' "
                         "(battery) or 'data/tracking/target_data'. Use beni_list_streams for all keys.")
async def beni_stream(key: str) -> dict:
    try:
        s = await _get("/api/state/" + key)
    except httpx.HTTPStatusError:
        return {"ok": False, "error": "unknown stream %s" % key}
    return {"key": key, "value": _summ(s.get("value")), "count": s.get("count"), "rate_hz": s.get("rate_hz"),
            "ts": s.get("ts")}


@server.tool(name="beni_list_streams", annotations=RO,
             description="All status/data stream keys Beni publishes, with message counts and rates.")
async def beni_list_streams() -> list[dict]:
    st = (await _get("/api/state"))["streams"]
    return [{"key": k, "count": v["count"], "rate_hz": v["rate_hz"]} for k, v in sorted(st.items())]


@server.tool(name="beni_events", annotations=RO,
             description="Recent gateway events (link changes, errors, device refreshes), newest last.")
async def beni_events(limit: int = 30) -> list[dict]:
    return await _get("/api/events", limit=max(1, min(limit, 200)))


@server.tool(name="beni_reconnect",
             annotations=ToolAnnotations(title=None, read_only_hint=False, destructive_hint=False,
                                         idempotent_hint=True, open_world_hint=False),
             description="Drop and re-establish the gateway's encrypted session to Beni.")
async def beni_reconnect() -> dict:
    return await _post("/api/link/reconnect", {})


@server.resource("beni://status", name="status", mime_type="application/json",
                 description="Link state and key status streams")
async def res_status() -> str:
    return json.dumps(await beni_status(), indent=1, default=str)


@server.resource("beni://device", name="device", mime_type="application/json",
                 description="Device dossier")
async def res_device() -> str:
    return json.dumps(await beni_device_info(), indent=1, default=str)


@server.resource("beni://commands", name="commands", mime_type="application/json",
                 description="All commands with danger levels and known fields")
async def res_commands() -> str:
    return json.dumps(await beni_list_commands(), indent=1, default=str)


@server.prompt(name="beni_debug_session", title="Investigate a Beni command",
               description="Guide for safely working out a Beni command's request format.")
def beni_debug_session(path: str = "") -> str:
    return (
        "Help me work out Beni's command %s. First call beni_status and beni_list_commands for its group. "
        "Prefer read-only commands. For a new request layout, send the smallest plausible request; Beni "
        "silently drops what it cannot parse, so a timeout means 'wrong layout', not 'refused'. Never send "
        "destructive commands without asking me first." % (path or "(choose one)")
    )


def main():
    ap = argparse.ArgumentParser(description="Beni MCP server")
    ap.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8771)
    a = ap.parse_args()
    if a.http:
        server.run("streamable-http", host=a.host, port=a.port, streamable_http_path="/mcp")
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
