"""A pure-Python stand-in for jiter (a Rust JSON parser with no Android build).

Only the anthropic SDK imports it, to read a tool's input while it is still streaming in
(`from_json(..., partial_mode="trailing-strings")`). The brain never streams, so this is rarely called, but it
does what jiter does: parse complete JSON, and with partial_mode, the longest valid prefix of a cut-off document.
"""
from __future__ import annotations

import json

__version__ = "0.0-pocket"


def _close(text: str, keep_strings: bool) -> str:
    """Close whatever a cut-off JSON document left open (strings, objects, arrays)."""
    stack: list[str] = []
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    if in_str:
        if not keep_strings:
            return ""
        if esc:                                        # cut right after a backslash: drop it
            text = text[:-1]
        text += '"'
    return text + "".join(reversed(stack))


def from_json(data: bytes | str, *, partial_mode: bool | str = False, **_ignored):
    text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        if not partial_mode:
            raise ValueError("invalid JSON") from None
    keep = partial_mode == "trailing-strings"
    text = text.rstrip()
    # Drop a dangling separator or key, then close what is open; back off one char at a time until it parses.
    for cut in range(len(text), 0, -1):
        head = text[:cut].rstrip().rstrip(",:")
        candidate = _close(head, keep)
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None
