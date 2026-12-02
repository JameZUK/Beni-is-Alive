"""Beni's voice: text-to-speech (kokoro) and speech-to-text (speaches/Whisper) on a speech server on your LAN.

Both are OpenAI-compatible HTTP APIs on the LAN: kokoro
POST /v1/audio/speech (72 voices, ~0.15 s for a short sentence), speaches POST /v1/audio/transcriptions
(Systran/faster-distil-whisper-large-v3). Speech is played through Beni's speaker with the talk-back
path (beni/audio.py); nothing here needs the cloud.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess

import httpx

from beni import audio

# An empty variable counts as unset (docker compose passes every voice setting, set or not).
TTS_URL = os.environ.get("BENI_TTS_URL") or "http://stt.home.arpa:8880/v1/audio/speech"
TTS_VOICES_URL = os.environ.get("BENI_TTS_VOICES_URL") or TTS_URL.rsplit("/", 1)[0] + "/voices"   # .../v1/audio/voices
STT_URL = os.environ.get("BENI_STT_URL") or "http://stt.home.arpa:8000/v1/audio/transcriptions"
STT_MODEL = os.environ.get("BENI_STT_MODEL") or "Systran/faster-distil-whisper-large-v3"
DEFAULT_VOICE = os.environ.get("BENI_TTS_VOICE") or "af_heart"
MAX_TEXT = 600

# Whisper hears "Beni" as Binnie/Benny/Penny...: bias it with a prompt and match loosely.
# b[ei]{1,2}a?n+[iey]{1,2}e? = beni, benny, bennie, benni, binny, binnie, beanie, beany, beeny (not "being", "bean").
WAKE_RE = re.compile(r"\b(hey|hi|ok|okay)?[ ,]*(b[ei]{1,2}a?n+[iey]{1,2}e?|benji|bonnie|penny|bunny|bernie)\b", re.I)


class VoiceError(RuntimeError):
    pass


async def tts(text: str, voice: str | None = None, speed: float | None = None) -> bytes:
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise VoiceError("nothing to say")
    body = {"model": "kokoro", "input": text, "voice": voice or DEFAULT_VOICE, "response_format": "mp3"}
    if speed:
        body["speed"] = speed
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(TTS_URL, json=body)
    if r.status_code != 200 or not r.content:
        raise VoiceError("text-to-speech failed: HTTP %d %s" % (r.status_code, r.text[:200]))
    return r.content


async def voices() -> list[str]:
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get(TTS_VOICES_URL)
    r.raise_for_status()
    d = r.json()
    v = d.get("voices", d) if isinstance(d, dict) else d
    return sorted(x["id"] if isinstance(x, dict) else str(x) for x in v)


ACCENTS = {"b": "British", "a": "American", "e": "Spanish", "f": "French", "h": "Hindi", "i": "Italian",
           "j": "Japanese", "p": "Portuguese (BR)", "z": "Mandarin"}
_ORDER = "baefhijpz"


def describe(vid: str) -> dict:
    """kokoro id -> {id, label, accent, gender}: 'bf_emma' -> 'Emma', British, female."""
    lang, _, name = vid.partition("_")
    old = name.startswith("v0")
    name = name[2:] if old else name
    label = " ".join(w.capitalize() for w in name.split("_") if w) or vid
    if old:
        label += " (older)"
    return {"id": vid, "label": label, "accent": ACCENTS.get(lang[:1], lang[:1]),
            "gender": {"f": "female", "m": "male"}.get(lang[1:2], "")}


def sort_key(vid: str):
    lang = vid[:1]
    return (_ORDER.index(lang) if lang in _ORDER else 99, "v0" in vid, vid)


def _to_wav16k(data: bytes) -> bytes:
    """Any audio (browser webm/opus, Safari mp4/aac, raw wav) -> 16 kHz mono WAV for Whisper."""
    argv = [audio.ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar", "16000",
            "-f", "wav", "pipe:1"]
    r = subprocess.run(argv, input=data, capture_output=True, timeout=30, check=False)
    if r.returncode != 0 or not r.stdout:
        raise VoiceError("could not decode the audio: %s" % r.stderr.decode(errors="replace")[-200:])
    return r.stdout


def pcm_to_wav16k(pcm48: bytes) -> bytes:
    """s16le 48 kHz mono (Beni's mic / browser PTT frames) -> 16 kHz mono WAV."""
    argv = [audio.ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", "48000", "-ac", "1",
            "-i", "pipe:0", "-ar", "16000", "-f", "wav", "pipe:1"]
    r = subprocess.run(argv, input=pcm48, capture_output=True, timeout=30, check=False)
    if r.returncode != 0:
        raise VoiceError("could not convert PCM")
    return r.stdout


STT_RETRIES = (1.0, 2.5)  # waits before retrying a server error


async def stt(data: bytes, already_wav16k: bool = False, detail: bool = False):
    """Whisper on the speech server. A 5xx there is usually 'CUDA out of memory' while it reloads the model after its
    5-minute idle unload (the GPU is shared; live 2026-11-17), which can clear a moment later: retry.

    detail=True returns {"text", "logprob"}: Whisper's confidence, the duration-weighted mean avg_logprob of
    its segments. It tells real speech from what Whisper invents out of room noise and Beni's own sounds:
    live 2026-11-18, real requests -0.32 / -0.60, phantoms ("I'm going to be.", "I don't know.", "Thank you.")
    -0.85 to -1.21 (no_speech_prob was ~0.1 for all of them, so it doesn't help)."""
    wav = data if already_wav16k else await asyncio.to_thread(_to_wav16k, data)
    r = None
    form = {"model": STT_MODEL, "prompt": "Beni, the little robot."}
    if detail:
        form["response_format"] = "verbose_json"
    for wait in (0.0, *STT_RETRIES):
        if wait:
            await asyncio.sleep(wait)
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(STT_URL, files={"file": ("speech.wav", wav, "audio/wav")}, data=form)
        if r.status_code < 500:
            break
    if r.status_code != 200:
        raise VoiceError("speech-to-text failed: HTTP %d %s%s" % (
            r.status_code, r.text[:200],
            " (the speech server on the speech server is likely out of GPU memory)" if r.status_code >= 500 else ""))
    j = r.json()
    text = (j.get("text") or "").strip()
    if not detail:
        return text
    segs = [x for x in (j.get("segments") or []) if isinstance(x, dict)]
    w = sum(max(0.05, float(x.get("end", 0)) - float(x.get("start", 0))) for x in segs)
    lp = (sum(float(x.get("avg_logprob", 0)) * max(0.05, float(x.get("end", 0)) - float(x.get("start", 0))) for x in segs)
          / w) if segs and w else None
    return {"text": text, "logprob": lp}


async def say(bridge: "audio.AudioBridge", text: str, voice: str | None = None) -> dict:
    """Speak `text` out of Beni's speaker."""
    mp3 = await tts(text, voice)
    packets = await asyncio.to_thread(audio.encode_clip, ["-i", "pipe:0"], mp3)
    await bridge.play_clip(packets, "say")
    return {"ok": True, "text": text, "voice": voice or DEFAULT_VOICE, "seconds": round(len(packets) * 0.02, 2)}
