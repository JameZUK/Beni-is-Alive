"""Audio bridge pieces that need no robot."""
import io
import shutil

import pytest

from beni import audio, media


def test_ogg_reader_roundtrip_and_split_feeding():
    pkts = [bytes([0x78]) + bytes(range(i % 200)) for i in range(1, 60)] + [b"\x78" + b"x" * 600]
    f = io.BytesIO()
    w = media.OggOpusWriter(f, packets_per_page=7)
    for p in pkts:
        w.write_packet(p)
    w.close()
    data = f.getvalue()
    rd = audio.OggPacketReader()
    out = []
    for i in range(0, len(data), 37):                 # arbitrary chunking, packets spanning feeds
        out += rd.feed(data[i:i + 37])
    assert out == pkts


def test_talkback_packet_shape():
    plain = media.build_talkback_packet(b"\x78\x01\x02", seq=5, timestamp=40)
    assert plain.startswith(b"\x0a")                  # field 1: WireHeader


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_synth_sounds_encode_to_20ms_opus():
    for name in audio.SYNTH:
        pk = audio.encode_clip(audio.synth_args(name), None)
        assert pk and all(media.opus_packet_samples(p) == 960 for p in pk)
        assert all(len(p) <= media.PLAYBACK_DATA_LEN for p in pk)


def test_default_talkback_shape_is_the_one_beni_plays():
    b = audio.AudioBridge(lambda p: None, None)
    assert (b.encoding_type, b.header, b.pad) == (0, "none", False)
    p = audio.talkback_packet(b"\x78\x01", 3, 40, b.encoding_type, b.header, b.pad)
    assert p[0] == 0x12                                 # starts with field 2 (data): no WireHeader
    from beni import proto
    d = proto.decode("AudioPlaybackDataData", p[3:] if p[1] & 0x80 else p[2:])
    assert d["encodingType"] == 0 and d["dataSize"] == 2 and bytes.fromhex(d["data"]) == b"\x78\x01"


def test_talk_pacer_smooths_bursts():
    import asyncio
    import time as _t

    sent = []

    def capture(plain):
        sent.append((_t.monotonic(), plain))

    async def run():
        b = audio.AudioBridge(capture, None)
        b.talk_active = True
        task = asyncio.get_running_loop().create_task(b._talk_pacer())
        for i in range(10):                       # a Wi-Fi burst: 10 packets at once
            b._talk_enqueue(b"\x78" + bytes([i]))
        await asyncio.sleep(0.35)
        task.cancel()
        return b

    b = asyncio.run(run())
    assert len(sent) == 10
    gaps = [b2[0] - b1[0] for b1, b2 in zip(sent, sent[1:])]
    assert min(gaps) > 0.012 and max(gaps) < 0.04          # paced ~20 ms, not burst out
    from beni import proto
    ts = []
    for _, p in sent:
        body = p[3:] if p[1] & 0x80 else p[2:]
        ts.append(proto.decode("AudioPlaybackDataData", body)["timestamp"])
    assert all(t2 - t1 >= 20 for t1, t2 in zip(ts, ts[1:]))
