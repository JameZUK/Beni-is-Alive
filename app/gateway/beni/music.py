"""Beni's dance music: an original 120 BPM, 80s-flavoured synth-pop track, written to the dance's length.

Every routine (beni/dance.py) is a whole number of 2-bar moves, so the song is arranged for exactly that
many bars (6, 12 or 18) plus a 2-bar ending that rings over the finale: it plays once, start to finish,
instead of a 12 s loop restarting under the dance.

The palette is the decade's: a LinnDrum-ish kick, a gated-reverb snare and claps, an octave-bouncing synth
bass, chorused Juno-style pads, a 16th-note arpeggio with a dotted-8th echo, a DX7-ish FM bell, a brassy
lead with delayed vibrato, tom fills and crashes. Chords and melodies are our own (A minor).

numpy throughout: oscillators are band-limited (PolyBLEP), filters are done in the frequency domain on
each note (a filter "pluck" is a crossfade between a bright and a dark copy), echoes and the room are
multi-tap. A 36 s song renders in well under a second.
"""
from __future__ import annotations

import numpy as np

SR = 48000
BPM = 120.0
BEAT = 60.0 / BPM
BAR = 4 * BEAT
ENDING_BARS = 2

# chords (MIDI notes, root first) and the arrangement
AM, F, C, G, EM = (57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62), (52, 55, 59)
VERSE = [AM, F, C, G]
CHORUS = [F, G, EM, AM]
LEAD = [  # chorus hook, one bar per chord: (beat, length in beats, MIDI note)
    [(0, .5, 72), (.5, .5, 74), (1, 1, 77), (2, .5, 76), (2.5, .5, 74), (3, 1, 72)],
    [(0, .5, 71), (.5, .5, 72), (1, 1, 74), (2, 1.5, 79), (3.5, .5, 76)],
    [(0, 1, 76), (1, .5, 74), (1.5, .5, 72), (2, 1, 71), (3, 1, 67)],
    [(0, 2.5, 69), (3, .5, 72), (3.5, .5, 74)],
]


def midi(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def arrangement(bars: int) -> list[tuple[str, tuple]]:
    """(section, chord) per bar for a 6, 12 or 18 bar body."""
    if bars <= 6:
        plan = [("intro", AM)] + [("chorus", c) for c in CHORUS] + [("build", G)]
    elif bars <= 12:
        plan = ([("intro", AM)] * 2 + [("verse", c) for c in VERSE] + [("chorus", c) for c in CHORUS]
                + [("build", F), ("build", G)])
    else:
        plan = ([("intro", AM)] * 2 + [("verse", c) for c in VERSE] + [("chorus", c) for c in CHORUS]
                + [("break", F), ("break", G)] + [("chorus", c) for c in CHORUS] + [("build", F), ("build", G)])
    return plan[:bars]


# ---------------------------------------------------------------------------------------- building blocks
def _t(dur: float) -> np.ndarray:
    return np.arange(int(dur * SR)) / SR


def _phase(freq, n: int) -> np.ndarray:
    f = np.full(n, float(freq)) if np.isscalar(freq) else np.asarray(freq, float)
    return np.cumsum(f / SR) % 1.0, f / SR


def _blep(t: np.ndarray, dt: np.ndarray) -> np.ndarray:
    out = np.zeros_like(t)
    a = t < dt
    x = t[a] / dt[a]
    out[a] = x + x - x * x - 1
    b = t > 1 - dt
    x = (t[b] - 1) / dt[b]
    out[b] = x * x + x + x + 1
    return out


def saw(freq, n: int) -> np.ndarray:
    ph, dt = _phase(freq, n)
    return 2 * ph - 1 - _blep(ph, dt)


def square(freq, n: int, width: float = 0.5) -> np.ndarray:
    ph, dt = _phase(freq, n)
    return np.where(ph < width, 1.0, -1.0) + _blep(ph, dt) - _blep((ph - width) % 1.0, dt)


def lowpass(x: np.ndarray, fc: float, res: float = 0.0, order: int = 2) -> np.ndarray:
    """Frequency-domain lowpass (Butterworth magnitude, optional resonant bump at fc)."""
    n = len(x)
    m = 1 << (n + 2048 - 1).bit_length()
    X = np.fft.rfft(x, m)
    f = np.fft.rfftfreq(m, 1 / SR)
    h = 1 / np.sqrt(1 + (f / fc) ** (2 * order))
    if res:
        h *= 1 + res * np.exp(-((f - fc) / (0.25 * fc)) ** 2)
    return np.fft.irfft(X * h, m)[:n]


def band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    n = len(x)
    m = 1 << (n + 2048 - 1).bit_length()
    X = np.fft.rfft(x, m)
    f = np.fft.rfftfreq(m, 1 / SR)
    h = (1 / np.sqrt(1 + (lo / np.maximum(f, 1)) ** 4)) / np.sqrt(1 + (f / hi) ** 4)
    return np.fft.irfft(X * h, m)[:n]


def adsr(n: int, a: float, d: float, s: float, r: float) -> np.ndarray:
    t = np.arange(n) / SR
    dur = n / SR
    e = np.where(t < a, t / max(a, 1e-4), s + (1 - s) * np.exp(-(t - a) / max(d, 1e-4)))
    rel = np.clip((dur - t) / max(r, 1e-4), 0, 1)
    return e * rel


def tone_shape(x: np.ndarray, hp: float = 110.0, shelf_hz: float = 2500.0, shelf_gain: float = 1.6) -> np.ndarray:
    """For Beni's small speaker: nothing below ~110 Hz (it can't play it, and it would only eat loudness),
    and a high shelf for the bright 80s top end."""
    n = len(x)
    m = 1 << (n - 1).bit_length()
    X = np.fft.rfft(x, m)
    f = np.fft.rfftfreq(m, 1 / SR)
    h = 1 / np.sqrt(1 + (hp / np.maximum(f, 1)) ** 4)
    r = (f / shelf_hz) ** 2
    h *= 1 + (shelf_gain - 1) * r / (1 + r)
    return np.fft.irfft(X * h, m)[:n]


def echo(x: np.ndarray, delay: float = 0.375, fb: float = 0.38, taps: int = 4, mix: float = 0.45) -> np.ndarray:
    y = x.copy()
    d = int(delay * SR)
    for k in range(1, taps + 1):
        y[k * d:] += x[:len(x) - k * d] * (fb ** k) * mix
    return y


def room(x: np.ndarray, amount: float = 0.18) -> np.ndarray:
    """A small bright room: prime-spaced decaying taps, slightly darkened."""
    y = np.zeros_like(x)
    for ms, g in ((23, .5), (31, .45), (43, .4), (59, .35), (71, .3), (89, .25), (113, .2), (151, .15)):
        d = int(ms * SR / 1000)
        y[d:] += x[:-d] * g
    return x + lowpass(y, 5000) * amount


class Track:
    def __init__(self, seconds: float):
        self.buf = np.zeros(int(seconds * SR) + SR)

    def add(self, x: np.ndarray, at: float, g: float = 1.0):
        i = int(round(at * SR))
        if i >= len(self.buf):
            return
        x = x[: len(self.buf) - i]
        self.buf[i:i + len(x)] += x * g


# ------------------------------------------------------------------------------------------- instruments
_rng = np.random.default_rng(80)
_NOISE = _rng.uniform(-1, 1, SR * 2)


def kick() -> np.ndarray:
    t = _t(0.38)
    f = 62 + 150 * np.exp(-t * 30)                    # higher than a club kick: Beni's speaker is small
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 8)
    click = band(_NOISE[:len(t)], 1500, 9000) * np.exp(-t * 350) * 0.9
    return np.tanh(1.6 * (body + click)) * 0.9


def snare(gated: bool = True) -> np.ndarray:
    """The 80s snare: a short body and a big reverb tail, chopped off by a noise gate."""
    t = _t(0.34)
    body = np.sin(2 * np.pi * 185 * t) * np.exp(-t * 30) * 0.7
    crack = band(_NOISE[:len(t)], 900, 9000) * np.exp(-t * 35)
    tail = band(_NOISE[SR // 2:SR // 2 + len(t)], 600, 7000) * np.exp(-t * (6 if gated else 18)) * 0.55
    gate = np.clip((0.30 - t) / 0.012, 0, 1) if gated else 1.0
    return (body + crack + tail) * gate


def clap() -> np.ndarray:
    t = _t(0.25)
    env = sum(np.exp(-np.clip(t - o, 0, None) * 180) * (t >= o) for o in (0, .009, .018)) + \
        np.exp(-np.clip(t - .027, 0, None) * 22) * (t >= .027) * 0.7
    return band(_NOISE[3000:3000 + len(t)], 900, 4000) * env * 0.8


def hat(open_: bool = False) -> np.ndarray:
    t = _t(0.22 if open_ else 0.05)
    return band(_NOISE[9000:9000 + len(t)], 7000, 16000) * np.exp(-t * (14 if open_ else 90))


def crash() -> np.ndarray:
    t = _t(1.8)
    metal = sum(np.sin(2 * np.pi * f * t + p) for f, p in ((3150, 0), (4270, 1), (5310, 2), (6790, 3))) * 0.12
    return (band(_NOISE[:len(t)], 4000, 15000) + metal) * np.exp(-t * 2.2) * 0.8


def tom(note: float) -> np.ndarray:
    t = _t(0.32)
    f0 = midi(note)
    f = f0 * (1 + 0.5 * np.exp(-t * 20))
    return (np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)
            + band(_NOISE[:len(t)], 200, 3000) * np.exp(-t * 40) * 0.25)


def bass(note: float, dur: float) -> np.ndarray:
    n = int(dur * SR)
    raw = saw(midi(note), n) * 0.7 + square(midi(note) / 2, n) * 0.3      # a sub for weight
    env = adsr(n, 0.004, 0.12, 0.55, 0.03)
    pluck = np.exp(-np.arange(n) / SR / 0.07)
    return (lowpass(raw, 2200, 1.2) * pluck + lowpass(raw, 420, 0.8) * (1 - pluck)) * env


def pad(chord: tuple, dur: float) -> np.ndarray:
    """Chorused, slightly detuned saws (Juno-ish), a slow attack and a gentle swell."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for note in (*chord, chord[0] + 12):
        f = midi(note)
        for det, lfo in ((-0.006, 0.7), (0.006, 0.9)):
            out += saw(f * (1 + det + 0.002 * np.sin(2 * np.pi * lfo * t)), n)
    return lowpass(out, 1700, 0.4) * adsr(n, 0.18, 0.6, 0.85, 0.35) * 0.25


def pluck_square(note: float, dur: float, bright: float = 3800) -> np.ndarray:
    n = int(dur * SR)
    raw = square(midi(note), n, 0.35)
    k = np.exp(-np.arange(n) / SR / 0.05)
    return (lowpass(raw, bright, 0.6) * k + lowpass(raw, 1200) * (1 - k)) * adsr(n, 0.002, 0.08, 0.35, 0.03)


def bell(note: float, dur: float) -> np.ndarray:
    """DX7-ish FM bell / e-piano: a decaying modulation index."""
    t = _t(dur)
    fc = midi(note)
    index = 2.2 * np.exp(-t * 6) + 0.25
    y = np.sin(2 * np.pi * fc * t + index * np.sin(2 * np.pi * fc * 3.5 * t))
    y += 0.4 * np.sin(2 * np.pi * fc * t + 0.8 * np.exp(-t * 3) * np.sin(2 * np.pi * fc * t))
    return y * np.exp(-t * 2.8) * adsr(len(t), 0.002, 1, 1, 0.08)


def brass(notes: list[tuple[float, float]], vib_delay: float = 0.18) -> np.ndarray:
    """A brassy synth lead over a phrase [(start s, MIDI note)...] (portamento between notes, delayed
    vibrato, a filter that opens on each attack). Returns the phrase from t = notes[0] start."""
    t0 = notes[0][0]
    end = notes[-1][0] + notes[-1][2] if len(notes[-1]) > 2 else notes[-1][0] + BEAT
    n = int((end - t0 + 0.25) * SR)
    t = np.arange(n) / SR + t0
    pitch = np.zeros(n)
    gate = np.zeros(n)
    since = np.zeros(n)
    for i, (start, note, length) in enumerate(notes):
        a, b = int((start - t0) * SR), int((start - t0 + length) * SR)
        prev = notes[i - 1][1] if i else note
        seg = np.arange(b - a) / SR
        pitch[a:b] = note + (prev - note) * np.exp(-seg / 0.025)
        gate[a:b] = 1.0
        since[a:b] = seg
    vib = 0.25 * np.sin(2 * np.pi * 5.6 * t) * np.clip((since - vib_delay) / 0.2, 0, 1)
    f = midi(pitch + vib)
    raw = saw(f * 1.004, n) * 0.55 + saw(f * 0.996, n) * 0.55 + square(f, n) * 0.25
    swell = np.clip(since / 0.06, 0, 1)
    env = np.convolve(gate, np.ones(240) / 240, mode="same")        # 5 ms soft gate edges
    return (lowpass(raw, 2600, 0.5) * swell + lowpass(raw, 700) * (1 - swell)) * env


# ------------------------------------------------------------------------------------------------ song
def song(body_bars: int = 12) -> np.ndarray:
    plan = arrangement(body_bars)
    bars = len(plan)
    tr = {k: Track((bars + ENDING_BARS) * BAR + 2) for k in ("drums", "bass", "pad", "arp", "bell", "lead", "fx")}
    K, S, CL, H, OH, CR = kick(), snare(), clap(), hat(), hat(True), crash()
    for i, (sec, chord) in enumerate(plan):
        t0 = i * BAR
        nxt = plan[i + 1][0] if i + 1 < bars else "end"
        if sec != (plan[i - 1][0] if i else None) and sec in ("verse", "chorus") or (i == 0 and sec == "chorus"):
            tr["drums"].add(CR, t0, 0.5)
        # drums
        if sec == "intro":
            if i == bars - 1 or nxt != "intro" or bars <= 6:
                for b in range(4):
                    tr["drums"].add(K, t0 + b * BEAT, 0.9)
            for e in range(8):
                tr["drums"].add(H, t0 + e * BEAT / 2, 0.10 + 0.05 * (e % 2))
        elif sec == "break":
            tr["drums"].add(K, t0, 0.9)
            tr["drums"].add(K, t0 + 2 * BEAT, 0.7)
            for e in range(8):
                tr["drums"].add(H, t0 + e * BEAT / 2, 0.08)
        else:
            for b in range(4):
                tr["drums"].add(K, t0 + b * BEAT, 1.0)
                if b in (1, 3):
                    tr["drums"].add(S, t0 + b * BEAT, 0.7)
                    if sec == "chorus":
                        tr["drums"].add(CL, t0 + b * BEAT, 0.45)
            subs = 16 if sec == "chorus" else 8
            for e in range(subs):
                tr["drums"].add(H, t0 + e * BAR / subs, (0.24 if e % (subs // 8) == 0 else 0.11) * (1.1 if e % 2 else 0.8))
            tr["drums"].add(OH, t0 + 3.5 * BEAT, 0.12)
        if sec == "build" and (nxt == "end" or nxt != "build"):         # tom fill into what comes next
            for k, note in enumerate((50, 50, 45, 45, 41, 41, 38, 38)):
                tr["drums"].add(tom(note), t0 + 2 * BEAT + k * BEAT / 4, 0.55)
        # bass: octave-bouncing 8ths (sparse in the intro and the break)
        root = chord[0] - 12
        for e in range(8):
            if sec in ("intro", "break") and e % 4:
                continue
            note = root + (12 if e % 2 else 0)
            tr["bass"].add(bass(note, BEAT / 2 * 0.92), t0 + e * BEAT / 2, 0.42)
        # pad on every bar but the build's last
        tr["pad"].add(pad(chord, BAR + 0.3), t0, 0.9 if sec != "intro" else 0.7)
        # 16th arpeggio up and down two octaves
        if sec != "break":
            tones = [n + 12 for n in chord] + [n + 24 for n in chord]
            order = tones + tones[-2:0:-1]
            for s in range(16):
                bright = 1600 + 2600 * min(1.0, (i * 16 + s) / 32) if sec == "intro" else 3800
                tr["arp"].add(pluck_square(order[s % len(order)], BEAT / 4 * 0.9, bright), t0 + s * BEAT / 4,
                              0.4 if sec == "chorus" else 0.48)
        # bell motif in the verse and the break
        if sec in ("verse", "break"):
            hi = [n + 12 for n in chord]
            for beat, note in ((0, hi[2]), (0.75, hi[1]), (1.5, hi[0]), (2.5, hi[1]), (3, hi[2] + (2 if i % 2 else 0))):
                tr["bell"].add(bell(note, 1.2), t0 + beat * BEAT, 0.5)
        # lead hook in the chorus
        if sec == "chorus":
            k = CHORUS.index(chord) if chord in CHORUS else 0
            phrase = [(t0 + b * BEAT, n, ln * BEAT * 0.96) for b, ln, n in LEAD[k]]
            tr["lead"].add(brass(phrase), phrase[0][0], 0.42)
        # a filtered-noise riser into the first chorus
        if nxt == "chorus" and sec != "chorus":
            t = _t(BAR)
            riser = band(_NOISE[:len(t)], 400, 9000) * (t / BAR) ** 2
            tr["fx"].add(lowpass(riser, 6000) * 0.5, t0)
    # ending: a big A minor hit with a crash, a held top note, and everything ringing out
    te = bars * BAR
    tr["drums"].add(K, te, 1.0)
    tr["drums"].add(S, te, 0.6)
    tr["drums"].add(CR, te, 0.8)
    final = (57, 60, 64)
    tr["pad"].add(pad(final, ENDING_BARS * BAR), te, 1.1)
    for note, g in ((final[0] - 12, 0.5), (final[0] - 24, 0.3)):
        tr["bass"].add(bass(note, 1.2), te, g)
    tr["lead"].add(brass([(te, 76, BEAT), (te + BEAT, 81, ENDING_BARS * BAR - BEAT - 0.4)]), te, 0.42)
    for k, note in enumerate((81, 76, 72, 69)):                        # a last falling bell arpeggio
        tr["bell"].add(bell(note, 1.6), te + 2 * BEAT + k * BEAT / 2, 0.45)
    mix = (tr["drums"].buf
           + tr["bass"].buf
           + room(tr["pad"].buf, 0.3)
           + echo(tr["arp"].buf, mix=0.35) * 0.8
           + room(echo(tr["bell"].buf, mix=0.3), 0.3)
           + room(echo(tr["lead"].buf, mix=0.3), 0.25)
           + tr["fx"].buf)
    mix = tone_shape(room(mix, 0.08))
    end = int((bars + ENDING_BARS) * BAR * SR)
    fade = np.clip((end - np.arange(len(mix))) / (1.2 * SR), 0, 1)     # the ending's last 1.2 s fade away
    mix = mix * fade
    mix = mix[:end]
    peak = np.max(np.abs(mix)) or 1.0
    return np.tanh(1.3 * mix / peak) / np.tanh(1.3)                    # gentle tape-ish saturation


def seconds(body_bars: int) -> float:
    return (len(arrangement(body_bars)) + ENDING_BARS) * BAR
