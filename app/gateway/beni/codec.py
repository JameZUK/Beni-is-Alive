"""Message codec for the gateway: by field name via the schema registry (beni.proto, extracted from
the app: 329 messages), plus a schema-less tag tree for the debug inspector and for the commands the
app has no schema for."""
from __future__ import annotations

import re
from typing import Any

from beni import catalog, pbgeneric

try:                                   # produced by app/gateway/tools/extract_schema.py
    from beni import proto as _proto  # type: ignore
except Exception:                      # registry not extracted
    _proto = None


def have_schema() -> bool:
    return _proto is not None and catalog.registry() is not None


def unwrap(plain: bytes) -> tuple[int | None, bytes | None]:
    """Envelope <Name>{1: WireHeader{1: seqNum}, 2: data}; returns (seq, data) or (None, None)."""
    try:
        top = {t: v for t, _, v in pbgeneric.fields(plain)}
        hdr = top.get(1)
        seq = None
        if isinstance(hdr, (bytes, bytearray)):
            seq = next((v for t, _, v in pbgeneric.fields(hdr) if t == 1), None)
        data = top.get(2)
        return seq, (bytes(data) if isinstance(data, (bytes, bytearray)) else None)
    except ValueError:
        return None, None


def _tags(b: bytes | None) -> Any:
    if not b:
        return {}
    try:
        return pbgeneric.decode_tree(b)
    except ValueError as e:
        return {"_error": str(e)}


_CODE_FIELDS = ("retCode", "result", "errorCode", "returnCode", "subRetCode")

# Wi-Fi passphrases travel in wifi_connect requests and come back in wifi_scan replies (recentPsk). They
# must never reach API responses, the message inspector, the WebSocket feed or debug bundles: named
# fields are masked, and for these topics the raw bytes and schema-less tag trees are dropped entirely.
_SECRET_KEY = re.compile(r"psk|passw|passphrase|secret", re.I)
SECRET_TOPICS = ("wifi_connect_req", "wifi_scan_rsp", "wifi_provision_start_req")
REDACTED = "<redacted>"

# Fixed buffer sizes the schema extraction missed (constructor writes, scripts/beni/beni_ap_session.py).
_FIXED_LEN = {("nm/wifi_provision_result", "resv"): 8,       # ctor 0xdcfe18, live-confirmed 2026-11-17
              ("nm/wifi_provision_commit", "resv"): 7,       # ctor 0xdd2034 (beni_ap_session.py)
              ("tracking/param_query", "reserved"): 3,       # 0xcc8d00 (docs/command_semantics.md)
              ("tracking/param_update", "reserved"): 3,      # 0xcc9fb8
              ("parameter/update", "reserved"): 2,           # 0x12cfb9c / 0x141b98c
              ("parameter/query", "reserved"): 2}            # live 2026-11-17: no reply without it, answered with 2 B
# Byte fields Beni's protobuf -> IDL converter (md_videotrans) takes only at exactly this length: anything else
# and the request is dropped. Found by emulating the converter, 2026-11-20 (re_work/scratch-scripts/fw_net/
# vt_codec_emu.py). Shorter values are padded with zeros, longer ones cut.
_EXACT_LEN = {("common/ping", "pingData"): 16,                       # "CommonPingReqData.ping_data"
              ("hms/action_response", "deliveryStoreId"): 16}        # "HmsActionResponseData.delivery_store_id"


def is_secret_topic(topic: str) -> bool:
    return topic.endswith(SECRET_TOPICS)


def redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if _SECRET_KEY.search(key) and not key.lower().endswith("len"):
                out[k] = REDACTED
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    return obj


def _labels(fields_sem: dict, values: dict) -> dict:
    out = {}
    for name, meta in (fields_sem or {}).items():
        vals = (meta or {}).get("values")
        if vals and name in values and str(values[name]) in vals:
            out[name] = vals[str(values[name])]
    return out


def meaning_for_reply(path: str, named: dict) -> dict | None:
    """Human meaning of a reply from the app's own tables: code -> app error text, enum labels."""
    sem = (catalog.semantics().get("commands") or {}).get(path) or {}
    if not sem or not isinstance(named, dict):
        return None
    out: dict[str, Any] = {}
    codes = ((sem.get("reply_code_map") or {}).get("codes")) or {}
    for f in _CODE_FIELDS:
        if f in named and isinstance(named[f], int):
            v = named[f]
            if v == 0:
                out["status"] = "ok"
            elif str(v) in codes:
                c = codes[str(v)]
                out["status"] = "error"
                out["error"] = {"device_code": v, "app_code": c.get("app_code"), "message": c.get("en"),
                                "message_zh": c.get("zh")}
            elif "status" not in out:
                out["status"] = "code %d (unmapped)" % v
            break
    lab = _labels(sem.get("reply") or {}, named)
    if lab:
        out["labels"] = lab
    return out or None


def meaning_for_stream(key: str, named: dict) -> dict | None:
    sem = (catalog.semantics().get("streams") or {}).get(key) or {}
    lab = _labels(sem.get("fields") or {}, named if isinstance(named, dict) else {})
    return {"labels": lab} if lab else None


def decode_reply(path: str, plain: bytes) -> dict[str, Any]:
    """Named fields (when the reply message is known) + `_meaning` + `_tags` (raw tag tree) + `_seq`."""
    seq, data = unwrap(plain)
    out: dict[str, Any] = {}
    if have_schema():
        try:
            s2, named = _proto.unwrap_rsp(path, plain)
            if isinstance(named, dict):
                out.update(named)
            seq = s2 if s2 is not None else seq
        except Exception as e:  # noqa: BLE001 — never fail a reply because of decoding
            out["_decode_error"] = str(e)
    m = meaning_for_reply(path, {k: v for k, v in out.items() if not k.startswith("_")})
    if m:
        out["_meaning"] = m
    secret = is_secret_topic("%s_rsp" % path)
    out["_tags"] = REDACTED if secret else _tags(data if data is not None else plain)
    out["_seq"] = seq
    return redact(out)


def decode_stream(topic: str, plain: bytes) -> dict[str, Any]:
    seq, data = unwrap(plain)
    out: dict[str, Any] = {}
    if have_schema():
        try:
            info, s2, named = _proto.unwrap_topic(topic, plain)
            if isinstance(named, dict):
                out.update(named)
        except Exception as e:  # noqa: BLE001
            out["_decode_error"] = str(e)
    key = catalog.stream_key(topic)
    m = meaning_for_stream(key, out) if key else None
    if m:
        out["_meaning"] = m
    out["_tags"] = _tags(data if data is not None else plain)
    return out


_RESERVED = re.compile(r"(resv|reserved|mqttResv)", re.I)
# Fields Beni's protobuf -> IDL converter (md_videotrans) insists on although they aren't named reserved: it
# treats proto3 `optional` fields as required and drops the request otherwise (logged as
# "transport.failed stage=inbound.validate error=-117"). Found by emulating its converter, 2026-11-20
# (re_work/media/fw/CONNECTIVITY.md §3.5b): it rejects "OtaUpgradeControlReqData.version_field1" missing.
_MUST_SEND = {"ota/upgrade_control": ("versionField1", "versionField2")}
_NUMERIC = {"uint32", "int32", "sint32", "uint64", "int64", "sint64", "fixed32", "sfixed32", "fixed64", "sfixed64",
            "float", "double", "enum"}


def encode_request(path: str, data: dict | None, raw_hex: str | None) -> bytes:
    """Build the `data` part of <Name>Req (AppCore.request wraps it with the seqNum header).
    raw_hex wins; a dict keyed by tag numbers is encoded schema-less; otherwise by field name."""
    if raw_hex:
        return bytes.fromhex(raw_hex)
    data = data or {}
    if data and all(str(k).isdigit() for k in data):
        return pbgeneric.encode_tagdict(data)
    cmd = catalog.command(path) or {}
    reserved = [f for f in cmd.get("fields") or [] if (_RESERVED.match(f.get("name", "")) or
                f.get("name") in _MUST_SEND.get(path, ())) and not f.get("repeated")]
    if not data and not reserved:
        return b""
    msg = cmd.get("req_message")
    if not (msg and have_schema()):
        if not data:
            return b""
        raise ValueError("no schema for %s: send fields by tag number or raw_hex" % path)
    # Beni silently drops a request whose reserved fields are missing: the app always writes them, and
    # Beni's parser wants every one present, even when it is zero. Live 2026-11-17:
    #  - bytes buffers: nm/wifi_provision_result without resv[8], nm/wifi_scan without resv[6] -> no reply;
    #  - numbers: tracking/ctrl without reserved1..3 and tracking/param_query without reserved -> no reply
    #    (so follow-me never selected anyone); the same requests with them written as 0 -> acked at once.
    # Fill omitted reserved fields with zeros (only reserved ones: a real field left out keeps its meaning).
    data = dict(data)
    for (p, name), n in _EXACT_LEN.items():
        if p == path and isinstance(data.get(name, ""), str):
            raw = bytes.fromhex(data.get(name) or "")
            data[name] = raw[:n].ljust(n, b"\0").hex()
    for f in reserved:
        name = f["name"]
        if name in data:
            continue
        t = f.get("type")
        if t == "bytes":
            size = f.get("max_len") or _FIXED_LEN.get((path, name))
            if size:
                data[name] = "00" * int(size)
        elif t in _NUMERIC:
            data[name] = 0.0 if t in ("float", "double") else 0
        elif t == "bool":
            data[name] = False
        elif t == "string":
            data[name] = ""
    try:
        return _proto.encode(msg, data)
    except Exception as e:  # noqa: BLE001
        raise ValueError("cannot encode %s: %s" % (msg, e)) from e
