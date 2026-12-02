"""What Beni's fault monitor did since it last powered on, read from its own fault log in the black box
(log/<sortie>/hms/events.log on :8080, read-only, through bbpose.PoseTail's client). It explains the
"unhappy" noises at start-up (re_work/media/fw/BEHAVIOURS.md §5).

At every boot, about 2 s after the start-up chime, Beni's health monitor raises 0xF0080003 (obstacle
avoidance software/data error, severity Error) because the avoidance system hasn't produced its first result
yet. Beni plays its sad error routine (motion 451: a low descending beep and a mew). A few seconds later a
start-up step briefly takes the motors' link, the fault flickers again and the beep repeats. It clears about
10 s after power-on. The gateway, and the official app, only connect after that, so neither sees the fault
live.

The official app has no special case for it either. Its fault dialog ("Critical anomaly detected") is for
severity fatal only, once per (module, code) (libapp _gsc filter 0xeb4a54 against Krc "fatal"). Its banner
follows the active faults, and this one is never active by the time it connects.
"""
from __future__ import annotations

import datetime as dt
import re
import time

from beni.faults import explain

CACHE_S = 20.0
# Faults Beni raises while it is still starting up. They are harmless if they clear on their own shortly after.
STARTUP_GLITCHES = {
    0xF0080003: {"window_s": 30.0, "clears_within_s": 20.0, "title": "Start-up glitch (harmless)",
                 "detail": "Beni checks its obstacle avoidance a few seconds before that system is ready, so it "
                           "flags an error and plays its sad error beep, usually twice. It clears by itself about "
                           "10 s after power-on. Nothing is wrong."},
    0xF0090003: {"window_s": 30.0, "clears_within_s": 30.0, "title": "Start-up check (harmless)",
                 "detail": "The lens-cleanliness check hadn't formed a result yet. It's silent and clears itself."},
}
SOUNDS = {451: "error beep (a low beep and a mew)", 452: "low-battery sigh", 455: "storage alert",
          456: "“can't do that” sound"}
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) \| \[(\w+)\] (.*)$")
FAULT = re.compile(r"#\d+ (ASSERT|CLEAR) code=(0x[0-9A-Fa-f]+) ([\w:]+)")
ACTION = re.compile(r"MOTION TRIGGER action_id=(\d+) .*?fault=(0x[0-9A-Fa-f]+)")


BENI_TZ = dt.timezone(dt.timedelta(hours=8))     # Beni's clock runs at UTC+8 (its log lines carry no zone)


def _ts(s: str, tz: dt.tzinfo = BENI_TZ) -> float:
    """A log line's time (Beni's local clock) -> epoch seconds."""
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=tz).timestamp()


def _start(sortie: dict) -> tuple[float | None, dt.tzinfo]:
    """The sortie (boot) start as epoch seconds, and Beni's zone from it."""
    try:
        d = dt.datetime.fromisoformat(sortie.get("sortie_start_timestamp") or "")
    except ValueError:
        return None, BENI_TZ
    return d.timestamp(), d.tzinfo or BENI_TZ


def parse(text: str, t0: float | None, tz: dt.tzinfo = BENI_TZ) -> dict:
    """events.log -> {events: [...], faults: {code: summary}, glitches: [...]} with times in s since `t0`."""
    events, faults = [], {}
    first = None
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if not m:
            continue
        t = _ts(m.group(1), tz)
        first = t if first is None else min(first, t)
        kind, rest = m.group(2), m.group(3)
        if kind == "FAULT":
            f = FAULT.search(rest)
            if not f:
                continue
            code = int(f.group(2), 16)
            events.append({"t": t, "kind": f.group(1).lower(), "code": "0x%08X" % code, "name": f.group(3)})
            s = faults.setdefault(code, {"code": "0x%08X" % code, "name": f.group(3), "asserts": 0, "sounds": [],
                                         "first": t, "last_clear": None, "active": False, "episodes": []})
            if f.group(1) == "ASSERT":
                s["asserts"] += 1
                if not s["active"]:
                    s["episodes"].append([t, None])
                s["active"] = True
            else:
                s["active"], s["last_clear"] = False, t
                if s["episodes"] and s["episodes"][-1][1] is None:
                    s["episodes"][-1][1] = t
        elif kind == "ACTION":
            a = ACTION.search(rest)
            if not a:
                continue
            code, motion = int(a.group(2), 16), int(a.group(1))
            events.append({"t": t, "kind": "sound" if motion in SOUNDS else "reaction", "code": "0x%08X" % code,
                           "motion": motion, "sound": SOUNDS.get(motion)})
            if code in faults and motion in SOUNDS:
                faults[code]["sounds"].append(SOUNDS[motion])
    base = t0 if t0 is not None else first
    rel = lambda t: round(t - base, 1) if t is not None and base is not None else None   # noqa: E731
    for e in events:
        e["t"] = rel(e["t"])
    out, glitches = [], []
    for code, s in faults.items():
        e = explain(code)
        g = STARTUP_GLITCHES.get(code)
        first_t, clear_t = rel(s["first"]), rel(s["last_clear"])
        eps = [(rel(a), rel(b)) for a, b in s["episodes"]]
        start = [x for x in eps if g and x[0] is not None and x[0] <= g["window_s"]]
        # start-up episodes that cleared quickly are the harmless glitch; anything after is listed separately
        is_glitch = bool(g and start and not s["active"]
                         and all(b is not None and b - a <= g["clears_within_s"] for a, b in start))
        if is_glitch:
            clear_t = start[-1][1]
        later = [{"at_s": a, "lasted_s": round(b - a, 1) if b is not None else None} for a, b in eps if (a, b) not in start]
        row = {"code": s["code"], "name": s["name"], "title": e["title"], "detail": e["detail"],
               "asserts": s["asserts"], "sounds": s["sounds"], "first_s": first_t, "cleared_s": clear_t,
               "active": s["active"], "startup_glitch": is_glitch, "later": later if is_glitch else []}
        if is_glitch:
            row.update(label=g["title"], explanation=g["detail"])
            glitches.append(row)
        out.append(row)
    return {"events": events, "faults": sorted(out, key=lambda r: r["first_s"] or 0), "glitches": glitches}


class BootLog:
    def __init__(self, link, clock=time.monotonic):
        self.link, self.clock = link, clock
        self._cache: dict | None = None
        self._at = -1e9

    async def status(self, refresh: bool = False) -> dict:
        if not refresh and self._cache is not None and self.clock() - self._at < CACHE_S:
            return self._cache
        tail = getattr(self.link, "pose", None)
        if tail is None or getattr(self.link, "state", None) != "ready":
            return self._cache or {"available": False, "reason": "Beni is not connected"}
        try:
            r = await tail._get("/sorties")
            r.raise_for_status()
            sorties = r.json().get("sorties") or []
            if not sorties:
                return {"available": False, "reason": "no boot log yet"}
            cur = max(sorties, key=lambda s: s["sortie_id"])
            r = await tail._get("/files/log/%s/hms/events.log" % cur["sortie_id"])
            text = r.text if r.status_code == 200 else ""
        except Exception as e:  # noqa: BLE001 - shown on the page, never fatal
            return self._cache or {"available": False, "reason": "%s: %s" % (type(e).__name__, e)}
        t0, tz = _start(cur)
        out = {"available": True, "sortie": cur["sortie_id"], "booted": cur.get("sortie_start_timestamp"),
               "booted_ts": t0, "uptime_s": round(time.time() - t0) if t0 else None, **parse(text, t0, tz)}
        self._cache, self._at = out, self.clock()
        return out
