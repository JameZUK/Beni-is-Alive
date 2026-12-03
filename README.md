<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img alt="Beni is Alive: local control for your Beni robot" src="docs/assets/logo-light.svg" width="560">
  </picture>
</p>

<p align="center">
  <b>Drive it, film with it, talk to it.</b><br>
  Your Beni camera robot on your own network, with no cloud account, and Claude as its brain if you like.
</p>

<p align="center">
  <a href="https://github.com/JameZUK/Beni-is-Alive/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/JameZUK/Beni-is-Alive?color=ff7a45&label=release"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-ff7a45"></a>
  <img alt="Gateway: Python" src="https://img.shields.io/badge/gateway-Python-3776ab">
  <img alt="Apps: web and Android" src="https://img.shields.io/badge/apps-web%20%2B%20Android-22b8a5">
  <img alt="Cloud: none" src="https://img.shields.io/badge/cloud-none-6c5e51">
</p>

<p align="center">
  <a href="docs/quick-start.md"><b>Quick start</b></a> ·
  <a href="docs/features.md">Features</a> ·
  <a href="docs/web-app.md">Web app</a> ·
  <a href="docs/android-app.md">Android app</a> ·
  <a href="docs/ai-and-voice.md">Claude &amp; voice</a> ·
  <a href="docs/screenshots.md">Screenshots</a> ·
  <a href="docs/README.md">All docs</a>
</p>

> [!IMPORTANT]
> **Unofficial.** Not affiliated with or endorsed by Mondo Robotics; "Beni" and "Mondo Robotics" are their
> trademarks. This is independent interoperability work for people who own a Beni. Use it with your own robot,
> at your own risk, with no warranty: installing firmware or changing Beni's network settings can leave it
> unreachable until you recover it.

## What is it?

Beni is a small two-wheeled camera robot by Mondo Robotics. Beni is Alive lets you run it entirely at home:

- a **gateway** on any always-on Linux machine, which talks to Beni over your Wi-Fi;
- an **app** for phones, tablets and computers (install it from the browser), and an **Android app** that can
  also set Beni up and take it out with you;
- **Claude** as Beni's brain (optional): talk to it, and it looks, moves, films and explores in character.

<p align="center">
  <img src="docs/assets/screenshots/web/home.webp" width="200" alt="Home: Beni's status, a camera peek and things to do">
  <img src="docs/assets/screenshots/web/talk.webp" width="200" alt="Talk: chatting with Beni's Claude brain">
  <img src="docs/assets/screenshots/web/drive.webp" width="200" alt="Drive: live view, tiles, the STOP button and two sticks">
  <img src="docs/assets/screenshots/web/drive-map.webp" width="200" alt="Drive with the map open">
</p>
<p align="center"><sub>Home · Talk · Drive · Map, from the app's demo mode. <a href="docs/screenshots.md"><b>More screenshots</b></a>, including tablets and the Android app.</sub></p>

## Highlights

| | |
|---|---|
| 🕹️ **Drive** | Two sticks, tilt, gamepad or keyboard. Stand up, sit, gears, height, omni, tricks and flips. Obstacle avoidance and a dead-man stop keep it safe. |
| 🎥 **Live video** | Low-latency WebRTC (native HEVC or H.264), with MJPEG fallback. Record, zoom, stabilise, pre-record, one-tap shots. |
| 🗣️ **Talk** | Chat with Beni by text, hold-to-talk, or say "Beni Beni" to Beni itself. It answers out loud. |
| 🧠 **A Claude brain** | Ten personalities with their own voices. Claude can look, move, film, follow, map, play sounds and run Beni's commands, with risky ones blocked. |
| 🚶 **Follow** | Watch, follow or walk alongside you, at the distance and speed you choose. |
| 🗺️ **Maps** | Map the walls, explore by itself, find things, remember places, tap to go there, drive back to its charger. 2D and 3D. |
| 🖼️ **Gallery** | Every recording with sound, straight from Beni over your LAN. Download or delete. |
| 🔊 **Sound and eyes** | Intercom both ways, "Make Beni say…", a robot soundboard, your own sounds, eye light patterns, dances. |
| ✋ **Senses** | React to touches and hand gestures with the action you choose. |
| 🎮 **Games** | Treasure hunt, Tug of war, AR racing and more, including phone-tilt control. |
| ⬆️ **Firmware** | Update Beni from local packages, with safety checks and no cloud. |
| 📱 **Android** | Set Beni up on *your* Wi-Fi over Bluetooth, reconnect it in one tap, and **away mode**: the whole gateway on your phone, anywhere. |
| 🔒 **Private** | LAN only, behind a login. No Mondo account. The telemetry Beni wants to send is kept locally. |
| 🛠️ **For tinkerers** | A command console for every Beni command, live streams, an MCP server for Claude Code, a REST + WebSocket API, a simulator and a mock mode. |

The full tour is in **[features.md](docs/features.md)**.

## How it fits together

```mermaid
flowchart LR
  app["Web app / Android app"] -- "HTTPS, login" --> gw["Gateway<br/>(Docker on your Linux box)"]
  gw -- "encrypted session over Wi-Fi" --> beni["Beni"]
  gw -. "optional" .-> claude["Claude API"]
  gw -. "optional" .-> speech["Speech server<br/>(TTS + STT)"]
```

More in [How it works](docs/architecture.md).

## Quick start

You need a Linux machine with Docker, and either an Android phone or a Linux machine with Bluetooth for the
first pairing. The **[full quick start](docs/quick-start.md)** explains each step.

```sh
git clone https://github.com/JameZUK/Beni-is-Alive.git && cd Beni-is-Alive
(cd app/web && npm ci && npm run build)        # build the web app

cd app/deploy
cp .env.example .env                           # set BENI_HOSTNAME, BENI_HOST_IP, BENI_WEBRTC_HOST
./make-cert.sh && ./init-authelia.sh           # HTTPS certificate and login service
./add-user.sh alice "Alice"                    # your login
docker compose up -d --build                   # start
```

1. **Trust** `app/deploy/tls/cert.pem` on your phone and computer.
2. **Pair Beni** and put it on your Wi-Fi, with the [Android app](docs/android-app.md#set-up-beni-on-your-wi-fi)
   or the [Linux tools](scripts/beni/README.md). The first time, press and hold Beni's power button for about
   2 seconds.
3. **Point the gateway at Beni:** set `BENI_HOSTS` and `BENI_SN` in `.env`, then `docker compose up -d`.
4. **Open** `https://<BENI_HOSTNAME>:3001`, sign in and install the app.

No Beni yet? Set `BENI_GATEWAY_MODE=sim` for a simulated one, or run `cd app/web && npm run dev:mock` to try the
app in a browser.

## The apps

**Web app:** works in any modern browser and installs to your home screen. Five tabs (**Home**, **Talk**,
**Drive**, **Gallery** and **Settings**) with phone, tablet and landscape layouts, dark and light themes, and
keyboard control. → [Guide](docs/web-app.md)

**Android app:** the same app, plus:

- **Wi-Fi onboarding** over Bluetooth, onto the network *you* choose;
- **one-tap reconnect** when Beni restarts as a hotspot;
- **away mode**: the gateway runs on the phone over Beni's hotspot, with live video, the brain (your Claude
  key, stored encrypted), and the phone's own voices and speech recognition;
- a **demo mode** that needs no Beni.

<p align="center">
  <img src="docs/assets/screenshots/android/set-up-wifi.webp" width="180" alt="Android: set up Beni's Wi-Fi">
  <img src="docs/assets/screenshots/android/app-settings.webp" width="180" alt="Android: app settings with home Wi-Fi and Beni's hotspot">
  <img src="docs/assets/screenshots/android/app-settings-away.webp" width="180" alt="Android: away mode, Claude key and the demo">
  <img src="docs/assets/screenshots/android/demo-drive.webp" width="180" alt="Android: Drive in demo mode">
</p>

**[Download the APK](https://github.com/JameZUK/Beni-is-Alive/releases/latest)** from Releases (or [build it](android/README.md#build)). → [Guide](docs/android-app.md)

## Add Claude and a voice

**Claude:** save your [Anthropic API key](https://console.anthropic.com/) in a file (`chmod 600`), then in
`app/deploy/.env`:

```sh
BENI_ANTHROPIC_KEY_HOST=/home/you/.config/beni-gateway/anthropic.key
# optional: BENI_BRAIN_MODEL=claude-opus-5-5   BENI_BRAIN_EFFORT=low
```

**Voice:** run an OpenAI-compatible speech server on your network, such as
[Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI) for speaking and
[speaches](https://github.com/speaches-ai/speaches) (Whisper) for listening, and add:

```sh
BENI_TTS_URL=http://speech.home.arpa:8880/v1/audio/speech
BENI_STT_URL=http://speech.home.arpa:8000/v1/audio/transcriptions
```

Apply with `docker compose up -d`. Personalities, voices, the wake word and what's sent where:
**[Claude and voice](docs/ai-and-voice.md)**.

## Documentation

| Start here | Use it | Run it | Under the hood |
|---|---|---|---|
| [Quick start](docs/quick-start.md) | [Features](docs/features.md) | [Configuration](docs/configuration.md) | [How it works](docs/architecture.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Web app](docs/web-app.md) | [Deployment details](app/deploy/README.md) | [API contract](docs/api_contract.md) |
| | [Android app](docs/android-app.md) | [Linux pairing tools](scripts/beni/README.md) | [Protocol reference](docs/README.md#protocol-reference) |
| | [Claude and voice](docs/ai-and-voice.md) | | |

## Repository layout

| Path | What it is |
|---|---|
| [`app/gateway/`](app/gateway) | The gateway: API, brain, voice, maps, gallery, firmware, MCP server (Python) |
| [`app/web/`](app/web/README.md) | The web app (React + TypeScript PWA) |
| [`app/deploy/`](app/deploy/README.md) | Docker Compose: gateway, Authelia, nginx, go2rtc |
| [`android/`](android/README.md) | The Android app (Kotlin), including away mode |
| [`scripts/beni/`](scripts/beni/README.md) | Linux pairing, provisioning and keeper tools |
| [`docs/`](docs/README.md) | Guides and protocol notes |
| [`design/`](design) | UI design mock |

## Development

```sh
cd app/gateway && python -m pytest                 # gateway (uses the simulator; no Beni needed)
cd app/web && npm ci && npx vitest run             # web app
cd android && ./gradlew testDebugUnitTest          # Android protocol port
python3 -I scripts/beni/beni_ap_session.py         # provisioning stack, offline self-test
python3 -I app/gateway/beni/secure_session.py      # secure session, offline self-test
```

## Scope of this release

This repository holds the application and interoperability code only. Deliberately **not** included:

- **Mondo's proprietary software:** the decompiled app, native libraries, firmware images, and keys or
  certificates extracted from them. The one exception is Beni's public local-TLS intermediate CA certificate
  (`app/gateway/beni/certs/`, no private key), which the gateway pins to talk to Beni's own HTTPS service.
  Beni's 3D model is also included: Mondo publishes it as open source in
  [Open-Beni](https://github.com/Mondo-Robotics/Open-Beni) under the MIT License, whose notice ships with it
  ([`app/web/public/beni/`](app/web/public/beni/README.md)).
- **The reverse-engineering workspace and research tooling.** Some docs and comments still mention research
  scripts and notes that aren't in this repository.
- **Security research on the device:** anti-tamper analysis, root access, firmware modification and traffic
  interception.
- **Personal configuration.** Examples use `home.arpa` names, `192.168.1.50`, `HOMEWIFI` and
  `RAARDXXXXXXXXXXX` as placeholders.

## Credits

Created by **[JameZUK](https://github.com/JameZUK)**, with Claude (Anthropic) as AI pair programmer.

Built on great open-source work: [Open-Beni](https://github.com/Mondo-Robotics/Open-Beni) (Beni's 3D model,
MIT), [FastAPI](https://fastapi.tiangolo.com/), [go2rtc](https://github.com/AlexxIT/go2rtc),
[Authelia](https://www.authelia.com/), [nginx](https://nginx.org/), [FFmpeg](https://ffmpeg.org/),
[Vosk](https://alphacephei.com/vosk/), [React](https://react.dev/), [three.js](https://threejs.org/),
[MediaPipe](https://ai.google.dev/edge/mediapipe), [Chaquopy](https://chaquo.com/chaquopy/) and
[Bouncy Castle](https://www.bouncycastle.org/). The logo uses the Fredoka and Nunito fonts (SIL Open Font
License).

## License

[MIT](LICENSE).
