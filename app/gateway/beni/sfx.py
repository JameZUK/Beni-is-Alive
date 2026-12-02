"""Beni's soundboard: robot voices and effects in the style of famous film robots, all made here.

Nothing is copied from a film. Two kinds of part, played back to back:
- synth: a beni/synth.py function (phase-accurate oscillators, 48 kHz mono) with ffmpeg effects after it:
    data chatter, servo whirs, ray guns, sirens...
- voice: one short line from the kokoro TTS voice (beni/voice.py), reshaped with ffmpeg filters:
    DALEK     ring modulation by a 30 Hz sine, compressed and band-limited (the classic 1963 trick);
    COMPUTER  zero-phase "robotization" (every FFT frame's phase set to 0): a flat, buzzy monotone;
    NUMBER5   pitched up with a short metallic comb echo;
    TRASHBOT  pitched right up, slowed, warbling and crushed: a squeaky little robot.
Each sound is rendered once (TTS + ffmpeg), loudness-matched, cached as PCM under <data_dir>/sfx/
(keyed by a hash of its recipe, so editing a recipe re-renders it) and as Opus packets in memory: only
the first play of a voice sound waits for the TTS server. prewarm() renders them all in the background.
"""
from __future__ import annotations

import array
import asyncio
import itertools
import hashlib
import json
import math
import os
import subprocess

from beni import audio as A

# ------------------------------------------------------------------------------------------- voice FX
ROBOTIZE = "afftfilt=real='hypot(re,im)':imag='0':win_size=%d:overlap=0.75"
DALEK = ("asetrate=50880,aresample=48000,highpass=f=220,lowpass=f=4200,"
         "acompressor=threshold=0.08:ratio=8:attack=3:release=60:makeup=4,"
         "aeval='val(0)*sin(2*PI*30*t)':c=same")
COMPUTER = (ROBOTIZE % 1024) + ",highpass=f=140,lowpass=f=3600,acrusher=bits=10:mode=log:aa=1"
NUMBER5 = "asetrate=57600,aresample=48000,atempo=0.9,aecho=0.7:0.55:7|13:0.35|0.22,highpass=f=180"
TRASHBOT = ("asetrate=72000,aresample=48000,atempo=0.75,vibrato=f=7:d=0.35,"
            "flanger=delay=1.5:depth=2:speed=0.6,acrusher=bits=9:mode=lin:samples=2,highpass=f=250")
TRASHBOT_LIGHT = ("asetrate=64800,aresample=48000,atempo=0.8,vibrato=f=6:d=0.25,"
                  "flanger=delay=1.2:depth=1.5:speed=0.5,acrusher=bits=11:mode=lin:samples=1,highpass=f=200")
CYLON = ("asetrate=43200,aresample=48000,atempo=1.08," + (ROBOTIZE % 1024) +
         ",chorus=0.6:0.9:40|60:0.4|0.32:0.25|0.4:2|1.3,highpass=f=150")
BRIDGE = "highpass=f=120,aecho=0.8:0.55:45|80:0.3|0.2"            # a voice on a starship bridge
SHIP_COMPUTER = "highpass=f=250,lowpass=f=6000,aecho=0.8:0.6:30|55:0.25|0.18"


# ------------------------------------------------------------------------------------------- synths
# (beni/synth.py function, ffmpeg effects applied afterwards). Phase-accurate oscillators: see synth.py.
WHIR = ("whir", "lowpass=f=1600,highpass=f=70")
OOH_CHIRP = ("ooh_chirp", "")
BLEEPS = ("bleeps", "")
CHATTER = ("chatter", "lowpass=f=5000")
CHATTER_SHORT = ("chatter_short", "lowpass=f=5000")
ASTRO = ("astro", "aecho=0.8:0.5:18:0.25")
RAY = ("ray", "bandpass=f=1800:width_type=h:w=2600,flanger=delay=3:depth=4:speed=4")
POWER_UP = ("power_up", "")
POWER_DOWN = ("power_down", "")
RED_ALERT = ("red_alert", "lowpass=f=4000")
LASER = ("laser", "")
BOING = ("boing", "")
CYLON_SCAN = ("cylon_scan", "lowpass=f=2600,aecho=0.8:0.7:60:0.3")
CYLON_SCAN_SHORT = ("cylon_scan_short", "lowpass=f=2600,aecho=0.8:0.7:60:0.3")
CYLON_BEE = ("cylon_bee", "aecho=0.8:0.6:35:0.3")
TREK_CHIRP = ("trek_chirp", "")
TREK_DOOR = ("trek_door", "flanger=delay=4:depth=4:speed=1")
TREK_BEAM = ("trek_beam", "highpass=f=900,aecho=0.8:0.8:40|70:0.4|0.3")
TREK_KLAXON = ("trek_klaxon", "lowpass=f=3500")
TREK_BLEEPS = ("trek_bleeps", "")
TREK_PHASER = ("trek_phaser", "flanger=delay=2:depth=5:speed=8")


def synth(spec) -> tuple:
    name, fx = spec
    return ("py", name, fx)


def voice(text: str, who: str, fx: str, speed: float = 1.0) -> tuple:
    return ("voice", text, who, speed, fx)


# ------------------------------------------------------------------------------------------- catalogue
GROUPS = [
    {"id": "trashbot", "label": "Little trash robot", "hint": "WALL-E-ish", "sounds": [
        {"id": "trashbot_name", "label": "Waaall-eee!", "emoji": "🤖", "parts": [synth(WHIR), voice("Wally!", "am_puck", TRASHBOT, 0.9)]},
        {"id": "trashbot_eva", "label": "Eee-vah?", "emoji": "💚", "parts": [voice("Eee-vah?", "af_sky", TRASHBOT_LIGHT, 0.85)]},
        {"id": "trashbot_ooh", "label": "Ooooh!", "emoji": "😮", "parts": [synth(OOH_CHIRP), voice("Ooooooh!", "af_sky", TRASHBOT, 0.9)]},
        {"id": "trashbot_tada", "label": "Ta-daaa!", "emoji": "🎉", "parts": [voice("Ta-da!", "af_sky", TRASHBOT_LIGHT, 0.9)]},
        {"id": "trashbot_whir", "label": "Servo whir", "emoji": "⚙️", "parts": [synth(WHIR), synth(OOH_CHIRP)]},
    ]},
    {"id": "number5", "label": "Number 5", "hint": "Short Circuit", "sounds": [
        {"id": "n5_alive", "label": "Number 5 is alive!", "emoji": "⚡", "parts": [synth(BLEEPS), voice("Number five is alive!", "am_puck", NUMBER5, 1.05)]},
        {"id": "n5_input", "label": "Need input!", "emoji": "📚", "parts": [synth(BLEEPS), voice("Need input! More input!", "am_puck", NUMBER5, 1.1)]},
        {"id": "n5_malfunction", "label": "Malfunction!", "emoji": "🙅", "parts": [synth(BLEEPS), voice("Malfunction! Malfunction!", "am_puck", NUMBER5, 1.05)]},
    ]},
    {"id": "computer", "label": "War-room computer", "hint": "WarGames", "sounds": [
        {"id": "wopr_chatter", "label": "Computing…", "emoji": "💾", "parts": [synth(CHATTER)]},
        {"id": "wopr_game", "label": "Shall we play a game?", "emoji": "🕹️", "parts": [synth(CHATTER_SHORT), voice("Shall we play a game?", "am_michael", COMPUTER, 0.9)]},
        {"id": "wopr_tictactoe", "label": "Tic-tac-toe?", "emoji": "❌", "parts": [synth(CHATTER_SHORT), voice("How about a quick game of tic-tac-toe?", "am_michael", COMPUTER, 0.9)]},
        {"id": "wopr_greetings", "label": "Greetings, human", "emoji": "👋", "parts": [voice("Greetings, human.", "am_michael", COMPUTER, 0.9)]},
        {"id": "wopr_nowinner", "label": "Winner: nobody", "emoji": "🏳️", "parts": [synth(CHATTER_SHORT), voice("Simulation complete. Winner: nobody.", "am_michael", COMPUTER, 0.9)]},
    ]},
    {"id": "dalek", "label": "Dalek", "hint": "Doctor Who", "sounds": [
        {"id": "dalek_exterminate", "label": "Exterminate!", "emoji": "🔫", "parts": [voice("Exterminate! Exterminate!", "bm_george", DALEK, 0.9), synth(RAY)]},
        {"id": "dalek_obey", "label": "Obey!", "emoji": "🫡", "parts": [voice("Obey! Obey! Obey!", "bm_george", DALEK, 0.9)]},
        {"id": "dalek_useless", "label": "Resistance is useless!", "emoji": "🛡️", "parts": [voice("Resistance is useless!", "bm_george", DALEK, 0.9)]},
        {"id": "dalek_ray", "label": "Ray gun", "emoji": "💥", "parts": [synth(RAY)]},
    ]},
    {"id": "cylon", "label": "Cylon", "hint": "Battlestar Galactica", "sounds": [
        {"id": "cylon_scan", "label": "Red-eye scanner", "emoji": "🔴", "parts": [synth(CYLON_SCAN)]},
        {"id": "cylon_bee", "label": "Bee-bee-bee", "emoji": "📡", "parts": [synth(CYLON_BEE)]},
        {"id": "cylon_command", "label": "By your command", "emoji": "🫡", "parts": [synth(CYLON_SCAN_SHORT), voice("By your command.", "am_onyx", CYLON, 0.85)]},
    ]},
    {"id": "trek", "label": "Starship", "hint": "Star Trek", "sounds": [
        {"id": "trek_comm", "label": "Communicator", "emoji": "📟", "parts": [synth(TREK_CHIRP)]},
        {"id": "trek_door", "label": "Sliding door", "emoji": "🚪", "parts": [synth(TREK_DOOR)]},
        {"id": "trek_beam", "label": "Transporter", "emoji": "✨", "parts": [synth(TREK_BEAM)]},
        {"id": "trek_redalert", "label": "Red alert klaxon", "emoji": "🚨", "parts": [synth(TREK_KLAXON)]},
        {"id": "trek_bleeps", "label": "Bridge computer", "emoji": "🖥️", "parts": [synth(TREK_BLEEPS)]},
        {"id": "trek_phaser", "label": "Phaser", "emoji": "🔫", "parts": [synth(TREK_PHASER)]},
        {"id": "trek_engage", "label": "Engage!", "emoji": "🚀", "parts": [voice("Engage!", "bm_lewis", BRIDGE, 0.95), synth(TREK_BEAM)]},
        {"id": "trek_beamup", "label": "Beam me up!", "emoji": "🌀", "parts": [synth(TREK_CHIRP), voice("Beam me up!", "am_eric", BRIDGE, 1.0)]},
        {"id": "trek_working", "label": "Computer: Working", "emoji": "💬", "parts": [synth(TREK_BLEEPS), voice("Working.", "af_nova", SHIP_COMPUTER, 0.95)]},
    ]},
    {"id": "classic", "label": "Robot classics", "hint": "", "sounds": [
        {"id": "beepboop", "label": "Beep-boop chatter", "emoji": "📟", "parts": [synth(ASTRO)]},
        {"id": "power_up", "label": "Power up", "emoji": "🔋", "parts": [synth(POWER_UP)]},
        {"id": "power_down", "label": "Power down", "emoji": "🪫", "parts": [synth(POWER_DOWN)]},
        {"id": "red_alert", "label": "Red alert", "emoji": "🚨", "parts": [synth(RED_ALERT)]},
        {"id": "laser", "label": "Pew!", "emoji": "💫", "parts": [synth(LASER)]},
        {"id": "boing", "label": "Boing", "emoji": "🪀", "parts": [synth(BOING)]},
        {"id": "dance_beat", "label": "Dance track (80s)", "emoji": "🕺", "parts": [synth(("dance_80s_24", ""))]},
    ]},
]
# Beni's own little personality sounds (beni/audio.py SYNTH) join the board as the first group.
BENI = {"id": "beni", "label": "Beni", "hint": "", "sounds": [
    {"id": n, "label": n.replace("-", " ").capitalize(), "emoji": e, "builtin": True}
    for n, e in (("hello", "👋"), ("happy", "😊"), ("excited", "🤩"), ("curious", "🤔"), ("uh-oh", "😬"),
                 ("sad", "😢"), ("sleepy", "😴"), ("alert", "❗"))]}


def _device_groups() -> list[dict]:
    """Sounds built into Beni's firmware (schema/beni_sounds.json: paths only). Played on the robot itself
    with audio/play_file, so they never pass through our audio path."""
    import re as _re
    try:
        with open(os.path.join(os.path.dirname(__file__), "schema", "beni_sounds.json"), encoding="utf-8") as f:
            data = json.load(f)["groups"]
    except (OSError, ValueError, KeyError):
        return []
    meta = {"system": ("Beni's own", "🔔", True), "motion": ("Beni's feelings", "🤖", False),
            "games": ("Beni's game sounds", "🎮", False), "voice": ("Beni's voice prompts", "🗣️", False)}
    out, seen = [], set()
    for key in ("system", "motion", "games", "voice"):
        label, emoji, brain = meta[key]
        sounds = []
        for e in data.get(key, []):
            sid = "beni_" + _re.sub(r"[^a-z0-9]+", "_", e["label"].lower()).strip("_")
            n, base = 2, sid
            while sid in seen:
                sid, n = "%s_%d" % (base, n), n + 1
            seen.add(sid)
            sounds.append({"id": sid, "label": e["label"], "emoji": emoji, "device": e["path"],
                           "seconds": float(e.get("seconds") or 2.0)})
        out.append({"id": "device_" + key, "label": label, "hint": "built into Beni", "sounds": sounds, "brain": brain})
    return out


DEVICE_GROUPS = _device_groups()
SOUNDS = {s["id"]: s for g in [BENI, *GROUPS, *DEVICE_GROUPS] for s in g["sounds"]}
# The dance track for each routine length (12 / 24 / 36 s + a 4 s ending), so a dance plays it once from
# start to finish (beni/music.py). Only the 24 s one is on the board (as "dance_beat").
DANCE_TRACKS = {12: "dance_beat_12", 24: "dance_beat", 36: "dance_beat_36"}
for _sec in (12, 36):
    SOUNDS["dance_beat_%d" % _sec] = {"id": "dance_beat_%d" % _sec, "label": "Dance track (80s, %d s)" % _sec,
                                      "emoji": "🕺", "parts": [synth(("dance_80s_%d" % _sec, ""))]}

_dir: str | None = None
_mem: dict[str, list[bytes]] = {}
_locks: dict[str, asyncio.Lock] = {}
_prewarm: asyncio.Task | None = None


def configure(data_dir: str):
    global _dir
    _dir = os.path.join(data_dir, "sfx")
    os.makedirs(_dir, exist_ok=True)


def catalogue() -> list[dict]:
    """The board for the app: groups of {id, label, emoji} (recipes stay here)."""
    return [{"id": g["id"], "label": g["label"], "hint": g.get("hint", ""),
             "sounds": [{"id": s["id"], "label": s["label"], "emoji": s["emoji"],
                         "ready": s["id"] in _mem or s.get("builtin", False) or "device" in s}
                        for s in g["sounds"]]} for g in [BENI, *GROUPS, *DEVICE_GROUPS]]


def brain_groups() -> list[dict]:
    return [BENI, *GROUPS, *(g for g in DEVICE_GROUPS if g.get("brain"))]


def brain_ids() -> list[str]:
    return [s["id"] for g in brain_groups() for s in g["sounds"]]


def describe_for_brain() -> str:
    return "; ".join("%s (%s): %s" % (g["label"], g.get("hint") or "Beni's own", ", ".join(s["id"] for s in g["sounds"]))
                     for g in brain_groups())


# ------------------------------------------------------------------------------------------- render
def _graph(parts: list[tuple], py_paths: dict[int, str]) -> tuple[list[str], str]:
    inputs, chains, labels, idx = [], [], [], 0
    if any(p[0] == "voice" for p in parts):
        inputs += ["-i", "pipe:0"]
        idx = 1
    for i, p in enumerate(parts):
        if p[0] == "voice":
            src, fx = "[0:a]", p[4]
        else:
            inputs += ["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", py_paths[i]]
            src, fx = "[%d:a]" % idx, p[2]
            idx += 1
        chain = "aresample=48000" + ("," + fx if fx else "") + \
                ",aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono"
        chains.append("%s%s[p%d]" % (src, chain, i))
        labels.append("[p%d]" % i)
    graph = ";".join(chains) + ";" + "".join(labels) + "concat=n=%d:v=0:a=1[out]" % len(labels)
    return inputs, graph


def render_pcm(parts: list[tuple], voice_mp3: bytes | None) -> bytes:
    """Recipe (+ the TTS mp3 for its voice part) -> s16le 48 kHz mono, loudness-matched."""
    import tempfile
    from beni import synth as S
    with tempfile.TemporaryDirectory(prefix="sfx-") as tmp:
        py_paths = {}
        for i, p in enumerate(parts):
            if p[0] == "py":
                py_paths[i] = os.path.join(tmp, "%d.s16" % i)
                with open(py_paths[i], "wb") as f:
                    f.write(S.render(p[1]))
        inputs, graph = _graph(parts, py_paths)
        argv = [A.ffmpeg(), "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[out]",
                "-t", "45", "-f", "s16le", "-ac", "1", "-ar", "48000", "pipe:1"]
        r = subprocess.run(argv, input=voice_mp3, capture_output=True, timeout=60, check=False)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("ffmpeg: %s" % r.stderr.decode(errors="replace")[-400:])
    return normalize(r.stdout)


def normalize(pcm: bytes, rms_db: float = -16.0, peak_db: float = -1.0) -> bytes:
    """Same loudness for every sound (RMS target), never louder than the peak cap."""
    try:
        import numpy as np                            # fast path (a 40 s dance track is ~2M samples)
        x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float64)
        if not x.size:
            return pcm
        peak = float(np.max(np.abs(x))) or 1.0
        rms = float(np.sqrt(np.mean(x * x))) or 1.0
        g = min(32767 * 10 ** (rms_db / 20) / rms, 32767 * 10 ** (peak_db / 20) / peak)
        return np.clip(np.trunc(x * g), -32768, 32767).astype("<i2").tobytes()
    except ImportError:
        pass
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    if not a:
        return pcm
    peak = max(abs(min(a)), max(a)) or 1
    rms = math.sqrt(sum(x * x for x in a) / len(a)) or 1.0
    g = min(32767 * 10 ** (rms_db / 20) / rms, 32767 * 10 ** (peak_db / 20) / peak)
    return array.array("h", (max(-32768, min(32767, int(x * g))) for x in a)).tobytes()


def _key(s: dict) -> str:
    from beni import synth as S
    return hashlib.sha1(json.dumps([S.VERSION, s["parts"]]).encode()).hexdigest()[:10]


async def packets(sid: str) -> list[bytes]:
    s = SOUNDS.get(sid)
    if s is None:
        raise KeyError(sid)
    if sid in _mem:
        return _mem[sid]
    async with _locks.setdefault(sid, asyncio.Lock()):
        if sid in _mem:
            return _mem[sid]
        if s.get("builtin"):
            pk = await asyncio.to_thread(A.encode_clip, A.synth_args(sid), None)
        else:
            path = os.path.join(_dir, "%s-%s.s16" % (sid, _key(s))) if _dir else None
            pcm = None
            if path and os.path.exists(path):
                with open(path, "rb") as f:
                    pcm = f.read()
            if pcm is None:
                from beni import voice as V
                vp = next((p for p in s["parts"] if p[0] == "voice"), None)
                mp3 = await V.tts(vp[1], vp[2], vp[3]) if vp else None
                pcm = await asyncio.to_thread(render_pcm, s["parts"], mp3)
                if path:
                    with open(path + ".tmp", "wb") as f:
                        f.write(pcm)
                    os.replace(path + ".tmp", path)
            pk = await asyncio.to_thread(A.encode_clip, ["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0"], pcm)
        _mem[sid] = pk
        return pk


_session = itertools.count(1)


def play_file_data(path: str, session: int) -> bytes:
    """AudioPlayFileReqData. Beni's app bridge requires audio_path to be exactly 128 bytes (zero-padded;
    md_videotrans 0x61cb0c "expected 128") and session_id < 65536, else it drops the request silently."""
    from beni import codec
    raw = path.encode()
    if len(raw) >= 128:
        raise ValueError("path too long for Beni (max 127 bytes)")
    return codec.encode_request("audio/play_file", {"1": session % 65535 + 1, "2": 1,
                                                    "3": "hex:" + raw.ljust(128, b"\0").hex()}, None)


async def play_device(link, path: str, seconds: float = 2.0) -> dict:
    """Play a WAV that lives on Beni (audio/play_file: session != 0, action 1 = play; COMMANDS.md §3.2).
    It plays on the robot, not through our audio path, so the listener is told for how long (busy_until),
    or Beni's mic would hear it as someone talking."""
    import time as _t
    data = play_file_data(path, next(_session))
    await link.request("audio/play_file", data, 5000)
    audio = getattr(link, "audio", None)
    if audio is not None:
        audio.busy_until = max(getattr(audio, "busy_until", 0.0), _t.monotonic() + seconds + 0.3)
    return {"ok": True, "path": path}


async def play(bridge, sid: str, link=None) -> dict:
    s = SOUNDS.get(sid)
    if s is not None and "device" in s:
        if link is None:
            raise RuntimeError("Beni's own sounds need the link")
        return {**await play_device(link, s["device"], s.get("seconds", 2.0)), "id": sid}
    pk = await packets(sid)
    await bridge.play_clip(pk, sid)
    return {"ok": True, "id": sid, "seconds": round(len(pk) * 0.02, 2)}


def prewarm():
    """Render every sound in the background (once), so the board plays instantly."""
    global _prewarm
    if _prewarm is not None:
        return
    async def run():
        for sid in SOUNDS:
            if "device" in SOUNDS[sid]:
                continue
            try:
                await packets(sid)
            except Exception:  # noqa: BLE001 - TTS down etc.: that sound renders on first play instead
                pass
    _prewarm = asyncio.get_running_loop().create_task(run(), name="sfx-prewarm")
