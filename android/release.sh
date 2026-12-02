#!/usr/bin/env bash
# release.sh — build the Android app from a clean copy of the committed source, sign it with the release key,
# check it, and publish it as a GitHub release tagged v<versionName>.
#
#   android/release.sh --dry-run    build and check only; the APK lands in dist/ (nothing is published)
#   android/release.sh              build, check and publish
#
# Before a release: bump versionCode and versionName in android/app/build.gradle.kts, commit and push.
# Extra notes for the release page: BENI_RELEASE_NOTES=path/to/notes.md (added above the standard notes).
#
# Needs: the release key settings (~/.config/beni-android/keystore.properties, or BENI_SIGNING=path); the
# Android SDK (ANDROID_HOME, default ~/Android/Sdk) with build-tools and NDK r29; JDK 17+; Node 20.19+; Python
# 3.13 for Chaquopy (python3.13 on PATH, or beniBuildPython in ~/.gradle/gradle.properties); curl, make,
# pkg-config; and gh, logged in.
set -euo pipefail
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$ROOT"
SIGNING=${BENI_SIGNING:-$HOME/.config/beni-android/keystore.properties}
SDK=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}
VERSION=$(sed -n 's/^ *versionName = "\(.*\)"/\1/p' android/app/build.gradle.kts)
CODE=$(sed -n 's/^ *versionCode = \([0-9]*\)/\1/p' android/app/build.gradle.kts)
TAG=v$VERSION
NAME=beni-is-alive-$TAG.apk
DIST=$ROOT/dist

die() { echo "release: $*" >&2; exit 1; }
prop() { sed -n "s/^$1=//p" "$SIGNING"; }

[ -n "$VERSION" ] && [ -n "$CODE" ] || die "can't read versionName/versionCode from android/app/build.gradle.kts"
[ -f "$SIGNING" ] || die "no release key settings at $SIGNING"
[ -d "$SDK" ] || die "Android SDK not found: set ANDROID_HOME"
if [ $DRY = 0 ]; then
    [ -z "$(git status --porcelain)" ] || die "commit or stash your changes first: the release is built from HEAD"
    git fetch -q origin
    [ "$(git rev-parse HEAD)" = "$(git rev-parse '@{u}' 2>/dev/null || true)" ] \
        || die "push HEAD first: the release tag must point at a published commit"
    if gh release view "$TAG" >/dev/null 2>&1; then die "$TAG is already released: bump versionName and versionCode"; fi
fi

WORK=$(mktemp -d "${BENI_RELEASE_TMP:-${XDG_CACHE_HOME:-$HOME/.cache}}/beni-release.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
echo "== $TAG (versionCode $CODE) from $(git rev-parse --short HEAD), building in $WORK"
git archive HEAD | tar -x -C "$WORK"                  # committed files only: nothing untracked gets in
printf 'sdk.dir=%s\n' "$SDK" > "$WORK/android/local.properties"

echo "== web app"
(cd "$WORK/app/web" && npm ci --no-audit --no-fund --loglevel=error && npm run build >/dev/null)

echo "== ffmpeg (arm64)"
ABIS=arm64-v8a ANDROID_NDK_HOME=${ANDROID_NDK_HOME:-$SDK/ndk/29.0.14206865} "$WORK/android/ffmpeg/build.sh" >/dev/null

echo "== tests and APK"
(cd "$WORK/android" && ./gradlew --no-daemon --console=plain -q -PbeniSigning="$SIGNING" \
    testReleaseUnitTest assembleRelease)
APK=$WORK/android/app/build/outputs/apk/release/app-release.apk
[ -f "$APK" ] || die "no signed APK was produced (check the key settings in $SIGNING)"

echo "== checks"
BT=$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)
got=$("$BT/apksigner" verify --print-certs "$APK" | sed -n 's/.*certificate SHA-256 digest: //p' | head -1)
BENI_KS_PW=$(prop storePassword) keytool -exportcert -rfc -keystore "$(prop storeFile)" -alias "$(prop keyAlias)" \
    -storepass:env BENI_KS_PW > "$WORK/release-cert.pem"
want=$(openssl x509 -in "$WORK/release-cert.pem" -noout -fingerprint -sha256 | sed 's/.*=//; s/://g' | tr 'A-F' 'a-f')
[ -n "$got" ] && [ "$got" = "$want" ] || die "APK is not signed with the release key"
if unzip -l "$APK" | grep -qiE '\.onnx$|BeniFocus'; then die "APK contains wake-word models (Beni's own, not ours to share)"; fi
if "$BT/aapt2" dump badging "$APK" | grep -q "application-debuggable"; then die "APK is debuggable"; fi
mkdir -p "$DIST"
cp "$APK" "$DIST/$NAME"
(cd "$DIST" && sha256sum "$NAME" > "$NAME.sha256")
SUM=$(cut -d' ' -f1 "$DIST/$NAME.sha256")
CERT=$(echo "$want" | tr 'a-f' 'A-F' | sed 's/../&:/g; s/:$//')
FFV=$(sed -n 's/^FFMPEG_VERSION=//p' android/ffmpeg/build.sh)
echo "   signed with the release key, not debuggable, no wake-word models; $(du -h "$DIST/$NAME" | cut -f1)"

BLOB=https://github.com/JameZUK/Beni-is-Alive/blob/$TAG
{
    if [ -n "${BENI_RELEASE_NOTES:-}" ]; then cat "$BENI_RELEASE_NOTES"; echo; fi
    cat <<EOF
## Android app

**\`$NAME\`** (arm64, versionCode $CODE). Needs Android 8 or newer, and Android 10+ for Wi-Fi onboarding and away mode.

1. Install your gateway's certificate on the phone first ([quick start, step 3]($BLOB/docs/quick-start.md#3-certificate-and-login)).
2. Download the APK below on the phone and open it. Android asks you to allow installs from your browser the first time.
3. Open **Beni**, set the gateway address if yours isn't \`https://beni-local.home.arpa:3001\`, and sign in.

Guide: [The Android app]($BLOB/docs/android-app.md). Updating: install the new APK over the old one; your settings stay.

### Verify the download

- SHA-256: \`$SUM\`
- Signing certificate SHA-256: \`$CERT\` (every release is signed with this key)

### What's inside

The app shell, the web app and the gateway's own Python for away mode. Bundled open source: FFmpeg $FFV
(LGPL 2.1+) with libopus (BSD), built by \`android/ffmpeg/build.sh\` from the pinned sources in this tag; ONNX
Runtime (MIT); Bouncy Castle (MIT); Python via Chaquopy (MIT). Beni's own wake-word models are not included,
so away mode has no "Beni Beni" wake word.
EOF
} > "$WORK/notes.md"

if [ $DRY = 1 ]; then
    cp "$WORK/notes.md" "$DIST/$TAG-notes.md"
    echo "== dry run: $DIST/$NAME and $DIST/$TAG-notes.md (nothing published)"
    exit 0
fi
echo "== publishing $TAG"
gh release create "$TAG" "$DIST/$NAME" "$DIST/$NAME.sha256" --target "$(git rev-parse HEAD)" \
    --title "Beni is Alive $TAG" --notes-file "$WORK/notes.md"
