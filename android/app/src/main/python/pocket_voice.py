"""Beni's voice and ears in away mode: the phone's own text-to-speech and speech recognition stand in for the
home AI server's Kokoro and Whisper (beni/voice.py), through PocketSpeech (Kotlin, via Chaquopy).

install() replaces voice.tts / voices / stt / describe / sort_key; every caller (the brain, the soundboard, the
API) goes through those module attributes. Voices are the phone's installed English ones, as "phone:<name>".
A Kokoro id (the personalities' voices, a saved setting) still works: it gets a phone voice with the same accent,
a different one per id so the personalities keep sounding different from each other.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import zlib

from beni import voice as V

PREFIX = "phone:"
ACCENTS = {"en-GB": "British", "en-US": "American", "en-AU": "Australian", "en-IN": "Indian", "en-IE": "Irish",
           "en-NG": "Nigerian", "en-ZA": "South African", "en-CA": "Canadian", "en-NZ": "New Zealand"}
_ORDER = ("en-GB", "en-US", "en-AU", "en-IE", "en-IN")
_KOKORO_LOCALE = {"b": "en-GB", "a": "en-US"}
SILENCE_TAIL = b"\0\0" * 9600                          # 0.6 s at 16 kHz: lets the recognizer close the utterance

_speech = None
_voices: list[dict] | None = None
_kokoro_describe, _kokoro_sort_key = V.describe, V.sort_key


def _s():
    global _speech
    if _speech is None:
        from java import jclass
        _speech = jclass("uk.co.jmuk.beni.pocket.PocketSpeech")
    return _speech


def _phone_voices() -> list[dict]:
    global _voices
    if not _voices:                                    # (re-asked while empty: the engine may still be starting)
        _voices = json.loads(str(_s().voices()))
    return _voices


def _resolve(vid: str | None) -> str | None:
    vs = _phone_voices()
    if not vs:
        return None                                    # the engine's default voice
    if vid and vid.startswith(PREFIX):
        name = vid[len(PREFIX):]
        if any(v["name"] == name for v in vs):
            return name
    want = _KOKORO_LOCALE.get((vid or "")[:1])
    pool = [v for v in vs if want and v["locale"] == want] or [v for v in vs if v["locale"] == "en-GB"] or vs
    return pool[zlib.crc32((vid or "").encode()) % len(pool)]["name"]


async def tts(text: str, voice: str | None = None, speed: float | None = None) -> bytes:
    text = (text or "").strip()[:V.MAX_TEXT]
    if not text:
        raise V.VoiceError("nothing to say")
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        name = await asyncio.to_thread(_resolve, voice)
        err = await asyncio.to_thread(lambda: str(_s().synthesize(text, name, float(speed or 1.0), path)))
        if err:
            raise V.VoiceError(err)
        with open(path, "rb") as f:
            data = f.read()
    finally:
        os.remove(path)
    if len(data) <= 44:
        raise V.VoiceError("text-to-speech made no sound")
    return data                                        # WAV: every caller decodes it with ffmpeg (-i pipe:0)


async def voices() -> list[str]:
    return [PREFIX + v["name"] for v in await asyncio.to_thread(_phone_voices)]


def describe(vid: str) -> dict:
    if not vid.startswith(PREFIX):
        return _kokoro_describe(vid)
    name = vid[len(PREFIX):]
    v = next((x for x in (_voices or []) if x["name"] == name), {})
    loc = v.get("locale", "")
    parts = name.split("-")                            # Google's: en-gb-x-gba-local -> "GBA"
    short = parts[3].upper() if len(parts) > 3 and parts[2] == "x" else name
    return {"id": vid, "label": "Phone voice " + short, "accent": ACCENTS.get(loc, loc or "Phone"), "gender": ""}


def sort_key(vid: str):
    if not vid.startswith(PREFIX):
        return (50,) + tuple(str(x) for x in _kokoro_sort_key(vid))
    name = vid[len(PREFIX):]
    loc = next((x["locale"] for x in (_voices or []) if x["name"] == name), "")
    return (_ORDER.index(loc) if loc in _ORDER else 20, name)


def _pcm(wav: bytes) -> bytes:
    """The samples of a 16 kHz mono s16 WAV. ffmpeg writing to a pipe can't fill in the chunk sizes, so the
    data chunk is simply everything after its header."""
    i = wav.find(b"data", 12)
    if wav[:4] != b"RIFF" or i < 0:
        raise V.VoiceError("could not read the audio")
    return wav[i + 8:]


async def stt(data: bytes, already_wav16k: bool = False, detail: bool = False):
    wav = data if already_wav16k else await asyncio.to_thread(V._to_wav16k, data)
    fd, path = tempfile.mkstemp(suffix=".pcm")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(_pcm(wav) + SILENCE_TAIL)
        res = json.loads(str(await asyncio.to_thread(lambda: _s().transcribe(path, None))))
    finally:
        os.remove(path)
    if res.get("error"):
        raise V.VoiceError(res["error"])
    text = (res.get("text") or "").strip()
    # No Whisper confidence here: the phone's recognizer says "no match" rather than inventing words from noise.
    return {"text": text, "logprob": None} if detail else text


def install() -> None:
    V.tts, V.voices, V.stt, V.describe, V.sort_key = tts, voices, stt, describe, sort_key
