"""Local wake-word spotting for the brain: "Beni Beni" (and "stop") on Beni's own microphone.

Vosk (offline Kaldi, Apache-2.0) in grammar mode: the recogniser may only choose between "benny benny",
"stop" and [unk], so it runs cheaply on the gateway and nothing leaves it. Only after a wake does the brain
record the following phrase and send it to Whisper (beni/brain.py). Tested on kokoro voices 2026-11-17:
"Beni Beni" (also "Beni, Beni") spotted 0.6-0.9 s in, ordinary sentences ("blender", "benefits") not.

Model: BENI_KWS_MODEL (default /srv/models/vosk-model-small-en-us-0.15, baked into the gateway image).
"""
from __future__ import annotations

import json
import os
import re

MODEL_PATH = os.environ.get("BENI_KWS_MODEL", "/srv/models/vosk-model-small-en-us-0.15")
WAKE = "benny benny"            # how the English lexicon spells "Beni Beni"
GRAMMAR = [WAKE, "stop", "[unk]"]
_STOP = re.compile(r"\bstop\b")


class Unavailable(RuntimeError):
    pass


class Spotter:
    """Feed s16le mono PCM (Beni's mic is 48 kHz); feed() returns "wake", "stop" or None."""

    def __init__(self, model_path: str = MODEL_PATH, rate: int = 48000):
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as e:                       # pragma: no cover - image without vosk
            raise Unavailable("vosk is not installed") from e
        if not os.path.isdir(model_path):
            raise Unavailable("wake-word model missing: %s" % model_path)
        SetLogLevel(-1)
        self._model = Model(model_path)
        self._rec = KaldiRecognizer(self._model, rate, json.dumps(GRAMMAR))

    def feed(self, pcm: bytes) -> str | None:
        if self._rec.AcceptWaveform(pcm):
            text = json.loads(self._rec.Result()).get("text", "")
        else:
            text = json.loads(self._rec.PartialResult()).get("partial", "")
        hit = "wake" if WAKE in text else ("stop" if _STOP.search(text) else None)
        if hit:
            self._rec.Reset()                           # partials repeat until reset
        return hit

    def reset(self):
        self._rec.Reset()


WAKE_DEDUP_S = 1.5


class CombinedSpotter:
    """Wake = Beni's own model (beni/kws_oww.py) and/or the Vosk grammar; "stop" always from Vosk.

    mode "both" (either engine wakes), "beni" (Beni's model only), "vosk" (the grammar only). Falls back
    to Vosk alone when the model files or numpy/onnxruntime are missing, and to Beni's model alone when Vosk
    is (the Android app's away mode has no Vosk: then there is no spoken "stop"). last_engine says who fired."""

    def __init__(self, mode: str = "beni", threshold: float = 0.5, gain: float = 4.0, rate: int = 48000):
        self.oww = None
        self.mode = mode
        self.error = None
        try:
            self.vosk: Spotter | None = Spotter(rate=rate)
        except Unavailable as e:
            self.vosk, vosk_error = None, str(e)
        if mode in ("both", "beni") or self.vosk is None:
            from beni import kws_oww
            try:
                self.oww = kws_oww.BeniWakeWord(rate=rate, threshold=threshold, input_gain=gain)
            except (kws_oww.Unavailable, ValueError, OSError) as e:
                if self.vosk is None:
                    raise Unavailable("no wake-word engine: %s; %s" % (vosk_error, e)) from e
                self.error = str(e)                     # stays on Vosk
        self.last_engine = None
        self._frames = 0
        self._last_wake = -10**9                   # frame index of the last wake (one "Beni Beni" = one wake)

    @property
    def engine(self) -> str:
        if self.oww is None:
            return "vosk"
        return "beni" if self.mode == "beni" or self.vosk is None else "both"

    def feed(self, pcm: bytes) -> str | None:
        self._frames += 1
        v = self.vosk.feed(pcm) if self.vosk is not None else None
        o = self.oww.feed(pcm) if self.oww is not None else []
        if v == "stop":
            self.last_engine = "vosk"
            return "stop"
        wake = None
        if o and (self.mode in ("both", "beni") or self.vosk is None):
            wake = "beni"
        elif v == "wake" and (self.oww is None or self.mode in ("both", "vosk")):
            wake = "vosk"
        # in "both" mode the two engines catch the same "Beni Beni" ~0.6 s apart: one wake per 1.5 s
        if wake and (self._frames - self._last_wake) * 0.02 >= WAKE_DEDUP_S:
            self._last_wake = self._frames
            self.last_engine = wake
            return "wake"
        return None

    def reset(self):
        if self.vosk is not None:
            self.vosk.reset()
        if self.oww is not None:
            self.oww.reset()

    def status(self) -> dict:
        o = self.oww
        return {"engine": self.engine, "error": self.error, "last_engine": self.last_engine,
                "beni_score": round(o.last_score, 3) if o else None, "beni_peak": round(o.peak, 3) if o else None,
                "threshold": o.threshold if o else None}
