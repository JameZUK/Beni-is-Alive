import asyncio
import time
from types import SimpleNamespace as NS

from beni import eyes as E


def _decode(b):
    """Tiny protobuf reader for LedCtrlOnewayData."""
    def varint(i):
        n = s = 0
        while True:
            x = b[i]; i += 1
            n |= (x & 0x7F) << s; s += 7
            if not x & 0x80:
                return n, i
    out, i = {}, 0
    while i < len(b):
        key, i = varint(i)
        if key & 7 == 0:
            out[key >> 3], i = varint(i)
        else:
            ln, i = varint(i)
            words, j = [], i
            while j < i + ln:
                w, j = varint(j)
                words.append(w)
            out[key >> 3], i = words, i + ln
    return out


def test_frame_encoding_matches_the_firmware_descriptor():
    words = E.eyes(E.hexw("01020200"), E.hexw("80EFFE00"))
    f = _decode(E.frame_bytes(7, words))
    assert f[1] == 7 and abs(f[2] / 1e6 - time.time()) < 5 and f[3] == words and len(words) == 14
    assert words[3] == words[10] == 0x80EFFE00 and words[0] == 0x01020200


def test_priority_manual_then_overlay_then_listening_then_mood():
    brain = NS(listening=True, _hearing=False, _armed_until=0.0, settings={"personality": "tyrant", "mood_eyes": True})
    e = E.Eyes(NS(brain=brain, state="ready", core=None))
    assert e.current()[0] == "mood:tyrant"
    brain._armed_until = time.monotonic() + 5
    assert e.current()[0] == "listening"
    e.overlay = ("dance", E.p_dance())
    assert e.current()[0] == "dance"
    e.set_manual("rainbow")
    assert e.current()[0] == "rainbow"
    e.set_manual("auto")
    e.overlay = None
    brain._armed_until, brain.settings["mood_eyes"] = 0.0, False
    assert e.current() is None                        # nothing to show: Beni keeps its own eyes
    for name, pat in {**E.PRESETS, **E.MOODS}.items():
        assert len(pat(1.23)) == 14, name


def test_streams_frames_when_ready():
    sent = []
    core = NS(seq=0, put_plain=lambda topic, plain: sent.append(topic))
    brain = NS(listening=False, _hearing=False, _armed_until=0.0, settings={"personality": "cheeky"})
    e = E.Eyes(NS(brain=brain, state="ready", core=core))

    async def run():
        e.start()
        await asyncio.sleep(0.35)
        e.task.cancel()

    asyncio.run(run())
    assert sent and set(sent) == {"app/cmd/led/ctrl_oneway"} and e.showing == "mood:cheeky"


def test_frames_are_sent_without_a_header():
    from beni.transport import core as tc
    sent = []
    core = NS(seq=0, put_plain=lambda topic, plain: sent.append(plain))
    brain = NS(listening=False, _hearing=False, _armed_until=0.0, settings={"personality": "cheeky"})
    e = E.Eyes(NS(brain=brain, state="ready", core=core))

    async def run():
        e.start()
        await asyncio.sleep(0.25)
        e.task.cancel()

    asyncio.run(run())
    raw = sent[0]
    assert raw[0] == 0x12                                  # field 2 (data) first: no field-1 header
    d = tc.pb_decode(raw)
    assert 1 not in d and 2 in d


def test_the_conversation_shows_on_the_eyes():
    brain = NS(listening=True, _hearing=False, _armed_until=time.monotonic() + 5, _transcribing=0, turn=None,
               settings={"personality": "cheeky", "mood_eyes": True})
    e = E.Eyes(NS(brain=brain, state="ready", core=None))
    assert e.current()[0] == "listening"                  # after "Beni Beni" / a reply
    brain._hearing = True
    assert e.current()[0] == "hearing"                    # speech being captured
    brain._hearing, brain._transcribing = False, 1
    assert e.current()[0] == "thinking"                   # Whisper, then Claude
    brain._transcribing, brain.turn = 0, {"phase": "thinking"}
    assert e.current()[0] == "thinking"
    brain.turn, brain._armed_until = {"phase": "speaking"}, 0.0
    assert e.current()[0] == "mood:cheeky"                # talking: the personality's eyes
    for p in (E.P_LISTENING, E.P_HEARING, E.P_THINKING):
        assert len(p(0.4)) == 14
