# Beni Android client

**User guide: [docs/android-app.md](../docs/android-app.md).** This file covers building the app and how it works.

A native Android client for the Beni software. Two parts:

1. **Mobile interface** — a native shell (this increment) that loads the gateway PWA
   (`app/web`, served at `BuildConfig.GATEWAY_URL`) in a full-screen WebView. The PWA already is the
   drive / talk / gallery / map UI, so the shell wraps it rather than re-implementing it.
2. **Wi-Fi onboarding** (done, validated on real hardware) — join Beni to the home Wi-Fi *itself*, entirely
   on the phone (like the official app). The official Mondo app **cannot** let *you* pick a network; we do,
   with the reverse-engineered BLE pairing + the full on-device SoftAP provisioning stack.

## Why native (not a plain PWA)

Onboarding needs native APIs a web page can't use: BLE GATT (`BluetoothGatt`) for the secure pairing, and
`WifiNetworkSpecifier` (API 29+) to join Beni's SoftAP. So the app is a thin native shell around the PWA, with
native onboarding screens in front of it. Pose/hand tracking (task #66) then lives in the PWA (MediaPipe.js), so
it works in the browser and inside this shell from one codebase.

## Build

Needs the Android SDK (platform 36, build-tools 36.x) and JDK 17+. From `android/`:

```
./gradlew assembleDebug          # -> app/build/outputs/apk/debug/app-debug.apk
./gradlew installDebug           # build + install to a connected device/emulator
```

Point the shell at a different gateway: `./gradlew assembleDebug -PbeniUrl=https://my-gateway:3001`
(default `https://beni-local.home.arpa:3001`). `local.properties` (git-ignored) holds `sdk.dir`.

**TLS:** the gateway uses your own (internal) CA. Install that CA on the phone (Settings → Security →
Encryption & credentials → Install a certificate → CA certificate); the WebView trusts user CAs
(`res/xml/network_security_config.xml`). Or point `-PbeniUrl` at a publicly-trusted URL.

Versions: AGP 8.13.2, Kotlin 2.0.21, Gradle 8.14 (wrapper), compileSdk 36, minSdk 26.

## Releases

Release APKs are published on GitHub by `android/release.sh`:

1. Bump `versionCode` and `versionName` in `app/build.gradle.kts`; commit and push.
2. `android/release.sh --dry-run` builds and checks without publishing (APK in `dist/`).
3. `android/release.sh` builds from a clean copy of HEAD, signs, checks and publishes `v<versionName>` with
   `gh release create`. `BENI_RELEASE_NOTES=notes.md` adds your own notes above the standard ones.

The script refuses to publish unless the APK is signed with the release key, isn't debuggable and contains
no wake-word models (Beni's own models aren't ours to distribute).

**The release key** lives outside the repository in `~/.config/beni-android/` (`release.jks` and
`keystore.properties` with its random password, both 0600). Gradle signs release builds with it when that file
exists (or the one in `-PbeniSigning=...`); otherwise release builds are unsigned. **Back that folder up
somewhere safe:** every future release must be signed with the same key, or users would have to uninstall to
update.

## Away mode: the gateway on the phone

Away from home there is no home gateway, but Beni still starts its own hotspot (it always does after a
restart). Away mode runs **the gateway's own code** (`app/gateway`, Python) inside this app with
[Chaquopy](https://chaquo.com/chaquopy/) and connects straight to Beni over that hotspot. The WebView then shows
the same web app, served by the phone at `http://127.0.0.1:8770`. Nearly everything works as at home: drive,
video, tricks, follow, map, gallery, games, senses, and the brain (Claude, over mobile data).

How it fits together:
- **`pocket/PocketService`** is a foreground service in its own process (`:pocket`).
  - Live mode joins Beni's hotspot as an app-only network (`WifiNetworkSpecifier`), then starts the gateway on
    Python 3.13 (`python/pocket.py`). Demo mode starts the gateway's simulator instead, with no Beni needed.
  - Each start is a fresh process: Python can't be restarted in place, and the gateway reads its settings at
    import.
  - Progress goes to `MainActivity` as broadcasts. The notification has a Stop button.
  - If Beni restarts or goes out of range, Android drops the hotspot request: the phone returns to any saved
    Wi-Fi and never comes back by itself. The service asks for the hotspot again every few seconds until
    Stop, and the gateway's link reconnects once it's back.
- **Routing:** only the sockets that talk to Beni (the UDP link, and HTTPS to its media server) are bound to the
  hotspot (`beni/netbind.py` → `PocketNet.bindFd`). Mobile data stays the default route, which is how the brain
  reaches Claude.
- **Locked to this app:** every request must carry a per-start token. The WebView gets it as a cookie
  (`server/app.py` `AccessToken`), because any app on the phone can reach 127.0.0.1.
- **Off on the phone:**
  - the Wi-Fi keeper (`BENI_WIFI_PERSIST=0`), which would pull Beni off its hotspot;
  - the shared pairing endpoint (`BENI_ONBOARD_SHARE=0`).
- **What the phone needs, saved while at home:**
  - Beni's pairing and hotspot details, saved by the app from the home gateway's onboarding bundle whenever it's
    reachable (at most every 6 h, or Settings → Refresh). The pairing is encrypted with an Android Keystore key
    (`PocketStore`).
  - The Claude API key, synced from the home gateway in the same refresh (`GET /api/pocket/claude-key`, behind
    its sign-in; `BENI_SHARE_CLAUDE_KEY=0` turns that off), or typed in under Settings → Away from home, which
    then wins over the synced one. It's encrypted the same way and handed to the gateway in memory only.
- **Speech:** Beni's voice and ears use the phone's own text-to-speech and speech recognition (`PocketSpeech`,
  `python/pocket_voice.py`) in place of the home AI server's Kokoro and Whisper. Recognition reads Beni's
  microphone audio from a pipe, which needs Android 13+.
- **Wake word:** "Beni Beni" runs Beni's own models on the ONNX Runtime Android library (`python/onnxruntime.py`
  stands in for the Python package). There's no Vosk, so there's no spoken "stop".
- **ffmpeg** is a static build per ABI (`ffmpeg/build.sh` → `jniLibs/<abi>/libffmpeg.so`, see
  `ffmpeg/README.md`). It has no libx264, so the gallery's H.264 copy (only for browsers without HEVC) answers
  501.
- **Packages:** the phone's Python set is `app/gateway/requirements-android.txt`. It's all pure Python except
  numpy, cryptography and cffi, which come prebuilt from Chaquopy's repository.
  - pydantic-core and jiter (Rust) have no Android build. FastAPI 0.125 with pydantic 1.10 replaces the first,
    and `python/jiter.py` stands in for the second.
  - The whole gateway test suite passes on this set under Python 3.13.
  - Chaquopy's native runtime libraries for its numpy and cffi builds (libffi, OpenBLAS, libgfortran,
    libc++) are pinned in `requirements-android-native.txt`. Because everything is installed with `--no-deps`,
    the build runs `check_python_deps.py` after pip and fails if any package's requirement is missing.
- **Self-test:** `GET /api/pocket/selftest` (phone only, `python/pocket.py`) tries each phone-only piece once:
  - Claude, with a tiny reply;
  - the phone's text-to-speech;
  - the wake-word models on ONNX Runtime;
  - ffmpeg.

  All four pass the same in demo mode, so it checks the AI without Beni.
- **Speech recognition detail:** Google's on-device recognizer reads a pipe as fast as it can and then hears
  nothing, so the audio is paced, at 4× real time. Its final result comes back empty; the text arrives in the
  partial results.

Building it needs, in addition to the above:
- Python 3.13 on the build machine (Chaquopy's pip), on PATH as `python3.13` or as `beniBuildPython=/path` in
  `~/.gradle/gradle.properties`.
- The web app built first: `cd app/web && npm run build`.
- The bundled ffmpeg: `ffmpeg/build.sh`.
- Beni's wake-word models in `re_work/artifacts/firmware/fs/mondo/etc/models` (from the firmware; not in git).
  Without them away mode works, but with no wake word.

The APK is arm64 only (about 64 MB). Add `-PbeniEmulator=true` for an x86_64 emulator build.

## Onboarding protocol

The flow, from the working Python drivers (`scripts/beni/beni_secure_pair.py`,
`app/gateway/beni/secure_session.py`):

1. **BLE secure pairing** (no cloud). Scan for a device whose MAC starts `38:B1:4E`; service has
   `FFF1` (write) / `FFF3` (notify). Frames are **ProtocolV0**: `55 | len | flag | cmd | payload | crc8`
   (crc8 poly `0x2F`, init `0x99`; len = whole-frame length). `flag 0x00` plaintext, `flag 0x04` AES-GCM
   record; `cmd 0x55` app→device, `0x56` device→app.
   - KEY (app X25519 identity pub, control type 1) → device "pending" → **user presses Beni's power
     button for ~2–3 s** → device pub (type 2) → HELLO (type 4) → nonce+sid (type 5) → derive keys
     (X25519 ECDH → HKDF-SHA256 → AES-256-GCM) → confirm (type 6) → ready (type 7).
   - A saved pairing (identity priv + pair_id + device pub) skips the button next time (starts at HELLO).
2. **Get Beni's SoftAP creds.** Encrypted business `cmd 0x50` (empty) → `0x51` = `[ssid_len][ssid][pw_len][pw]`.
3. **Join Beni's SoftAP** (`Beni-XXXXXX`, WPA3, gateway `192.168.7.1`) with `WifiNetworkSpecifier`.
4. **Push the home network.** POST `wifi_connect_req` `{ssid, psk, security, timeout_sec, uuid}` to Beni's
   SoftAP API (ssid 1..32, psk 8..64 for WPA). Beni stores it, joins the home Wi-Fi, waits ~25 s for a
   confirm (rolls back to AP on failure). The gateway's keeper then holds Beni on the network after boots.

The crypto/framing port lives in `uk.co.jmuk.beni.onboarding` (`Protocol.kt`, `Crypto.kt`, `Session.kt`) and
is **done and verified**: `SessionTest` checks it byte-for-byte against vectors generated from the reference
(`scripts/beni/genvectors.py`) — CRC8, X25519 keys, control frames, the key schedule and the AES-GCM records all
match — and runs a full two-party handshake that reads the SoftAP creds. Run it with `./gradlew testDebugUnitTest`.
X25519 is BouncyCastle (the JCA provider only has it from API 33; we target 26); HKDF/AES-GCM/SHA/HMAC are JCA.

## On-device provisioning (done)

Step 4 above — the `wifi_connect` — is the UCP/zenoh app protocol. It runs **on the phone**: a single-radio
phone leaves home Wi-Fi when it joins Beni's AP (it is not reliably dual-homed), so the phone cannot relay to
a LAN gateway — it must speak the protocol itself. The full stack is ported from
`scripts/beni/beni_ap_session.py`, byte-for-byte, and validated against vectors (`ProvisionTest`,
generated by `scripts/beni/genvectors_ap.py`):

- `Ucp.kt` — the KCP-lite reliable UDP transport (ucp_segment/parse, retransmit, BAK acks).
- `Zenoh.kt` — MZU framing + the minimal zenoh 1.x codec (init/open/frame/put/declare, the batch parser).
- `Provision.kt` — the ch=2 security envelope, the md.protocol protobufs, and the nm_* request builders.
- `AppCore.kt` — the session state machine: UCP → zenoh open → ch=2 handshake (reusing `SecureChannel`/
  `derive` with `CH_ZENOH` + the topic AAD) → ready → sealed requests.
- `Provisioner.kt` — owns the socket bound to Beni's AP and drives wifi_connect → provision_start →
  provision_commit, then the phone falls back to home Wi-Fi.

**Validated end-to-end on a OnePlus 9 Pro (2026-11-22):** pair (HELLO, no button) → join AP → `UCP connected`
→ `secure session READY` → `wifi_connect ok` → `provision_commit ok` → Beni joined the home Wi-Fi. (Beni actually holds
several pairings at once — the gateway's own identity stays connected alongside a phone's — so the on-device
`AppCore` just uses whatever pairing it has.)

## Shared pairing (every phone onboards with no BLE after the first)

So a phone doesn't need its own BLE pairing + button press, the gateway stores a **shared bundle** — the
pairing identity + Beni's hotspot creds — at `GET/PUT /api/onboard/pairing` (behind Authelia/TLS; `GatewayOnboard`
on the phone reuses the WebView's logged-in session). At "Start" the phone **fetches** it: if complete, it skips
BLE entirely and goes straight to joining Beni's AP + self-provisioning; otherwise it BLE-pairs once and
**uploads** the bundle so later phones (and the keeper) reuse it. NB this endpoint returns a pairing *private
key*, unlike the rest of the gateway API — gated by `BENI_ONBOARD_SHARE` (default on).

## Why the phone provisions, not a relay (settled 2026-11-22)

An earlier design had the phone *relay* UDP to the gateway, which would run `beni_ap_session.py` through it
(hence the `--port` flag still on that script). **A live test killed it:** the test phone did not
stay dual-homed — joining Beni's AP via `WifiNetworkSpecifier` makes Beni's AP the phone's *only* Wi-Fi
(TRANSPORT_PRIMARY, default route via `192.168.7.1`), so it leaves home Wi-Fi and the gateway can't reach it.
The phone therefore has to run the provisioning itself (see *On-device provisioning* above), which is what the
official app does.
