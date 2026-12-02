"""A tiny synthesizer for the soundboard's effects (pure Python, 48 kHz mono floats in -1..1).

The first versions were ffmpeg aevalsrc expressions of the form sin(2*pi*f(t)*t). That is only right for a
constant f: with a moving pitch the real frequency is f(t) + t*f'(t), so glides ran away the longer a sound
played and stepped "chatter" clicked at every step. Here every oscillator accumulates its phase sample by
sample (phase += 2*pi*f/sr), so pitch curves are exactly what they say, and each note has a short attack and
release so nothing clicks. ffmpeg still adds echo/flanger/filters afterwards (beni/sfx.py).
"""
from __future__ import annotations

import math
import random

SR = 48000
TAU = 2 * math.pi
VERSION = 4                                          # bump when a sound changes, so caches re-render


def _n(dur: float) -> int:
    return int(dur * SR)


def env(i: int, n: int, attack: float = 0.005, release: float = 0.02) -> float:
    """Linear attack/release (seconds) so notes start and stop without clicks."""
    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    return min(1.0, i / a, (n - i) / r)


def tone(freq, dur: float, wave: str = "sine", vib=None, amp=None, attack=0.005, release=0.02) -> list[float]:
    """freq/vib/amp: numbers or functions of t (seconds). vib = (rate Hz, depth Hz). Phase-accurate."""
    n, ph, out = _n(dur), 0.0, []
    for i in range(n):
        t = i / SR
        f = freq(t) if callable(freq) else freq
        if vib:
            f += vib[1] * math.sin(TAU * vib[0] * t)
        ph += TAU * f / SR
        if wave == "sine":
            v = math.sin(ph)
        elif wave == "square":                       # band-limited-ish: 3 odd harmonics, not a hard edge
            v = (math.sin(ph) + math.sin(3 * ph) / 3 + math.sin(5 * ph) / 5) * 0.9
        elif wave == "saw":
            v = (math.sin(ph) - math.sin(2 * ph) / 2 + math.sin(3 * ph) / 3 - math.sin(4 * ph) / 4) * 0.6
        else:
            v = math.sin(ph)
        a = amp(t) if callable(amp) else (1.0 if amp is None else amp)
        out.append(v * a * env(i, n, attack, release))
    return out


def noise(dur: float, amp=None, seed: int = 1) -> list[float]:
    rnd = random.Random(seed)
    n = _n(dur)
    return [(rnd.random() * 2 - 1) * (amp(i / SR) if callable(amp) else (amp or 1.0)) * env(i, n) for i in range(n)]


def silence(dur: float) -> list[float]:
    return [0.0] * _n(dur)


def seq(*parts: list[float]) -> list[float]:
    out: list[float] = []
    for p in parts:
        out.extend(p)
    return out


def mix(*parts: list[float]) -> list[float]:
    n = max(len(p) for p in parts)
    return [sum(p[i] for p in parts if i < len(p)) for i in range(n)]


def gain(x: list[float], g: float) -> list[float]:
    return [v * g for v in x]


def lowpass(x: list[float], hz: float) -> list[float]:
    a = 1 - math.exp(-TAU * hz / SR)
    y, out = 0.0, []
    for v in x:
        y += a * (v - y)
        out.append(y)
    return out


def glide(f0: float, f1: float, dur: float, curve: str = "exp"):
    """Pitch from f0 to f1 over dur (exponential sounds natural for sweeps)."""
    if curve == "exp":
        return lambda t: f0 * (f1 / f0) ** min(1.0, t / dur)
    return lambda t: f0 + (f1 - f0) * min(1.0, t / dur)


# ------------------------------------------------------------------------------------------- sounds
def whir():                                          # a little servo/tread motor spinning up and down
    d = 0.9
    return tone(lambda t: 95 + 70 * math.sin(math.pi * t / d), d, "saw", vib=(31, 6),
                amp=lambda t: 0.55 * math.sin(math.pi * t / d) ** 0.5, attack=0.03, release=0.08)


def ooh_chirp():                                     # curious rising "ooh?" with a flutter
    return tone(glide(480, 1150, 0.55), 0.6, vib=(16, 25), amp=0.55, attack=0.02, release=0.08)


def bleeps():                                        # excited two-tone blips
    rnd = random.Random(5)
    return seq(*(seq(tone(rnd.choice((1100, 1480, 1760, 2090)), 0.06, "square", amp=0.45), silence(0.015)) for _ in range(6)))


def chatter(dur: float = 1.8):                       # war-room computer: fast data blips
    rnd, out = random.Random(1), []
    notes = (523, 659, 784, 880, 1047, 1319, 1568)
    while len(out) < _n(dur):
        out += tone(rnd.choice(notes) * rnd.choice((1, 1, 2)), rnd.choice((0.03, 0.04, 0.06)), "square", amp=0.32,
                    attack=0.002, release=0.006)
        out += silence(rnd.choice((0.0, 0.01, 0.02)))
    return mix(out[:_n(dur)], gain(tone(110, dur, "sine", vib=(3, 2)), 0.08))


def chatter_short():
    return chatter(0.7)


def astro():                                         # beep-boop droid chatter: chirps, warbles, whistles
    rnd, parts = random.Random(3), []
    for _ in range(9):
        d = rnd.choice((0.07, 0.1, 0.14))
        f0, f1 = rnd.uniform(900, 2600), rnd.uniform(700, 3000)
        warble = (rnd.choice((18, 26, 34)), rnd.uniform(60, 180)) if rnd.random() < 0.35 else None
        parts += [tone(glide(f0, f1, d), d, vib=warble, amp=0.55, attack=0.006, release=0.015), silence(rnd.choice((0.0, 0.02, 0.04)))]
    return seq(*parts)


def ray():                                           # pulsing extermination ray: gated noise over a falling tone
    d = 1.2
    gate = lambda t: (0.55 + 0.45 * (1 if math.sin(TAU * 24 * t) > 0 else -1)) * (1 - t / (d + 0.05))
    return mix(gain(noise(d, gate, seed=7), 0.5), tone(glide(1900, 1100, d), d, "square", amp=lambda t: 0.3 * (1 - t / (d + 0.05))))


def power_up():
    return tone(glide(90, 1500, 1.2), 1.2, vib=(22, 12), amp=lambda t: 0.6 * min(1, t * 6), release=0.05)


def power_down():
    return tone(glide(900, 55, 1.25), 1.25, vib=(12, 10), amp=lambda t: 0.6 * (1 - t / 1.3), attack=0.01)


def red_alert():
    return seq(*(tone(glide(320, 1350, 0.5, "lin"), 0.55, "square", amp=0.5, attack=0.01, release=0.05) for _ in range(3)))


def laser():
    return tone(glide(2800, 120, 0.3), 0.3, vib=(55, 90), amp=lambda t: 0.7 * (1 - t / 0.32), attack=0.002)


def boing():                                         # a spring: wobbling pitch that settles
    d = 1.1
    return tone(lambda t: 190 + 110 * math.exp(-3 * t) * math.sin(TAU * 7 * t), d, amp=lambda t: 0.7 * math.exp(-1.8 * t),
                attack=0.002, release=0.05)


def cylon_scan():                                    # the red eye sweeping side to side
    d, lfo = 2.2, 1.4
    return tone(lambda t: 600 + 160 * math.sin(TAU * lfo * t), d, "saw",
                amp=lambda t: 0.5 * (0.55 + 0.45 * math.sin(TAU * lfo * t)), attack=0.15, release=0.2)


def cylon_scan_short():
    return cylon_scan()[: _n(1.2)]


def cylon_bee():                                     # bee-bee-bee: three rising electronic pulses
    return seq(*(seq(tone(glide(800, 1180, 0.18, "lin"), 0.18, "square", amp=0.5, attack=0.004, release=0.03), silence(0.07)) for _ in range(3)))


def trek_chirp():                                    # communicator: a quick warbling rising chirp
    return tone(glide(1150, 2500, 0.45), 0.5, vib=(45, 160), amp=0.55, attack=0.004, release=0.06)


def trek_door():                                     # sliding door: a short airy swoosh
    d = 0.7
    sw = lambda t: math.sin(math.pi * t / d) ** 1.5
    return mix(gain(lowpass(noise(d, sw, seed=11), 2600), 1.6), tone(glide(380, 900, d), d, amp=lambda t: 0.18 * sw(t)))


def trek_beam():                                     # transporter shimmer
    d, rnd = 2.5, random.Random(9)
    shimmer = [tone(f, d, vib=(rnd.uniform(5, 11), f * 0.004), amp=lambda t, p=rnd.uniform(0, 6): 0.11 * (0.5 + 0.5 * math.sin(TAU * 9 * t + p))
                    * min(1, t * 1.5) * min(1, (d - t) * 2), attack=0.2, release=0.3) for f in (1760, 2217, 2637, 3136, 3520)]
    return mix(*shimmer, gain(noise(d, lambda t: 0.12 * min(t / d, 1) * min(1, (d - t) * 4), seed=13), 1.0))


def trek_klaxon():
    return seq(*(seq(tone(glide(420, 880, 0.55, "lin"), 0.6, "square", amp=0.5, attack=0.01, release=0.04), silence(0.1)) for _ in range(3)))


def trek_bleeps():                                   # bridge computer working
    rnd = random.Random(5)
    notes = (988, 1175, 1319, 1568, 1760, 1976)
    return seq(*(seq(tone(rnd.choice(notes), 0.055, amp=0.45, attack=0.003, release=0.015), silence(0.02)) for _ in range(18)))


def trek_phaser():
    return tone(glide(1450, 1250, 1.5, "lin"), 1.5, vib=(60, 70), amp=lambda t: 0.5 * min(1, t * 20) * (1 - t / 1.6))


def dance_beat(bars: int = 6, bpm: float = 120.0):
    """An original little 120 BPM groove for Beni's dances: four-on-the-floor kick, off-beat hats, a bouncy
    bassline and a bright arpeggio (A minor - F - C - G). ~12 s."""
    beat = 60.0 / bpm
    n = _n(bars * 4 * beat)
    out = [0.0] * n

    def add(x, at):
        i0 = int(at * SR)
        for k, v in enumerate(x):
            if i0 + k < n:
                out[i0 + k] += v

    kick = [math.sin(TAU * (50 * t + 70 * (1 - math.exp(-t * 30)) / 30)) * math.exp(-t * 9) * 0.9
            for t in (i / SR for i in range(_n(0.3)))]
    hat = gain(noise(0.05, lambda t: math.exp(-t * 90), seed=21), 0.35)
    hat = [h - l for h, l in zip(hat, lowpass(hat, 5000))]          # crude high-pass: just the sizzle
    roots = (110.0, 87.31, 130.81, 98.0)                             # A2 F2 C3 G2
    arps = ((440, 523.25, 659.25), (349.23, 440, 523.25), (523.25, 659.25, 783.99), (392, 493.88, 587.33))
    for bar in range(bars):
        chord = bar % 4
        for b in range(4):
            t0 = (bar * 4 + b) * beat
            add(kick, t0)
            add(hat, t0 + beat / 2)
            add(tone(roots[chord] * (2 if b % 2 else 1), beat * 0.45, "saw", amp=0.32, attack=0.004, release=0.04), t0)
            for k in range(2):                                       # 8th-note arpeggio
                note = arps[chord][(b * 2 + k) % 3]
                add(tone(note, beat * 0.4, "square", amp=0.13, attack=0.003, release=0.05), t0 + k * beat / 2)
    return out


SOUNDS = {f.__name__: f for f in (dance_beat, whir, ooh_chirp, bleeps, chatter, chatter_short, astro, ray, power_up, power_down, red_alert,
                                  laser, boing, cylon_scan, cylon_scan_short, cylon_bee, trek_chirp, trek_door, trek_beam,
                                  trek_klaxon, trek_bleeps, trek_phaser)}


def _song(seconds: int):
    def f():
        from beni import music                       # numpy; the 80s dance track (beni/music.py)
        return music.song(seconds // 2)               # 2 s bars: 12 / 24 / 36 s bodies + the ending
    f.__name__ = "dance_80s_%d" % seconds
    return f


SOUNDS.update({f.__name__: f for f in (_song(12), _song(24), _song(36))})


def render(name: str) -> bytes:
    """s16le PCM of one sound (peak-safe: hard-limited to +-1)."""
    import array
    x = SOUNDS[name]()
    if hasattr(x, "dtype"):                           # numpy (beni/music.py)
        import numpy as np
        return (np.clip(x, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return array.array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in x)).tobytes()
