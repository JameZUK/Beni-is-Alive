import numpy as np
import pytest

from beni import dance, music, sfx, synth


@pytest.mark.parametrize("seconds", [12, 24, 36])
def test_one_track_per_routine_length_with_an_ending(seconds):
    routine = dance.plan("groove", seconds)
    assert dance.duration(routine) == seconds
    sid = sfx.DANCE_TRACKS[seconds]
    assert sid in sfx.SOUNDS
    name = sfx.SOUNDS[sid]["parts"][0][1]
    x = synth.SOUNDS[name]()
    assert len(x) / music.SR == pytest.approx(seconds + music.ENDING_BARS * music.BAR, abs=0.01)
    assert not np.isnan(x).any() and np.max(np.abs(x)) <= 1.0


def test_arrangements_fill_the_bars_and_have_a_chorus():
    for bars in (6, 12, 18):
        plan = music.arrangement(bars)
        assert len(plan) == bars and any(sec == "chorus" for sec, _ in plan) and plan[-1][0] == "build"


def test_mix_suits_a_small_speaker():
    x = music.song(6)
    X = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / music.SR)
    assert X[f < 120].sum() / X.sum() < 0.08          # little energy the speaker can't play
    assert X[f > 2000].sum() / X.sum() > 0.05         # some 80s sparkle
    assert abs(x.mean()) < 0.005


def test_render_and_normalize_handle_numpy_tracks():
    pcm = synth.render("dance_80s_12")
    assert len(pcm) == 2 * int(16 * music.SR)
    out = np.frombuffer(sfx.normalize(pcm), dtype="<i2").astype(float)
    assert 20 * np.log10(np.sqrt(np.mean(out ** 2)) / 32767) == pytest.approx(-16, abs=1.0)


def test_the_longest_track_fits_the_clip_cap():
    from beni import audio
    assert music.seconds(18) <= audio.MAX_CLIP_S
