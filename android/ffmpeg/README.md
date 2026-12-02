# ffmpeg for the Android app

When the gateway runs on the phone (Chaquopy), it runs ffmpeg as a subprocess, just as it does on the CT.
`build.sh` builds that ffmpeg as a program for each ABI:

| file | size | in the APK (deflate) |
|---|---|---|
| `app/src/main/jniLibs/arm64-v8a/libffmpeg.so` | 6,070,944 bytes | ~3.0 MB |
| `app/src/main/jniLibs/x86_64/libffmpeg.so` (emulator only, no x86 asm) | 6,621,312 bytes | ~3.1 MB |

Android only lets an app execute native code from its `nativeLibraryDir`, so the program is named like a
library. The libs must be extracted at install time (`packaging { jniLibs { useLegacyPackaging = true } }`).
The gateway finds it through `BENI_FFMPEG`.

## What it is

- FFmpeg 9.1 + libopus 1.6.1, LGPL 2.1+ (no `--enable-gpl`, no nonfree; libopus is BSD).
- Fully static (`-static` against the NDK's bionic `libc.a`): no `NEEDED` entries and no interpreter. It
  runs as is under `qemu-aarch64`. `LINK=dynamic` builds a PIE that needs only `libc.so` and `libm.so`
  (5.9 MB) but cannot run under qemu.
- NDK r29 (29.0.14206865), API 26, stripped, `--disable-debug --disable-doc`, no ffplay or ffprobe,
  `--disable-autodetect` (no zlib, iconv, mediacodec or vulkan). Sections are garbage-collected.
- The build is deterministic: two runs give byte-identical binaries.

Only what the gateway's call sites use is enabled (`--disable-everything`, then these lists in `build.sh`):

| | enabled | used by |
|---|---|---|
| decoders | hevc, wrapped_avframe, opus, libopus, aac, mp3float, vorbis, flac, alac, pcm_s16le/s16be/s24le/s32le/f32le/f64le/u8/alaw/mulaw, adpcm_ima_wav, adpcm_ms | live view and snapshots (HEVC); Beni's mic (Ogg Opus); `-f lavfi` (wrapped_avframe, pcm_f64le); TTS mp3, uploads and browser recordings (mp3, m4a, ogg, webm, wav, flac) |
| encoders | mjpeg, libopus, aac, pcm_s16le | MJPEG live view and snapshots; talk and clips to Beni (Opus); gallery H.264 audio; wav and s16le outputs |
| demuxers | hevc, ogg, pcm_s16le (`-f s16le`), wav, mp3, aac (ADTS), mov (mp4/m4a/.lrv), matroska (webm), flac | |
| muxers | mjpeg, image2pipe, ogg, pcm_s16le, wav, mp4, mpegts | |
| parsers, bsfs | hevc, aac, mpegaudio, opus, vorbis, flac; aac_adtstoasc, hevc_mp4toannexb, extract_extradata | |
| protocols | file, pipe, http, tcp | the gallery remux and transcode read `http://127.0.0.1:<port>/api/gallery/files/<id>/content` (server/app.py) |
| lavfi | the lavfi input device; sources aevalsrc, testsrc2, testsrc, nullsrc | synth sounds and beeps (audio.py), simulator test card (snapshot.py) |
| filters | fps, scale, reverse, null, aresample, aformat, anull, adelay, concat, afftfilt, asetrate, highpass, lowpass, bandpass, acompressor, aeval, acrusher, atempo, aecho, vibrato, flanger, chorus | livevideo.py, snapshot.py, audio.py, sfx.py |
| filters ffmpeg inserts itself | format, trim, atrim, crop, transpose, hflip, vflip, rotate, premultiply_dynamic | format conversion, `-t`, rotation and cropping side data |

`extract_extradata` is in the list because the demuxer uses it while probing. Without it the HEVC parser
logs `PPS id out of range` at stream start, which a full ffmpeg build does not.

Not included: **libx264** (GPL, and big). Without it, `GET /api/gallery/files/{id}/h264` (server/app.py, the
H.264 copy for browsers without HEVC) fails: ffmpeg exits with `Unrecognized option 'preset'`. Everything
else in the gallery (the stream-copy remux with sound, faststart) works.

## Rebuilding

```sh
android/ffmpeg/build.sh                      # both ABIs, about a minute on 8 cores
ABIS=arm64-v8a android/ffmpeg/build.sh       # one ABI
```

- `ANDROID_NDK_HOME`: the NDK (default `~/Android/Sdk/ndk/29.0.14206865`).
- `BUILD_DIR`: downloads and build trees (default `~/.cache/beni-ffmpeg`). Each run wipes its build trees.
- `LINK=dynamic`, `JOBS`, and `OUT` (default `android/app/src/main/jniLibs`).
- Needs curl, make, pkg-config and the NDK. nasm, cmake and meson are not needed.

The sources are pinned by SHA-256 in `build.sh`. The FFmpeg tarball was also checked against its GPG
signature (FFmpeg release key `FCF986EA15E6E293A5644F10B4322F04D67658D8`), and the opus tarball against
xiph's `SHA256SUMS.txt`. To move to a new release, change the version and checksum together.

If you add a call site that uses a new codec, format, filter or protocol, add it to the lists in `build.sh`.
The script stops if configure does not know a name (configure itself would drop it silently). Raw PCM
formats are named `pcm_s16le`, not `s16le`.
