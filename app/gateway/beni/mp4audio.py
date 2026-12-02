"""Pull just the soundtrack out of one of Beni's recordings without downloading the video.

The gallery plays the 720p preview (.lrv), which Beni records without sound; the sound is only in the full
4K .mp4 (AAC LC, 48 kHz mono, ~1 kB/s), interleaved with ~100 Mbit/s of video. ffmpeg reading it over HTTP
pulls nearly the whole file (36 s for a 675 MB, 56 s clip, live 2026-11-20). Here we read the MP4 index (the
moov box, at the end of Beni's files) with a few small range requests, fetch only the audio chunks, and return
them as an ADTS AAC stream that ffmpeg can put next to the preview's video (stream copy, no re-encode).

`fetch(start, end)` returns bytes start..end inclusive (an HTTP Range read).
"""
from __future__ import annotations

import asyncio
import struct
from typing import Awaitable, Callable

Fetch = Callable[[int, int], Awaitable[bytes]]
PARALLEL = 3                  # the media client's pool is 4: leave one for thumbnails and listings


def _boxes(buf: bytes, start: int = 0, end: int | None = None):
    end = len(buf) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", buf, pos)
        hl = 8
        if size == 1:
            size, hl = struct.unpack_from(">Q", buf, pos + 8)[0], 16
        elif size == 0:
            size = end - pos
        if size < hl:
            return
        yield typ, pos + hl, min(pos + size, end)
        pos += size


def _child(buf: bytes, start: int, end: int, *path: bytes):
    for name in path:
        for typ, s, e in _boxes(buf, start, end):
            if typ == name:
                start, end = s, e
                break
        else:
            return None
    return start, end


def _desc(buf: bytes, pos: int) -> tuple[int, int, int]:
    """An MPEG-4 descriptor at pos -> (tag, body start, body end)."""
    tag, n, pos = buf[pos], 0, pos + 1
    for _ in range(4):
        b = buf[pos]
        pos += 1
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            break
    return tag, pos, pos + n


def _asc(buf: bytes, s: int, e: int) -> bytes | None:
    """The AudioSpecificConfig inside an esds box (body s..e)."""
    tag, p, end = _desc(buf, s + 4)                    # after the full-box version/flags
    if tag != 0x03:
        return None
    flags = buf[p + 2]
    p += 3
    if flags & 0x80:
        p += 2
    if flags & 0x40:
        p += 1 + buf[p]
    if flags & 0x20:
        p += 2
    tag, p, end = _desc(buf, p)
    if tag != 0x04:
        return None
    tag, p, end = _desc(buf, p + 13)
    return bytes(buf[p:end]) if tag == 0x05 else None


def audio_track(moov: bytes) -> dict | None:
    """The first sound track's chunks [(offset, [sample sizes])] and its AAC config, from a moov body."""
    for typ, s, e in _boxes(moov):
        if typ != b"trak":
            continue
        hd = _child(moov, s, e, b"mdia", b"hdlr")
        if not hd or moov[hd[0] + 8:hd[0] + 12] != b"soun":
            continue
        st = _child(moov, s, e, b"mdia", b"minf", b"stbl")
        if not st:
            return None
        box = {t: (bs, be) for t, bs, be in _boxes(moov, *st)}
        if b"stsd" not in box or b"stsz" not in box or b"stsc" not in box:
            return None
        ds, de = box[b"stsd"]
        entry = next(_boxes(moov, ds + 8, de), None)  # full box + entry count, then the first sample entry
        if not entry or entry[0] != b"mp4a":
            return None
        ver = struct.unpack_from(">H", moov, entry[1] + 8)[0]
        kids = entry[1] + 28 + {1: 16, 2: 36}.get(ver, 0)
        es = _child(moov, kids, entry[2], b"esds")
        asc = _asc(moov, *es) if es else None
        if not asc or len(asc) < 2:
            return None
        zs, _ = box[b"stsz"]
        fixed, count = struct.unpack_from(">II", moov, zs + 4)
        sizes = [fixed] * count if fixed else list(struct.unpack_from(">%dI" % count, moov, zs + 12))
        cs, _ = box[b"stsc"]
        runs = [struct.unpack_from(">III", moov, cs + 8 + 12 * i)[:2] for i in range(struct.unpack_from(">I", moov, cs + 4)[0])]
        if b"stco" in box:
            os_, _ = box[b"stco"]
            n = struct.unpack_from(">I", moov, os_ + 4)[0]
            offsets = list(struct.unpack_from(">%dI" % n, moov, os_ + 8))
        elif b"co64" in box:
            os_, _ = box[b"co64"]
            n = struct.unpack_from(">I", moov, os_ + 4)[0]
            offsets = list(struct.unpack_from(">%dQ" % n, moov, os_ + 8))
        else:
            return None
        chunks, k = [], 0
        for ci, off in enumerate(offsets, 1):
            per = next((spc for first, spc in reversed(runs) if first <= ci), 0)
            chunks.append((off, sizes[k:k + per]))
            k += per
        obj = asc[0] >> 3
        fi = ((asc[0] & 7) << 1) | (asc[1] >> 7)
        ch = (asc[1] >> 3) & 0xF
        return {"chunks": [c for c in chunks if c[1]], "object": obj, "freq_index": fi, "channels": ch,
                "samples": count}
    return None


def adts_header(n: int, obj: int, fi: int, ch: int) -> bytes:
    length = n + 7
    return bytes([0xFF, 0xF1, ((obj - 1) << 6) | (fi << 2) | (ch >> 2), ((ch & 3) << 6) | (length >> 11),
                  (length >> 3) & 0xFF, ((length & 7) << 5) | 0x1F, 0xFC])


async def find_moov(fetch: Fetch, size: int) -> bytes | None:
    pos = 0
    while pos + 8 <= size:
        hdr = await fetch(pos, min(pos + 15, size - 1))
        sz, typ = struct.unpack_from(">I4s", hdr, 0)
        hl = 8
        if sz == 1:
            sz, hl = struct.unpack_from(">Q", hdr, 8)[0], 16
        elif sz == 0:
            sz = size - pos
        if sz < hl:
            return None
        if typ == b"moov":
            return await fetch(pos + hl, pos + sz - 1)
        pos += sz
    return None


async def extract_adts(fetch: Fetch, size: int) -> bytes | None:
    """The recording's soundtrack as ADTS AAC; b"" if its index has no AAC track; None if the index can't be
    read (no moov yet: still being written, or not an MP4), so the caller doesn't remember "no sound"."""
    moov = await find_moov(fetch, size) if size > 0 else None
    if not moov:
        return None
    tr = audio_track(moov)
    if not tr or tr["object"] < 1 or tr["object"] > 4:
        return b""
    sem = asyncio.Semaphore(PARALLEL)

    async def one(off: int, sizes: list[int]) -> bytes:
        async with sem:
            return await fetch(off, off + sum(sizes) - 1)
    datas = await asyncio.gather(*(one(o, s) for o, s in tr["chunks"]))
    out = bytearray()
    for (_, sizes), data in zip(tr["chunks"], datas):
        p = 0
        for n in sizes:
            out += adts_header(n, tr["object"], tr["freq_index"], tr["channels"]) + data[p:p + n]
            p += n
    return bytes(out)
