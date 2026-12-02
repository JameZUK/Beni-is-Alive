"""Firmware: what each part of Beni runs, the update packages the gateway keeps, and installing one with Beni's
own update service (md_upgrade), no cloud. Control goes over the app link (ota/upgrade_control); the image
goes by TUS upload to md_upgrade's HTTPS :8085, with the same app bearer as the gallery
(re_work/media/fw/CONNECTIVITY.md §3 and §3.5b).

An install runs in steps:
  stage   = Start (task CREATED + upload grant) -> upload (RECEIVING) -> Beni verifies (VERIFYING) -> READY
  install = Install -> INSTALLING -> AWAITING_REBOOT -> Beni reboots -> CONFIRMING -> SUCCEEDED
The person confirms the install separately. Beni skips every part whose version already matches the package
(`skip_if_firmware_version_matched`). So re-installing the running package only updates the parts that are
behind: on 2026-11-20 that was the Motion Tracker, 26.09.18.52 -> 26.10.19.52.

Preconditions: connected, folded, battery >= 25 % (md_upgrade refuses below 25), nothing else installing.
Driving is locked from Install until the task ends.

Beni's bridge converts the control request into a C struct and drops it unless every field is present and
non-empty. A Query for "active" therefore still carries a full (dummy) task context.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import tomllib
import uuid
import zipfile

import httpx

from beni import codec

SERVICE_PORT = 8085
CHUNK = 8 * 1024 * 1024           # TUS PATCH limit on Beni (CHUNK_TOO_LARGE above 8 MiB)
UPLOAD_CHUNK_MAX = 32 * 1024 * 1024   # browser -> gateway chunks (nginx allows 64m)
MIN_BATTERY = 25
CONTROL = {"start": 0, "cancel": 1, "query": 3, "install": 4, "probe": 0x7F}
DONE_STATES = ("SUCCEEDED", "FAILED", "CANCELLED", "EXPIRED", "RECOVERY_REQUIRED")
DUMMY_TASK = {"sha256": "0" * 64, "size": 1, "version": "0.0.0.0", "originalFilename": "query.zip"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,159}\.zip$")
SERVICE_TIMEOUT_S = 5.0          # md_upgrade's /health and /status answer at once when it is up
INCOMING_KEEP_S = 6 * 3600       # a half-uploaded package older than this was abandoned: removed
VERSION_PARALLEL = 4             # get_module_version requests in flight at once
STATUS_WAIT_S = 6.0              # GET /api/firmware waits this long for a version sweep, then answers
PART_RE = re.compile(r"^lz\d+_([0-9A-Fa-f]{4})_V(\d+\.\d+\.\d+\.\d+)_")
FILE_RE = re.compile(r"^V(\d+\.\d+\.\d+\.\d+)_(0x[0-9A-Fa-f]+)_(.+?)_(\d+GB)(?:\.[0-9a-f]+)?\.zip$")

# host_id -> (name, group). Order is display order.
PARTS = [
    ("0300", "Main board (X5)", "core"), ("0301", "Camera board (A350)", "core"),
    ("0500", "Power board", "core"), ("0A00", "Battery", "core"),
    ("0200", "Hip motors", "motors"), ("0201", "Knee motors", "motors"),
    ("0202", "Wheel motors", "motors"), ("023F", "Head motor", "motors"),
    ("0701", "Motion Tracker · UWB", "accessories"), ("0702", "Motion Tracker · buttons", "accessories"),
    ("0711", "Motion Tracker 2 · UWB", "accessories"), ("0712", "Motion Tracker 2 · buttons", "accessories"),
    ("0721", "Motion Tracker 3 · UWB", "accessories"), ("0722", "Motion Tracker 3 · buttons", "accessories"),
    ("0731", "Motion Tracker 4 · UWB", "accessories"), ("0732", "Motion Tracker 4 · buttons", "accessories"),
    ("0503", "Charging base", "accessories"), ("0504", "Charger chip", "core"), ("0800", "LTE dongle", "accessories"),
]
PART_NAMES = {p: n for p, n, _ in PARTS}


def fmt_version(hexstr: str | None) -> str | None:
    """md_upgrade's firmware version bytes (LE yy mm dd nn) -> "26.10.19.52"; all zero = nothing there."""
    try:
        b = bytes.fromhex(hexstr or "")
    except ValueError:
        return None
    if len(b) < 4 or not any(b[:4]):
        return None
    return "%02d.%02d.%02d.%02d" % tuple(reversed(b[:4]))


def vkey(v: str | None) -> tuple:
    return tuple(int(x) for x in v.split(".")) if v else ()


def read_package(path: str, name: str | None = None) -> dict:
    """A package zip: its version, board and the version of each part (from the entry names and the 0000
    config; board and batch from the file `name`). Raises ValueError if it isn't an update package."""
    name = name or os.path.basename(path)
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ValueError("not a zip file: %s" % e) from e
    with z:
        parts, cfg = {}, None
        for info in z.infolist():
            m = PART_RE.match(info.filename)
            if not m:
                continue
            part = m.group(1).upper()
            if part == "0000":
                if info.file_size < 1 << 20:
                    try:
                        cfg = tomllib.loads(z.read(info).decode("utf-8", "replace"))
                    except tomllib.TOMLDecodeError:
                        cfg = None
                continue
            parts[part] = m.group(2)
        if cfg is None or not parts:
            raise ValueError("not a Beni update package (no 0000 config or no parts)")
        details = package_details(z, cfg)
    fm = FILE_RE.match(name)
    pkg = cfg.get("package") or {}
    return {"file": name, "version": str(pkg.get("version") or (fm.group(1) if fm else "")),
            "package_id": pkg.get("package_id"), "created_at": pkg.get("created_at"),
            "board": fm.group(2).lower() if fm else None, "batch": fm.group(3) if fm else None,
            "parts": dict(sorted(parts.items())), "size": os.path.getsize(path), "details": details}


ENTRY_RE = re.compile(r"^lz\d+_([0-9A-Fa-f]{4})_V([\d.]+)_(\d{8})\.(\w+)\.(\w+)\.(plain|secure)\.(sign|unsign)$")


def package_details(z: zipfile.ZipFile, cfg: dict) -> dict:
    """What the package says about itself (there is no changelog): each part's build date, type, size and
    checksum; the main board's system version and partitions (A/B, anti-rollback); the camera board's build
    and SDK commits and security profiles; the install strategy. Read from small files only."""
    out: dict = {"strategy": cfg.get("strategy") or {}, "entries": []}
    types = {str(f.get("part", "")).upper(): f for f in cfg.get("firmwares") or []}
    for info in z.infolist():
        m = ENTRY_RE.match(info.filename)
        if not m or m.group(1) == "0000":
            continue
        f = types.get(m.group(1).upper(), {})
        out["entries"].append({"part": m.group(1).upper(), "version": m.group(2),
                               "built": "%s-%s-%s" % (m.group(3)[:4], m.group(3)[4:6], m.group(3)[6:]),
                               "mode": m.group(4), "plain": m.group(6) == "plain", "signed": m.group(7) == "sign",
                               "type": f.get("device_type"), "size": info.file_size,
                               "sha256": str(f.get("checksum") or "").replace("sha256:", "") or None,
                               "required": f.get("required")})
    for info in z.infolist():
        part = (PART_RE.match(info.filename) or [None, None])[1]
        if part not in ("0300", "0301"):
            continue
        try:
            inner = zipfile.ZipFile(z.open(info))
        except (zipfile.BadZipFile, OSError, ValueError):
            continue
        with inner:
            if part == "0300":
                try:
                    d = json.loads(inner.read("data.json"))
                except (KeyError, ValueError):
                    continue
                parts = d.get("partition_info") or {}
                out["main_board"] = {
                    "system": d.get("sys_version"),
                    "partitions": [{"name": k, "slots": {"AB": "A/B", "BAK": "backup copy"}.get(v.get("part_type"), v.get("part_type")),
                                    "anti_rollback": bool(v.get("have_anti_ver")), "medium": v.get("medium")}
                                   for k, v in parts.items()]}
            else:
                conf = next((n for n in inner.namelist() if n.endswith("package-info.conf")), None)
                if not conf:
                    continue
                kv = {}
                for line in inner.read(conf).decode("utf-8", "replace").splitlines():
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        kv[k.strip()] = v.strip()
                build = kv.get("VERSION", "")
                out["camera_board"] = {"board": kv.get("BOARD"), "build": build,
                                       "built": "%s-%s-%s %s:%s" % (build[:4], build[4:6], build[6:8], build[8:10], build[10:12])
                                       if re.match(r"^\d{14}", build) else None,
                                       "commit": build.split("_", 1)[1] if "_" in build else None,
                                       "sdk_commit": kv.get("SDK_COMMIT"), "layout": kv.get("PACKAGE_LAYOUT"),
                                       "security": kv.get("SECURITY_PROFILES"), "root": conf.split("/", 1)[0]}
    return out


def compare(a: dict, b: dict) -> list[dict]:
    """The parts whose version differs between packages a and b (what moving from a to b changes)."""
    out = []
    for part in sorted(set(a.get("parts", {})) | set(b.get("parts", {}))):
        va, vb = a.get("parts", {}).get(part), b.get("parts", {}).get(part)
        if va != vb:
            out.append({"part": part, "name": PART_NAMES.get(part, part), "from": va, "to": vb})
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(4 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def plan(versions: dict, package: dict) -> list[dict]:
    """What installing `package` should do to each part, given what each part runs now. Beni decides by itself;
    this is the prediction: parts that are there and differ get flashed, the rest are skipped."""
    out = []
    for part, name, group in PARTS:
        running, target = versions.get(part), package["parts"].get(part)
        if target is None:
            action = "not in package"
        elif running is None:
            action = "not fitted"
        elif running == target:
            action = "up to date"
        else:
            action = "update" if vkey(target) > vkey(running) else "reflash (older)"
        out.append({"part": part, "name": name, "group": group, "running": running, "package": target, "action": action})
    return out


def uuid_v8() -> str:
    b = bytearray(uuid.uuid4().bytes)
    b[6] = (b[6] & 0x0F) | 0x80
    b[8] = (b[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(b)))


class FirmwareError(RuntimeError):
    def __init__(self, msg: str, status: int = 409):
        super().__init__(msg)
        self.status = status


class Firmware:
    def __init__(self, link, data_dir: str | None, sn: str, transport: httpx.AsyncBaseTransport | None = None,
                 clock=time.time):
        self.link, self.sn, self.clock = link, sn, clock
        self.dir = os.path.join(data_dir, "firmware") if data_dir else None
        self.host = "%s.lz100.mondorobotics.internal" % sn
        self._transport = transport
        self.versions: dict[str, str | None] = {}
        self.module_info: dict[str, dict] = {}
        self.versions_ts = 0.0
        self.versions_error: str | None = None
        self.job: dict | None = None
        self._task: asyncio.Task | None = None
        self._hashing: set[str] = set()
        self._bg: set[asyncio.Task] = set()          # background tasks, referenced until they end
        self._versions_task: asyncio.Task | None = None
        self._service_task: asyncio.Task | None = None
        self._service: dict = {"checked": 0.0}
        self._load_job()

    # ------------------------------------------------------------------ persistence
    def _path(self, *p) -> str:
        if not self.dir:
            raise FirmwareError("no data directory for firmware", 503)
        os.makedirs(self.dir, exist_ok=True)
        return os.path.join(self.dir, *p)

    def _load_job(self):
        try:
            with open(self._path("job.json")) as f:
                self.job = json.load(f)
        except (OSError, ValueError, FirmwareError):
            self.job = None

    def _save_job(self):
        if self.job is None or not self.dir:
            return
        p = self._path("job.json")
        fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.job, f)
        os.replace(p + ".tmp", p)

    def _log(self, text: str, **kw):
        j = self.job
        if j is None:
            return
        j.update(kw, updated=self.clock())
        j.setdefault("log", []).append({"ts": round(self.clock(), 1), "text": text})
        del j["log"][:-60]
        self._save_job()
        pub = getattr(self.link, "publish", None)
        if pub:
            try:
                pub("firmware", self.public_job())
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ library
    def packages(self) -> list[dict]:
        if not self.dir or not os.path.isdir(self.dir):
            return []
        out = []
        for name in sorted(os.listdir(self.dir)):
            if name.startswith(".incoming-"):          # an upload in progress, or one that was abandoned
                try:
                    if time.time() - os.path.getmtime(os.path.join(self.dir, name)) > INCOMING_KEEP_S:
                        os.remove(os.path.join(self.dir, name))
                except OSError:
                    pass
                continue
            if not name.endswith(".zip") or not NAME_RE.match(name):
                continue
            out.append(self.package(name))
        return sorted(out, key=lambda p: vkey(p.get("version")), reverse=True)

    def package(self, name: str) -> dict:
        if not NAME_RE.match(name or ""):
            raise FirmwareError("bad package name", 400)
        path = self._path(name)
        if not os.path.isfile(path):
            raise FirmwareError("no package called %s" % name, 404)
        side = path + ".json"
        st = os.stat(path)
        try:
            with open(side) as f:
                meta = json.load(f)
            if meta.get("size") != st.st_size or meta.get("mtime") != int(st.st_mtime) or "details" not in meta:
                raise ValueError("stale")
        except (OSError, ValueError):
            old_sha = None
            try:
                with open(side) as f:
                    old = json.load(f)
                old_sha = old.get("sha256") if old.get("size") == st.st_size else None
            except (OSError, ValueError):
                pass
            try:
                meta = {**read_package(path), "mtime": int(st.st_mtime), "sha256": old_sha}
            except ValueError as e:
                return {"file": name, "size": st.st_size, "error": str(e), "added": int(st.st_mtime)}
            self._write_side(path, meta)
        return {**meta, "added": meta.get("mtime"), "hashing": name in self._hashing,
                "matches_board": self._matches_board(meta)}

    def _write_side(self, path: str, meta: dict):
        try:
            with open(path + ".json", "w") as f:
                json.dump(meta, f)
        except OSError:
            pass

    def _matches_board(self, meta: dict) -> bool | None:
        hw = ((getattr(self.link, "device", None) or {}).get("hardware") or "").lower()
        return (meta.get("board") == hw) if hw and meta.get("board") else None

    def _ensure_hashes(self, packages: list[dict]):
        """Start hashing packages whose sha256 isn't known yet (call from the event loop)."""
        for p in packages:
            if not p.get("error") and not p.get("sha256") and p["file"] not in self._hashing:
                self._hash_later(p["file"])

    def _hash_later(self, name: str):
        loop = asyncio.get_running_loop()
        self._hashing.add(name)

        async def run():
            path = self._path(name)
            try:
                digest = await asyncio.to_thread(sha256_file, path)
                side = path + ".json"
                with open(side) as f:
                    meta = json.load(f)
                meta["sha256"] = digest
                self._write_side(path, meta)
            except (OSError, ValueError):
                pass
            finally:
                self._hashing.discard(name)
        task = loop.create_task(run())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def delete(self, name: str):
        if self.job and self.job.get("package") == name and self.job.get("phase") not in ("done", "failed", "cancelled"):
            raise FirmwareError("that package is being installed")
        path = self._path(self.package(name)["file"])
        os.remove(path)
        try:
            os.remove(path + ".json")
        except OSError:
            pass

    def receive_chunk(self, name: str, offset: int, total: int, data: bytes) -> dict:
        """A browser upload, in chunks: data at `offset` of a `total`-byte file. The last chunk checks it is an
        update package and adds it to the library."""
        if not NAME_RE.match(name or ""):
            raise FirmwareError("the file must be a .zip with a plain name (letters, digits, . _ -)", 400)
        if not (0 < total <= 8 << 30) or offset < 0 or offset + len(data) > total or len(data) > UPLOAD_CHUNK_MAX:
            raise FirmwareError("bad chunk", 400)
        if os.path.exists(self._path(name)):
            raise FirmwareError("a package with that name is already in the library", 409)
        part = self._path(".incoming-" + name)
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if offset == 0:
            have = 0
            open(part, "wb").close()
        if offset != have:
            raise FirmwareError("expected offset %d" % have, 409)
        with open(part, "r+b") as f:
            f.seek(offset)
            f.write(data)
        done = offset + len(data)
        if done < total:
            return {"received": done, "total": total, "done": False}
        try:
            meta = read_package(part, name)
        except ValueError as e:
            os.remove(part)
            raise FirmwareError(str(e), 400) from e
        final = self._path(name)
        os.replace(part, final)
        st = os.stat(final)
        self._write_side(final, {**meta, "file": name, "size": st.st_size, "mtime": int(st.st_mtime), "sha256": None})
        return {"received": done, "total": total, "done": True, "package": self.package(name)}

    # ------------------------------------------------------------------ Beni
    def _stream(self, key: str) -> dict:
        s = (getattr(self.link, "streams", None) or {}).get(key)
        return (getattr(s, "value", None) or {}) if s is not None else {}

    async def _request(self, path: str, data: dict, timeout_ms: int = 8000) -> dict:
        _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), timeout_ms)
        return codec.decode_reply(path, plain)

    async def control(self, cmd: int, task: dict | None = None) -> dict:
        data: dict = {"controlCmd": cmd}
        if task is not None:
            data["task"] = {"protocolVersion": 2, "deviceId": self.sn, **DUMMY_TASK, **task}
        r = await self._request("ota/upgrade_control", data)
        return {k: v for k, v in r.items() if not k.startswith("_")}

    async def refresh_versions(self) -> dict:
        """Every part's version (common/get_module_version), VERSION_PARALLEL at a time. Parts that aren't
        fitted (Motion Trackers 2-4, LTE) don't answer: they are listed in versions_error. A second call while
        a sweep runs waits for that sweep instead of starting another."""
        if getattr(self.link, "state", None) != "ready":
            raise FirmwareError("Beni is not connected", 503)
        if self._versions_task is None or self._versions_task.done():
            self._versions_task = asyncio.get_running_loop().create_task(self._sweep_versions())
        return await asyncio.shield(self._versions_task)

    async def _sweep_versions(self) -> dict:
        out, silent = {}, []
        sem = asyncio.Semaphore(VERSION_PARALLEL)

        async def one(part: str):
            async with sem:
                try:
                    r = await self._request("common/get_module_version", {"sender": 0, "receiver": int(part, 16)}, 4000)
                except (TimeoutError, ConnectionError):
                    silent.append(part)
                    out[part] = self.versions.get(part)
                    return
                out[part] = fmt_version(r.get("firmwareVersion")) if r.get("retCode", 0) == 0 else None
                if out[part]:
                    hw = bytes.fromhex(r.get("hardwareVersion") or "").rstrip(b"\0").decode("ascii", "replace")
                    self.module_info[part] = {"hardware": hw or None, "loader": fmt_version(r.get("loaderVersion")),
                                              "mass_product": bool(r.get("isMassProduct"))}
        await asyncio.gather(*(one(p) for p, _, _ in PARTS))
        names = {p: n for p, n, _ in PARTS}
        self.versions = {p: out.get(p) for p, _, _ in PARTS}
        self.versions_ts = self.clock()
        self.versions_error = ("no answer from %s (not fitted?)" % ", ".join(names[p] for p in silent)) if silent else None
        return self.versions

    def _client(self) -> httpx.AsyncClient:
        ip = (getattr(self.link, "target", None) or {}).get("ip")
        if not ip:
            raise FirmwareError("Beni's address is unknown (not connected)", 503)
        from beni import gallery as G
        kw = G.https_kw(self._transport)
        return httpx.AsyncClient(base_url="https://%s:%d" % (ip, SERVICE_PORT), timeout=httpx.Timeout(20, read=120),
                                 headers={"authorization": "Bearer " + G.APP_LOCAL_BEARER, "host": self.host}, **kw)

    async def _http(self, c: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
        return await c.request(method, path, extensions={"sni_hostname": self.host}, **kw)

    async def service(self, max_age: float = 15.0) -> dict:
        """md_upgrade's health and its last result (GET /health, /v2/upgrades/status), cached briefly. While a
        check is running, callers get the last result rather than starting another."""
        if self.clock() - self._service.get("checked", 0) < max_age:
            return self._service
        if self._service_task is not None and not self._service_task.done():
            return self._service
        self._service_task = asyncio.get_running_loop().create_task(self._check_service())
        return await asyncio.shield(self._service_task)

    async def _check_service(self) -> dict:
        out: dict = {"checked": self.clock()}
        try:
            async with self._client() as c:
                h = await self._http(c, "GET", "/health", timeout=SERVICE_TIMEOUT_S)
                out["healthy"] = h.status_code == 200
                s = await self._http(c, "GET", "/v2/upgrades/status", timeout=SERVICE_TIMEOUT_S)
                if s.status_code == 200:
                    d = s.json()
                    last = d.get("lastResult") or {}
                    out["active"] = bool(d.get("active"))
                    out["last"] = {k: last.get(k) for k in ("upgradeId", "version", "state", "errorCode",
                                                            "completedAt", "rebootAttempts", "size")} if last else None
        except (httpx.HTTPError, FirmwareError, ValueError) as e:
            out["healthy"], out["error"] = False, "%s: %s" % (type(e).__name__, e)
        self._service = out
        return out

    def preflight(self) -> list[dict]:
        pmu = self._stream("status/pmu/osd_status")
        drive = getattr(self.link, "drive", None)
        soc = pmu.get("soc")
        rs = getattr(drive, "robot_state", None)
        busy = self.job is not None and self.job.get("phase") not in (None, "done", "failed", "cancelled")
        return [
            {"id": "link", "ok": getattr(self.link, "state", None) == "ready", "text": "Beni is connected"},
            {"id": "battery", "ok": soc is not None and soc >= MIN_BATTERY,
             "text": "Battery %s%% (needs %d %%)" % ("?" if soc is None else soc, MIN_BATTERY)},
            {"id": "folded", "ok": rs != 3 and getattr(drive, "state", "off") != "armed",
             "text": "Beni is sitting down, nobody driving"},
            {"id": "idle", "ok": not busy, "text": "No other update running"},
        ]

    def history(self, n: int = 20) -> list[dict]:
        """Installs done from this gateway, newest first (data/firmware/history.jsonl)."""
        try:
            with open(self._path("history.jsonl")) as f:
                rows = [json.loads(line) for line in f if line.strip()]
        except (OSError, ValueError, FirmwareError):
            return []
        return rows[::-1][:n]

    def _remember(self, entry: dict):
        try:
            with open(self._path("history.jsonl"), "a") as f:
                f.write(json.dumps(entry) + "\n")
        except (OSError, FirmwareError):
            pass

    def drive_block(self) -> str | None:
        """Why driving is refused right now (DriveController.blocked), or None."""
        j = self.job
        if j and j.get("phase") in ("installing", "rebooting", "confirming"):
            return "a firmware update is installing: wait for it to finish"
        return None

    def public_job(self) -> dict | None:
        if self.job is None:
            return None
        return {k: v for k, v in self.job.items() if k != "token"}

    async def status(self, refresh: bool = False) -> dict:
        if refresh or (not self.versions and getattr(self.link, "state", None) == "ready"):
            try:                                       # a sweep that takes longer carries on; the page polls
                await asyncio.wait_for(self.refresh_versions(), STATUS_WAIT_S)
            except asyncio.TimeoutError:
                pass
            except FirmwareError as e:
                self.versions_error = str(e)
        pk = await asyncio.to_thread(self.packages)      # a new package's details take ~10 s to read once
        self._ensure_hashes(pk)
        pk = [{**p, "hashing": p["file"] in self._hashing} for p in pk]
        job = self.public_job()
        sel = (job or {}).get("package") if job and job.get("phase") not in ("done", "failed", "cancelled") else None
        return {"device": {k: (getattr(self.link, "device", None) or {}).get(k) for k in ("firmware", "hardware", "sn")},
                "versions": self.versions, "versions_ts": self.versions_ts, "versions_error": self.versions_error,
                "versions_loading": self._versions_task is not None and not self._versions_task.done(),
                "parts": [{"part": p, "name": n, "group": g, "running": self.versions.get(p), **self.module_info.get(p, {})}
                          for p, n, g in PARTS],
                "history": self.history(),
                "packages": pk, "plans": {p["file"]: plan(self.versions, p) for p in pk if "parts" in p},
                "job": job, "selected": sel, "preflight": self.preflight(), "service": await self.service(),
                "progress": self._stream("status/ota/upgrade_progress") or None, "min_battery": MIN_BATTERY}

    # ------------------------------------------------------------------ install flow
    def _running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def stage(self, name: str) -> dict:
        """Create a task on Beni for package `name` and upload it, in the background, until Beni has verified it
        (READY). Nothing is flashed until install()."""
        if self._running():
            raise FirmwareError("an update step is already running")
        pkg = await asyncio.to_thread(self.package, name)
        if pkg.get("error"):
            raise FirmwareError("not a usable package: %s" % pkg["error"], 400)
        if pkg.get("matches_board") is False:
            raise FirmwareError("this package is for board %s, Beni is %s" % (pkg.get("board"),
                                (self.link.device or {}).get("hardware")), 400)
        bad = [c["text"] for c in self.preflight() if not c["ok"]]
        if bad:
            raise FirmwareError("not ready: " + "; ".join(bad))
        active = await self.control(CONTROL["query"], {"upgradeId": "active"})
        if (active.get("task") or {}).get("errorCode") not in ("NO_ACTIVE_TASK", None, "NONE") or \
                (active.get("taskObservation") or {}).get("active"):
            raise FirmwareError("Beni already has an update task (%s): cancel it first" %
                                (active.get("task") or {}).get("state"))
        self.job = {"id": uuid_v8(), "package": name, "version": pkg["version"], "size": pkg["size"],
                    "phase": "hashing", "sent": 0, "total": pkg["size"], "started": self.clock(), "log": []}
        self._log("Checking the package (sha256)")
        self._task = asyncio.get_running_loop().create_task(self._stage_run(pkg))
        return self.public_job()

    async def _stage_run(self, pkg: dict):
        j = self.job
        try:
            path = self._path(pkg["file"])
            sha = pkg.get("sha256") or await asyncio.to_thread(sha256_file, path)
            j["sha256"] = sha
            r = await self.control(CONTROL["start"], {"upgradeId": j["id"], "sha256": sha, "size": pkg["size"],
                                                      "version": pkg["version"], "originalFilename": pkg["file"]})
            t = r.get("task") or {}
            if r.get("retCode") or not t.get("uploadGrantToken"):
                raise FirmwareError("Beni refused to start: %s (retCode %s)" % (t.get("errorCode"), r.get("retCode")))
            j["token"] = t["uploadGrantToken"]
            self._log("Task created on Beni; uploading", phase="uploading", beni_state=t.get("state"))
            await self._upload(path)
            self._log("Uploaded; Beni is checking it", phase="verifying")
            for _ in range(240):
                r = await self.control(CONTROL["query"], {"upgradeId": j["id"], "sha256": sha, "size": pkg["size"],
                                                          "version": pkg["version"], "originalFilename": pkg["file"]})
                t = r.get("task") or {}
                if t.get("state") == "READY":
                    self._log("Beni verified the package: ready to install", phase="ready", beni_state="READY")
                    return
                if t.get("state") in DONE_STATES:
                    raise FirmwareError("Beni rejected it: %s %s" % (t.get("state"), t.get("errorCode")))
                await asyncio.sleep(5)
            raise FirmwareError("Beni took too long to verify the package")
        except asyncio.CancelledError:
            self._log("Stopped", phase="cancelled")
            raise
        except Exception as e:  # noqa: BLE001 - every failure ends up in the job for the page
            self._log("Failed: %s" % e, phase="failed", error=str(e))
            if j.get("token"):                         # Beni has a task for it: don't leave it blocking the next try
                try:
                    r = await self.control(CONTROL["cancel"], self._task_ctx())
                    self._log("Cancelled the task on Beni (%s)" % ((r.get("task") or {}).get("state") or r.get("retCode")))
                    j["beni_cleared"] = True
                except Exception as e2:  # noqa: BLE001
                    self._log("Couldn't cancel the task on Beni (%s): use Cancel" % e2)

    async def _upload(self, path: str):
        j = self.job
        hdr = {"Tus-Resumable": "1.0.0", "Upgrade-Id": j["id"], "Upload-Token": j["token"]}
        url = "/v2/upgrades/%s/upload" % j["id"]
        t0, errors = time.monotonic(), 0
        async with self._client() as c:
            with open(path, "rb") as f:
                while True:
                    h = await self._http(c, "HEAD", url, headers=hdr)
                    if h.status_code >= 400:
                        raise FirmwareError("upload refused: HTTP %s %s" % (h.status_code, h.headers.get("Upgrade-Error-Code")))
                    off = int(h.headers.get("Upload-Offset", "0"))
                    j["sent"] = off
                    if off >= j["total"]:
                        return
                    f.seek(off)
                    blk = f.read(CHUNK)
                    p = await self._http(c, "PATCH", url, content=blk, headers={
                        **hdr, "Upload-Offset": str(off), "Content-Type": "application/offset+octet-stream"})
                    if p.status_code >= 400:
                        errors += 1
                        if errors > 6:
                            raise FirmwareError("upload failed: HTTP %s %s" % (p.status_code, p.headers.get("Upgrade-Error-Code")))
                        await asyncio.sleep(2)
                        continue
                    el = max(1e-3, time.monotonic() - t0)
                    j["sent"], j["rate"] = off + len(blk), round((off + len(blk)) / el)
                    if (off // CHUNK) % 8 == 0:
                        self._save_job()

    async def install(self, confirm: str) -> dict:
        """Install the staged package: the step that flashes. `confirm` must be the package version."""
        j = self.job
        if not j or j.get("phase") != "ready":
            raise FirmwareError("nothing is staged: upload a package to Beni first")
        if confirm != j.get("version"):
            raise FirmwareError("type the version (%s) to confirm" % j.get("version"), 400)
        if self._running():
            raise FirmwareError("an update step is already running")
        bad = [c["text"] for c in self.preflight() if not c["ok"] and c["id"] != "idle"]
        if bad:
            raise FirmwareError("not ready: " + "; ".join(bad))
        r = await self.control(CONTROL["install"], self._task_ctx())
        t = r.get("task") or {}
        if r.get("retCode") or t.get("state") not in ("INSTALLING", "AWAITING_REBOOT", "CONFIRMING"):
            raise FirmwareError("Beni refused to install: %s %s (retCode %s)" % (t.get("state"), t.get("errorCode"), r.get("retCode")))
        self._log("Installing (do not move Beni or its accessories)", phase="installing", beni_state=t.get("state"),
                  install_started=self.clock())
        self._task = asyncio.get_running_loop().create_task(self._watch_install())
        return self.public_job()

    def _task_ctx(self) -> dict:
        j = self.job
        return {"upgradeId": j["id"], "sha256": j.get("sha256") or "0" * 64, "size": j.get("size") or 1,
                "version": j.get("version") or "0.0.0.0", "originalFilename": j.get("package") or "x.zip"}

    async def _watch_install(self):
        j = self.job
        seen, t_end = None, time.monotonic() + 3600
        try:
            while time.monotonic() < t_end:
                snap = None
                try:
                    async with self._client() as c:
                        r = await self._http(c, "GET", "/v2/upgrades/%s" % j["id"])
                        snap = r.json() if r.status_code == 200 else None
                except (httpx.HTTPError, FirmwareError, ValueError):
                    snap = None                        # rebooting: unreachable for a while
                state = (snap or {}).get("state")
                phase = {"INSTALLING": "installing", "AWAITING_REBOOT": "rebooting", "CONFIRMING": "confirming"}.get(state)
                if snap is None and j.get("phase") in ("installing", "rebooting"):
                    phase = "rebooting"
                if state != seen and state:
                    self._log("Beni: %s" % state, beni_state=state, **({"phase": phase} if phase else {}))
                    seen = state
                elif phase and phase != j.get("phase"):
                    self._log("Beni is restarting" if phase == "rebooting" else phase, phase=phase)
                if state in DONE_STATES:
                    ok = state == "SUCCEEDED"
                    await self._after_install(ok, snap)
                    return
                await asyncio.sleep(4)
            self._log("No result after an hour", phase="failed", error="timeout")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self._log("Watching failed: %s" % e, phase="failed", error=str(e))

    async def _after_install(self, ok: bool, snap: dict):
        for _ in range(60):                            # the link comes back after the reboot
            if getattr(self.link, "state", None) == "ready":
                break
            await asyncio.sleep(2)
        before = dict(self.versions)
        try:
            after = await self.refresh_versions()
        except FirmwareError:
            after = {}
        changed = {p: [before.get(p), v] for p, v in after.items() if before.get(p) != v and v}
        self._service = {"checked": 0.0}
        self._remember({"ts": round(self.clock()), "version": self.job.get("version"), "package": self.job.get("package"),
                        "result": "SUCCEEDED" if ok else (snap.get("state") or "FAILED"), "changed": changed,
                        "started": self.job.get("install_started")})
        if ok:
            text = ("Done: " + ", ".join("%s %s → %s" % (PART_NAMES.get(p, p), a or "?", b) for p, (a, b) in changed.items())
                    if changed else "Done: everything was already up to date")
            self._log(text, phase="done", changed=changed, result="SUCCEEDED")
        else:
            self._log("Beni reports %s (%s)" % (snap.get("state"), snap.get("errorCode")), phase="failed",
                      error=snap.get("errorCode") or snap.get("state"), changed=changed, result=snap.get("state"))

    async def cancel(self) -> dict:
        j = self.job
        if j and j.get("phase") == "failed" and j.get("token") and not j.get("beni_cleared"):
            try:                                       # a failed upload whose task is still on Beni
                r = await self.control(CONTROL["cancel"], self._task_ctx())
                j["beni_cleared"] = True
                self._log("Cancelled the task on Beni (%s)" % ((r.get("task") or {}).get("state") or r.get("retCode")),
                          phase="cancelled")
            except (TimeoutError, ConnectionError) as e:
                raise FirmwareError("Beni didn't answer the cancel: %s" % e, 503) from e
            return self.public_job()
        if not j or j.get("phase") in ("done", "failed", "cancelled"):
            raise FirmwareError("nothing to cancel")
        if j.get("phase") in ("installing", "rebooting", "confirming"):
            raise FirmwareError("the install has started and can't be stopped: let it finish")
        if self._running():
            self._task.cancel()
        if j.get("token") or j.get("phase") in ("uploading", "verifying", "ready"):
            try:
                r = await self.control(CONTROL["cancel"], self._task_ctx())
                self._log("Cancelled on Beni (%s)" % ((r.get("task") or {}).get("state") or r.get("retCode")), phase="cancelled")
            except (TimeoutError, ConnectionError) as e:
                self._log("Cancel sent, no answer (%s)" % e, phase="cancelled")
        else:
            self._log("Cancelled", phase="cancelled")
        return self.public_job()

    async def on_ready(self):
        """The link (re)connected: pick up a job a gateway restart left behind. An install is watched again
        (Beni carries on by itself). An interrupted upload is cancelled on Beni, so it doesn't sit there."""
        j = self.job
        if not j or self._running():
            return
        phase = j.get("phase")
        if phase in ("installing", "rebooting", "confirming"):
            self._task = asyncio.get_running_loop().create_task(self._watch_install())
        elif phase in ("hashing", "uploading", "verifying"):
            try:
                if j.get("token"):
                    await self.control(CONTROL["cancel"], self._task_ctx())
            except (TimeoutError, ConnectionError):
                pass
            self._log("The gateway restarted during the upload: cancelled it on Beni (stage it again)",
                      phase="cancelled")

    def clear(self):
        """Forget a finished job (the page's Dismiss)."""
        if self.job and self.job.get("phase") not in ("done", "failed", "cancelled"):
            raise FirmwareError("the update is still running")
        self.job = None
        try:
            os.remove(self._path("job.json"))
        except OSError:
            pass
