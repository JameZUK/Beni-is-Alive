from beni import kws


class FakeVosk:
    def __init__(self, hits):
        self.hits, self.i, self.resets = hits, 0, 0

    def feed(self, pcm):
        self.i += 1
        return self.hits.get(self.i)

    def reset(self):
        self.resets += 1


class FakeOww:
    def __init__(self, at):
        self.at, self.i, self.last_score, self.peak, self.threshold = at, 0, 0.0, 0.0, 0.55

    def feed(self, pcm):
        self.i += 1
        return [{"score": 0.7}] if self.i in self.at else []

    def reset(self):
        pass


def make(mode, vosk_hits, oww_at):
    s = kws.CombinedSpotter.__new__(kws.CombinedSpotter)
    s.vosk, s.oww, s.mode, s.error, s.last_engine = FakeVosk(vosk_hits), FakeOww(oww_at), mode, None, None
    s._frames, s._last_wake = 0, -10**9
    return s


def run(s, n=6):
    return [(s.feed(b""), s.last_engine) for _ in range(n)]


def test_both_mode_wakes_once_per_beni_beni_and_stop_always_counts():
    out = run(make("both", {2: "wake", 5: "stop"}, {4}))
    assert [h for h, _ in out] == [None, "wake", None, None, "stop", None]    # beni at frame 4 = same utterance
    assert out[1][1] == "vosk" and out[4][1] == "vosk"
    out = run(make("both", {2: "wake"}, {200}), 220)                          # 4 s later: a new wake
    assert [i for i, (h, _) in enumerate(out) if h == "wake"] == [1, 199]


def test_beni_mode_ignores_vosk_wakes_but_keeps_stop():
    out = run(make("beni", {2: "wake", 5: "stop"}, {4}))
    assert [h for h, _ in out] == [None, None, None, "wake", "stop", None]


def test_vosk_mode_ignores_the_model():
    out = run(make("vosk", {2: "wake"}, {4}))
    assert [h for h, _ in out] == [None, "wake", None, None, None, None]


def test_falls_back_to_vosk_without_models(monkeypatch, tmp_path):
    from beni import kws_oww
    monkeypatch.setattr(kws_oww, "MODELS_DIR", str(tmp_path))
    try:
        s = kws.CombinedSpotter("both")
    except kws.Unavailable:                     # no Vosk model here either: nothing to test
        return
    assert s.oww is None and s.engine == "vosk" and "missing" in (s.error or "")


def test_beni_model_alone_when_vosk_is_missing(monkeypatch):
    """The phone's away mode has no Vosk: Beni's own model wakes on its own (no spoken "stop" then)."""
    from beni import kws_oww

    def no_vosk(*a, **k):
        raise kws.Unavailable("vosk is not installed")
    monkeypatch.setattr(kws, "Spotter", no_vosk)
    monkeypatch.setattr(kws_oww, "BeniWakeWord", lambda **k: FakeOww({3}))
    s = kws.CombinedSpotter("vosk")                    # even a saved "vosk" choice falls back to the model
    assert s.vosk is None and s.engine == "beni"
    assert [s.feed(b"") for _ in range(4)] == [None, None, "wake", None]
    s.reset()


def test_no_engine_at_all_is_unavailable(monkeypatch):
    from beni import kws_oww

    def no_vosk(*a, **k):
        raise kws.Unavailable("vosk is not installed")

    def no_model(**k):
        raise kws_oww.Unavailable("numpy/onnxruntime not installed")
    monkeypatch.setattr(kws, "Spotter", no_vosk)
    monkeypatch.setattr(kws_oww, "BeniWakeWord", no_model)
    import pytest
    with pytest.raises(kws.Unavailable, match="no wake-word engine"):
        kws.CombinedSpotter("beni")
