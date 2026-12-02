"""Beni's own wake word ("Beni Beni", Mondo's BeniFocus275 classifier) running on the gateway.

Beni's firmware spots its wake word on the robot with an openWakeWord-style pipeline (re_work/media/fw/
WAKEWORD.md), but suspends it whenever the intercom is on, and we need the intercom to hear Beni's mic at
all. So the gateway runs the same three models on the mic stream, the way md_audio does:

  48 kHz s16 mono --(mean of every 3 samples, /32768, x input_gain)--> 16 kHz float
  --> 1280-sample chunks (80 ms) --> melspectrogram.onnx [1,1280] -> [1,1,5,32]; x/10 + 2; 76-frame ring
  --> embedding_model.onnx [1,76,32,1] -> [1,1,1,96]; 16-entry ring
  --> BeniFocus275.onnx [1,16,96] -> score; >= threshold (0.45) outside a 500 ms cooldown -> wake;
      the embedding ring is cleared on a wake (the next score comes 1.28 s later).

The model files are Mondo's and are not in git: they live in BENI_OWW_MODELS (default /data/models/kws)
on the gateway, copied there from the firmware package. Our stream has been through Beni's echo
cancellation, noise suppression and Opus, unlike the raw mic mix the model expects, so input_gain and
threshold are settings to tune.
"""
from __future__ import annotations

import collections
import os
import time

MODELS_DIR = os.environ.get("BENI_OWW_MODELS", "/data/models/kws")
FILES = ("melspectrogram.onnx", "embedding_model.onnx", "BeniFocus275.onnx")
KWS_RATE, CHUNK, MEL_BINS, MEL_CTX, EMB_DIM, EMB_CTX = 16000, 1280, 32, 76, 96, 16


class Unavailable(RuntimeError):
    pass


def available(model_dir: str = MODELS_DIR) -> bool:
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return all(os.path.isfile(os.path.join(model_dir, f)) for f in FILES)


class BeniWakeWord:
    """feed(s16le bytes at `rate`) -> list of wake events {"score", "t"}; last_score/peak for tuning."""

    def __init__(self, model_dir: str | None = None, rate: int = 48000, threshold: float = 0.45,
                 input_gain: float = 4.0, cooldown_ms: int = 500):
        try:
            import numpy as np
            import onnxruntime as ort
        except ImportError as e:
            raise Unavailable("numpy/onnxruntime not installed") from e
        if rate % KWS_RATE:
            raise ValueError("rate must be a multiple of 16000")
        model_dir = model_dir or MODELS_DIR
        for f in FILES:
            if not os.path.isfile(os.path.join(model_dir, f)):
                raise Unavailable("wake-word model missing: %s" % os.path.join(model_dir, f))
        if hasattr(ort, "disable_telemetry_events"):       # privacy: no ONNX Runtime telemetry from the gateway
            ort.disable_telemetry_events()
        self.np = np
        self.decim = rate // KWS_RATE
        self.threshold = float(threshold)
        self.gain = float(input_gain)
        self.cooldown = int(cooldown_ms) * KWS_RATE // 1000
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        load = lambda f: ort.InferenceSession(os.path.join(model_dir, f), sess_options=so, providers=["CPUExecutionProvider"])
        self._mel, self._emb, self._cls = (load(f) for f in FILES)
        self._mel_in, self._emb_in, self._cls_in = (s.get_inputs()[0].name for s in (self._mel, self._emb, self._cls))
        self.last_score = self.peak = 0.0
        self.proc_s = 0.0
        self.chunks = 0
        self.reset()

    def reset(self):
        np = self.np
        self._carry = np.empty(0, np.int16)
        self._pend = np.empty(0, np.float32)
        self.mel = collections.deque(maxlen=MEL_CTX)
        self.emb = collections.deque(maxlen=EMB_CTX)
        self.since = self.cooldown
        zeros = np.zeros(CHUNK, np.float32)                 # warm the rings with silence, as md_audio does
        while len(self.mel) < MEL_CTX:
            self._push_mel(zeros)
        while len(self.emb) < EMB_CTX:
            self.emb.append(self._embed())

    def _push_mel(self, chunk):
        np = self.np
        out = self._mel.run(None, {self._mel_in: chunk.reshape(1, -1).astype(np.float32)})[0]
        for f in np.asarray(out, np.float32).reshape(-1, MEL_BINS) / 10.0 + 2.0:
            self.mel.append(f)

    def _embed(self):
        np = self.np
        x = np.stack(self.mel).astype(np.float32)[None, :, :, None]
        return np.asarray(self._emb.run(None, {self._emb_in: x})[0], np.float32).reshape(EMB_DIM)

    def feed(self, pcm: bytes) -> list[dict]:
        np = self.np
        a = np.frombuffer(pcm, dtype="<i2")
        if self._carry.size:
            a = np.concatenate((self._carry, a))
        n = a.size - a.size % self.decim
        self._carry = a[n:].copy()
        if n:
            x = a[:n].astype(np.float32).reshape(-1, self.decim).mean(axis=1) * (self.gain / 32768.0)
            self._pend = np.concatenate((self._pend, x.astype(np.float32)))
        events = []
        while self._pend.size >= CHUNK:
            chunk, self._pend = self._pend[:CHUNK], self._pend[CHUNK:]
            t0 = time.perf_counter()
            self.chunks += 1
            self.since += CHUNK
            self._push_mel(chunk)
            self.emb.append(self._embed())
            if len(self.emb) < EMB_CTX:                     # refilling after a wake
                self.proc_s += time.perf_counter() - t0
                continue
            x = np.stack(self.emb).astype(np.float32)[None, :, :]
            score = float(np.asarray(self._cls.run(None, {self._cls_in: x})[0]).reshape(-1)[0])
            self.proc_s += time.perf_counter() - t0
            self.last_score, self.peak = score, max(self.peak, score)
            if score >= self.threshold and self.since >= self.cooldown:
                self.since = 0
                self.emb.clear()
                events.append({"score": round(score, 3), "t": round(self.chunks * CHUNK / KWS_RATE, 2)})
        return events
