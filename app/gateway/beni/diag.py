"""Diagnostics in one place: link health, safety, Beni's own position source, faults and refusals, Beni's
recording sessions (black-box :8080 /sorties) and its parameter centre (:8083 params_export.json). Read-only: GET
only, cached (re_work/media/fw/LOCAL_SERVICES.md)."""
from __future__ import annotations

import time

import httpx

from beni import gallery

PARAMS_PORT = 8083
SORTIES_TTL_S = 60.0
PARAMS_TTL_S = 300.0


class Diag:
    def __init__(self, link, sn: str):
        self.link, self.sn = link, sn
        self.host = "%s.lz100.mondorobotics.internal" % sn
        self._cache: dict[str, tuple[float, object]] = {}

    async def _fetch(self, port: int, path: str, ttl: float):
        hit = self._cache.get(path)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        ip = (getattr(self.link, "target", None) or {}).get("ip")
        if not ip:
            raise RuntimeError("Beni's address is unknown")
        async with httpx.AsyncClient(**gallery.https_kw(), timeout=httpx.Timeout(5, read=10),
                                     headers={"authorization": "Bearer " + gallery.APP_LOCAL_BEARER,
                                              "host": self.host}) as c:
            r = await c.get("https://%s:%d%s" % (ip, port, path), extensions={"sni_hostname": self.host})
            r.raise_for_status()
            v = r.json()
        self._cache[path] = (time.monotonic(), v)
        return v

    async def sorties(self) -> list[dict]:
        d = await self._fetch(8080, "/sorties", SORTIES_TTL_S)
        out = []
        for s in (d or {}).get("sorties") or []:
            out.append({"id": s.get("sortie_id"), "start": s.get("sortie_start_timestamp"), "duration": s.get("duration"),
                        "size_mb": s.get("size_mb"), "crash": bool(s.get("has_crash"))})
        return out

    async def params(self) -> dict:
        d = await self._fetch(PARAMS_PORT, "/files/params_export.json", PARAMS_TTL_S)
        return {p.get("key"): p.get("value") for p in d or [] if isinstance(p, dict) and p.get("key")}

    def _stream(self, key: str) -> dict:
        st = self.link.streams.get(key)
        return (st.value if st else None) or {}

    async def summary(self) -> dict:
        link = self.link
        perf = {k: v for k, v in self._stream("data/vt/perf_data").items() if not k.startswith("_")}
        drive = getattr(link, "drive", None)
        out = {"link": link.status() if hasattr(link, "status") else None, "perf": perf,
               "safety": {"avoidance": getattr(drive, "avoidance", None), "lux": link._camera_lux()
                          if hasattr(link, "_camera_lux") else None},
               "pose": link.pose.status() if getattr(link, "pose", None) is not None else None,
               "faults": link.faults.status() if getattr(link, "faults", None) is not None else None,
               "battery": self._stream("status/pmu/osd_status").get("soc")}
        for name, fn in (("sorties", self.sorties), ("params", self.params)):
            try:
                out[name] = await fn()
            except Exception as e:  # noqa: BLE001
                out[name] = None
                out.setdefault("errors", {})[name] = "%s: %s" % (type(e).__name__, e)
        return out
