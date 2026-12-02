"""The gateway on the phone ("away mode"): app/gateway's own code, run by PocketService in its own process.

PocketService (Kotlin) calls run(settings_json) on a background thread; it blocks until stop(). The settings
are BENI_* environment variables (server/config.py and the modules read them at import, so they are applied
before anything is imported; a new mode means a new process). When Beni is reached over its hotspot the
service passes bind_network=true and every socket to Beni is bound to that network (beni/netbind.py), so the
phone's mobile data stays the default route and the brain still reaches Claude. phone_voice=true swaps the home
AI server's Kokoro/Whisper for the phone's own speech engines (pocket_voice.py); Beni's wake word runs on the
ONNX Runtime Android library (onnxruntime.py here) with the models the service unpacked into BENI_OWW_MODELS.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time

_server = None
_lock = threading.Lock()


def _install_binder() -> None:
    from java import jclass  # Chaquopy's bridge to the app's Kotlin
    from beni import netbind

    net = jclass("uk.co.jmuk.beni.pocket.PocketNet")

    def bind(sock):
        if not net.bindFd(sock.fileno()):
            raise OSError("not on Beni's hotspot")

    netbind.set_binder(bind)


def run(settings_json: str) -> None:
    global _server
    settings = json.loads(settings_json)
    os.environ.update({k: str(v) for k, v in settings.get("env", {}).items()})
    # TLS to Claude: Python on Android finds no CA certificates of its own (httpcore2 looks in Linux paths), so
    # use certifi's bundle (extracted to a real file: build.gradle.kts extractPackages).
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())

    import uvicorn
    from server.app import create_app
    from server.config import Config

    if settings.get("bind_network"):
        _install_binder()
    if settings.get("phone_voice"):
        import pocket_voice
        pocket_voice.install()
    cfg = Config()
    app = create_app(cfg)
    _add_selftest(app)
    config = uvicorn.Config(app, host=cfg.bind, port=cfg.port, log_level="info", access_log=False,
                            ws_ping_interval=20, loop="asyncio", http="h11", ws="websockets")
    server = uvicorn.Server(config)
    with _lock:
        _server = server
    server.run()


def _add_selftest(app) -> None:
    """GET /api/pocket/selftest: try each phone-only piece once, right now. Claude (the key, TLS and the SDK
    the brain uses, with a tiny reply), the phone's text-to-speech, Beni's wake-word models on ONNX Runtime,
    and the bundled ffmpeg. They work the same in demo mode, so this checks away mode's AI without Beni."""

    async def check(fn):
        t0 = time.monotonic()
        try:
            res = await fn()
            return {"ok": True, **(res or {}), "ms": round((time.monotonic() - t0) * 1000)}
        except Exception as e:  # noqa: BLE001 - reported, not raised
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "ms": round((time.monotonic() - t0) * 1000)}

    async def claude():
        from beni import brain as B
        key = B.load_key()
        if not key:
            raise RuntimeError("no Claude key on this phone")
        from anthropic import AsyncAnthropic
        r = await AsyncAnthropic(api_key=key, max_retries=0, timeout=30).messages.create(
            model=B.MODEL, max_tokens=8, messages=[{"role": "user", "content": "Reply with just the word OK."}])
        return {"model": r.model, "reply": "".join(getattr(b, "text", "") for b in r.content).strip()[:40]}

    async def tts():
        from beni import voice as V
        wav = await V.tts("Hello, I'm Beni.")
        return {"bytes": len(wav)}

    async def wake_word():
        from beni import kws_oww
        w = await asyncio.to_thread(kws_oww.BeniWakeWord, rate=48000)
        await asyncio.to_thread(w.feed, b"\0" * 96000 * 2)        # 2 s of silence through all three models
        return {"score": round(w.last_score, 4), "chunks": w.chunks}

    async def ffmpeg():
        from beni import audio as A
        if not await asyncio.to_thread(A.has_encoder, "libopus"):
            raise RuntimeError("no libopus encoder in %s" % A.ffmpeg_path())
        return {"path": os.path.basename(A.ffmpeg_path() or "")}

    @app.get("/api/pocket/selftest")
    async def selftest():
        return {name: await check(fn) for name, fn in
                (("claude", claude), ("tts", tts), ("wake_word", wake_word), ("ffmpeg", ffmpeg))}

    app.router.routes.insert(0, app.router.routes.pop())   # ahead of the web app's catch-all route


def stop() -> None:
    with _lock:
        server = _server
    if server is not None:
        server.should_exit = True
