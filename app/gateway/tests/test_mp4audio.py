"""Pulling a recording's soundtrack with range reads only (beni/mp4audio.py)."""
import asyncio
import shutil
import subprocess

import pytest

from beni import mp4audio as M


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_extracts_the_aac_track_from_an_mp4_with_moov_at_the_end(tmp_path):
    src = tmp_path / "rec.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "nullsrc=s=320x240:r=30,geq=random(1)*255:128:128",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "3", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "8",
                    "-c:a", "aac", "-ac", "1", "-b:a", "64k", str(src)], check=True)
    data = src.read_bytes()
    reads = []

    async def fetch(a, b):
        reads.append(b - a + 1)
        return data[a:b + 1]
    adts = asyncio.run(M.extract_adts(fetch, len(data)))
    assert adts and adts[:2] == b"\xff\xf1"
    out = tmp_path / "a.aac"
    out.write_bytes(adts)
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels:format=duration",
                        "-of", "default=nw=1", str(out)], capture_output=True, text=True, check=True).stdout
    assert "codec_name=aac" in p and "sample_rate=48000" in p and "channels=1" in p
    dur = float(next(x for x in p.splitlines() if x.startswith("duration=")).split("=")[1])
    assert 2.5 < dur < 3.5
    assert sum(reads) < len(data) / 2                      # the video was not read


def test_no_audio_track_gives_none():
    async def fetch(a, b):
        return (b"\x00\x00\x00\x08free" * 4)[a:b + 1]
    assert asyncio.run(M.extract_adts(fetch, 32)) is None


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_the_extracted_sound_muxes_into_a_fragmented_h264_copy(tmp_path):
    """The gateway's /h264?audio= argv shape: ADTS needs aac_adtstoasc for fragmented MP4 (live 2026-11-20)."""
    src = tmp_path / "rec.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "2", "-c:v", "libx264",
                    "-c:a", "aac", "-ac", "1", str(src)], check=True)
    data = src.read_bytes()

    async def fetch(a, b):
        return data[a:b + 1]
    snd = tmp_path / "s.aac"
    snd.write_bytes(asyncio.run(M.extract_adts(fetch, len(data))))
    out = tmp_path / "o.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(src), "-i", str(snd), "-map", "0:v:0",
                    "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "copy", "-bsf:a", "aac_adtstoasc",
                    "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", str(out)], check=True)
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(out)],
                       capture_output=True, text=True, check=True).stdout.split()
    assert p == ["video", "audio"]
