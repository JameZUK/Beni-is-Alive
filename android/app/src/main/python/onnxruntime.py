"""The part of onnxruntime's Python API that Beni's wake word uses (beni/kws_oww.py), on the official ONNX Runtime
Android library's Java API (com.microsoft.onnxruntime:onnxruntime-android, through Chaquopy). The Python package
has no Android build.

Covers: SessionOptions (thread counts, sequential execution), ExecutionMode, and InferenceSession(path,
sess_options, providers) with get_inputs() and run(None, {name: float32 array}) -> [numpy arrays].
"""
from __future__ import annotations

import numpy as np
from java import jarray, jclass, jfloat, jlong

__version__ = "android"

_OrtEnvironment = jclass("ai.onnxruntime.OrtEnvironment")
_JSessionOptions = jclass("ai.onnxruntime.OrtSession$SessionOptions")
_JExecutionMode = jclass("ai.onnxruntime.OrtSession$SessionOptions$ExecutionMode")
_OnnxTensor = jclass("ai.onnxruntime.OnnxTensor")
_FloatBuffer = jclass("java.nio.FloatBuffer")
_HashMap = jclass("java.util.HashMap")
_env = None


def _environment():
    global _env
    if _env is None:
        _env = _OrtEnvironment.getEnvironment()
    return _env


class ExecutionMode:
    ORT_SEQUENTIAL = "sequential"
    ORT_PARALLEL = "parallel"


class SessionOptions:
    def __init__(self):
        self.intra_op_num_threads = 0
        self.inter_op_num_threads = 0
        self.execution_mode = ExecutionMode.ORT_SEQUENTIAL


class _NodeArg:
    def __init__(self, name: str):
        self.name = name


class InferenceSession:
    def __init__(self, path: str, sess_options: SessionOptions | None = None, providers=None):
        so = sess_options or SessionOptions()
        opts = _JSessionOptions()
        if so.intra_op_num_threads:
            opts.setIntraOpNumThreads(int(so.intra_op_num_threads))
        if so.inter_op_num_threads:
            opts.setInterOpNumThreads(int(so.inter_op_num_threads))
        opts.setExecutionMode(_JExecutionMode.PARALLEL if so.execution_mode == ExecutionMode.ORT_PARALLEL
                              else _JExecutionMode.SEQUENTIAL)
        self._s = _environment().createSession(str(path), opts)
        self._inputs = [_NodeArg(str(n)) for n in self._s.getInputInfo().keySet().toArray()]
        self._outputs = [_NodeArg(str(n)) for n in self._s.getOutputInfo().keySet().toArray()]

    def get_inputs(self):
        return self._inputs

    def get_outputs(self):
        return self._outputs

    def run(self, output_names, feed: dict):
        tensors = {}
        try:
            for name, arr in feed.items():
                a = np.ascontiguousarray(arr, dtype=np.float32)
                buf = _FloatBuffer.wrap(jarray(jfloat)(a.ravel().tolist()))
                tensors[name] = _OnnxTensor.createTensor(_environment(), buf, jarray(jlong)([int(d) for d in a.shape]))
            m = _HashMap()
            for name, t in tensors.items():
                m.put(name, t)
            res = self._s.run(m)
            try:
                outs = []
                for i in range(res.size()):
                    t = res.get(i)
                    shape = [int(d) for d in t.getInfo().getShape()]
                    fb = t.getFloatBuffer()
                    vals = jarray(jfloat)(fb.remaining())
                    fb.get(vals)
                    outs.append(np.array(vals, dtype=np.float32).reshape(shape))
            finally:
                res.close()
        finally:
            for t in tensors.values():
                t.close()
        if output_names:
            idx = {o.name: i for i, o in enumerate(self._outputs)}
            return [outs[idx[n]] for n in output_names]
        return outs
