"""Beni gateway HTTP + WebSocket API (contract: docs/api_contract.md)."""
from __future__ import annotations

import asyncio
import hmac
import math
import io
import json
import os
import time
import zipfile
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response

from beni import __version__, catalog, codec
from beni.drive import DriveError
from beni.link import BeniLink, LinkConfig, now_ms
from beni.sim import SimLink
from server.config import Config

WS_TYPES = {"link": "link", "state": "state", "events": "event", "messages": "message", "device": "device",
            "drive": "drive", "senses": "sense"}


class Hub:
    """Fan-out of gateway events to WebSocket clients, per subscribed channel."""

    def __init__(self):
        self.clients: dict[WebSocket, tuple[set[str], asyncio.Queue]] = {}

    def publish(self, channel: str, data: dict):
        t = WS_TYPES.get(channel, channel)
        if channel == "state":
            msg = {"type": "state", "key": data["key"], "data": data["data"]}
        else:
            msg = {"type": t, "data": data}
        for chans, q in list(self.clients.values()):
            if channel in chans:
                if q.qsize() > 500:          # slow client: drop debug firehose first
                    if channel == "messages":
                        continue
                if q.qsize() > 2000:         # far behind (or gone): drop the oldest, never grow without bound
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(msg)


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
WS_PING_S = 5.0                                          # /api/ws: a ping after this long without a message
MAX_TRANSCODES = 2                                       # H.264 copies of recordings made at once
LOCAL_ORIGINS = {"localhost", "127.0.0.1", "::1"}       # the dev server (vite proxies with changeOrigin)


def _host_only(h: str | None) -> str:
    h = (h or "").strip().lower()
    if h.startswith("["):                                # [ipv6]:port
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def origin_ok(headers: dict) -> bool:
    """A browser request that changes something (or opens a WebSocket) must come from the app's own page:
    Origin's host = the Host it was sent to. The login cookie is otherwise the only credential, and another
    site in the same home domain could drive Beni or factory-reset it with it. No Origin = not a browser
    (scripts, the MCP server): allowed, they still have to get past the login in nginx."""
    origin = headers.get("origin")
    if origin is None:
        return True
    from urllib.parse import urlsplit
    o = (urlsplit(origin).hostname or "").lower()
    if not o:
        return False                                     # "null": a sandboxed frame or a file
    host = _host_only(headers.get("host") or headers.get("x-forwarded-host"))   # nginx sends Host: $http_host
    extra = {x.strip().lower() for x in os.environ.get("BENI_ALLOWED_ORIGINS", "").split(",") if x.strip()}
    return o == host or o in LOCAL_ORIGINS or o in extra


class OriginGuard:
    """ASGI middleware applying origin_ok to WebSockets and to non-GET requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        t = scope["type"]
        if t == "websocket" or (t == "http" and scope.get("method") not in SAFE_METHODS):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
            if not origin_ok(headers):
                if t == "websocket":
                    await receive()                      # websocket.connect, then refuse it
                    await send({"type": "websocket.close", "code": 4403})
                    return
                await JSONResponse({"detail": "cross-site request refused"}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


ACCESS_COOKIE = "beni_access"


class AccessToken:
    """ASGI middleware for the phone's away mode: the gateway then listens on 127.0.0.1, which every app on the
    phone can reach, so each request must carry the per-start token the Android app sets as a cookie in its
    WebView (or as an x-beni-access header from its own code). Not installed when no token is configured."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    def _ok(self, scope) -> bool:
        for k, v in scope.get("headers") or []:
            if k == b"cookie":
                for part in v.split(b";"):
                    name, _, val = part.strip().partition(b"=")
                    if name == ACCESS_COOKIE.encode() and hmac.compare_digest(val, self.token):
                        return True
            elif k == b"x-beni-access" and hmac.compare_digest(v.strip(), self.token):
                return True
        return False

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not self._ok(scope):
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 4401})
                return
            await JSONResponse({"detail": "not allowed"}, 401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or Config()
    hub = Hub()
    started = time.monotonic()
    if cfg.mode == "sim":
        link: Any = SimLink(hub.publish, cfg.beni_sn)
    else:
        link = BeniLink(LinkConfig(hosts=cfg.beni_hosts, port=cfg.beni_port, pair_file=cfg.pair_file,
                                   data_dir=cfg.data_dir), hub.publish)

    @asynccontextmanager
    async def lifespan(app):
        link.start()
        yield
        await link.stop()

    app = FastAPI(title="Beni gateway", version=__version__, lifespan=lifespan)
    app.add_middleware(OriginGuard)
    if cfg.access_token:
        app.add_middleware(AccessToken, token=cfg.access_token)
    app.state.link, app.state.hub, app.state.cfg = link, hub, cfg

    # ---------------------------------------------------------------- REST
    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__, "mode": link.mode, "uptime_s": round(time.monotonic() - started),
                "schema": codec.have_schema()}

    @app.get("/api/link")
    async def get_link():
        return link.status()

    @app.post("/api/link/reconnect")
    async def reconnect():
        await link.reconnect()
        return {"ok": True}

    @app.get("/api/device")
    async def device():
        return link.device

    @app.get("/api/state")
    async def state():
        return {"streams": link.state_snapshot()}

    @app.get("/api/state/{key:path}")
    async def state_key(key: str):
        s = link.state_snapshot().get(key)
        if s is None:
            raise HTTPException(404, "unknown stream %s" % key)
        return s

    @app.get("/api/schema")
    async def schema():
        reg = catalog.registry() or {}
        sem = catalog.semantics()
        return {"messages": reg.get("messages", {}), "enums": reg.get("enums", {}),
                "commands": {c["path"]: c for c in catalog.commands()}, "streams": catalog.streams(),
                "semantics": {k: sem.get(k) for k in ("legend", "conventions", "streams", "enum_tables",
                                                       "app_error_codes")} if sem else None,
                "extracted": bool(reg)}

    @app.get("/api/commands")
    async def commands():
        return catalog.commands()

    @app.post("/api/cmd/{group}/{name}")
    async def cmd(group: str, name: str, call: dict = Body(default={})):
        path = "%s/%s" % (group, name)
        info = catalog.command(path)
        if info is None:
            raise HTTPException(404, "unknown command %s" % path)
        if info["danger"] == "destructive" and call.get("confirm") != path:
            raise HTTPException(409, "destructive command: repeat the path in 'confirm' to proceed")
        try:
            data = codec.encode_request(path, call.get("data"), call.get("raw_hex"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        seq = None
        try:
            env = call.get("envelope")
            _, plain, latency = await (link.request(path, data, call.get("timeout_ms"), envelope=env) if env
                                       else link.request(path, data, call.get("timeout_ms")))
        except (ConnectionError, TimeoutError) as e:
            return {"ok": False, "path": path, "seq": seq, "error": str(e)}
        if not plain:                                   # one-way command: sent, no reply expected
            from beni.link import NO_ACK
            return {"ok": True, "path": path, "oneway": True, "latency_ms": round(latency, 1), "response": None,
                    **({"unconfirmed": True, "note": "Sent. Beni does not acknowledge this command, so it can't be confirmed."}
                       if path in NO_ACK else {})}
        resp = codec.decode_reply(path, plain)
        return {"ok": True, "path": path, "seq": resp.get("_seq"), "latency_ms": round(latency, 1),
                "response": resp,
                "response_raw_hex": codec.REDACTED if codec.is_secret_topic(path + "_rsp") else plain.hex()}

    # ---------------------------------------------------------------- drive (RC heartbeat; beni/drive.py)
    def _drive_status():
        st = link.drive.status()
        s = getattr(link, "settings", None)
        if s is not None:
            st["muted"] = s.muted()                    # Beni's speaker muted (manual toggle or auto while driving)
        link.publish("drive", st)
        return st

    @app.get("/api/drive")
    async def drive_status():
        return link.drive.status()

    @app.get("/api/drive/trace")
    async def drive_trace(seconds: float = 120):
        """Beni's body reports (10 Hz) next to the frame we were sending, for the last `seconds`."""
        tr = list(link.drive.trace)
        if tr:
            cut = tr[-1]["t"] - max(1.0, seconds)
            tr = [x for x in tr if x["t"] >= cut]
        return {"samples": tr}

    async def _auto_quiet(on: bool):
        """Mute/unmute Beni's speaker while it's being driven (the HMS error beep fires on bumps); best-effort."""
        s = getattr(link, "settings", None)
        if s is not None:
            try:
                await s.mute("drive", on)
            except Exception:  # noqa: BLE001
                pass

    @app.post("/api/drive/engage")
    async def drive_engage():
        """Control screen open: send idle locked frames. Repeat ~1/s; frames stop 5 s after the last call."""
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        link.drive.engage()
        return _drive_status()

    @app.post("/api/drive/arm")
    async def drive_arm(body: dict = Body(default={})):
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        if body.get("confirm") != "drive":
            raise HTTPException(409, "Beni stands up and can move: send {\"confirm\": \"drive\"} to arm")
        try:
            link.drive.arm(body.get("cap"), owner=body.get("client"))
        except DriveError as e:
            raise HTTPException(409, str(e))
        await _auto_quiet(True)                        # hush the error beep while driving (bumps fire it)
        return _drive_status()

    @app.post("/api/drive/input")
    async def drive_input(body: dict = Body(default={})):
        """Axes -1..1, e.g. {"forward": 0.5, "turn": 0}. Repeat at 10-50 Hz: input older than 300 ms is
        treated as centred, older than 2 s locks Beni again."""
        try:
            link.drive.update(owner=body.get("client"),
                              **{k: v for k, v in body.items() if isinstance(k, str) and k != "client"})
        except DriveError as e:
            raise HTTPException(409, str(e))
        return {"ok": True, "state": link.drive.state}

    @app.post("/api/drive/gear")
    async def drive_gear(body: dict = Body(default={})):
        """{"gear": "low"|"medium"|"high" or 0..2}: max_speed while standing (folded frames always use 0)."""
        try:
            link.drive.set_gear(body.get("gear"))
        except DriveError as e:
            raise HTTPException(400, str(e))
        return _drive_status()

    @app.post("/api/drive/avoidance")
    async def drive_avoidance(body: dict = Body(default={})):
        """{"on": bool}: Beni's obstacle avoidance while driving. Off = nudge mode (drives with nav_flag 0, so
        Beni won't brake for things and can gently push them, like a ball). Resets to on when Beni sits/stops."""
        on = bool(body.get("on", True))
        link.drive.set_avoidance(on)
        return _drive_status()

    @app.post("/api/drive/takeover")
    async def drive_takeover(body: dict = Body(default={})):
        """{"client": id}: take the drive from whoever has it (the brain, a script, another device)."""
        try:
            link.drive.takeover(str(body.get("client") or "app"))
        except DriveError as e:
            raise HTTPException(409, str(e))
        b = getattr(link, "brain", None)
        if b is not None and b.lock.locked():
            b.abort()                              # end the brain's current move/dance/follow promptly
        return _drive_status()

    @app.post("/api/drive/height")
    async def drive_height(body: dict = Body(default={})):
        """{"cm": 8..15} or {"raw": 4..31}: Beni's stand height while standing (16 raw = 11.1 cm, the default)."""
        try:
            if body.get("cm") is not None:
                cm = float(body["cm"])
                if not math.isfinite(cm):
                    raise ValueError("cm must be a number")
                link.drive.set_height(meters=cm / 100)
            else:
                link.drive.set_height(raw=int(body.get("raw", 16)))
        except (TypeError, ValueError, OverflowError) as e:
            raise HTTPException(400, str(e))
        return _drive_status()

    @app.post("/api/drive/look")
    async def drive_look(body: dict = Body(default={})):
        """{"head_deg": -180..180}: turn the head while Beni is folded (+ = right of the body; only the head
        moves). Re-send at least every 0.5 s to hold it; it recentres after that. Standing: use the head axis
        of /api/drive/input."""
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            deg = float(body.get("head_deg", 0.0))
            if link.drive.state == "off":
                link.drive.engage()
            link.drive.look(deg / 180.0)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))
        except DriveError as e:
            raise HTTPException(409, str(e))
        return _drive_status()

    @app.post("/api/drive/stunt")
    async def drive_stunt(body: dict = Body(default={})):
        """{"action": "jump"|"flip_forward"|"flip_backward"|"flip_left"|"flip_right", "confirm": "stunt"}.
        One-shot, only while standing; flip directions per the app's enum order (not yet seen live)."""
        if body.get("confirm") != "stunt":
            raise HTTPException(409, "Beni will jump/flip: send {\"confirm\": \"stunt\"}")
        try:
            link.drive.stunt(str(body.get("action")), owner=body.get("client"))
        except DriveError as e:
            raise HTTPException(409, str(e))
        return _drive_status()

    sit_tasks: set = set()

    def _sit_note(msg: str):
        ev = getattr(link, "_event", None)
        if ev is not None:
            ev("warn", "drive", msg)

    async def _leave_missions(game_running: bool):
        """Back to the camera mission (Manual), so a game or Beni's own pet / dock mission doesn't hold it up
        against the fold. A game is left the app's way (pause, then the camera mission)."""
        games = getattr(link, "games", None)
        if games is None:
            return
        try:
            if game_running:
                await games.exit()
            else:
                await games._mission(1, 0, timeout_ms=2000)
        except Exception as e:  # noqa: BLE001 - the fold frames are going out anyway
            _sit_note("Sit: couldn't leave the mission (%s)" % e)

    def _end_whatever_holds_beni_up():
        """The person's Sit ends whatever else is keeping Beni up, or Beni can ignore the fold: the brain's
        turn (a dance, a drive, the dock run) and a game or pet mission (user report 2026-11-22: left
        standing after a chat or a game). Only for the person's Sit; the brain's own sit-down doesn't
        stop its own turn."""
        b = getattr(link, "brain", None)
        if b is not None:
            try:
                b.stop("Sit pressed")
            except Exception as e:  # noqa: BLE001
                _sit_note("Sit: couldn't stop the brain (%s)" % e)
        st = link.streams.get("status/scheduler/status")
        mode = (st.value or {}).get("currentMode") if st is not None and isinstance(st.value, dict) else None
        games = getattr(link, "games", None)
        game_running = bool(games is not None and getattr(games, "active", None)) or mode == 2
        if game_running or mode == 3:
            t = asyncio.get_running_loop().create_task(_leave_missions(game_running))
            sit_tasks.add(t)
            t.add_done_callback(sit_tasks.discard)

    @app.post("/api/drive/disarm")
    async def drive_disarm():
        """Fold / sit down (islock=1). Only where it is safe for Beni to sit. Works whatever stood Beni up
        (beni/drive.py disarm), and ends whatever else is holding it up."""
        link.drive.disarm("folded by client")
        _end_whatever_holds_beni_up()
        await _auto_quiet(False)
        return _drive_status()

    @app.post("/api/drive/estop")
    async def drive_estop():
        """Emergency stop (ispause=1, sticks centred, still standing). Resume = arm again."""
        link.drive.estop("e-stop by client")
        await _auto_quiet(False)
        return _drive_status()

    @app.post("/api/drive/stop")
    async def drive_stop():
        link.drive.stop()
        await _auto_quiet(False)
        return _drive_status()

    @app.get("/api/network/persist")
    async def wifi_persist_status():
        w = getattr(link, "wifi", None)
        return w.status() if w else {}

    @app.post("/api/network/persist")
    async def wifi_persist_run():
        """Re-provision Beni's saved home network over the LAN now (makes the passphrase survive a reboot)."""
        w = getattr(link, "wifi", None)
        if w is None or link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        if link.drive.state in ("armed", "paused"):
            raise HTTPException(409, "Beni is being driven")
        return await w.run(w.boot_epoch())

    # ---------------------------------------------------------------- onboarding (shared pairing)
    # A phone puts Beni on the home Wi-Fi on its own (BLE pair -> join Beni's AP -> UCP/zenoh provisioning).
    # To spare every phone a BLE pairing + button press, the gateway stores a shared bundle (the pairing +
    # Beni's hotspot creds) that the first phone uploads and all later phones fetch. SECURITY: GET returns a
    # pairing PRIVATE KEY — unlike the rest of this API, which never returns secrets — behind Authelia/TLS and
    # gated by cfg.onboard_share.
    _onboard_file = os.path.join(cfg.data_dir, "onboard.json") if cfg.data_dir else None

    def _read_onboard() -> dict:
        if not _onboard_file:
            return {}
        try:
            with open(_onboard_file) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _valid_identity(d: Any) -> bool:
        try:
            return (isinstance(d, dict) and len(bytes.fromhex(d["identity_priv"])) == 32
                    and len(bytes.fromhex(d["pair_id"])) == 16 and len(bytes.fromhex(d["device_pub"])) == 32)
        except (KeyError, ValueError, TypeError):
            return False

    def _valid_home(d: Any) -> bool:
        # Home Wi-Fi Beni should join: md.protocol security enum (open=0, wpa2=3, wpa3=4, wpa2wpa3=5); an
        # open network has no key, anything else needs an 8-64 char key (Beni rejects a short/empty one).
        try:
            sec, psk = int(d.get("security", 3)), str(d.get("psk", ""))
            return (isinstance(d, dict) and bool(d.get("ssid")) and len(str(d["ssid"])) <= 32
                    and 0 <= sec <= 5 and (sec == 0 or 8 <= len(psk) <= 64))
        except (KeyError, ValueError, TypeError):
            return False

    @app.get("/api/onboard/pairing")
    async def onboard_pairing_get():
        if not cfg.onboard_share:
            raise HTTPException(404, "shared onboarding is disabled")
        d = _read_onboard()
        return {"identity": d.get("identity"), "ap": d.get("ap"), "home": d.get("home"),
                "present": bool(d.get("identity") and d.get("ap"))}

    @app.get("/api/pocket/claude-key")
    async def pocket_claude_key():
        """The brain's Claude API key, for the Android app's away mode: the app runs this gateway on the phone
        and keeps the key there, Keystore-encrypted, so the brain works away from home without typing it in.
        Like the onboarding bundle this hands out a secret: only behind Authelia on the private LAN, never cached,
        never logged. BENI_SHARE_CLAUDE_KEY=0 turns it off (the phone's own gateway does, so it never re-shares)."""
        from beni import brain as B
        if not cfg.share_claude_key:
            raise HTTPException(404, "sharing the Claude key is disabled")
        key = B.load_key()
        if not key:
            raise HTTPException(404, "this gateway has no Claude key")
        return JSONResponse({"key": key}, headers={"Cache-Control": "no-store"})

    @app.put("/api/onboard/pairing")
    async def onboard_pairing_put(bundle: dict = Body(...)):
        """Store the pairing identity + Beni's hotspot creds a phone learned by BLE-pairing, so later phones
        (and the keeper) reuse them. Only well-formed fields are kept; each is optional so a phone can add the
        AP creds to an existing identity or vice-versa."""
        if not cfg.onboard_share or not _onboard_file:
            raise HTTPException(404, "shared onboarding is disabled")
        out = _read_onboard()
        if _valid_identity(bundle.get("identity")):
            i = bundle["identity"]
            out["identity"] = {k: i[k] for k in ("identity_priv", "pair_id", "device_pub")}
        ap = bundle.get("ap")
        if isinstance(ap, dict) and ap.get("ssid") and ap.get("password"):
            out["ap"] = {"ssid": str(ap["ssid"]), "password": str(ap["password"])}
        home = bundle.get("home")
        if _valid_home(home):
            out["home"] = {"ssid": str(home["ssid"]), "psk": str(home["psk"]),
                           "security": int(home.get("security", 3))}
        if not out:
            raise HTTPException(400, "nothing valid to store")
        os.makedirs(cfg.data_dir, exist_ok=True)
        with open(_onboard_file, "w") as f:
            json.dump(out, f)
        os.chmod(_onboard_file, 0o600)
        return {"ok": True, "present": bool(out.get("identity") and out.get("ap"))}

    # One phone at a time puts Beni back on the home Wi-Fi ("Reconnect Beni with this phone"): it joins Beni's
    # hotspot, which takes it off the home Wi-Fi for a while, so two at once would fight over Beni's single
    # provisioning session. A phone claims a lease first; the lease runs out on its own (a phone on Beni's
    # hotspot can't reach us to release it), and it ends early once Beni is back on the link.
    RECONNECT_LEASE_S = 120.0
    reconnect: dict = {}

    def _reconnect_state() -> dict:
        if reconnect and (time.monotonic() > reconnect["until"] or link.state == "ready"):
            reconnect.clear()                              # ran out, or Beni is back: free again
        if not reconnect:
            return {"busy": False}
        return {"busy": True, "name": reconnect["name"], "left_s": round(reconnect["until"] - time.monotonic())}

    @app.get("/api/onboard/reconnect")
    async def onboard_reconnect_get():
        return _reconnect_state()

    @app.post("/api/onboard/reconnect/claim")
    async def onboard_reconnect_claim(body: dict = Body(default={})):
        """A phone asks to reconnect Beni. 200 = go ahead (for RECONNECT_LEASE_S); 409 = another phone is."""
        client = str(body.get("client") or "")[:64]
        if not client:
            raise HTTPException(400, "client is required")
        st = _reconnect_state()
        if st["busy"] and reconnect["client"] != client:
            raise HTTPException(409, "%s is already reconnecting Beni (%d s left)" % (st["name"], st["left_s"]))
        same = bool(reconnect) and reconnect["client"] == client
        name = body.get("name") or (reconnect["name"] if same else None) or "A phone"
        reconnect.update({"client": client, "name": str(name)[:40], "until": time.monotonic() + RECONNECT_LEASE_S})
        return {"ok": True, "lease_s": RECONNECT_LEASE_S}

    @app.post("/api/onboard/reconnect/release")
    async def onboard_reconnect_release(body: dict = Body(default={})):
        if reconnect and reconnect.get("client") == str(body.get("client") or ""):
            reconnect.clear()
        return _reconnect_state()

    # ---------------------------------------------------------------- gallery (beni/gallery.py)
    def _media():
        m = getattr(link, "media", None)
        if m is None:
            raise HTTPException(503, "the gallery is not available in simulator mode")
        return m

    async def _g(coro):
        from beni.gallery import GalleryError
        try:
            return await coro
        except GalleryError as e:
            raise HTTPException(e.status, str(e))

    @app.get("/api/gallery/recordings")
    async def gallery_recordings(limit: int = 30, cursor: str | None = None):
        """Recordings grouped like the app: video (.mp4 4K HEVC), preview (.lrv 720p), thumbnail (.thm)."""
        return await _g(_media().recordings(limit, cursor))

    @app.get("/api/gallery/files/{file_id}")
    async def gallery_file(file_id: str):
        return await _g(_media().file(file_id))

    @app.get("/api/gallery/files/{file_id}/thumb")
    async def gallery_thumb(file_id: str):
        """A .thm thumbnail as JPEG, cached on disk (files are immutable per id)."""
        import re as _re
        if not _re.match(r"^[0-9]{1,12}$", file_id):
            raise HTTPException(400, "bad file id")
        cache_dir = os.path.join(cfg.data_dir, "gallery", "thumbs")
        path = os.path.join(cache_dir, file_id + ".jpg")
        if not os.path.exists(path):
            status, headers, body, close = await _g(_media().stream(file_id, None))
            data = bytearray()
            try:
                async for chunk in body:
                    data += chunk
                    if len(data) > 5 * 1024 * 1024:
                        raise HTTPException(502, "thumbnail too large")
            finally:
                await close()
            os.makedirs(cache_dir, exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    H264_CACHE_MAX = 2 * 1024 ** 3

    def _h264_dir() -> str:
        return os.path.join(cfg.data_dir, "gallery", "h264")

    def _prune_h264():
        _prune_media()

    def _prune_media():
        """One LRU budget (H264_CACHE_MAX) over both caches of converted recordings (h264/ and play/)."""
        files = []
        for d in (_h264_dir(), os.path.join(cfg.data_dir, "gallery", "play")):
            if os.path.isdir(d):
                files += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".mp4")]
        files.sort(key=os.path.getmtime)
        total = sum(os.path.getsize(f) for f in files)
        while files and total > H264_CACHE_MAX:
            f = files.pop(0)
            total -= os.path.getsize(f)
            os.remove(f)

    transcodes = {"n": 0}
    remuxes = {"n": 0}
    _sound_locks: dict[str, asyncio.Lock] = {}
    PLAY_WAIT_MAX = 150 * 1024 ** 2      # bigger previews play straight away (silent) while sound is added
    PLAY_RETRY_S = 3600                  # a failed sound remux is retried after this long

    def _gdir(name: str) -> str:
        d = os.path.join(cfg.data_dir, "gallery", name)
        os.makedirs(d, exist_ok=True)
        return d

    async def _soundtrack(main_id: str) -> str | None:
        """The full recording's soundtrack as an AAC file (cached), read with range requests only
        (beni/mp4audio.py: ~2.5 s for a 675 MB clip). Beni's 720p preview has no sound of its own. Never
        fails the request: None means play without sound. "No sound" is only remembered when the recording's
        index was read and has no AAC track."""
        import re as _re
        from beni import mp4audio
        if not _re.match(r"^[0-9]{1,12}$", str(main_id)):
            raise HTTPException(400, "bad file id")
        path = os.path.join(_gdir("sound"), "%s.aac" % main_id)
        async with _sound_locks.setdefault(path, asyncio.Lock()):
            if os.path.exists(path):
                return path
            if os.path.exists(path + ".none"):
                return None
            try:
                ms = _media()
                meta = await _g(ms.file(main_id))
                size = int(meta.get("file_size") or 0)
                if size <= 0:
                    return None
                adts = await mp4audio.extract_adts(lambda a, b: ms.read_range(main_id, a, b), size)
            except Exception as e:  # noqa: BLE001 - play without sound rather than fail
                link._event("warn", "gallery", "reading the soundtrack of %s: %s" % (main_id, getattr(e, "detail", e)))
                return None
            if adts is None:                                      # index not readable (yet): try again later
                return None
            if not adts:
                open(path + ".none", "w").close()                 # read the index: no sound track at all
                return None
            with open(path + ".tmp", "wb") as f:
                f.write(adts)
            os.replace(path + ".tmp", path)
            return path

    async def _remux_sound(file_id: str, snd: str, out: str, request: Request | None = None) -> bool:
        """The preview's video + the soundtrack -> `out` (stream copy). Stops if the viewer goes away
        (`request` disconnects); a failure is remembered for PLAY_RETRY_S."""
        from beni import audio as A
        remuxes["n"] += 1
        try:
            src = "http://127.0.0.1:%d/api/gallery/files/%s/content" % (cfg.port, file_id)
            tmp = "%s.tmp%d" % (out, os.getpid())
            proc = await asyncio.create_subprocess_exec(
                A.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-i", snd,
                "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-bsf:a", "aac_adtstoasc",
                "-movflags", "+faststart", "-f", "mp4", tmp,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            err_task = asyncio.get_running_loop().create_task(proc.stderr.read())
            while True:
                try:
                    await asyncio.wait_for(asyncio.shield(proc.wait()), 0.5)
                    break
                except asyncio.TimeoutError:
                    if request is not None and await request.is_disconnected():
                        proc.kill()
                        await proc.wait()
                        err_task.cancel()
                        if os.path.exists(tmp):
                            os.remove(tmp)
                        return False                              # not a failure: built next time
            err = await err_task
            if proc.returncode != 0:
                if os.path.exists(tmp):
                    os.remove(tmp)
                open(out + ".failed", "w").close()
                link._event("warn", "gallery", "adding sound to %s: %s" % (file_id, err.decode(errors="replace")[-200:]))
                return False
            os.replace(tmp, out)
            _prune_media()
            return True
        finally:
            remuxes["n"] -= 1

    @app.get("/api/gallery/files/{file_id}/play")
    async def gallery_play(file_id: str, request: Request, audio: str | None = None):
        """The 720p preview with the full recording's sound (`audio` = the .mp4's file id): Beni records the
        preview silent. Stream copy, no re-encode; built once, then cached (seekable). One build at a time; a
        busy gateway, a failed build or a very large preview plays the silent preview at once instead."""
        import re as _re
        from fastapi.responses import RedirectResponse
        if not _re.match(r"^[0-9]{1,12}$", file_id):
            raise HTTPException(400, "bad file id")
        plain = RedirectResponse("content", status_code=307)       # the silent preview, next to this URL
        if not audio:
            return plain
        out = os.path.join(_gdir("play"), "%s-%s.mp4" % (file_id, audio))
        if os.path.exists(out):
            os.utime(out)
            return FileResponse(out, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})
        if os.path.exists(out + ".failed") and time.time() - os.path.getmtime(out + ".failed") < PLAY_RETRY_S:
            return plain
        if remuxes["n"] >= 1:
            return plain
        snd = await _soundtrack(audio)
        if snd is None:
            return plain
        try:
            size = int((await _g(_media().file(file_id))).get("file_size") or 0)
        except HTTPException:
            return plain
        lock = _sound_locks.setdefault(out, asyncio.Lock())
        if size > PLAY_WAIT_MAX:                                  # tens of seconds: build it for next time
            if not lock.locked():
                async def later():
                    async with lock:
                        if not os.path.exists(out):
                            await _remux_sound(file_id, snd, out)
                spawn = getattr(link, "_spawn_bg", None)
                if spawn is not None:                     # the simulator has no recordings anyway
                    spawn(later())
            return plain
        async with lock:
            if not os.path.exists(out) and not await _remux_sound(file_id, snd, out, request):
                return plain
        return FileResponse(out, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/gallery/files/{file_id}/h264")
    async def gallery_h264(file_id: str, audio: str | None = None):
        """A 720p H.264 copy of a recording's preview for browsers without HEVC (Android Firefox). The first
        play streams ffmpeg's output as fragmented MP4 while it transcodes (~2.6x real time on the CT); the
        finished file is remuxed with faststart and cached, so later plays are seekable files."""
        import re as _re
        from fastapi.responses import StreamingResponse
        if not _re.match(r"^[0-9]{1,12}$", file_id):
            raise HTTPException(400, "bad file id")
        d = _h264_dir()
        cached = os.path.join(d, file_id + ("-a%s" % audio if audio else "") + ".mp4")
        if os.path.exists(cached):                                # cached: no need to reach Beni at all
            os.utime(cached)
            return FileResponse(cached, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})
        snd = await _soundtrack(audio) if audio else None
        path = os.path.join(d, file_id + ("-a%s" % audio if snd else "") + ".mp4")
        if os.path.exists(path):
            os.utime(path)                                        # LRU
            return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})
        from beni import audio as A
        if not await asyncio.to_thread(A.has_encoder, "libx264"):  # the phone's ffmpeg (away mode) has none
            raise HTTPException(501, "this gateway can't make H.264 copies (its ffmpeg has no H.264 encoder)")
        await _g(_media().file(file_id))                          # 404 / unreachable before starting ffmpeg
        if transcodes["n"] >= MAX_TRANSCODES:                     # each one holds a Beni download + a CPU core
            raise HTTPException(503, "busy converting other recordings: try again in a minute",
                                headers={"Retry-After": "30"})
        src = "http://127.0.0.1:%d/api/gallery/files/%s/content" % (cfg.port, file_id)
        sound = ["-i", snd, "-map", "0:v:0", "-map", "1:a:0"] if snd else ["-map", "0:v:0", "-map", "0:a?"]
        argv = [A.ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", src, *sound,
                "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-pix_fmt", "yuv420p", *(["-c:a", "copy", "-bsf:a", "aac_adtstoasc"] if snd else ["-c:a", "aac", "-b:a", "96k"]),
                "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
        proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        transcodes["n"] += 1
        os.makedirs(d, exist_ok=True)
        part = "%s.part%d" % (path, proc.pid)

        async def finish(ok: bool):
            if not ok:
                if os.path.exists(part):
                    os.remove(part)
                return
            fast = await asyncio.create_subprocess_exec(
                A.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", part, "-c", "copy",
                "-movflags", "+faststart", "-f", "mp4", path + ".tmp",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            if await fast.wait() == 0:
                os.replace(path + ".tmp", path)
                _prune_h264()
            for f in (part, path + ".tmp"):
                if os.path.exists(f):
                    os.remove(f)

        async def gen():
            ok = False
            f = open(part, "wb")
            try:
                while True:
                    chunk = await proc.stdout.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    yield chunk
                ok = await proc.wait() == 0
            finally:
                transcodes["n"] -= 1
                f.close()
                if proc.returncode is None:                       # the viewer went away mid-transcode
                    proc.kill()
                    await proc.wait()
                asyncio.get_running_loop().create_task(finish(ok))

        return StreamingResponse(gen(), media_type="video/mp4", headers={"Cache-Control": "no-store"})

    @app.delete("/api/gallery/sessions/{session_id}")
    async def gallery_delete(session_id: str, confirm: str = ""):
        """Delete a recording from Beni for good (?confirm=delete). Also drops its cached thumbnail/H.264."""
        if confirm != "delete":
            raise HTTPException(409, "Deleting a recording is permanent: send ?confirm=delete")
        ids: list[str] = []
        try:
            page = await _media().files(session_id, 100)
            ids = [str(f.get("id")) for f in page.get("items", []) if f.get("id") is not None]
        except Exception:  # noqa: BLE001 — only used to clean the local caches afterwards
            pass
        out = await _g(_media().delete_session(session_id))
        import glob as _glob
        for fid in ids:
            for p in (os.path.join(cfg.data_dir, "gallery", "thumbs", fid + ".jpg"), os.path.join(_h264_dir(), fid + ".mp4"),
                      *_glob.glob(os.path.join(_h264_dir(), fid + "-a*.mp4")),
                      *_glob.glob(os.path.join(cfg.data_dir, "gallery", "play", fid + "-*.mp4")),
                      *_glob.glob(os.path.join(cfg.data_dir, "gallery", "play", "*-%s.mp4" % fid)),
                      *_glob.glob(os.path.join(cfg.data_dir, "gallery", "sound", fid + ".aac*"))):
                if os.path.exists(p):
                    os.remove(p)
        return out

    @app.get("/api/gallery/files/{file_id}/content")
    async def gallery_content(file_id: str, request: Request, download: int = 0):
        """Stream a file from Beni (Range passthrough, so video players can seek)."""
        from fastapi.responses import StreamingResponse
        status, headers, body, close = await _g(_media().stream(file_id, request.headers.get("range")))
        if download:
            headers["content-disposition"] = headers["content-disposition"].replace("inline", "attachment", 1)

        async def gen():
            try:
                async for chunk in body:
                    yield chunk
            finally:
                await close()

        return StreamingResponse(gen(), status_code=status, headers=headers)

    # ---------------------------------------------------------------- brain (beni/brain.py)
    def _brain():
        b = getattr(link, "brain", None)
        if b is None:
            raise HTTPException(503, "the brain is not available in simulator mode")
        return b

    @app.get("/api/brain")
    async def brain_status():
        return _brain().status()

    @app.post("/api/brain/ask")
    async def brain_ask(body: dict = Body(default={})):
        """{"text": "...", "speak": true, "wait": false}: Claude answers (with tools) and Beni speaks the reply.
        Returns at once ({accepted}); follow the turn via GET /api/brain (turn, log). wait=true blocks until
        the reply (scripts; a long turn can outlast a proxy's timeout)."""
        b = _brain()
        try:
            if body.get("wait"):
                return await b.ask(str(body.get("text", "")), "text", bool(body.get("speak", True)))
            return b.ask_async(str(body.get("text", "")), "text", bool(body.get("speak", True)))
        except (ValueError, RuntimeError) as e:
            raise HTTPException(409, str(e))

    @app.post("/api/brain/ask_audio")
    async def brain_ask_audio(request: Request):
        """Raw body = a recording from the browser (push-to-talk): Whisper -> Claude -> Beni speaks."""
        from beni import voice as V
        data = await request.body()
        if not data or len(data) > 10 * 1024 * 1024:
            raise HTTPException(400, "send audio (<= 10 MB) as the request body")
        try:
            text = await V.stt(data)
        except V.VoiceError as e:
            raise HTTPException(409, str(e))
        if not text:
            return {"heard": "", "accepted": False}
        try:
            out = {"heard": text, **_brain().ask_async(text, "ptt")}
        except (ValueError, RuntimeError) as e:
            raise HTTPException(409, str(e))
        return {"heard": text, **out}

    @app.post("/api/brain/listen")
    async def brain_listen(body: dict = Body(default={})):
        """{"on": true}: listen on Beni's own microphone for "Beni, ..." (wake word)."""
        try:
            await _brain().set_listening(bool(body.get("on")), remember=True)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return _brain().status()

    @app.get("/api/brain/settings")
    async def brain_settings():
        from beni import brain as B, voice as V
        b = _brain()
        try:
            ids = await V.voices()
        except Exception:  # noqa: BLE001 — kokoro down: still offer the British voices
            ids = ["bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis"]
        if b.settings["voice"] not in ids:
            ids.append(b.settings["voice"])
        return {"settings": dict(b.settings), "efforts": list(B.EFFORTS), "gears": list(B.GEARS),
                "personalities": [{"id": k, "label": v["label"], "emoji": v["emoji"], "hint": v.get("hint", ""),
                                   "voice": v.get("voice"), "fx": bool(v.get("fx"))} for k, v in B.PERSONALITIES.items()],
                "voices": [V.describe(v) for v in sorted(ids, key=V.sort_key)]}

    @app.post("/api/brain/settings")
    async def brain_settings_set(body: dict = Body(default={})):
        """{voice?, effort?, speed? (0.1..1 of full stick), gear? (low|medium|high)}; persisted."""
        try:
            _brain().update_settings(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return await brain_settings()

    @app.post("/api/brain/wake_test")
    async def brain_wake_test(body: dict = Body(default={})):
        try:
            return _brain().start_wake_test(int(body.get("seconds", 60)))
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/brain/wake_test")
    async def brain_wake_test_status():
        return _brain().wake_test_status()

    @app.post("/api/brain/dance")
    async def brain_dance(body: dict = Body(default={})):
        """Beni dances (the brain's choreography + dance beat), without asking Claude. Runs as the brain, so
        it refuses while another device is driving."""
        b = _brain()
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        if b.lock.locked():
            raise HTTPException(409, "Beni is busy")
        async with b.lock:
            b._abort = False
            try:
                out = await b._dance(str(body.get("style", "groove")), float(body.get("seconds") or 24),
                                     str(body.get("finale", "bow")), body.get("moves"))
            except RuntimeError as e:
                raise HTTPException(409, str(e))
        b._note("system", out)
        return {"ok": True, "result": out}

    # ---------------------------------------------------------------- places (beni/odometry.py)
    def _odo():
        o = getattr(link, "odometry", None)
        if o is None:
            raise HTTPException(503, "position tracking is not available in simulator mode")
        return o

    def _places_out(since_rev: int | None = None) -> dict:
        from beni import geometry
        b = _brain()
        return {**_odo().status(since_rev=since_rev), "nav": b.nav_status() if hasattr(b, "nav_status") else None,
                "robot": geometry.footprint()}

    @app.get("/api/places")
    async def places_status(since_rev: int | None = None):
        """since_rev: the obstacles_rev the app already has; the obstacle cells are left out if unchanged."""
        return _places_out(since_rev)

    @app.post("/api/places")
    async def places_edit(body: dict = Body(default={})):
        """{"action": "remember"|"forget"|"here_is"|"reset"|"clear_seen", "name": ...}"""
        o, action, name = _odo(), str(body.get("action", "")), str(body.get("name") or "")
        try:
            if action == "remember":
                if o.heading is None:
                    raise HTTPException(409, "Beni isn't reporting its heading yet")
                o.remember(name)
            elif action == "forget":
                o.forget(name)
            elif action == "here_is":
                o.here_is(name)
            elif action == "reset":
                o.reset()
            elif action == "clear_seen":
                o.clear_seen()
            elif action == "clear_obstacles":
                o.clear_obstacles()
            else:
                raise HTTPException(400, "action must be remember, forget, here_is, reset, clear_seen or clear_obstacles")
        except KeyError:
            raise HTTPException(404, "no place called %r" % name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return _places_out()

    nav_task: dict = {"task": None}

    def _start_nav(b, coro_fn, what: str):
        """Run a drive (places go / map walls) in the background under the brain's lock: it can take minutes
        (a route round things, Claude looking), longer than any HTTP request should wait. Progress is in
        GET /api/places "nav"; the result also goes to the chat."""
        from beni.brain import OWNER
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        if b.lock.locked() or (nav_task["task"] is not None and not nav_task["task"].done()):
            raise HTTPException(409, "Beni is busy")
        if link.drive.state == "paused":
            raise HTTPException(409, "Beni is e-stopped: release it first")
        if link.drive.state == "armed" and link.drive.owner not in (None, OWNER):
            link.drive.takeover(OWNER)

        async def run():
            async with b.lock:
                b._abort = False
                try:
                    f = getattr(link, "follow", None)
                    if f is not None:
                        await f.end("Follow off: %s" % what)
                    out = await coro_fn()
                except RuntimeError as e:
                    out = str(e)
                    b.nav_state.update(active=False, phase="done", text=out, result=out, ts=int(time.time() * 1000))
                except Exception as e:  # noqa: BLE001 - shown on the map, never a silent dead task
                    out = "That went wrong: %s: %s" % (type(e).__name__, e)
                    b.nav_state.update(active=False, phase="done", text=out, result=out, ts=int(time.time() * 1000))
            b._note("system", out)
        b.nav_state = {"active": True, "phase": "starting", "text": "Starting…", "route": [], "result": None,
                       "started": int(time.time() * 1000), "ts": int(time.time() * 1000)}
        nav_task["task"] = asyncio.get_running_loop().create_task(run())

    @app.post("/api/places/go")
    async def places_go(body: dict = Body(default={})):
        """{"name": ...} or {"x": m, "y": m} (a point on the map), optional "anyway": true (drive although it is
        too dark for Beni's obstacle avoidance): Beni drives there by itself, round the obstacles on the map
        (beni/nav.py), in the background. Returns at once; GET /api/places "nav" shows how it goes. If this
        device is driving, the drive is handed to the brain first; the person gets it back with Take control."""
        b, o = _brain(), _odo()
        name = str(body.get("name") or "").strip().lower()
        anyway = body.get("anyway") is True
        point = None
        if body.get("x") is not None and body.get("y") is not None:
            try:
                point = (float(body["x"]), float(body["y"]))
            except (TypeError, ValueError):
                raise HTTPException(400, "x and y must be numbers (metres)")
            if not all(math.isfinite(v) for v in point):
                raise HTTPException(400, "x and y must be numbers (metres)")
            if math.hypot(point[0] - o.x, point[1] - o.y) > 15:
                raise HTTPException(400, "that point is too far away (over 15 m)")
        elif name not in o.places:
            raise HTTPException(404, "no place called %r" % name)
        try:
            b.check_dark(anyway)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        _start_nav(b, (lambda: b._go_to_point(*point, anyway=anyway)) if point else (lambda: b._go_to(name, anyway=anyway)),
                   "going to a place")
        return {"ok": True, "started": True, "places": _places_out()}

    @app.post("/api/places/walls")
    async def places_walls():
        """Beni turns round on the spot so its depth camera puts the walls and furniture round it on the map
        (beni/nav.py). In the background, like places/go."""
        b = _brain()
        _start_nav(b, b._map_walls, "mapping the walls")
        return {"ok": True, "started": True, "places": _places_out()}

    @app.post("/api/places/explore")
    async def places_explore(body: dict = Body(default={})):
        """Beni maps the area on its own: scan, drive to the nearest unmapped frontier (beni/nav.frontiers),
        map there, repeat. In the background, like places/go. Optional "anyway": true to drive although it is
        too dark for obstacle avoidance."""
        b = _brain()
        anyway = body.get("anyway") is True
        try:
            b.check_dark(anyway)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        _start_nav(b, lambda: b._explore(anyway=anyway), "exploring the area")
        return {"ok": True, "started": True, "places": _places_out()}

    # ---- firmware (beni/firmware.py): versions, the package library, staged installs through Beni's own service
    def _fw():
        f = getattr(link, "firmware", None)
        if f is None:
            raise HTTPException(503, "firmware updates are not available in simulator mode")
        return f

    async def _fw_do(coro):
        from beni.firmware import FirmwareError
        try:
            return await coro
        except FirmwareError as e:
            raise HTTPException(e.status, str(e))
        except (TimeoutError, ConnectionError) as e:
            raise HTTPException(504, str(e))

    @app.get("/api/firmware")
    async def firmware_status(refresh: bool = False):
        """Each part's running version, the gateway's package library with what installing each would do,
        Beni's update service (health, last result), the preflight checks and the current install job."""
        return await _fw_do(_fw().status(refresh))

    @app.post("/api/firmware/packages/upload")
    async def firmware_upload(request: Request, name: str, offset: int, total: int):
        """One chunk (<= 32 MiB, raw bytes) of a package being added from the browser: ?name=&offset=&total=."""
        from beni.firmware import UPLOAD_CHUNK_MAX
        data = await request.body()
        if len(data) > UPLOAD_CHUNK_MAX:
            raise HTTPException(413, "chunks are at most 32 MiB")
        return await _fw_do(asyncio.to_thread(_fw().receive_chunk, name, offset, total, data))

    @app.delete("/api/firmware/packages/{name}")
    async def firmware_delete(name: str, confirm: str = ""):
        if confirm != name:
            raise HTTPException(400, "repeat the package name in ?confirm= to delete it")

        async def run():
            await asyncio.to_thread(_fw().delete, name)
            return {"ok": True, "packages": _fw().packages()}
        return await _fw_do(run())

    @app.post("/api/firmware/stage")
    async def firmware_stage(body: dict = Body(default={})):
        """{"package": name}: create the task on Beni and upload the package until Beni has verified it
        (READY), in the background. Nothing is flashed yet."""
        return await _fw_do(_fw().stage(str(body.get("package") or "")))

    @app.post("/api/firmware/install")
    async def firmware_install(body: dict = Body(default={})):
        """{"confirm": "<version>"}: install the staged package (flashes the parts that differ; Beni reboots)."""
        return await _fw_do(_fw().install(str(body.get("confirm") or "")))

    @app.post("/api/firmware/cancel")
    async def firmware_cancel():
        return await _fw_do(_fw().cancel())

    @app.post("/api/firmware/clear")
    async def firmware_clear():
        async def run():
            _fw().clear()
            return {"ok": True}
        return await _fw_do(run())

    @app.post("/api/places/scan")
    async def places_scan(body: dict = Body(default={})):
        """Beni looks all round with its head and puts the things it recognises on the map (beni/scan.py).
        {"wide": false} = only ahead and to the sides."""
        from beni.scan import Scanner
        b, o = _brain(), _odo()
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        if b.lock.locked():
            raise HTTPException(409, "Beni is busy")
        from beni.brain import OWNER
        if link.drive.state == "armed" and link.drive.owner not in (None, OWNER):
            link.drive.takeover(OWNER)
        async with b.lock:
            b._abort = False
            try:
                f = getattr(link, "follow", None)
                if f is not None:
                    await f.end("Watch off: Beni is looking round", watch_too=True)
                r = await Scanner(b).scan(body.get("wide", True) is not False)
            except RuntimeError as e:
                raise HTTPException(409, str(e))
        out = Scanner.describe(r)
        b._note("system", out)
        return {"ok": True, "result": out, "things": r["things"], "places": _places_out()}

    @app.post("/api/dock")
    async def dock(body: dict = Body(default={})):
        """{"action": "start"|"cancel"}: Beni returns to its charging dock by itself (mission pet/dock)."""
        b = _brain()
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            if body.get("action", "start") == "cancel":
                return {"ok": True, "result": await b._cancel_dock()}
            out = await b._go_charge()
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        b._note("system", out)
        return {"ok": True, "result": out}

    @app.post("/api/brain/stop")
    async def brain_stop():
        """The chat's Stop button: end the brain's current turn, move, speech, follow or docking at once."""
        out = _brain().stop()
        return {**out, "status": _brain().status()}

    @app.get("/api/brain/shots/{name}")
    async def brain_shot(name: str):
        """A picture the brain took during a turn (look, look_around, after a move)."""
        from fastapi.responses import FileResponse
        p = _brain().shot_path(name)
        if not p:
            raise HTTPException(404, "no such picture")
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400, immutable"})

    @app.post("/api/brain/reset")
    async def brain_reset():
        _brain().reset()
        return _brain().status()

    # ---------------------------------------------------------------- robot settings (beni/robotsettings.py)
    def _rsettings():
        rs = getattr(link, "settings", None)
        if rs is None or not hasattr(rs, "get_all"):
            raise HTTPException(503, "robot settings are not available in simulator mode")
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        return rs

    @app.get("/api/settings/robot")
    async def robot_settings():
        rs = _rsettings()
        return {**await rs.get_all(), "muted": rs.muted()}

    @app.post("/api/settings/mute")
    async def robot_mute(body: dict = Body(default={})):
        """{"on": bool}: mute/unmute Beni's speaker on demand (quiets the HMS error beep and everything else).
        Separate from the auto-quiet while driving; both must be off for Beni to make sound."""
        rs = _rsettings()
        try:
            muted = await rs.mute("manual", bool(body.get("on", True)))
        except (TimeoutError, ConnectionError) as e:
            raise HTTPException(502, str(e))
        return {"muted": muted}

    @app.post("/api/settings/robot")
    async def robot_settings_set(body: dict = Body(default={})):
        """{key: value} for any of robot_volume_db / intercom_volume_db (-30..0), noise_reduction, voice_language
        (english|chinese), wake_word, wake_head_turn, wake_led (bools), name. Returns the values read back."""
        from beni.robotsettings import SettingsError
        rs = _rsettings()
        out = {}
        try:
            for k, v in body.items():
                out[k] = await rs.set(k, v)
        except SettingsError as e:
            raise HTTPException(400, str(e))
        except (TimeoutError, ConnectionError) as e:
            raise HTTPException(502, str(e))
        return out

    # ---------------------------------------------------------------- camera settings (beni/camera.py)
    def _camera():
        cam = getattr(link, "camera", None)
        if cam is None:
            raise HTTPException(503, "camera settings are not available in simulator mode")
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        return cam

    @app.get("/api/camera")
    async def camera_status():
        return _camera().summary()

    @app.post("/api/camera")
    async def camera_set(body: dict = Body(default={})):
        """One of {"profile_id": n} (record profile from the device's video modes), {"zoom": 1.0..2.0},
        {"eis_level": 0..2}, {"highlight": true} (mark this moment of the recording), {"raw": true} (a RAW
        frame). Sent the official app's way (camera/unified, full current state, one-way)."""
        from beni.camera import CameraError
        cam = _camera()
        try:
            if "profile_id" in body:
                r = await cam.set_profile(int(body["profile_id"]))
            elif "zoom" in body:
                r = await cam.set_zoom(float(body["zoom"]))
            elif "eis_level" in body:
                r = await cam.set_eis(int(body["eis_level"]))
            elif body.get("highlight"):
                r = await cam.highlight()
            elif body.get("raw"):
                r = await cam.raw_frame()
            else:
                raise HTTPException(400, "nothing to set")
        except CameraError as e:
            raise HTTPException(409, str(e))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))
        return {**r, "camera": cam.summary()}

    @app.get("/api/camera/pro")
    async def camera_pro_status():
        """Beni's effective manual-exposure state (device/status/camera/capture_controls)."""
        return {"status": _camera().capture_controls()}

    @app.post("/api/camera/pro")
    async def camera_pro_set(body: dict = Body(default={})):
        """Manual exposure (pro mode): any of {"pro": bool} (overall pro/auto), {"shutter": "auto"|ns},
        {"iso": "auto"|value}, {"wb": "auto"|kelvin}, {"ev": float}. Only the keys given change. Beni validates
        the final combination and reports applied_mask/failed_mask; whether this camera honours it is verified live."""
        from beni.camera import CameraError
        cam = _camera()
        kw = {k: body[k] for k in ("pro", "shutter", "iso", "wb", "ev") if k in body}
        try:
            r = await cam.set_capture_controls(**kw)
        except CameraError as e:
            raise HTTPException(409, str(e))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))
        except (TimeoutError, ConnectionError) as e:
            raise HTTPException(502, str(e))
        return r

    @app.get("/api/diag")
    async def diag():
        """Link health, safety, position source, faults, Beni's sessions and parameter centre (read-only)."""
        d = getattr(link, "diag", None)
        if d is None:
            raise HTTPException(503, "diagnostics are not available in simulator mode")
        return await d.summary()

    @app.get("/api/camera/path")
    async def camera_path_status():
        cp = getattr(link, "camera_path", None)
        if cp is None:
            raise HTTPException(503, "not available in simulator mode")
        return cp.status()

    @app.post("/api/camera/path")
    async def camera_path_start(body: dict = Body(default={})):
        """{"kind": orbit_left|orbit_right|push_in|pull_out|reveal, "degrees": 5..90, "ratio": 0.05..0.4,
        "seconds": 2..30}: Beni flies the move round the person it is tracking (Watch first). Experimental."""
        from beni.camerapath import PathError
        cp = getattr(link, "camera_path", None)
        if cp is None:
            raise HTTPException(503, "not available in simulator mode")
        try:
            return await cp.start(str(body.get("kind", "orbit_right")), float(body.get("degrees", 30)),
                                  float(body.get("ratio", 0.2)), float(body.get("seconds", 6)))
        except PathError as e:
            raise HTTPException(409, str(e))
        except (TimeoutError, ConnectionError) as e:
            raise HTTPException(502, str(e))

    # ---------------------------------------------------------------- Beni's own personality (beni/ego.py)
    def _ego():
        e = getattr(link, "ego", None)
        if e is None:
            raise HTTPException(503, "Beni's personality switch is not available in simulator mode")
        return e

    def _ego_status():
        return {**_ego().status(), "stay_standing_s": round(link.drive.stand_hold_left()),
                "standing": link.drive.robot_state == 3}

    @app.get("/api/ego")
    async def ego_status():
        return _ego_status()

    @app.post("/api/ego")
    async def ego_set(body: dict = Body(default={})):
        """{"enabled": true|false}: Beni's own personality (gestures, touch, "Beni Beni", dancing to music).
        Stored on Beni; the gateway pauses it while the brain moves Beni."""
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            await _ego().set(bool(body.get("enabled")))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, str(e))
        return _ego_status()

    @app.post("/api/ego/stand")
    async def ego_stand(body: dict = Body(default={})):
        """{"minutes": 1..60}: stand Beni up and leave it standing (no auto-fold) so its personality can act;
        {"minutes": 0}: fold it again. Someone driving, STOP or Sit end it too."""
        if link.mode == "live" and link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            minutes = float(body.get("minutes", 15))
        except (TypeError, ValueError):
            raise HTTPException(400, "minutes must be a number")
        if not math.isfinite(minutes):
            raise HTTPException(400, "minutes must be a number")
        d = link.drive
        if minutes > 0 and d.state == "paused":
            raise HTTPException(409, "Beni is e-stopped: release it first")
        try:
            if minutes <= 0:
                if d.owner == "ego" and d.state == "armed":
                    d.disarm("Beni's free time is over: folding")
                return _ego_status()
            if d.state == "armed" and d.owner not in (None, "ego"):
                raise HTTPException(409, "someone is driving Beni")
            if d.state != "armed":
                d.engage()
                d.arm(owner="ego")
            d.stand_hold(minutes * 60)
        except DriveError as e:
            raise HTTPException(409, str(e))
        _drive_status()
        return _ego_status()

    # ---------------------------------------------------------------- senses (beni/senses.py)
    def _senses():
        s = getattr(link, "senses", None)
        if s is None:
            raise HTTPException(503, "senses are not available")
        return s

    @app.get("/api/senses")
    async def senses_status():
        """Gestures and touches: recent events, what Beni sees now, the bindings, the gesture lab."""
        return _senses().status()

    @app.post("/api/senses/settings")
    async def senses_settings(body: dict = Body(default={})):
        """{"settings": {"react", "notes", "custom": bool}, "bindings": {key: {"action", "arg"}}}."""
        try:
            return _senses().update(body.get("settings"), body.get("bindings"))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/senses/label")
    async def senses_label(body: dict = Body(default={})):
        """{"raw": class id, "name": "fist"} names one of the classifier's classes ("" forgets the name)."""
        try:
            return _senses().set_label(int(body.get("raw")), body.get("name"))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/senses/name")
    async def senses_name(body: dict = Body(default={})):
        """{"key": "g102", "name": "OK sign"}: rename one of Beni's own gestures ("" = the default name)."""
        try:
            return _senses().set_name(str(body.get("key") or ""), body.get("name"))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/senses/capture")
    async def senses_capture(body: dict = Body(default={})):
        """{"name": "fist", "seconds": 3}: the gesture lab. Hold the gesture up to Beni's camera; the class it
        sees most is given the name."""
        try:
            return _senses().start_capture(str(body.get("name") or ""), float(body.get("seconds") or 3))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/senses/test")
    async def senses_test(body: dict = Body(default={})):
        """{"key": "g102" | "t201" | "r118"}: a pretend gesture or touch, through its binding like a real one."""
        try:
            return _senses().simulate(str(body.get("key") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/senses/unparsed")
    async def senses_unparsed():
        """Gesture records no layout fitted (hex): for fixing the decoder."""
        return _senses().unparsed

    # ---------------------------------------------------------------- follow-me (beni/follow.py)
    def _follow():
        f = getattr(link, "follow", None)
        if f is None:
            raise HTTPException(503, "follow is not available in simulator mode")
        return f

    @app.get("/api/follow")
    async def follow_status():
        return _follow().status()

    @app.post("/api/follow/start")
    async def follow_start(body: dict = Body(default={})):
        """{"mode": "spotlight"|"tail"|"parallel", "target_id": n (optional: current or largest), and optionally
        "dist_m" (0 = Beni's default, 1..5), "angle_deg" (offset, parallel), "orbit" ("cw"|"ccw"|"none": circle
        the person; Beni must stand), "view" (spotlight: "first"|"third"), "orbit_speed" (m/s)}. Options persist
        across restarts of the mode; calling it again while following updates them.
        spotlight = head locks on the target; tail/parallel = Beni drives after it (must be standing)."""
        from beni.follow import FollowError
        try:
            tid = body.get("target_id")
            opts = {k: body[k] for k in ("dist_m", "angle_deg", "orbit", "view", "orbit_speed") if k in body}
            return await _follow().start(str(body.get("mode", "spotlight")), int(tid) if tid is not None else None, **opts)
        except (FollowError, TimeoutError, ConnectionError) as e:
            raise HTTPException(409, str(e))

    @app.post("/api/drive/omni")
    async def drive_omni(body: dict = Body(default={})):
        """{"on": true|false}: omni drive. The camera keeps pointing where it points and Beni's body steers (or
        reverses) under it towards the stick direction. Not with Watch / Follow."""
        from beni.follow import FollowError
        try:
            r = await _follow().set_omni(bool(body.get("on")))
        except (FollowError, TimeoutError, ConnectionError) as e:
            raise HTTPException(409, str(e))
        _drive_status()
        return r

    @app.post("/api/follow/stop")
    async def follow_stop():
        return await _follow().stop()

    @app.get("/api/privacy/analytics")
    async def privacy_analytics(limit: int = 200, event: str = ""):
        """Telemetry Beni hands to the app for Mondo's cloud (status/gateway/analytics_event_transfer),
        logged locally and never forwarded: beni/analytics.py."""
        log = getattr(link, "analytics", None)
        if log is None:
            return {"total_unique": 0, "offers_seen": 0, "by_event": {}, "events": []}
        return log.query(limit, event)

    @app.get("/api/events")
    async def events(since: int = 0, limit: int = 200):
        ev = [e for e in link.events if e["ts"] > since and e["level"] != "debug"]
        return ev[-limit:]

    @app.get("/api/messages")
    async def messages(limit: int = 200, topic: str = ""):
        ms = [m for m in link.messages if topic in m["topic"]]
        return ms[-limit:]

    @app.get("/api/config")
    async def get_config():
        return cfg.public()

    @app.put("/api/config")
    async def put_config(patch: dict = Body(...)):
        if "beni_hosts" in patch and isinstance(link, BeniLink):
            link.cfg.hosts = [h for h in patch["beni_hosts"] if isinstance(h, str)]
            cfg.beni_hosts = list(link.cfg.hosts)
            await link.reconnect()
        return {"ok": True}

    @app.get("/api/snapshot.jpg")
    async def snapshot(width: int = 1280, mode: str = "latest"):
        from beni.snapshot import SnapshotUnavailable
        try:
            jpg, meta = await link.snapshot(max(160, min(width, 3840)), "key" if mode == "key" else "latest")
        except SnapshotUnavailable as e:
            raise HTTPException(503, str(e))
        return Response(jpg, media_type="image/jpeg", headers={
            "Cache-Control": "no-store", "X-Beni-Frame-Ns": str(meta.get("frame_ns", 0)),
            "X-Beni-Age-Ms": str(meta.get("age_ms", 0)), "X-Beni-Mode": str(meta.get("mode"))})

    @app.get("/api/video.ts")
    async def video_ts():
        """Beni's native HEVC (stream copy) as MPEG-TS, for go2rtc on the compose network."""
        relay = getattr(link, "ts", None)
        if relay is None:
            raise HTTPException(503, "native video is not available in simulator mode")
        from fastapi.responses import StreamingResponse
        return StreamingResponse(relay.stream(), media_type="video/mp2t",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/video.mp4")
    async def video_mp4():
        """Beni's native HEVC (stream copy) as fragmented MP4, for the browser's own (hardware) decoder through
        Media Source Extensions: what the phone's WebView plays in away mode (beni/livevideo.py TsRelay)."""
        relay = getattr(link, "mp4", None)
        if relay is None:
            raise HTTPException(503, "native video is not available in simulator mode")
        from fastapi.responses import StreamingResponse
        return StreamingResponse(relay.stream(), media_type="video/mp4",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/video.mjpg")
    async def video_mjpg():
        """Live video as MJPEG (multipart/x-mixed-replace) for an <img>: beni/livevideo.py."""
        live = getattr(link, "live", None)
        if live is None:
            raise HTTPException(503, "live video is not available in simulator mode")
        if not live.running_or_startable():
            raise HTTPException(503, live.error or "ffmpeg is not installed on the gateway host")
        from fastapi.responses import StreamingResponse
        from beni.livevideo import media_type
        return StreamingResponse(live.stream(), media_type=media_type(), headers={
            "Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------------- audio (beni/audio.py)
    def _audio():
        a = getattr(link, "audio", None)
        if a is None:
            raise HTTPException(503, "audio is not available in simulator mode")
        return a

    @app.get("/api/audio/status")
    async def audio_status():
        return _audio().status()

    @app.post("/api/audio/sound")
    async def audio_sound(body: dict = Body(default={})):
        """{"effect": 0|1} plays one of Beni's two built-in effects (speaker/play); {"name": "happy"} plays a
        synthesized personality sound through Beni's speaker (talk-back path)."""
        from beni import audio as A
        if "effect" in body:
            return await cmd("speaker", "play", call={"data": {"soundEffectId": int(body["effect"])}})
        name = str(body.get("name", ""))
        if name not in A.SYNTH:
            raise HTTPException(400, "unknown sound %r (one of %s)" % (name, ", ".join(sorted(A.SYNTH))))
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        bridge = _audio()
        try:
            packets = await asyncio.to_thread(A.encode_clip, A.synth_args(name), None)
            await bridge.play_clip(packets, name)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"ok": True, "name": name, "packets": len(packets), "seconds": round(len(packets) * 0.02, 2)}

    # ---------------------------------------------------------------- games (beni/games.py)
    @app.get("/api/games")
    async def games_status():
        return link.games.status()

    @app.post("/api/games/start")
    async def games_start(body: dict = Body(default={})):
        from beni.games import GameError
        try:
            return await link.games.start(int(body.get("game", 0)))
        except (GameError, ValueError) as e:
            raise HTTPException(409, str(e))

    @app.post("/api/games/action")
    async def games_action(body: dict = Body(default={})):
        from beni.games import GameError
        try:
            return await link.games.action(str(body.get("action", "")))
        except GameError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/games/exit")
    async def games_exit():
        return await link.games.exit()

    @app.get("/api/faults")
    async def faults():
        """Beni's active health faults with plain-English explanations (beni/faults.py)."""
        return link.faults.status()

    @app.get("/api/faults/boot")
    async def faults_boot(refresh: bool = False):
        """What Beni's fault monitor did since it powered on (its black-box events.log), with the harmless
        start-up glitches labelled (beni/bootlog.py): the sad beeps at power-on."""
        b = getattr(link, "bootlog", None)
        if b is None:
            raise HTTPException(503, "not available in simulator mode")
        return await b.status(refresh)

    # ---------------------------------------------------------------- eyes (beni/eyes.py)
    @app.get("/api/eyes")
    async def eyes_status():
        return link.eyes.status()

    @app.post("/api/eyes")
    async def eyes_set(body: dict = Body(default={})):
        """{"pattern": auto|default|off|color|rainbow|police|scanner|party|computer|breathe|pirate,
        "color": "rrggbb" (for color), "seconds": n (0 = until changed)}"""
        try:
            return link.eyes.set_manual(body.get("pattern"), body.get("color"), float(body.get("seconds") or 0))
        except ValueError as e:
            raise HTTPException(400, str(e))

    # ---------------------------------------------------------------- soundboard (beni/sfx.py)
    @app.get("/api/sfx")
    async def sfx_list():
        from beni import sfx
        sfx.prewarm()                       # render the board in the background so taps are instant
        return {"groups": sfx.catalogue()}

    @app.post("/api/sfx/{sid}")
    async def sfx_play(sid: str):
        from beni import sfx
        if sid not in sfx.SOUNDS:
            raise HTTPException(404, "unknown sound %r" % sid)
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            return await sfx.play(_audio(), sid, link)
        except RuntimeError as e:           # already playing something, ffmpeg failed
            raise HTTPException(409, str(e))
        except Exception as e:  # noqa: BLE001 - TTS server down etc.
            raise HTTPException(502, "could not make that sound: %s" % e)

    @app.post("/api/audio/play")
    async def audio_play(request: Request):
        """Raw body = any audio file ffmpeg can read (mp3, wav, ogg, m4a...); first 30 s are played on Beni."""
        from beni import audio as A
        data = await request.body()
        if not data or len(data) > 20 * 1024 * 1024:
            raise HTTPException(400, "send an audio file (<= 20 MB) as the request body")
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        bridge = _audio()
        try:
            packets = await asyncio.to_thread(A.encode_clip, ["-i", "pipe:0"], data)
            await bridge.play_clip(packets, "upload")
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"ok": True, "packets": len(packets), "seconds": round(len(packets) * 0.02, 2)}

    @app.post("/api/voice/say")
    async def voice_say(body: dict = Body(default={})):
        """{"text": "...", "voice": "af_heart"}: kokoro text-to-speech out of Beni's speaker."""
        from beni import voice as V
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        try:
            b = getattr(link, "brain", None)            # default to Beni's voice (brain settings)
            v = body.get("voice") or (b.settings.get("voice") if b is not None else None)
            return await V.say(_audio(), str(body.get("text", "")), v)
        except (V.VoiceError, RuntimeError) as e:
            raise HTTPException(409, str(e))

    @app.get("/api/voice/voices")
    async def voice_voices():
        from beni import voice as V
        try:
            return {"default": V.DEFAULT_VOICE, "voices": await V.voices()}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, "voices unavailable: %s" % e)

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(request: Request):
        """Raw body = audio from the browser (webm/ogg/mp4/wav) -> {"text": ...} via speaches/Whisper."""
        from beni import voice as V
        data = await request.body()
        if not data or len(data) > 10 * 1024 * 1024:
            raise HTTPException(400, "send audio (<= 10 MB) as the request body")
        try:
            return {"text": await V.stt(data)}
        except V.VoiceError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/audio/encoding")
    async def audio_encoding(body: dict = Body(default={})):
        """Playback packet shape: {"type": encodingType, "header": "seq"|"empty"|"none", "pad": bool}."""
        a = _audio()
        if "type" in body:
            a.encoding_type = int(body["type"])
        if body.get("header") in ("seq", "empty", "none"):
            a.header = body["header"]
        if "pad" in body:
            a.pad = bool(body["pad"])
        return a.status()

    @app.post("/api/audio/format_test")
    async def audio_format_test(body: dict = Body(default={})):
        """{"variant": 0..8} plays ONE packet-shape variant (A..I) as a 1 s two-tone chirp, then restores
        the default shape. Without "variant": the old sweep (variant n = n beeps)."""
        from beni import audio as A
        if link.state != "ready":
            raise HTTPException(409, "Beni is not connected")
        a = _audio()
        saved = (a.encoding_type, a.header, a.pad)
        vs = A.FORMAT_VARIANTS
        try:
            if "variant" in body:
                i = int(body["variant"])
                if not 0 <= i < len(vs):
                    raise HTTPException(400, "variant 0..%d" % (len(vs) - 1))
                a.encoding_type, a.header, a.pad = vs[i]["encoding_type"], vs[i]["header"], vs[i]["pad"]
                packets = await asyncio.to_thread(A.encode_clip, A.synth_args("uh-oh"), None)
                await a.play_clip(packets, "format-%s" % "ABCDEFGHI"[i])
                return {"ok": True, "variant": "ABCDEFGHI"[i], **vs[i]}
            played = []
            for n, v in enumerate(vs, start=1):
                a.encoding_type, a.header, a.pad = v["encoding_type"], v["header"], v["pad"]
                packets = await asyncio.to_thread(A.encode_clip, A.beeps_args(n), None)
                await a.play_clip(packets, "format-test-%d" % n)
                played.append({"beeps": n, **v})
                await asyncio.sleep(1.5)
            return {"ok": True, "variants": played}
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        finally:
            a.encoding_type, a.header, a.pad = saved

    @app.websocket("/api/audio/ws")
    async def audio_ws(sock: WebSocket):
        """Binary audio, both ways, s16le 48 kHz mono. Server -> client: Beni's mic in 20 ms frames.
        Client -> server: text {"type": "talk", "on": true|false}; binary = mic PCM while talking."""
        await sock.accept()
        bridge = getattr(link, "audio", None)
        if bridge is None or link.state != "ready":
            await sock.close(code=1013)
            return
        q, talking, sender = None, False, None

        async def pump():
            while True:
                await sock.send_bytes(await q.get())

        try:
            q = await bridge.listen()                  # inside the try: a failed audio/op still unlistens
            sender = asyncio.create_task(pump())
            while True:
                msg = await sock.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    if talking:
                        bridge.talk_pcm(msg["bytes"])
                elif msg.get("text"):
                    try:
                        m = json.loads(msg["text"])
                    except ValueError:
                        continue
                    if m.get("type") == "talk":
                        if m.get("on") and not talking:
                            talking = True
                            await bridge.talk_start()
                        elif not m.get("on") and talking:
                            talking = False
                            bridge.talk_stop()
        except (WebSocketDisconnect, RuntimeError, TimeoutError, ConnectionError):
            pass
        finally:
            if sender is not None:
                sender.cancel()
            if talking:
                bridge.talk_stop()
            if q is not None:
                bridge.unlisten(q)

    @app.get("/api/video/status")
    async def video_status():
        return link.video_status()

    @app.post("/api/debug/media_capture")
    async def media_capture(body: dict = Body(default={})):
        try:
            path = link.start_media_capture(float(body.get("seconds", 10)))
        except (TypeError, ValueError) as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"ok": True, "path": path}

    @app.get("/api/debug/bundle")
    async def bundle():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("link.json", json.dumps(link.status(), indent=1))
            z.writestr("device.json", json.dumps(link.device, indent=1, default=str))
            z.writestr("state.json", json.dumps(link.state_snapshot(), indent=1, default=str))
            z.writestr("events.json", json.dumps(list(link.events), indent=1, default=str))
            z.writestr("messages.json", json.dumps(list(link.messages), indent=1, default=str))
            z.writestr("config.json", json.dumps(cfg.public(), indent=1))
            z.writestr("commands.json", json.dumps(catalog.commands(), indent=1))
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="beni-debug-%d.zip"' % int(time.time())})

    # ---------------------------------------------------------------- WebSocket
    @app.websocket("/api/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        q: asyncio.Queue = asyncio.Queue()
        chans: set[str] = {"link", "events", "device"}

        async def pump():
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), WS_PING_S)
                except asyncio.TimeoutError:            # quiet: a ping, so the app can tell a stalled socket
                    msg = {"type": "ping", "ts": now_ms()}
                await sock.send_json(msg)

        sender = None
        drove = None                                # the client id this socket drove with (stick input)
        last_drive_err = None
        try:
            hub.clients[sock] = (chans, q)          # registered inside the try: a hangup now still cleans up
            await sock.send_json({"type": "hello", "version": "1", "mode": link.mode, "link": link.status()})
            sender = asyncio.create_task(pump())
            while True:
                msg = await sock.receive_json()
                t = msg.get("type")
                if t == "subscribe":
                    chans.update(c for c in msg.get("channels", []) if c in WS_TYPES)
                    if "state" in msg.get("channels", []):
                        for k, v in link.state_snapshot().items():
                            q.put_nowait({"type": "state", "key": k, "data": v})
                elif t == "unsubscribe":
                    chans.difference_update(msg.get("channels", []))
                elif t == "drive":
                    # high-rate stick input: {"type": "drive", "axes": {"forward": .., "turn": ..}} or
                    # {"type": "drive", "engage": true}. Errors are reported once per state change.
                    try:
                        if msg.get("engage"):
                            link.drive.engage()
                        if isinstance(msg.get("axes"), dict):
                            link.drive.update(owner=msg.get("client"),
                                              **{k: v for k, v in msg["axes"].items() if isinstance(k, str)})
                            drove = msg.get("client") or ""
                        last_drive_err = None
                    except DriveError as e:
                        if str(e) != last_drive_err:
                            last_drive_err = str(e)
                            q.put_nowait({"type": "drive_error", "data": {"error": str(e), "state": link.drive.state}})
                elif t == "game_input":
                    # phone motion for the tilt games: {"type": "game_input", "acc": [g], "gyro": [deg/s],
                    # "att": [roll, pitch, yaw deg], "period_us": n}
                    g = getattr(link, "games", None)
                    if g is not None and hasattr(g, "feed_input"):
                        try:
                            await g.feed_input(msg.get("acc") or [0, 0, 0], msg.get("gyro") or [0, 0, 0],
                                               msg.get("att") or [0, 0, 0], int(msg.get("period_us") or 20000))
                        except Exception:  # noqa: BLE001 - a dropped sample is harmless
                            pass
                elif t == "cmd":
                    try:
                        group, name = str(msg.get("path", "")).split("/", 1)
                        res = await cmd(group, name, call=msg)
                    except (HTTPException, ValueError) as e:
                        res = {"ok": False, "path": msg.get("path"), "error": getattr(e, "detail", str(e))}
                    q.put_nowait({"type": "cmd_result", "id": msg.get("id"), "data": res})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if sender is not None:
                sender.cancel()
            hub.clients.pop(sock, None)
            # halt now if this socket was still the one driving (not if the brain or another device has the
            # drive since); auto-fold follows if nobody returns
            if drove is not None and link.drive.state == "armed" and (link.drive.owner or "") == drove:
                link.drive.estop("driving client disconnected")

    # ---------------------------------------------------------------- PWA (optional, if built)
    dist = os.path.realpath(cfg.web_dist)
    if os.path.isdir(dist):
        no_cache = {"sw.js", "index.html", "manifest.webmanifest", "offline.html"}

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404, "not found")
            target = os.path.realpath(os.path.join(dist, full_path))
            if not (target == dist or target.startswith(dist + os.sep)):
                raise HTTPException(404, "not found")          # path traversal
            if not os.path.isfile(target):
                target = os.path.join(dist, "index.html")        # client-side routes (/pilot, /lab, …)
            name = os.path.basename(target)
            headers = {"Cache-Control": "no-cache"} if name in no_cache else {
                "Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in target else {}
            if name == "sw.js":
                headers["Service-Worker-Allowed"] = "/"
            return FileResponse(target, headers=headers)

    return app
