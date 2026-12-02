from beni import sfx


def test_catalogue_is_consistent():
    ids = [s["id"] for g in sfx.catalogue() for s in g["sounds"]]
    hidden = {v for v in sfx.DANCE_TRACKS.values() if v not in ids}   # the other dance-track lengths
    assert hidden == {"dance_beat_12", "dance_beat_36"}
    assert len(ids) == len(set(ids)) == len(sfx.SOUNDS) - len(hidden)
    for s in sfx.SOUNDS.values():
        if s.get("builtin") or "device" in s:          # Beni's own sounds play on the robot: no recipe
            continue
        assert s["parts"] and sum(p[0] == "voice" for p in s["parts"]) <= 1, s["id"]   # one TTS input per sound


def test_graph_and_normalize():
    inputs, graph = sfx._graph(sfx.SOUNDS["dalek_exterminate"]["parts"], {1: "/tmp/x.s16"})
    assert inputs[:2] == ["-i", "pipe:0"] and inputs[-1] == "/tmp/x.s16" and graph.endswith("concat=n=2:v=0:a=1[out]")
    import array
    loud = array.array("h", [20000, -20000] * 4800).tobytes()
    out = array.array("h")
    out.frombytes(sfx.normalize(loud))
    assert max(out) <= int(32767 * 10 ** (-1 / 20)) + 1



def test_beni_device_sounds_play_by_path():
    import asyncio
    dev = [s for s in sfx.SOUNDS.values() if "device" in s]
    assert len(dev) > 200 and all(s["device"].startswith("/md/") and s["device"].endswith(".wav") for s in dev)
    assert all(not s["id"].startswith("beni_") or s["id"] in sfx.SOUNDS for s in dev)
    sent = []

    class Link:
        async def request(self, path, data, timeout_ms=None):
            sent.append((path, data))
            return "", b"", 1.0

    trumpet = next(s for s in dev if s["device"] == "/md/etc/trumpet.wav")
    asyncio.run(sfx.play(None, trumpet["id"], Link()))
    assert sent[0][0] == "audio/play_file"
    assert b"/md/etc/trumpet.wav" in sent[0][1] and sent[0][1][2:4] == b"\x10\x01"   # play_action 1
    assert set(sfx.brain_ids()) < set(sfx.SOUNDS) and len(sfx.brain_ids()) < 100      # the prompt stays short


def test_play_file_path_is_padded_to_128_bytes():
    d = sfx.play_file_data("/md/etc/trumpet.wav", 70000)
    assert d.startswith(b"\x08") and b"\x10\x01\x1a\x80\x01/md/etc/trumpet.wav\x00" in d and len(d) == 136
    import pytest
    with pytest.raises(ValueError):
        sfx.play_file_data("/md/" + "x" * 130 + ".wav", 1)
