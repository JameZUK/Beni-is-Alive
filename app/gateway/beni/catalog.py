"""Command / stream catalog: the 79 commands from the app's native op table, the 31 streams Beni
declared live, and a danger level for each command. Merged with the schema registry when present."""
from __future__ import annotations

import json
import os
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))

# Anything that can wipe data, change identity/network, or flash firmware.
DESTRUCTIVE = {
    "system/factory_reset", "security/device_activate", "security/device_deactivate",
    "security/e2e_provision", "ota/upgrade_control", "storage/op", "common/accessory_deactivate",
    "nm/wifi_connect", "nm/wifi_provision_start", "nm/wifi_provision_commit", "nm/wifi_switch_to_station",
    "mic/forget", "md_gateway/mqtt_endpoint_update",
    # erases /private/bt_authorized_devices.txt (re_work/media/fw/CONNECTIVITY.md): every paired phone is forgotten
    "vt/reset_conn",
}
READ_WORDS = ("get", "query", "list", "snapshot", "state", "version", "info", "size", "result")
READ_EXACT = {"security/core_board_sn", "robot/sn", "security/local_tls_identity", "security/device_attest",
              "common/ping", "mic/saved_list"}


def danger(path: str) -> str:
    if path in DESTRUCTIVE:
        return "destructive"
    name = path.split("/", 1)[1]
    if path in READ_EXACT or any(w in name.split("_") for w in READ_WORDS) or name.endswith("_get"):
        return "read"
    return "control"


@lru_cache(maxsize=1)
def native() -> dict:
    with open(os.path.join(HERE, "catalog_native.json")) as f:
        return json.load(f)


@lru_cache(maxsize=1)
def registry() -> dict | None:
    p = os.path.join(HERE, "schema", "registry.json")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        reg = json.load(f)
    from beni import proto
    proto.merge_fw(reg)                 # firmware-derived supplements (schema/registry_fw.json)
    return reg


@lru_cache(maxsize=1)
def semantics() -> dict:
    """Value meanings recovered from the app (docs/command_semantics.md). Static, not live-verified."""
    p = os.path.join(HERE, "schema", "semantics.json")
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        return json.load(f)


def reload() -> None:
    native.cache_clear()
    registry.cache_clear()
    semantics.cache_clear()
    _commands.cache_clear()


@lru_cache(maxsize=1)
def _commands() -> tuple:
    reg = registry() or {}
    rcmds = reg.get("commands", {})
    msgs = reg.get("messages", {})
    nat = native()["commands"]
    sem = semantics().get("commands", {})
    out = []
    for path in sorted(set(nat) | set(rcmds)):         # registry adds led/ctrl_oneway, md_gateway/…
        c, r = nat.get(path, {}), rcmds.get(path, {})
        req_data = r.get("req_data")
        s = sem.get(path) or {}
        out.append({
            "summary": s.get("summary"),
            "semantics": {"fields": {k: {kk: vv for kk, vv in v.items() if kk in ("values", "confidence", "note", "range")}
                                     for k, v in (s.get("fields") or {}).items()},
                          "example": s.get("example"), "example_note": s.get("example_note")} if s else None,
            "path": path, "req_topic": r.get("req_topic") or c.get("req_topic"),
            "rsp_topic": r.get("rsp_topic", c.get("rsp_topic")),
            "timeout_ms": r.get("timeout_ms") or c.get("timeout_ms") or 5000, "danger": danger(path),
            "req_message": req_data, "rsp_message": r.get("rsp_data"),
            "fields": (msgs.get(req_data) or {}).get("fields") if req_data else None,
            "rsp_fields": (msgs.get(r.get("rsp_data")) or {}).get("fields") if r.get("rsp_data") else None,
            "schema": bool(req_data), "notes": r.get("notes"),
        })
    return tuple(out)


def commands() -> list[dict]:
    return [dict(c) for c in _commands()]


def command(path: str) -> dict | None:
    return next((dict(c) for c in _commands() if c["path"] == path), None)


def streams() -> list[dict]:
    reg = registry() or {}
    rs = reg.get("streams", {})
    msgs = reg.get("messages", {})
    out = []
    for topic in native()["streams_live"]:
        key = topic[len("device/"):]
        s = rs.get(key) or {}
        out.append({"key": key, "topic": topic, "message": s.get("message"), "data": s.get("data"),
                    "fields": (msgs.get(s.get("data")) or {}).get("fields") if s.get("data") else None})
    return out


def stream_key(topic: str) -> str | None:
    if topic.startswith(("device/status/", "device/data/")):
        return topic[len("device/"):]
    return None
