"""Beni's eyes: the 14 RGBW LEDs, driven over the app link (re_work/media/fw/MOTION.md §4, COMMANDS.md).

Hardware: two eyes of 7 LEDs each, indices 0-6 and 7-13; the pupil is index 3 / 10 (4 / 11 its bright
neighbours in Beni's default look: a dim ring 01020200 with cyan pupils 80EFFE00).
Wire: app/cmd/led/ctrl_oneway, one-way, protobuf (from the firmware's own descriptor), sent WITHOUT the
header (the bridge rejects frames that carry one): LedCtrlOneway { 2: LedCtrlOnewayData {1: seq u32,
2: timestamp_us u64, 3: rgbw_data repeated u32 (packed, exactly 14)} }
each word 0xRRGGBBWW. Beni goes back to its own eyes ~2 s after the last frame, so frames stream at 10 Hz
while we have something to show, and simply stop otherwise. Beni's own emotes and games also write the
eyes and win while they run.

What is shown (highest first): an explicit pattern from the app, the dance light show, the conversation
(solid cyan while it hears you, a blue breath while Claude thinks, a pulsing cyan ring while it waits for you
after "Beni Beni" or a reply), the personality's mood eyes (if enabled), else nothing (Beni's default eyes).
"""
from __future__ import annotations

import asyncio
import colorsys
import math
import time

from beni.transport import core as tc

N = 14
EYE = (range(0, 7), range(7, 14))
PUPILS = (3, 10)
RATE_HZ = 10.0


def rgbw(r: float, g: float, b: float, w: float = 0.0) -> int:
    c = lambda v: max(0, min(255, int(round(v))))
    return (c(r) << 24) | (c(g) << 16) | (c(b) << 8) | c(w)


def hexw(s: str) -> int:
    s = s.lstrip("#")
    return int(s, 16) if len(s) == 8 else (int(s, 16) << 8)


def frame_bytes(seq: int, words: list[int]) -> bytes:
    """LedCtrlOnewayData, hand-encoded (seq, timestamp_us, packed rgbw_data)."""
    def varint(n: int) -> bytes:
        out = bytearray()
        while True:
            b, n = n & 0x7F, n >> 7
            out.append(b | (0x80 if n else 0))
            if not n:
                return bytes(out)
    packed = b"".join(varint(w & 0xFFFFFFFF) for w in words)
    return (b"\x08" + varint(seq) + b"\x10" + varint(int(time.time() * 1e6)) + b"\x1a" + varint(len(packed)) + packed)


def eyes(ring: int, pupil: int, neighbour: int | None = None) -> list[int]:
    w = [ring] * N
    for p in PUPILS:
        w[p] = pupil
        if neighbour is not None:
            w[p + 1] = neighbour
    return w


def scale(word: int, k: float) -> int:
    return rgbw(*(((word >> s) & 0xFF) * k for s in (24, 16, 8, 0)))


# ------------------------------------------------------------------------------------------- patterns
# Each is f(t seconds) -> 14 words.
def p_solid(color: int):
    return lambda t: [color] * N


def p_breathe(color: int, period: float = 2.0, low: float = 0.25):
    return lambda t: [scale(color, low + (1 - low) * (0.5 + 0.5 * math.sin(2 * math.pi * t / period)))] * N


def p_pupils(ring: int, pupil: int, neighbour: int | None = None):
    return lambda t: eyes(ring, pupil, neighbour)


def p_scanner(color: int = rgbw(255, 0, 0), period: float = 1.6):
    """A dot sweeping side to side across both eyes (left eye 0-6, then right eye 7-13)."""
    def f(t):
        x = (math.sin(2 * math.pi * t / period) + 1) / 2 * (N - 1)
        return [scale(color, max(0.0, 1 - abs(i - x) / 1.5)) for i in range(N)]
    return f


def p_rainbow(speed: float = 0.25):
    def f(t):
        out = []
        for i in range(N):
            r, g, b = colorsys.hsv_to_rgb((t * speed + i / N) % 1.0, 1, 1)
            out.append(rgbw(r * 255, g * 255, b * 255))
        return out
    return f


def p_police(period: float = 0.5):
    def f(t):
        red = int(t / period) % 2 == 0
        a, b = rgbw(255, 0, 0), rgbw(0, 0, 255)
        return [a if red else 0] * 7 + [0 if red else b] * 7
    return f


def p_computer():
    """Blinking 'thinking' lights, a different random-ish pattern every 120 ms."""
    def f(t):
        k = int(t / 0.12)
        return [rgbw(255, 160, 0) if (k * 7 + i * 13) % 5 < 2 else rgbw(20, 8, 0) for i in range(N)]
    return f


def p_listening():
    """'I'm listening': the whole eye bright cyan, pulsing (2026-11-19: the first version only lit the pupils,
    which looked like the mood eyes and went unnoticed)."""
    def f(t):
        k = 0.55 + 0.45 * math.sin(2 * math.pi * t / 0.8)
        return eyes(scale(rgbw(0, 150, 200, 20), k), scale(rgbw(150, 255, 255, 140), 0.6 + 0.4 * k),
                    scale(rgbw(60, 230, 255, 60), k))
    return f


def p_hearing():
    """'I can hear you': solid, full-bright cyan while speech is being captured."""
    w = eyes(rgbw(0, 200, 255, 60), rgbw(180, 255, 255, 200), rgbw(100, 240, 255, 120))
    return lambda t: list(w)


def p_thinking():
    """'Thinking': a slow deep-blue breath while Claude works on the answer."""
    def f(t):
        k = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 1.6))
        return eyes(scale(rgbw(0, 20, 160), k), scale(rgbw(60, 90, 255, 30), k), scale(rgbw(20, 50, 220), k))
    return f


def p_dance(bpm: float = 120.0):
    """Party lights on the beat: the eyes swap colours each beat and flash on it."""
    beat = 60.0 / bpm

    def f(t):
        n, ph = divmod(t, beat)
        hue = (int(n) * 0.17) % 1.0
        k = 1.0 - 0.6 * (ph / beat)
        r, g, b = colorsys.hsv_to_rgb(hue, 1, 1)
        r2, g2, b2 = colorsys.hsv_to_rgb((hue + 0.5) % 1.0, 1, 1)
        a = rgbw(r * 255 * k, g * 255 * k, b * 255 * k)
        c = rgbw(r2 * 255 * k, g2 * 255 * k, b2 * 255 * k)
        return ([a] * 7 + [c] * 7) if int(n) % 2 == 0 else ([c] * 7 + [a] * 7)
    return f


def p_pirate():
    """A golden eye and an eye-patch."""
    return lambda t: eyes(rgbw(40, 25, 0), rgbw(255, 190, 0), rgbw(160, 110, 0))[:7] + [0] * 7


def p_hello():
    """Connected: two quick bright pulses, then a fade back (HELLO_S long; t from the start of the flash)."""
    c = rgbw(0, 255, 140, 120)

    def f(t):
        if t < 0.25 or 0.4 <= t < 0.65:
            return eyes(scale(c, 0.5), c, scale(c, 0.8))
        if t < 0.4:
            return [0] * N
        k = max(0.0, 1.0 - (t - 0.65) / (HELLO_S - 0.65))
        return eyes(scale(c, 0.2 * k), scale(c, k), scale(c, 0.6 * k))
    return f


HELLO_S = 1.6
P_LISTENING, P_HEARING, P_THINKING = p_listening(), p_hearing(), p_thinking()
DEFAULT_LOOK = eyes(hexw("01020200"), hexw("80EFFE00"), hexw("80EFFE00"))

# Personality mood eyes (beni/brain.py PERSONALITIES ids)
MOODS = {
    "cheeky": p_pupils(rgbw(12, 6, 0), rgbw(255, 140, 0, 40), rgbw(160, 80, 0)),
    "tyrant": p_breathe(rgbw(255, 0, 0), 1.2, 0.35),
    "grump": p_pupils(rgbw(6, 0, 10), rgbw(90, 30, 140), None),
    "computer": p_computer(),
    "curious": p_pupils(rgbw(0, 10, 20), rgbw(0, 220, 255, 80), rgbw(0, 120, 200)),
    "cute": p_pupils(rgbw(4, 12, 4), rgbw(120, 255, 120, 60), rgbw(60, 180, 60)),
    "centurion": p_scanner(rgbw(255, 0, 0), 1.6),
    "starship": p_pupils(rgbw(0, 4, 20), rgbw(40, 120, 255, 30), rgbw(20, 60, 200)),
    "butler": p_pupils(rgbw(10, 8, 4), rgbw(0, 0, 0, 200), rgbw(0, 0, 0, 90)),
    "pirate": p_pirate(),
}

PRESETS = {
    "rainbow": p_rainbow(), "police": p_police(), "scanner": p_scanner(), "party": p_dance(),
    "computer": p_computer(), "breathe": p_breathe(rgbw(0, 160, 255)), "pirate": p_pirate(),
}


class Eyes:
    def __init__(self, link):
        self.link = link
        self.manual = None                 # (name, pattern) set from the app, or None
        self.manual_until = 0.0
        self.overlay = None                # (name, pattern) set by the brain (dance), or None
        self.flash_until = 0.0             # a short flash (the hello on connect) shown over everything
        self._flash = None
        self.seq = 0
        self.task: asyncio.Task | None = None
        self.showing: str | None = None
        self.frames = 0

    # ---- what to show now
    def _brain(self):
        return getattr(self.link, "brain", None)

    def current(self):
        now = time.monotonic()
        if self._flash and now < self.flash_until:
            return self._flash
        if self.manual and (not self.manual_until or now < self.manual_until):
            return self.manual
        self.manual = None if self.manual and self.manual_until and now >= self.manual_until else self.manual
        if self.overlay:
            return self.overlay
        b = self._brain()
        # the conversation, so you can always see where it is: hearing you -> thinking -> (mood while it
        # talks) -> listening for your answer
        if b is not None and b.listening and b._hearing:
            return ("hearing", P_HEARING)
        if b is not None and (getattr(b, "_transcribing", 0) or ((getattr(b, "turn", None) or {}).get("phase") == "thinking")):
            return ("thinking", P_THINKING)
        if b is not None and b.listening and now < b._armed_until:
            return ("listening", P_LISTENING)
        if b is not None and b.settings.get("mood_eyes", True):
            p = b.settings.get("personality", "cheeky")
            if p in MOODS:
                return ("mood:" + p, MOODS[p])
        return None

    # ---- control
    def set_manual(self, name: str | None, color: str | None = None, seconds: float = 0) -> dict:
        if not name or name == "auto":
            self.manual = None
        elif name == "default":
            self.manual = ("default", lambda t: list(DEFAULT_LOOK))
        elif name == "color":
            c = hexw(color or "00a0ff")
            self.manual = ("color", p_pupils(scale(c, 0.08), c, scale(c, 0.6)))
        elif name == "off":
            self.manual = ("off", lambda t: [0] * N)
        elif name in PRESETS:
            self.manual = (name, PRESETS[name])
        else:
            raise ValueError("unknown eyes pattern %r (one of auto, default, off, color, %s)" % (name, ", ".join(PRESETS)))
        self.manual_until = time.monotonic() + seconds if seconds else 0.0
        return self.status()

    def flash(self, name: str = "hello", pattern=None, seconds: float = HELLO_S):
        """Show `pattern` (t counted from now) for `seconds` over whatever else is showing."""
        f, t0 = pattern or p_hello(), time.monotonic()
        self._flash = (name, lambda _t: f(time.monotonic() - t0))
        self.flash_until = t0 + seconds

    def status(self) -> dict:
        return {"showing": self.showing, "manual": self.manual[0] if self.manual else None,
                "overlay": self.overlay[0] if self.overlay else None, "frames": self.frames,
                "presets": ["auto", "default", "off", "color", *PRESETS]}

    # ---- streaming
    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._run(), name="eyes")

    async def _run(self):
        t0 = time.monotonic()
        while True:
            await asyncio.sleep(1.0 / RATE_HZ)
            cur = self.current()
            self.showing = cur[0] if cur else None
            core = getattr(self.link, "core", None)
            if cur is None or self.link.state != "ready" or core is None:
                continue
            try:
                words = cur[1](time.monotonic() - t0)
                self.seq = (self.seq + 1) & 0xFFFFFFFF or 1
                # NO WireHeader: Beni's app bridge drops ctrl_oneway frames that carry one (md_videotrans
                # 0x618780, "unexpected Header"; re_work/media/fw/MOTION.md §4.4). Just field 2 = the data.
                core.put_plain("app/cmd/led/ctrl_oneway", tc.pb_bytes(2, frame_bytes(self.seq, words)))
                self.frames += 1
            except Exception:  # noqa: BLE001 - a dropped frame is harmless; never kill the loop
                pass
