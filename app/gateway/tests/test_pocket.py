"""The gateway pieces the Android app's away mode relies on (the "pocket gateway" running on the phone):
the per-start access token, Beni's sockets bound to one network (beni/netbind.py), the Wi-Fi keeper switch
and the bundled ffmpeg override."""
import asyncio
import datetime
import os
import socket
import ssl
import tempfile

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from beni import audio, netbind, wifipersist
from server.app import create_app
from server.config import Config


def _client(token=""):
    cfg = Config()
    cfg.mode, cfg.web_dist, cfg.access_token = "sim", "/nonexistent", token
    return TestClient(create_app(cfg))


# ------------------------------------------------------------------ access token
def test_access_token_gates_every_request():
    with _client("s3cret") as c:
        assert c.get("/api/health").status_code == 401
        assert c.get("/api/health", headers={"cookie": "beni_access=wrong"}).status_code == 401
        assert c.get("/api/health", headers={"cookie": "x=1; beni_access=s3cret"}).status_code == 200
        assert c.get("/api/health", headers={"x-beni-access": "s3cret"}).status_code == 200
        assert c.get("/", headers={"x-beni-access": "nope"}).status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws") as ws:
                ws.receive_json()
        with c.websocket_connect("/api/ws", headers={"cookie": "beni_access=s3cret"}) as ws:
            assert ws.receive_json()["type"] == "hello"


def test_no_token_configured_means_no_gate():
    with _client("") as c:
        assert c.get("/api/health").status_code == 200


def test_token_never_exposed():
    cfg = Config()
    cfg.access_token = "s3cret"
    assert "access_token" not in cfg.public() and "s3cret" not in repr(cfg.public())


# ------------------------------------------------------------------ netbind
@pytest.fixture
def binder():
    bound = []
    netbind.set_binder(lambda s: bound.append(s.fileno()))
    yield bound
    netbind.set_binder(None)


def test_inactive_netbind_changes_nothing():
    assert not netbind.active()
    assert netbind.udp_socket("127.0.0.1", 9) is None
    assert netbind.transport(ssl.create_default_context()) is None


def test_udp_socket_is_bound_then_connected(binder):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    s = netbind.udp_socket("127.0.0.1", srv.getsockname()[1])
    try:
        assert binder == [s.fileno()]
        s.send(b"ucp:sync")
        assert srv.recv(64) == b"ucp:sync"
    finally:
        s.close()
        srv.close()


def test_binder_failure_closes_the_socket():
    def refuse(sock):
        raise OSError("Beni's network is gone")
    netbind.set_binder(refuse)
    try:
        with pytest.raises(OSError):
            netbind.udp_socket("127.0.0.1", 9)
    finally:
        netbind.set_binder(None)


def _self_signed(host: str):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .sign(key, hashes.SHA256()))
    d = tempfile.mkdtemp()
    cp, kp = os.path.join(d, "c.pem"), os.path.join(d, "k.pem")
    with open(cp, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(kp, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    return cp, kp


def test_bound_https_with_sni_like_the_gallery(binder):
    """The gallery connects to Beni's IP and names its certificate host only via SNI (pinned CA)."""
    host = "RAARDXXXXXXXXXXX.lz100.mondorobotics.internal"
    cp, kp = _self_signed(host)

    async def run():
        srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv_ctx.load_cert_chain(cp, kp)
        seen = {}

        async def handle(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            seen["head"] = head.decode()
            body = b'{"ok": true}'
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\n\r\n%s"
                         % (len(body), body))
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=srv_ctx)
        port = server.sockets[0].getsockname()[1]
        ctx = ssl.create_default_context(cafile=cp)
        t = netbind.transport(ctx)
        assert isinstance(t, netbind.BoundTransport)
        async with httpx.AsyncClient(transport=t, base_url="https://127.0.0.1:%d" % port,
                                     headers={"host": host}) as c:
            r = await c.get("/media/sessions", extensions={"sni_hostname": host})
        server.close()
        await server.wait_closed()
        return r, seen

    r, seen = asyncio.run(run())
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "GET /media/sessions" in seen["head"]
    assert len(binder) == 1                       # the connection's socket went through the binder


def test_bound_https_refuses_the_wrong_certificate(binder):
    cp, kp = _self_signed("someone-else.example")

    async def run():
        srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv_ctx.load_cert_chain(cp, kp)
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=srv_ctx)
        port = server.sockets[0].getsockname()[1]
        try:
            async with httpx.AsyncClient(transport=netbind.transport(ssl.create_default_context()),
                                         base_url="https://127.0.0.1:%d" % port) as c:
                await c.get("/", extensions={"sni_hostname": "x.lz100.mondorobotics.internal"})
        finally:
            server.close()
            await server.wait_closed()

    with pytest.raises(httpx.ConnectError):
        asyncio.run(run())


def test_gallery_clients_use_the_bound_transport(binder):
    from beni import gallery
    assert isinstance(gallery.https_kw()["transport"], netbind.BoundTransport)
    sentinel = httpx.MockTransport(lambda r: httpx.Response(200))
    assert gallery.https_kw(sentinel) == {"transport": sentinel}      # tests' own transports still win


# ------------------------------------------------------------------ Wi-Fi keeper, ffmpeg
def test_wifi_keeper_switched_off(monkeypatch):
    class Link:
        state = "ready"
    monkeypatch.setattr(wifipersist, "ENABLED", False)
    w = wifipersist.WifiPersist(Link(), None)

    async def never(*a, **k):
        raise AssertionError("must not run")
    w.run = never
    assert asyncio.run(w.maybe_run()) is None


def test_bundled_ffmpeg_overrides_path(monkeypatch):
    monkeypatch.setenv("BENI_FFMPEG", "/data/app/x/lib/arm64/libffmpeg.so")
    assert audio.ffmpeg_path() == "/data/app/x/lib/arm64/libffmpeg.so"
    assert audio.ffmpeg() == "/data/app/x/lib/arm64/libffmpeg.so"


def test_h264_copy_refused_without_an_h264_encoder(monkeypatch):
    monkeypatch.setattr(audio, "has_encoder", lambda name: False)
    with _client() as c:
        r = c.get("/api/gallery/files/123/h264")
        assert r.status_code == 501 and "H.264" in r.json()["detail"]


def test_has_encoder_reads_ffmpeg(monkeypatch):
    import subprocess

    class R:
        stdout = b" V....D libx264              libx264 H.264\n A....D libopus  Opus\n"
    monkeypatch.setattr(audio, "_ENCODERS", {})
    monkeypatch.setattr(audio, "ffmpeg", lambda: "/x/ffmpeg")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R())
    assert audio.has_encoder("libx264") and audio.has_encoder("libopus") and not audio.has_encoder("libx265")


# ------------------------------------------------------------------ the Claude key, for the phone
def test_claude_key_shared_for_away_mode(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-123")
    with _client() as c:
        r = c.get("/api/pocket/claude-key")
        assert r.status_code == 200 and r.json() == {"key": "sk-ant-test-123"}
        assert r.headers["cache-control"] == "no-store"
        assert "sk-ant-test-123" not in c.get("/api/config").text          # only on its own endpoint


def test_claude_key_not_shared_when_off_or_missing(monkeypatch, tmp_path):
    from beni import brain
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-123")
    cfg = Config()
    cfg.mode, cfg.web_dist, cfg.share_claude_key = "sim", "/nonexistent", False
    with TestClient(create_app(cfg)) as c:                                # the phone's own gateway
        assert c.get("/api/pocket/claude-key").status_code == 404
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(brain, "KEY_FILE", str(tmp_path / "none"))
    with _client() as c:
        assert c.get("/api/pocket/claude-key").status_code == 404


# ------------------------------------------------------------------ native video for MSE (away mode)
def _hevc_clip():
    import shutil
    import subprocess
    exe = shutil.which("ffmpeg")
    if not exe or b"libx265" not in subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True).stdout:
        pytest.skip("needs ffmpeg with libx265 to make a test clip")
    r = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=960x720:rate=60",
                        "-t", "1", "-c:v", "libx265", "-x265-params", "bframes=0:log-level=none", "-f", "hevc", "pipe:1"],
                       capture_output=True, check=True)
    return r.stdout


def test_mp4_relay_streams_fragmented_mp4_with_hvcc():
    """GET /api/video.mp4 for the phone's WebView: init segment (with the HEVC decoder config), then a fragment
    per frame, stream-copied (no decoding)."""
    from beni.livevideo import TsRelay
    clip = _hevc_clip()

    class Frames:                                   # beni.snapshot.FrameStore's interface
        def __init__(self):
            self.on_au, self.params = [], {}

    frames = Frames()
    relay = TsRelay(frames, "mp4")

    async def run():
        out = bytearray()
        gen = relay.stream()
        first = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.2)
        assert len(frames.on_au) == 1 and relay.clients == 1
        frames.on_au[0](clip[:100], False)         # not a keyframe: ignored until one comes
        for _ in range(6):                         # a live stream never stops: past ffmpeg's 64 kB probe
            frames.on_au[0](clip, True)            # (the clip carries its own VPS/SPS/PPS)
        out += await asyncio.wait_for(first, 10)
        try:
            while out.count(b"moof") < 30:
                out += await asyncio.wait_for(gen.__anext__(), 10)
        finally:
            await gen.aclose()
        return bytes(out), relay.clients

    data, clients = asyncio.run(run())
    assert data[4:8] == b"ftyp" and b"moov" in data[:4096] and b"hvcC" in data[:4096]
    assert data.find(b"moov") < data.find(b"moof")
    assert clients == 0 and frames.on_au == []


def test_relay_rejects_unknown_containers():
    from beni.livevideo import TsRelay
    with pytest.raises(ValueError):
        TsRelay(None, "webm")
