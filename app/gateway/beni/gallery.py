"""Gallery: Beni's recordings over its local HTTPS media server (port 8084), no cloud.

re_work/media/GALLERY.md (static RE + live read-only checks, 2026-11-17):
  - GET /media/sessions?limit&cursor, /media/sessions/{sid}, /media/files?limit&cursor&session_id,
    /media/files/{id}, /media/files/{id}/content (HEAD + Range supported, ~11 MB/s on the LAN).
  - Auth: a static bearer token that is a literal in the official app (same for every Beni [I]).
  - TLS: Beni's leaf is issued by "LZ100 Sub CA Mock" for <SN>.lz100.mondorobotics.internal; we pin that CA
    (beni/certs/lz100_sub_ca_mock.pem, partial-chain) and send the name via SNI.
  - Each recording = 3 files sharing a stem: .mp4 (4K60 HEVC + AAC), .lrv (720p HEVC preview, no audio),
    .thm (720p JPEG thumbnail).
Read-only by design; deleting is not implemented here.
"""
from __future__ import annotations

import asyncio
import os
import re
import ssl
from typing import AsyncIterator

import httpx

from beni import netbind

PORT = int(os.environ.get("BENI_MEDIA_PORT", "8084"))
APP_LOCAL_BEARER = "mB4W0zOuQOMgyH1Slzcai0UsneRxEpQ4eLloqEC4cGk"   # app literal (pp+0x1cda0); never returned by our API
CA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs", "lz100_sub_ca_mock.pem")
_ID = re.compile(r"^[0-9]{1,12}$")
_SID = re.compile(r"^[A-Za-z0-9_]{1,64}$")
CONTENT_TYPES = {"mp4": "video/mp4", "lrv": "video/mp4", "thm": "image/jpeg", "jpg": "image/jpeg"}


class GalleryError(RuntimeError):
    def __init__(self, msg: str, status: int = 502):
        super().__init__(msg)
        self.status = status


def https_kw(transport: httpx.AsyncBaseTransport | None = None, max_connections: int = 4) -> dict:
    """httpx.AsyncClient arguments for HTTPS to Beni: a test transport if given; in the phone's away mode a
    transport whose sockets are bound to Beni's hotspot (beni/netbind.py); otherwise the pinned CA."""
    if transport is not None:
        return {"transport": transport}
    ctx = _ssl_context()
    bound = netbind.transport(ctx, max_connections)
    return {"transport": bound} if bound is not None else {"verify": ctx}


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=CA_FILE)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return ctx


def content_type(file_name: str) -> str:
    return CONTENT_TYPES.get(file_name.rsplit(".", 1)[-1].lower(), "application/octet-stream")


def group_recordings(sessions: list[dict], files: list[dict]) -> list[dict]:
    """Group files by session like the app: one entry per session with its video / preview / thumbnail."""
    by_sid: dict[str, list[dict]] = {}
    for f in files:
        by_sid.setdefault(f.get("session_id") or "", []).append(f)
    out = []
    for s in sessions:
        fs = by_sid.get(s["session_id"], [])
        pick = lambda t: next((f for f in fs if f.get("file_type") == t), None)   # noqa: E731
        video, lrv, thm = pick("video"), pick("lrv"), pick("thumbnail")
        out.append({
            "session_id": s["session_id"], "started_at": s.get("started_at"), "duration_ms": s.get("total_duration_ms"),
            "status": s.get("status"), "has_highlights": s.get("has_highlights"), "segments": s.get("segment_count"),
            "video": {k: video.get(k) for k in ("id", "file_name", "file_size", "width", "height", "fps")} if video else None,
            "preview_id": lrv.get("id") if lrv else None, "thumb_id": thm.get("id") if thm else None,
            "files": [{k: f.get(k) for k in ("id", "file_name", "file_type", "file_size")} for f in fs]})
    return out


class MediaServer:
    def __init__(self, link, sn: str, transport: httpx.AsyncBaseTransport | None = None):
        self.link, self.sn = link, sn
        self.host = "%s.lz100.mondorobotics.internal" % sn
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._ip: str | None = None

    def _ip_now(self) -> str:
        ip = (getattr(self.link, "target", None) or {}).get("ip")
        if not ip:
            raise GalleryError("Beni's address is unknown (not connected)", 503)
        return ip

    def client(self) -> httpx.AsyncClient:
        ip = self._ip_now()
        if self._client is None or ip != self._ip:
            old = self._client
            if old is not None:                          # Beni moved: close the old pool once it is idle
                try:
                    asyncio.get_running_loop().create_task(old.aclose())
                except RuntimeError:
                    pass
            self._ip = ip
            kw = https_kw(self._transport)
            self._client = httpx.AsyncClient(
                base_url="https://%s:%d" % (ip, PORT), timeout=httpx.Timeout(15, read=60),
                headers={"authorization": "Bearer " + APP_LOCAL_BEARER, "host": self.host},
                limits=httpx.Limits(max_connections=4), **kw)
        return self._client

    async def _get(self, path: str, params: dict | None = None) -> dict:
        try:
            r = await self.client().get(path, params=params, extensions={"sni_hostname": self.host})
        except httpx.HTTPError as e:
            raise GalleryError("Beni's media server is unreachable: %s" % type(e).__name__, 503)
        if r.status_code == 401:
            raise GalleryError("Beni rejected the media token (401)", 502)
        if r.status_code == 404:
            raise GalleryError("not found", 404)
        if r.status_code != 200:
            raise GalleryError("media server HTTP %d" % r.status_code, 502)
        return r.json()

    async def sessions(self, limit: int = 50, cursor: str | None = None) -> dict:
        return await self._get("/media/sessions", {"limit": max(1, min(limit, 100)), **({"cursor": cursor} if cursor else {})})

    async def files(self, session_id: str | None = None, limit: int = 100, cursor: str | None = None) -> dict:
        if session_id is not None and not _SID.match(session_id):
            raise GalleryError("bad session id", 400)
        p = {"limit": max(1, min(limit, 100))}
        if session_id:
            p["session_id"] = session_id
        if cursor:
            p["cursor"] = cursor
        return await self._get("/media/files", p)

    async def file(self, file_id: str) -> dict:
        if not _ID.match(str(file_id)):
            raise GalleryError("bad file id", 400)
        return await self._get("/media/files/%s" % file_id)

    async def recordings(self, limit: int = 30, cursor: str | None = None) -> dict:
        s = await self.sessions(limit, cursor)
        files: list[dict] = []
        for sess in s.get("items", []):
            fcur = None
            for _ in range(20):                                   # 100 per page, like the app
                page = await self.files(sess["session_id"], 100, fcur)
                files += page.get("items", [])
                fcur = page.get("next_cursor")
                if not page.get("has_more") or not fcur:
                    break
        return {"items": group_recordings(s.get("items", []), files), "next_cursor": s.get("next_cursor"),
                "has_more": s.get("has_more", False)}

    async def delete_session(self, session_id: str) -> dict:
        """DELETE /media/sessions/{sid}: removes the recording (video, preview, thumbnail) from Beni for good.
        The endpoint is the app's own (GALLERY.md [C]); the caller must have the person's confirmation."""
        if not _SID.match(session_id or ""):
            raise GalleryError("bad session id", 400)
        try:
            r = await self.client().request("DELETE", "/media/sessions/%s" % session_id,
                                            extensions={"sni_hostname": self.host})
        except httpx.HTTPError as e:
            raise GalleryError("Beni's media server is unreachable: %s" % type(e).__name__, 503)
        if r.status_code == 404:
            raise GalleryError("not found", 404)
        if r.status_code == 401:
            raise GalleryError("Beni rejected the media token (401)", 502)
        if r.status_code not in (200, 202, 204):
            raise GalleryError("Beni refused the delete: HTTP %d %s" % (r.status_code, r.text[:120]), 502)
        try:
            body = r.json() if r.content else {}
        except ValueError:
            body = {}
        return {"ok": True, "status": r.status_code, "session_id": session_id, "beni": body}

    async def read_range(self, file_id: str, start: int, end: int) -> bytes:
        """Bytes start..end (inclusive) of a file: for reading a recording's index and soundtrack only."""
        if not _ID.match(str(file_id)):
            raise GalleryError("bad file id", 400)
        try:
            async with self.client().stream("GET", "/media/files/%s/content" % file_id,
                                            headers={"range": "bytes=%d-%d" % (start, end)},
                                            extensions={"sni_hostname": self.host}) as r:
                if r.status_code == 206:
                    return await r.aread()
                # 200 = the Range was ignored: never read the whole (multi-GB) file to slice it
                raise GalleryError("media server HTTP %d to a range read" % r.status_code, 502 if r.status_code != 404 else 404)
        except httpx.HTTPError as e:
            raise GalleryError("Beni's media server is unreachable: %s" % type(e).__name__, 503)

    async def stream(self, file_id: str, range_header: str | None) -> tuple[int, dict, AsyncIterator[bytes], callable]:
        """Open /content (Range passthrough). Returns (status, headers, body iterator, close)."""
        if not _ID.match(str(file_id)):
            raise GalleryError("bad file id", 400)
        meta = await self.file(file_id)
        headers = {"range": range_header} if range_header else {}
        req = self.client().build_request("GET", "/media/files/%s/content" % file_id, headers=headers,
                                          extensions={"sni_hostname": self.host})
        try:
            resp = await self.client().send(req, stream=True)
        except httpx.HTTPError as e:
            raise GalleryError("Beni's media server is unreachable: %s" % type(e).__name__, 503)
        if resp.status_code not in (200, 206):
            await resp.aclose()
            raise GalleryError("media server HTTP %d" % resp.status_code, 502 if resp.status_code != 404 else 404)
        name = meta.get("file_name") or ("file-%s" % file_id)
        out = {"content-type": content_type(name), "accept-ranges": "bytes",
               "content-disposition": 'inline; filename="%s"' % name.replace('"', "")}
        for h in ("content-length", "content-range"):
            if resp.headers.get(h):
                out[h] = resp.headers[h]
        return resp.status_code, out, resp.aiter_bytes(256 * 1024), resp.aclose
