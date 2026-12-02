"""Gallery client against Beni's captured media-server JSON (httpx MockTransport, no robot)."""
import asyncio
import json
import os

import httpx
import pytest

from beni import gallery

DATA = os.path.join(os.path.dirname(__file__), "data")


class Link:
    target = {"ip": "192.0.2.1"}


def transport(seen):
    sessions = json.load(open(os.path.join(DATA, "sessions.json")))
    files = json.load(open(os.path.join(DATA, "files.json")))

    def handler(req: httpx.Request):
        seen.append(req)
        if req.headers.get("authorization") != "Bearer " + gallery.APP_LOCAL_BEARER:
            return httpx.Response(401, json={"error": "AUTH_REQUIRED"})
        p = req.url.path
        if p == "/media/sessions":
            return httpx.Response(200, json=sessions)
        if p == "/media/files":
            sid = req.url.params.get("session_id")
            items = [f for f in files["items"] if f["session_id"] == sid]
            return httpx.Response(200, json={"items": items, "next_cursor": None, "has_more": False})
        if p.startswith("/media/files/") and p.endswith("/content"):
            body = b"0123456789"
            if req.headers.get("range") == "bytes=2-4":
                return httpx.Response(206, content=body[2:5], headers={"content-range": "bytes 2-4/10", "content-length": "3"})
            return httpx.Response(200, content=body, headers={"content-length": "10"})
        if p.startswith("/media/files/"):
            fid = int(p.rsplit("/", 1)[1])
            f = next((x for x in files["items"] if x["id"] == fid), None)
            return httpx.Response(200, json=f) if f else httpx.Response(404)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_recordings_grouped_by_session():
    seen = []
    m = gallery.MediaServer(Link(), "RAARDXXXXXXXXXXX", transport=transport(seen))
    rec = asyncio.run(m.recordings())
    assert rec["items"] and all(r["video"] and r["thumb_id"] and r["preview_id"] for r in rec["items"])
    assert rec["items"][0]["video"]["file_name"].endswith(".mp4")
    assert all(r.headers["host"] == "RAARDXXXXXXXXXXX.lz100.mondorobotics.internal" for r in seen)


def test_stream_passes_range_and_validates_ids():
    m = gallery.MediaServer(Link(), "SN", transport=transport([]))
    files = json.load(open(os.path.join(DATA, "files.json")))["items"]
    fid = str(next(f["id"] for f in files if f["file_name"].endswith(".thm")))

    async def go():
        st, h, body, close = await m.stream(fid, "bytes=2-4")
        data = b"".join([c async for c in body])
        await close()
        return st, h, data
    st, h, data = asyncio.run(go())
    assert st == 206 and data == b"234" and h["content-range"] == "bytes 2-4/10" and h["content-type"] == "image/jpeg"
    with pytest.raises(gallery.GalleryError):
        asyncio.run(m.stream("../etc/passwd", None))
    with pytest.raises(gallery.GalleryError):
        asyncio.run(m.files("bad/sid"))


def test_ssl_context_pins_the_mock_ca():
    ctx = gallery._ssl_context()
    assert ctx.verify_mode.name == "CERT_REQUIRED"
    assert ctx.get_ca_certs() and "LZ100 Sub CA Mock" in json.dumps(ctx.get_ca_certs())


def test_delete_session_sends_delete_and_validates():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.method == "DELETE" and req.url.path == "/media/sessions/VID_20261117_171218":
            return httpx.Response(204)
        if req.method == "DELETE":
            return httpx.Response(404)
        return httpx.Response(500)

    m = gallery.MediaServer(Link(), "RAARDXXXXXXXXXXX", transport=httpx.MockTransport(handler))
    out = asyncio.run(m.delete_session("VID_20261117_171218"))
    assert out["ok"] and out["status"] == 204
    assert seen[-1].method == "DELETE" and seen[-1].headers["authorization"].startswith("Bearer ")
    with pytest.raises(gallery.GalleryError, match="not found"):
        asyncio.run(m.delete_session("VID_20990101_000000"))
    for bad in ("../etc", "VID_1; rm", ""):
        with pytest.raises(gallery.GalleryError, match="bad session id"):
            asyncio.run(m.delete_session(bad))
