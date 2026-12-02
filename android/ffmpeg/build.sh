#!/usr/bin/env bash
# Builds the ffmpeg command-line program for the Android app (the gateway runs it as a subprocess).
#
#   android/ffmpeg/build.sh                    # both ABIs -> android/app/src/main/jniLibs/<abi>/libffmpeg.so
#   ABIS=arm64-v8a android/ffmpeg/build.sh     # one ABI
#
# LGPL ffmpeg (no --enable-gpl, no nonfree) + libopus (BSD), linked statically into one executable
# (LINK=dynamic links against Android's libc.so/libm.so instead). Named lib*.so because Android only lets
# an app execute native code from its nativeLibraryDir. Sources are pinned by version and SHA-256 and
# built out of tree under BUILD_DIR; the build directories are wiped on every run, so a rerun starts clean.
# The component list follows the gateway's ffmpeg call sites: see README.md before changing it.
set -euo pipefail

FFMPEG_VERSION=9.1
FFMPEG_SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
OPUS_VERSION=1.6.1
OPUS_SHA256=6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1
API=26

NDK="${ANDROID_NDK_HOME:-$HOME/Android/Sdk/ndk/29.0.14206865}"
ABIS="${ABIS:-arm64-v8a x86_64}"
LINK="${LINK:-static}"
JOBS="${JOBS:-$(nproc)}"
BUILD_DIR="${BUILD_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/beni-ffmpeg}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:-$HERE/../app/src/main/jniLibs}"

TC="$NDK/toolchains/llvm/prebuilt/linux-x86_64"
[ -x "$TC/bin/clang" ] || { echo "no NDK llvm toolchain at $TC (set ANDROID_NDK_HOME)" >&2; exit 1; }
case "$LINK" in static|dynamic) ;; *) echo "LINK must be static or dynamic" >&2; exit 1 ;; esac
# Plain tool names on PATH (not absolute paths), so the configuration string that ffmpeg -version prints
# carries no paths from this machine.
export PATH="$TC/bin:$PATH"

logged() {  # log cmd...: quiet unless it fails
    local log=$1
    shift
    if ! "$@" >"$log" 2>&1; then
        tail -n 40 "$log" >&2
        echo "failed: $* (full log: $log)" >&2
        return 1
    fi
}

fetch() {  # url file sha256
    local url=$1 file=$2 sum=$3
    if [ -f "$file" ] && echo "$sum  $file" | sha256sum -c --status; then
        return
    fi
    curl -fL --retry 3 -o "$file.part" "$url"
    if ! echo "$sum  $file.part" | sha256sum -c --status; then
        echo "checksum mismatch for $url" >&2
        sha256sum "$file.part" >&2
        exit 1
    fi
    mv "$file.part" "$file"
}

unpack() {  # archive dir: a fresh, empty directory per archive (unpacked again when the archive changes)
    local archive=$1 dir=$2
    if [ "$(cat "$dir/.unpacked" 2>/dev/null)" = "$(basename "$archive")" ]; then
        return
    fi
    rm -rf "$dir"
    mkdir -p "$dir"
    tar -xf "$archive" -C "$dir"
    basename "$archive" >"$dir/.unpacked"
}

mkdir -p "$BUILD_DIR/dl"
fetch "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" \
      "$BUILD_DIR/dl/ffmpeg-$FFMPEG_VERSION.tar.xz" "$FFMPEG_SHA256"
fetch "https://downloads.xiph.org/releases/opus/opus-$OPUS_VERSION.tar.gz" \
      "$BUILD_DIR/dl/opus-$OPUS_VERSION.tar.gz" "$OPUS_SHA256"
unpack "$BUILD_DIR/dl/ffmpeg-$FFMPEG_VERSION.tar.xz" "$BUILD_DIR/src/ffmpeg"
unpack "$BUILD_DIR/dl/opus-$OPUS_VERSION.tar.gz" "$BUILD_DIR/src/opus"

# What the gateway uses (app/gateway: beni/livevideo.py, snapshot.py, audio.py, voice.py, sfx.py and
# server/app.py), plus the formats people upload or record in a browser (mp3, m4a/mp4, ogg, webm, wav, flac).
# -f lavfi hands video over as wrapped_avframe and audio as pcm_f64le/pcm_s16le, so those decoders are needed.
DECODERS=hevc,wrapped_avframe,aac,mp3float,opus,libopus,vorbis,flac,alac,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s32le,pcm_f32le,pcm_f64le,pcm_u8,pcm_alaw,pcm_mulaw,adpcm_ima_wav,adpcm_ms
ENCODERS=mjpeg,libopus,aac,pcm_s16le
DEMUXERS=hevc,ogg,pcm_s16le,wav,mp3,aac,mov,matroska,flac
MUXERS=mjpeg,image2pipe,ogg,pcm_s16le,wav,mp4,mpegts
PARSERS=hevc,aac,mpegaudio,opus,vorbis,flac
BSFS=aac_adtstoasc,hevc_mp4toannexb,extract_extradata
PROTOCOLS=file,pipe,http,tcp
# The filters ffmpeg inserts by itself (format conversion, -t trimming, rotation and cropping side data;
# buffer/buffersink are always built), then the filters and lavfi sources the call sites name.
FILTERS=format,aformat,null,anull,scale,aresample,trim,atrim,crop,transpose,hflip,vflip,rotate,premultiply_dynamic
FILTERS=$FILTERS,fps,reverse,testsrc,testsrc2,nullsrc
FILTERS=$FILTERS,aevalsrc,aeval,adelay,concat,afftfilt,asetrate,highpass,lowpass,bandpass,acompressor,acrusher,atempo,aecho,vibrato,flanger,chorus

build_abi() {
    local abi=$1 triple arch cpu
    case "$abi" in
        arm64-v8a) triple=aarch64-linux-android; arch=aarch64; cpu=armv8-a ;;
        x86_64)    triple=x86_64-linux-android;  arch=x86_64;  cpu=x86-64 ;;
        *) echo "unsupported ABI $abi" >&2; exit 1 ;;
    esac
    local cc=$triple$API-clang b="$BUILD_DIR/build/$abi-$LINK"
    local prefix="$b/prefix"
    rm -rf "$b"
    mkdir -p "$b/opus" "$b/ffmpeg" "$prefix"

    echo "== opus $OPUS_VERSION for $abi"
    # Configure through a relative path so __FILE__ strings hold no build-machine paths.
    cd "$b/opus"
    logged configure.log ../../../src/opus/opus-$OPUS_VERSION/configure \
        --host=$triple --prefix="$prefix" --enable-static --disable-shared \
        --disable-doc --disable-extra-programs \
        CC=$cc AR=llvm-ar RANLIB=llvm-ranlib STRIP=llvm-strip NM=llvm-nm \
        CFLAGS="-O2 -fPIC -ffunction-sections -fdata-sections"
    logged build.log make -j"$JOBS"
    logged install.log make install

    echo "== ffmpeg $FFMPEG_VERSION for $abi ($LINK)"
    local extra=() ldflags="-Wl,--gc-sections"                     # with -f*-sections: ~6% smaller
    if [ "$abi" = x86_64 ]; then extra+=(--disable-x86asm); fi    # no nasm here; x86_64 is for the emulator
    if [ "$LINK" = static ]; then ldflags="-static $ldflags"; fi
    cd "$b/ffmpeg"
    PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig" PKG_CONFIG_PATH= logged configure.log \
        ../../../src/ffmpeg/ffmpeg-$FFMPEG_VERSION/configure \
        --target-os=android --arch=$arch --cpu=$cpu --enable-cross-compile \
        --cc=$cc --cxx=$triple$API-clang++ --ar=llvm-ar --nm=llvm-nm --ranlib=llvm-ranlib --strip=llvm-strip \
        --pkg-config=pkg-config --pkg-config-flags=--static \
        --extra-cflags="-ffunction-sections -fdata-sections" --extra-ldflags="$ldflags" \
        --enable-pic --disable-debug --disable-doc --disable-autodetect \
        --disable-ffplay --disable-ffprobe --disable-everything \
        --enable-libopus \
        --enable-decoder=$DECODERS --enable-encoder=$ENCODERS \
        --enable-demuxer=$DEMUXERS --enable-muxer=$MUXERS \
        --enable-parser=$PARSERS --enable-bsf=$BSFS \
        --enable-protocol=$PROTOCOLS --enable-indev=lavfi --enable-filter=$FILTERS \
        "${extra[@]}"
    # configure silently drops a name in a list that matches nothing (e.g. "s16le" for pcm_s16le).
    local missing="" spec type list name
    for spec in decoder:$DECODERS encoder:$ENCODERS demuxer:$DEMUXERS muxer:$MUXERS parser:$PARSERS \
                bsf:$BSFS protocol:$PROTOCOLS indev:lavfi filter:$FILTERS; do
        type=${spec%%:*}
        list=${spec#*:}
        for name in ${list//,/ }; do
            grep -q "^#define CONFIG_${name^^}_${type^^} 1$" config_components.h || missing+=" ${name}_$type"
        done
    done
    [ -z "$missing" ] || { echo "not enabled by configure:$missing" >&2; exit 1; }
    logged build.log make -j"$JOBS" ffmpeg
    cd "$HERE"

    mkdir -p "$OUT/$abi"
    llvm-strip --strip-all -o "$OUT/$abi/libffmpeg.so" "$b/ffmpeg/ffmpeg"
    chmod 755 "$OUT/$abi/libffmpeg.so"
    echo "-> $OUT/$abi/libffmpeg.so ($(stat -c %s "$OUT/$abi/libffmpeg.so") bytes)"
}

for abi in $ABIS; do
    build_abi "$abi"
done
