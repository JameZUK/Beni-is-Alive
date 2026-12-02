"""Build the DeviceInfo dossier from Beni's read-only query replies (live-verified layouts)."""
from __future__ import annotations

PROBES = [
    "common/get_version", "common/get_crypto_info", "security/core_board_sn",
    "security/device_activation_state", "capability/hardware_snapshot",
    "capability/software_snapshot", "camera/pre_record_get",
]


def _t(r: dict, *path):
    """Walk a reply's schema-less tag tree."""
    v = (r or {}).get("_tags", r or {})
    for p in path:
        if isinstance(v, list):
            v = v[0] if v else None
        if not isinstance(v, dict):
            return None
        v = v.get(str(p))
    return v


def _fw(hexstr) -> str | None:
    if not isinstance(hexstr, str):
        return None
    try:
        b = bytes.fromhex(hexstr)
    except ValueError:
        return hexstr
    return ".".join(str(x) for x in b) if b else None


def _find_modes(v):
    """The mode list is a repeated message whose items look like {1 id, 2 "4K", 3 {1 fps}}."""
    if isinstance(v, list):
        if v and all(isinstance(m, dict) and isinstance(m.get("2"), str) and isinstance(m.get("3"), dict) for m in v):
            return v
        for x in v:
            r = _find_modes(x)
            if r:
                return r
    elif isinstance(v, dict):
        if isinstance(v.get("2"), str) and isinstance(v.get("3"), dict) and "1" in v:
            return [v]
        for x in v.values():
            r = _find_modes(x)
            if r:
                return r
    return None


def _modes(hw: dict) -> list[dict]:
    """capability/hardware_snapshot (live 2026-11-16): reply 2 -> 2 -> 2 = [mode]; mode = {1 id,
    2 "4K"|"3K"|"1080P", 3 {1 fps, 2 ?}, 4 {1 w, 2 h} frame orientation (16:9 or 9:16 = vertical),
    5 {1 w, 2 h} (4:3), 6 ?, 8 ?}. Eight modes on our unit: 4K60/30, 3K60/30, 3K60/30 vertical, 1080P60/30."""
    modes = _find_modes((hw or {}).get("_tags", hw))
    out = []
    for m in modes or []:
        if not isinstance(m, dict):
            continue
        asp = []
        for k in ("4", "5"):
            a = m.get(k)
            if isinstance(a, dict) and "1" in a and "2" in a:
                asp.append("%s:%s" % (a["1"], a["2"]))
        fps = m.get("3", {}).get("1") if isinstance(m.get("3"), dict) else None
        o = m.get("4") if isinstance(m.get("4"), dict) else {}
        vertical = bool(o) and o.get("1", 0) < o.get("2", 0)
        out.append({"id": m.get("1"), "resolution": m.get("2"), "fps": fps, "aspect": asp,
                    "orientation": "vertical" if vertical else "landscape"})
    return out


def _compat(packed, minor2) -> str | None:
    """common/get_version tag 2 is a packed compatibility byte (hi nibble major, lo nibble minor); tag 3 is a
    separate minor byte kept independently [C: Mondo SDK protocol-reference]."""
    if not isinstance(packed, int):
        return None
    s = "%d.%d" % ((packed >> 4) & 0xF, packed & 0xF)
    return s + (".%d" % minor2 if isinstance(minor2, int) and minor2 else "")


def build(raw: dict, target: dict, sn: str | None = None) -> dict:
    ver = raw.get("common/get_version", {})
    cry = raw.get("common/get_crypto_info", {})
    hw = raw.get("capability/hardware_snapshot", {})
    st = _t(raw.get("security/device_activation_state", {}), 2)
    return {
        "sn": sn or "RAARDXXXXXXXXXXX",
        "core_board_sn": _t(raw.get("security/core_board_sn", {}), 2),
        "name": None,
        "firmware": _fw(_t(ver, 6)),
        "hardware": _t(ver, 4),
        "loader": _t(ver, 5),
        "compat_version": _compat(_t(ver, 2), _t(ver, 3)),   # tag2 packed: hi nibble major, lo nibble minor (SDK)
        "production": (bool(int(_t(ver, 7)) & 1) if isinstance(_t(ver, 7), int) else None),   # is_mass_product bit0
        "crypto": {"batch_id": _t(cry, 4), "fields": cry.get("_tags")},
        "activation_state": st,
        "activated": (st == 1) if isinstance(st, int) else None,
        "network": {"ip": target.get("ip"), "hostname": target.get("host")},
        "capabilities": {"video_modes": _modes(hw)},
        "raw": raw,
    }
