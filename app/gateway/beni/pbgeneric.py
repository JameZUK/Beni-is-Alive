"""Schema-less protobuf helpers: decode any message to a JSON-able tree, encode from a tag dict.

Used until/unless the schema registry (beni/schema/registry.json) names a message's fields, and by
the debug inspector to show raw structure. Heuristics for length-delimited fields: nested message
if it parses cleanly and consumes every byte, printable text if it is ASCII, otherwise hex.
"""
from __future__ import annotations

from typing import Any


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        if i >= len(b):
            raise ValueError("truncated varint")
        c = b[i]; i += 1
        v |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return v, i
        if s > 70:
            raise ValueError("varint too long")


def fields(b: bytes) -> list[tuple[int, int, Any]]:
    """-> [(tag, wire_type, raw_value)]; raw_value is int for varint/fixed, bytes for len-delimited."""
    out, i = [], 0
    while i < len(b):
        key, i = _varint(b, i)
        tag, wt = key >> 3, key & 7
        if tag == 0:
            raise ValueError("tag 0")
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            if i + 8 > len(b):
                raise ValueError("truncated fixed64")
            v = int.from_bytes(b[i:i + 8], "little"); i += 8
        elif wt == 2:
            n, i = _varint(b, i)
            if i + n > len(b):
                raise ValueError("truncated bytes")
            v = b[i:i + n]; i += n
        elif wt == 5:
            if i + 4 > len(b):
                raise ValueError("truncated fixed32")
            v = int.from_bytes(b[i:i + 4], "little"); i += 4
        else:
            raise ValueError("wire type %d" % wt)
        out.append((tag, wt, v))
    return out


def _printable(v: bytes) -> bool:
    s = v.rstrip(b"\0")
    return bool(s) and all(32 <= c < 127 or c in (9, 10, 13) for c in s)


def decode_tree(b: bytes, depth: int = 0, max_depth: int = 6) -> dict[str, Any]:
    """Decode to {"<tag>": value | [values]}; nested messages become dicts."""
    tree: dict[str, Any] = {}
    for tag, wt, v in fields(b):
        if wt == 2:
            val: Any
            sub = None
            if depth < max_depth and v and not _printable(v):
                try:
                    sub = decode_tree(v, depth + 1, max_depth)
                except ValueError:
                    sub = None
            if sub:
                val = sub
            elif _printable(v):
                val = v.rstrip(b"\0").decode("ascii")
            else:
                val = v.hex()
        else:
            val = v
        k = str(tag)
        if k in tree:
            tree[k] = tree[k] + [val] if isinstance(tree[k], list) else [tree[k], val]
        else:
            tree[k] = val
    return tree


def _key(tag: int, wt: int) -> bytes:
    return enc_varint(tag << 3 | wt)


def enc_varint(n: int) -> bytes:
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def encode_tagdict(d: dict) -> bytes:
    """Encode {"<tag>": int | "hex:…" | "text" | bytes | dict | [..]} — for raw console use."""
    out = bytearray()
    for k in sorted(d, key=lambda x: int(x)):
        vals = d[k] if isinstance(d[k], list) else [d[k]]
        tag = int(k)
        for v in vals:
            if isinstance(v, bool):
                out += _key(tag, 0) + enc_varint(int(v))
            elif isinstance(v, int):
                out += _key(tag, 0) + enc_varint(v)
            elif isinstance(v, dict):
                sub = encode_tagdict(v)
                out += _key(tag, 2) + enc_varint(len(sub)) + sub
            else:
                if isinstance(v, (bytes, bytearray)):
                    raw = bytes(v)
                elif isinstance(v, str) and v.startswith("hex:"):
                    raw = bytes.fromhex(v[4:])
                else:
                    raw = str(v).encode()
                out += _key(tag, 2) + enc_varint(len(raw)) + raw
    return bytes(out)
