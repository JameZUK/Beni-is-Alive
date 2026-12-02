"""End-to-end: gateway in sim mode (uvicorn, real HTTP) + beni-mcp over stdio + an MCP client session."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _start_gateway(port):
    env = dict(os.environ, BENI_GATEWAY_MODE="sim", BENI_GATEWAY_PORT=str(port), BENI_WEB_DIST="/nonexistent")
    p = subprocess.Popen([sys.executable, "-m", "server"], cwd=HERE, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            if httpx.get("http://127.0.0.1:%d/api/device" % port, timeout=1).json().get("firmware"):
                return p
        except Exception:
            pass
        time.sleep(0.1)
    p.kill()
    raise AssertionError("gateway did not start")


async def _session(port):
    params = StdioServerParameters(command=sys.executable, args=["-m", "beni_mcp"], cwd=HERE,
                                   env=dict(os.environ, BENI_GATEWAY_URL="http://127.0.0.1:%d" % port))
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name: t for t in (await s.list_tools()).tools}
            assert {"beni_status", "beni_device_info", "beni_query", "beni_command", "beni_stream"} <= set(tools)
            assert tools["beni_query"].annotations.read_only_hint is True
            assert tools["beni_command"].annotations.destructive_hint is True
            st = await s.call_tool("beni_status", {})
            body = json.loads(st.content[0].text)
            assert body["link"]["state"] == "ready"
            dev = json.loads((await s.call_tool("beni_device_info", {})).content[0].text)
            assert dev["firmware"] == "26.10.28.4"
            q = json.loads((await s.call_tool("beni_query", {"path": "security/core_board_sn"})).content[0].text)
            assert q["ok"]
            refused = json.loads((await s.call_tool("beni_query", {"path": "camera/record"})).content[0].text)
            assert not refused["ok"]
            danger = json.loads((await s.call_tool("beni_command", {"path": "system/factory_reset"})).content[0].text)
            assert not danger["ok"] and danger["status"] == 409
            look = await s.call_tool("beni_look", {"width": 320})
            kinds = [c.type for c in look.content]
            assert "image" in kinds, kinds                     # Claude gets an actual image block
            img = next(c for c in look.content if c.type == "image")
            assert img.mime_type == "image/jpeg" and len(img.data) > 100      # MCP SDK 2.x: snake_case
            assert any("SIMULATOR" in getattr(c, "text", "") for c in look.content)
            rec = json.loads((await s.call_tool("beni_record", {"action": "start"})).content[0].text)
            assert rec["ok"] and rec["sent"]["action"] == 1 and rec["meaning"]["labels"]["state"].startswith("recording")
            stop = json.loads((await s.call_tool("beni_record", {"action": "stop"})).content[0].text)
            assert stop["ok"] and stop["sent"]["action"] == 2
            # follow-me runs the app's two-step sequence on the live robot only (beni/follow.py)
            trk = json.loads((await s.call_tool("beni_track", {"action": "start", "mode": "spotlight", "target_id": 3})).content[0].text)
            assert trk["ok"] is False and "simulator" in trk["error"]
            bad = json.loads((await s.call_tool("beni_track", {"action": "dance"})).content[0].text)
            assert not bad["ok"]
            horn = json.loads((await s.call_tool("beni_horn", {})).content[0].text)
            assert horn["ok"] and horn["sent"] == {"soundEffectId": 0}
            res = await s.list_resources()
            assert any(str(x.uri) == "beni://device" for x in res.resources)
            prompts = await s.list_prompts()
            assert any(p.name == "beni_debug_session" for p in prompts.prompts)


def test_mcp_over_stdio_against_sim_gateway():
    port = _free_port()
    gw = _start_gateway(port)
    try:
        asyncio.run(asyncio.wait_for(_session(port), 60))
    finally:
        gw.terminate(); gw.wait(10)
