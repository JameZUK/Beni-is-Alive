"""beni.proto - schema-driven protobuf codec for Beni's md.protocol.* messages (pure Python, no deps).

The schema comes from schema/registry.json, generated statically from the Mondo app by
app/gateway/tools/extract_schema.py (see docs/schema_extraction.md).

    from beni import proto
    payload = proto.wrap_req("nm/wifi_connect", seq, {"ssidLen": 7, "ssid": b"HomeNet", ...})
    seq, data = proto.unwrap_rsp("nm/wifi_connect", rsp_payload)      # {"result": 0, "ssid": "48..."}

Values
  * integers: Python int (uint64/int64 too). sint32/sint64 are zigzag-encoded for you.
  * float/double: Python float.   bool: True/False.   string: str.
  * bytes: bytes / bytearray / list[int] / hex str / {"hex": ..} / {"utf8": ..} / {"b64": ..}.
    decode() returns bytes as a hex str by default (bytes_as="bytes" returns bytes).
  * message: dict (or already-encoded bytes).   repeated: list.   packed repeated scalars: handled.
  * enums: md.protocol has none on the wire (all enum-like fields are uint32), but enum-typed fields
    are supported if a registry ever carries them (names in, names out).
  * Field keys may be the schema name ("ssidLen"), its snake_case form ("ssid_len") or the tag number.
  * Unknown wire fields are kept by decode() under "_unknown": {tag: [{"varint"|"fixed32"|"fixed64"|
    "bytes": value}, ...]} and are written back by encode().
Beni quirk (live-verified): fixed-size byte buffers must be sent at their REAL length. The encoder
never pads; `max_len` from the registry is only enforced as an upper bound (strict=True).
"""
import base64
import json
import os
import re
import struct

REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema", "registry.json")

WIRE_VARINT, WIRE_FIXED64, WIRE_LEN, WIRE_FIXED32 = 0, 1, 2, 5
WIRE_OF = {"int32": 0, "int64": 0, "uint32": 0, "uint64": 0, "sint32": 0, "sint64": 0, "bool": 0, "enum": 0,
           "fixed64": 1, "sfixed64": 1, "double": 1, "fixed32": 5, "sfixed32": 5, "float": 5,
           "string": 2, "bytes": 2, "message": 2}
RANGES = {"int32": (-(1 << 31), (1 << 31) - 1), "sint32": (-(1 << 31), (1 << 31) - 1),
          "sfixed32": (-(1 << 31), (1 << 31) - 1), "uint32": (0, (1 << 32) - 1), "fixed32": (0, (1 << 32) - 1),
          "int64": (-(1 << 63), (1 << 63) - 1), "sint64": (-(1 << 63), (1 << 63) - 1),
          "sfixed64": (-(1 << 63), (1 << 63) - 1), "uint64": (0, (1 << 64) - 1), "fixed64": (0, (1 << 64) - 1),
          "enum": (-(1 << 31), (1 << 31) - 1)}
MASK64 = (1 << 64) - 1


class ProtoError(ValueError):
    """Bad input to encode(), malformed protobuf for decode(), or an unknown message/command."""


# ---------------------------------------------------------------------------------------------- registry
_DEFAULT = {}


FW_SUPPLEMENT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema", "registry_fw.json")


def merge_fw(reg: dict) -> dict:
    """Add the firmware-derived supplements (schema/registry_fw.json, re_work/media/fw/ROUTES_GAP.md §5.1) for
    routes the app has no message for: new messages are added, command entries only fill in what's missing."""
    if not os.path.exists(FW_SUPPLEMENT_PATH):
        return reg
    with open(FW_SUPPLEMENT_PATH, encoding="utf-8") as fh:
        fw = json.load(fh)
    for k, v in fw.get("messages", {}).items():
        reg.setdefault("messages", {}).setdefault(k, v)
    for path, v in fw.get("commands", {}).items():
        c = reg.setdefault("commands", {}).setdefault(path, {})
        for kk, vv in v.items():
            if not c.get(kk):
                c[kk] = vv
    for key, v in fw.get("streams", {}).items():
        st = reg.setdefault("streams", {}).setdefault(key, {})
        for kk, vv in v.items():
            if not st.get(kk):
                st[kk] = vv
    return reg


def load_registry(path=None, reload=False):
    """Load (and cache) the schema registry dict (the default one with the firmware supplements merged)."""
    path = path or REGISTRY_PATH
    if reload or path not in _DEFAULT:
        with open(path, encoding="utf-8") as fh:
            reg = json.load(fh)
        _DEFAULT[path] = merge_fw(reg) if path == REGISTRY_PATH else reg
    return _DEFAULT[path]


class _Index:
    def __init__(self, reg):
        self.reg = reg
        self.by_name, self.by_tag = {}, {}
        for n, m in reg["messages"].items():
            self.by_name[n] = {f["name"]: f for f in m["fields"]}
            self.by_tag[n] = {f["tag"]: f for f in m["fields"]}
        self.topics = {}
        for key, c in reg.get("commands", {}).items():
            self.topics[c["req_topic"]] = ("command_req", key)
            if c.get("rsp_topic"):
                self.topics.setdefault(c["rsp_topic"], ("command_rsp", key))
        for key, s in reg.get("streams", {}).items():
            self.topics[s["topic"]] = ("stream", key)
        for key, d in reg.get("device_requests", {}).items():
            self.topics[d["topic"]] = ("device_request", key)
        self.wrappers = {}
        for key, c in reg.get("commands", {}).items():
            for k in ("req", "rsp"):
                if c.get(k):
                    self.wrappers.setdefault(c[k], key)


_INDEX = {}


def _ix(registry=None):
    reg = registry if registry is not None else load_registry()
    ent = _INDEX.get(id(reg))
    if ent is None or ent.reg is not reg:
        ent = _INDEX[id(reg)] = _Index(reg)
    return ent


def _camel(key):
    return re.sub(r"_([a-z0-9])", lambda m: m.group(1).upper(), key)


def _field(ix, msg, key):
    if isinstance(key, int) or (isinstance(key, str) and key.isdigit()):
        return ix.by_tag[msg].get(int(key))
    return ix.by_name[msg].get(key) or ix.by_name[msg].get(_camel(key))


def message_fields(msg_name, registry=None):
    """The registry field list of a message (raises ProtoError if unknown)."""
    ix = _ix(registry)
    if msg_name not in ix.by_name:
        raise ProtoError("unknown message %r" % msg_name)
    return ix.reg["messages"][msg_name]["fields"]


# ---------------------------------------------------------------------------------------------- wire
def _varint(n):
    if n < 0:
        n &= MASK64                                   # negative int32/int64: 10-byte two's complement
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(buf, pos):
    result = shift = 0
    for i in range(10):
        if pos >= len(buf):
            raise ProtoError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result & MASK64, pos
        shift += 7
    raise ProtoError("varint longer than 10 bytes")


def _key(tag, wire):
    return _varint(tag << 3 | wire)


def _len_delim(tag, payload):
    return _key(tag, WIRE_LEN) + _varint(len(payload)) + payload


def _zigzag(n):
    return (n << 1) ^ (n >> 63)


def _unzigzag(n):
    return (n >> 1) ^ -(n & 1)


def _signed(n, bits):
    n &= (1 << bits) - 1
    return n - (1 << bits) if n >> (bits - 1) else n


def iter_fields(buf):
    """Yield (tag, wire, value, raw_slice) for each field of a protobuf message. value is an int for
    varint/fixed wire types and bytes for length-delimited ones."""
    buf = bytes(buf)
    pos = 0
    while pos < len(buf):
        start = pos
        k, pos = _read_varint(buf, pos)
        tag, wire = k >> 3, k & 7
        if tag == 0:
            raise ProtoError("field tag 0 at offset %d" % start)
        if wire == WIRE_VARINT:
            v, pos = _read_varint(buf, pos)
        elif wire == WIRE_FIXED64:
            if pos + 8 > len(buf):
                raise ProtoError("truncated fixed64")
            v, pos = struct.unpack_from("<Q", buf, pos)[0], pos + 8
        elif wire == WIRE_FIXED32:
            if pos + 4 > len(buf):
                raise ProtoError("truncated fixed32")
            v, pos = struct.unpack_from("<I", buf, pos)[0], pos + 4
        elif wire == WIRE_LEN:
            n, pos = _read_varint(buf, pos)
            if pos + n > len(buf):
                raise ProtoError("length-delimited field %d overruns the buffer (%d > %d)" % (tag, n, len(buf) - pos))
            v, pos = buf[pos:pos + n], pos + n
        else:
            raise ProtoError("unsupported wire type %d (field %d)" % (wire, tag))
        yield tag, wire, v, buf[start:pos]


# ---------------------------------------------------------------------------------------------- encode
def _as_bytes(v, what):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, (list, tuple)) and all(isinstance(x, int) and 0 <= x < 256 for x in v):
        return bytes(v)
    if isinstance(v, dict) and len(v) == 1:
        (k, s), = v.items()
        if k == "hex":
            return bytes.fromhex(s)
        if k in ("utf8", "text"):
            return s.encode("utf-8")
        if k == "b64":
            return base64.b64decode(s)
    if isinstance(v, str):
        s = v[2:] if v.startswith(("0x", "0X")) else v
        try:
            return bytes.fromhex(s)
        except ValueError:
            raise ProtoError("%s: a str for a bytes field must be hex (pass bytes or {'utf8': ...} for text)"
                             % what) from None
    raise ProtoError("%s: cannot use %r as bytes" % (what, type(v).__name__))


def _int(v, ftype, what):
    if isinstance(v, bool):
        v = int(v)
    if not isinstance(v, int):
        raise ProtoError("%s: %s needs an int, got %r" % (what, ftype, v))
    lo, hi = RANGES[ftype]
    if not lo <= v <= hi:
        raise ProtoError("%s: %d out of %s range" % (what, v, ftype))
    return v


def _scalar_payload(f, v, ix, what):
    """-> (wire, payload bytes) for one non-message value."""
    t = f["type"]
    if t == "enum":
        if isinstance(v, str):
            values = ix.reg.get("enums", {}).get(f.get("enum") or "", {})
            if v not in values:
                raise ProtoError("%s: unknown enum value %r" % (what, v))
            v = values[v]
        return WIRE_VARINT, _varint(_int(v, "enum", what))
    if t in ("int32", "int64", "uint32", "uint64"):
        return WIRE_VARINT, _varint(_int(v, t, what))
    if t in ("sint32", "sint64"):
        return WIRE_VARINT, _varint(_zigzag(_int(v, t, what)))
    if t == "bool":
        if v not in (True, False, 0, 1):
            raise ProtoError("%s: bool needs True/False" % what)
        return WIRE_VARINT, _varint(int(bool(v)))
    if t in ("fixed32", "sfixed32"):
        return WIRE_FIXED32, struct.pack("<i" if t == "sfixed32" else "<I", _int(v, t, what))
    if t in ("fixed64", "sfixed64"):
        return WIRE_FIXED64, struct.pack("<q" if t == "sfixed64" else "<Q", _int(v, t, what))
    if t in ("float", "double"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ProtoError("%s: %s needs a number" % (what, t))
        return (WIRE_FIXED32, struct.pack("<f", v)) if t == "float" else (WIRE_FIXED64, struct.pack("<d", v))
    if t == "string":
        b = v.encode("utf-8") if isinstance(v, str) else _as_bytes(v, what)
        return WIRE_LEN, b
    if t == "bytes":
        return WIRE_LEN, _as_bytes(v, what)
    raise ProtoError("%s: unsupported field type %s" % (what, t))


def _encode_field(f, v, ix, strict, what):
    tag, t = f["tag"], f["type"]
    if f["repeated"]:
        if not isinstance(v, (list, tuple)):
            raise ProtoError("%s: repeated field needs a list" % what)
        if t != "message" and f.get("packed") and WIRE_OF.get(t) in (0, 1, 5):
            if not v:
                return b""
            return _len_delim(tag, b"".join(_scalar_payload(f, x, ix, what)[1] for x in v))
        return b"".join(_encode_one(f, x, ix, strict, "%s[%d]" % (what, i)) for i, x in enumerate(v))
    return _encode_one(f, v, ix, strict, what)


def _encode_one(f, v, ix, strict, what):
    tag, t = f["tag"], f["type"]
    if t == "message":
        if isinstance(v, (bytes, bytearray, memoryview)):
            return _len_delim(tag, bytes(v))
        if not isinstance(v, dict):
            raise ProtoError("%s: message field needs a dict" % what)
        return _len_delim(tag, encode(f["message"], v, registry=ix.reg, strict=strict, _path=what))
    wire, payload = _scalar_payload(f, v, ix, what)
    if strict and wire == WIRE_LEN and f.get("max_len") is not None and len(payload) > f["max_len"]:
        raise ProtoError("%s: %d bytes exceeds max_len %d (the app's fixed buffer size)"
                         % (what, len(payload), f["max_len"]))
    if wire == WIRE_LEN:
        return _len_delim(tag, payload)
    return _key(tag, wire) + payload


def _encode_unknown(unknown, what):
    out = []
    for tag, vals in sorted(unknown.items(), key=lambda kv: int(kv[0])):
        tag = int(tag)
        for v in (vals if isinstance(vals, list) else [vals]):
            if isinstance(v, int) and not isinstance(v, bool):
                v = {"varint": v}
            if not isinstance(v, dict) or len(v) != 1:
                raise ProtoError("%s._unknown[%d]: need {'varint'|'fixed32'|'fixed64'|'bytes': value}" % (what, tag))
            (kind, x), = v.items()
            if kind == "varint":
                out.append(_key(tag, WIRE_VARINT) + _varint(x))
            elif kind == "fixed32":
                out.append(_key(tag, WIRE_FIXED32) + struct.pack("<I", x & 0xFFFFFFFF))
            elif kind == "fixed64":
                out.append(_key(tag, WIRE_FIXED64) + struct.pack("<Q", x & MASK64))
            elif kind == "bytes":
                out.append(_len_delim(tag, _as_bytes(x, what)))
            else:
                raise ProtoError("%s._unknown[%d]: bad kind %r" % (what, tag, kind))
    return b"".join(out)


def encode_raw(values, _path="raw"):
    """Schema-less encode of {tag: value} (for commands the app carries no schema for).
    int -> varint (negative as int64), bytes/hex str -> length-delimited, dict -> nested message,
    list -> repeated, {"fixed32"|"fixed64"|"varint"|"bytes"|"sint": v} -> explicit wire form."""
    out = []
    for tag, v in sorted(values.items(), key=lambda kv: int(kv[0])):
        tag = int(tag)
        for x in (v if isinstance(v, list) else [v]):
            if x is None:
                continue
            if isinstance(x, bool) or isinstance(x, int):
                out.append(_key(tag, WIRE_VARINT) + _varint(int(x)))
            elif isinstance(x, dict) and len(x) == 1 and next(iter(x)) in ("fixed32", "fixed64", "varint", "bytes", "sint"):
                (kind, y), = x.items()
                if kind == "sint":
                    out.append(_key(tag, WIRE_VARINT) + _varint(_zigzag(y)))
                else:
                    out.append(_encode_unknown({tag: [x]}, _path))
            elif isinstance(x, dict):
                out.append(_len_delim(tag, encode_raw(x, "%s.%d" % (_path, tag))))
            else:
                out.append(_len_delim(tag, _as_bytes(x, "%s.%d" % (_path, tag))))
    return b"".join(out)


def encode(msg_name, values, registry=None, strict=True, _path=None):
    """Encode `values` (field name/tag -> value) as message `msg_name`. Only the keys given are
    written (in tag order), like the Dart app which writes only fields that were set; nothing is
    padded. msg_name=None encodes a schema-less {tag: value} dict (see encode_raw)."""
    if msg_name is None:
        return encode_raw(values or {})
    ix = _ix(registry)
    if msg_name not in ix.by_name:
        raise ProtoError("unknown message %r" % msg_name)
    what = _path or msg_name
    chunks = []
    for key, v in (values or {}).items():
        if key == "_unknown":
            chunks.append((1 << 30, _encode_unknown(v, what)))
            continue
        if v is None:
            continue
        f = _field(ix, msg_name, key)
        if f is None:
            raise ProtoError("%s has no field %r (fields: %s)" % (
                msg_name, key, ", ".join(x["name"] for x in ix.reg["messages"][msg_name]["fields"])))
        chunks.append((f["tag"], _encode_field(f, v, ix, strict, "%s.%s" % (what, f["name"]))))
    chunks.sort(key=lambda c: c[0])
    return b"".join(c[1] for c in chunks)


# ---------------------------------------------------------------------------------------------- decode
def _unknown_value(wire, v):
    if wire == WIRE_VARINT:
        return {"varint": v}
    if wire == WIRE_FIXED32:
        return {"fixed32": v}
    if wire == WIRE_FIXED64:
        return {"fixed64": v}
    return {"bytes": v.hex()}


def _decode_scalar(f, wire, v, ix, bytes_as):
    t = f["type"]
    if t in ("uint32", "fixed32"):
        return v & 0xFFFFFFFF
    if t in ("uint64", "fixed64"):
        return v
    if t == "int32":
        return _signed(v, 32)
    if t in ("int64", "sfixed64"):
        return _signed(v, 64)
    if t == "sfixed32":
        return _signed(v, 32)
    if t == "sint32":
        return _signed(_unzigzag(v), 32)
    if t == "sint64":
        return _unzigzag(v)
    if t == "bool":
        return bool(v)
    if t == "float":
        return struct.unpack("<f", struct.pack("<I", v))[0]
    if t == "double":
        return struct.unpack("<d", struct.pack("<Q", v))[0]
    if t == "enum":
        n = _signed(v, 32)
        names = {num: name for name, num in ix.reg.get("enums", {}).get(f.get("enum") or "", {}).items()}
        return names.get(n, n)
    if t == "string":
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v.hex() if bytes_as == "hex" else v
    if t == "bytes":
        return v.hex() if bytes_as == "hex" else bytes(v)
    raise ProtoError("unsupported field type %s" % t)


def _unpack(f, payload):
    """Values of a packed repeated scalar field."""
    wire, out, pos = WIRE_OF[f["type"]], [], 0
    while pos < len(payload):
        if wire == WIRE_VARINT:
            v, pos = _read_varint(payload, pos)
        else:
            size = 4 if wire == WIRE_FIXED32 else 8
            if pos + size > len(payload):
                raise ProtoError("%s: truncated packed field" % f["name"])
            v = struct.unpack_from("<I" if size == 4 else "<Q", payload, pos)[0]
            pos += size
        out.append(v)
    return [(wire, v) for v in out]


def _defaults(fields, bytes_as):
    out = {}
    for f in fields:
        if f["repeated"]:
            out[f["name"]] = []
        elif f["type"] == "message":
            out[f["name"]] = None
        elif f["type"] == "bytes":
            out[f["name"]] = "" if bytes_as == "hex" else b""
        elif f["type"] == "string":
            out[f["name"]] = ""
        elif f["type"] == "bool":
            out[f["name"]] = False
        elif f["type"] in ("float", "double"):
            out[f["name"]] = 0.0
        else:
            out[f["name"]] = 0
    return out


def decode(msg_name, data, registry=None, bytes_as="hex", defaults=False):
    """Decode protobuf `data` as `msg_name` -> {field name: value}. Fields absent on the wire are left
    out (defaults=True fills proto3 defaults). Unknown / wrong-wire-type fields go to "_unknown".
    msg_name=None decodes schema-less into {tag: value | [values]} (see decode_raw)."""
    if msg_name is None:
        return decode_raw(data)
    ix = _ix(registry)
    if msg_name not in ix.by_tag:
        raise ProtoError("unknown message %r" % msg_name)
    fields = ix.by_tag[msg_name]
    out = _defaults(fields.values(), bytes_as) if defaults else {}
    for tag, wire, v, _ in iter_fields(data):
        f = fields.get(tag)
        want = WIRE_OF.get(f["type"]) if f else None
        if f is not None and f["repeated"] and f["type"] != "message" and wire == WIRE_LEN and want != WIRE_LEN:
            out.setdefault(f["name"], []).extend(_decode_scalar(f, w, x, ix, bytes_as) for w, x in _unpack(f, v))
            continue
        if f is None or wire != want:
            out.setdefault("_unknown", {}).setdefault(tag, []).append(_unknown_value(wire, v))
            continue
        if f["type"] == "message":
            val = decode(f["message"], v, registry=ix.reg, bytes_as=bytes_as, defaults=defaults)
        else:
            val = _decode_scalar(f, wire, v, ix, bytes_as)
        if f["repeated"]:
            out.setdefault(f["name"], []).append(val)
        elif f["type"] == "message" and isinstance(out.get(f["name"]), dict):
            out[f["name"]].update(val)                     # protobuf merges repeated singular messages
        else:
            out[f["name"]] = val                           # last one wins
    return out


def decode_raw(data, depth=0):
    """Schema-less decode -> {tag: value or [values]}; length-delimited payloads that parse as a
    message are decoded recursively (as {"msg": {...}, "hex": ...}), others are hex strings."""
    out = {}
    for tag, wire, v, _ in iter_fields(data):
        if wire == WIRE_LEN:
            val = v.hex()
            if v and depth < 8:
                try:
                    val = {"msg": decode_raw(v, depth + 1), "hex": v.hex()}
                except ProtoError:
                    pass
        else:
            val = v
        if tag in out:
            out[tag] = out[tag] if isinstance(out[tag], list) else [out[tag]]
            out[tag].append(val)
        else:
            out[tag] = val
    return out


# ---------------------------------------------------------------------------------------------- commands
def _norm_path(path):
    p = path.strip()
    for pre in ("app/", "device/"):
        if p.startswith(pre):
            p = p[len(pre) - 1:]
    return p


def command(path, registry=None):
    """Registry entry (with "key") for a command given as its key ("common/get_version"), its request
    or reply topic ("app/cmd/common/get_version_req", "/cmd/common/get_version_rsp"), or its wrapper
    message name ("CommonGetVersionReq")."""
    ix = _ix(registry)
    cmds = ix.reg["commands"]
    if path in cmds:
        return dict(cmds[path], key=path)
    if path in ix.wrappers:
        k = ix.wrappers[path]
        return dict(cmds[k], key=k)
    p = _norm_path(path)
    for t in ("app" + p, "device" + p):
        hit = ix.topics.get(t)
        if hit and hit[0] in ("command_req", "command_rsp"):
            return dict(cmds[hit[1]], key=hit[1])
    if p.startswith("/cmd/"):
        k = re.sub(r"_(req|cmd|ack|rsp)$", "", p[len("/cmd/"):])
        if k in cmds:
            return dict(cmds[k], key=k)
    raise ProtoError("unknown command %r" % path)


def topic_info(topic, registry=None):
    """What a key expression carries: {"role": command_req|command_rsp|stream|device_request,
    "key": ..., "message": wrapper, "data": data message} (None if the topic is unknown)."""
    ix = _ix(registry)
    hit = ix.topics.get(topic)
    if not hit:
        return None
    role, key = hit
    if role == "command_req":
        c = ix.reg["commands"][key]
        return {"role": role, "key": key, "message": c["req"], "data": c["req_data"]}
    if role == "command_rsp":
        c = ix.reg["commands"][key]
        return {"role": role, "key": key, "message": c["rsp"], "data": c["rsp_data"]}
    s = ix.reg["streams" if role == "stream" else "device_requests"][key]
    return {"role": role, "key": key, "message": s["message"], "data": s["data"]}


def wrap(data_msg, seq, data=None, registry=None, strict=True):
    """<Name>{1: header WireHeader{1: seqNum}, 2: data <Name>Data}. `data` may be a dict (encoded as
    data_msg, or schema-less {tag: value} when data_msg is None) or already-encoded bytes. The data
    field is always written, even when empty, as the app does."""
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 < seq <= 0xFFFFFFFF:
        raise ProtoError("seqNum must be 1..2^32-1 (the app rejects 'sequence' messages without a non-zero seqNum)")
    if isinstance(data, (bytes, bytearray, memoryview)):
        body = bytes(data)
    else:
        body = encode(data_msg, data or {}, registry=registry, strict=strict)
    return _len_delim(1, _key(1, WIRE_VARINT) + _varint(seq)) + _len_delim(2, body)


def unwrap(data_msg, payload, registry=None, bytes_as="hex", defaults=False):
    """-> (seq, data dict) for a {1 header, 2 data} wrapper. data_msg=None decodes schema-less.
    Extra top-level fields are returned in data["_wrapper_unknown"]."""
    seq, body, extra = 0, None, {}
    for tag, wire, v, _ in iter_fields(payload):
        if tag == 1 and wire == WIRE_LEN:
            for t2, w2, v2, _ in iter_fields(v):
                if t2 == 1 and w2 == WIRE_VARINT:
                    seq = v2 & 0xFFFFFFFF
        elif tag == 2 and wire == WIRE_LEN:
            body = v if body is None else body + v
        else:
            extra.setdefault(tag, []).append(_unknown_value(wire, v))
    out = decode(data_msg, body or b"", registry=registry, bytes_as=bytes_as, defaults=defaults)
    if extra:
        out["_wrapper_unknown"] = extra
    return seq, out


def wrap_req(path, seq, data=None, registry=None, strict=True):
    """Request payload for command `path` (key, topic or wrapper name) with sequence number `seq`.
    For the commands the app has no schema for (req_data null in the registry) pass bytes or a
    schema-less {tag: value} dict; the standard wrapper is assumed."""
    c = command(path, registry)
    return wrap(c["req_data"], seq, data, registry=registry, strict=strict)


def unwrap_rsp(path, payload, registry=None, bytes_as="hex", defaults=False):
    """-> (seq, data dict) for a reply to command `path` (key, topic or wrapper name)."""
    c = command(path, registry)
    return unwrap(c["rsp_data"], payload, registry=registry, bytes_as=bytes_as, defaults=defaults)


def unwrap_topic(topic, payload, registry=None, bytes_as="hex", defaults=False):
    """-> (info, seq, data) for any known key expression (command req/rsp, stream, device request);
    unknown topics are decoded schema-less with info=None."""
    info = topic_info(topic, registry)
    seq, data = unwrap(info["data"] if info else None, payload, registry=registry, bytes_as=bytes_as,
                       defaults=defaults)
    return info, seq, data
