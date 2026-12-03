# Features

Everything Beni is Alive can do, by area. Where a feature lives in the app is shown like **Drive → Follow**.
Anything marked *experimental* works but hasn't been fully confirmed on a real Beni. Pictures of every screen:
[Screenshots](screenshots.md).

**On this page:** [Setup and connection](#setup-and-connection) · [Driving](#driving) ·
[Camera and live video](#camera-and-live-video) · [Follow](#follow) · [Gallery](#gallery) ·
[Talk and the Claude brain](#talk-and-the-claude-brain) · [Sound, voice and eyes](#sound-voice-and-eyes) ·
[Senses and gestures](#senses-and-gestures) · [Maps and navigation](#maps-and-navigation) · [Games](#games) ·
[Firmware updates](#firmware-updates) · [Settings and device management](#settings-and-device-management) ·
[Diagnostics and developer tools](#diagnostics-and-developer-tools) · [Integrations](#integrations) ·
[Android extras](#android-extras) · [Try it without a Beni](#try-it-without-a-beni)

## Setup and connection

- **No cloud, no account.** Pairing is a Bluetooth handshake between your device and Beni, approved by a
  2-second press of Beni's power button the first time. Details: [secure_ble_pairing.md](secure_ble_pairing.md).
- **Choose Beni's Wi-Fi yourself**: the official app can't. Onboard from the Android app or a Linux machine,
  and move Beni to another network later from **Settings → Network → Move Beni to another Wi-Fi**.
- **Pair once, share it.** The first phone that pairs shares the pairing with your gateway, so other phones and
  the gateway itself skip Bluetooth.
- **Back after a restart.** Beni comes back as a hotspot after a power cycle. One tap of **Reconnect Beni with
  this phone** (Android) puts it back on your Wi-Fi, or a [keeper script](../scripts/beni/README.md) does it
  automatically. While Beni is on your network, the gateway re-saves the Wi-Fi details once per boot so they
  survive the next restart.
- **A robust link.** One encrypted session over your LAN that reconnects by itself, syncs Beni's clock, reports
  active faults and greets you with a chime when it connects.

## Driving

<p align="center"><img src="assets/screenshots/web/drive.webp" width="200" alt="Drive with Beni standing"> <img src="assets/screenshots/web/drive-tricks.webp" width="200" alt="Tricks"> <img src="assets/screenshots/web/drive-follow.webp" width="200" alt="Follow me"></p>

**Drive** tab. Hold **Stand up** for 2 seconds; the big button then becomes **STOP**, then **Resume**.

- **Two sticks:** Drive (forward and turn) and Camera (pan and tilt Beni's head). The head can spring back or
  stay put.
- **Other controls:** tilt your phone, a gamepad, or the keyboard (WASD to drive, Shift for full speed,
  arrows for the head, Space = STOP, Enter = Resume, R = record, 1–8 = tools).
- **Body control** *(experimental)*: drive Beni with your own body pose through your camera (MediaPipe).
- **Gears** L/M/H, **top speed**, and **height** (crouch, normal, tall, or a slider from 8 to 15 cm). **Drive
  feel** in Settings tunes stick response, turn rate and acceleration.
- **Omni** sideways driving, and **Nudge** mode (avoidance off, for gentle pushes).
- **Tricks:** jump, and flips in four directions (hold 1 s to confirm).
- **Safety first:** obstacle avoidance is on while driving; Beni stops if your controls go quiet for 0.3 s,
  sits down after 10 s without anyone in control, and stops if the driving phone disconnects. Driving is
  blocked during a firmware install. Another phone can **Take over**; the first one sees who has control.

## Camera and live video

- **Live view** in Drive (Home shows a camera peek): WebRTC through go2rtc (native HEVC where the browser supports it, H.264
  otherwise), with MJPEG and still frames as fallbacks. On Android away mode, the phone's hardware decoder.
  Tap the LIVE label to switch engine; full screen available.
- **Tracking boxes** on the video: tap a person to pick them.
- **Record** (with pre-record), **zoom** 1–2×, **stabilisation**, **video modes**, **grid**, **Mark highlight**,
  **RAW frame**, and a pro **exposure** readout.
- **Shots:** Beni's one-tap shots, plus *experimental* **Custom moves** around a tracked person (orbit, push in,
  pull out, reveal).

## Follow

**Drive → Follow**, or **Home → Follow me**. **Watch** (Beni's head stays on you), **Follow** (behind you) or
**Side** (alongside), with distance, circling direction and speed. Settings are remembered. Moving the drive
stick ends Follow.

## Gallery

**Gallery** tab. Beni's recordings straight from its storage over your LAN.

- Grouped by day with All / Today / Week filters; swipe or use arrow keys in the viewer.
- Plays the light 720p preview **with sound** (the gateway adds the 4K file's soundtrack), and makes an H.264
  copy for browsers that can't play HEVC.
- **Download** the original or the preview, **Delete** with confirmation.
- **Storage** sheet: SD card, catalogue and storage operations.

## Talk and the Claude brain

**Talk** tab, with a Claude API key ([set up](ai-and-voice.md)).

- Type, or **hold to talk**; or switch on the ear and say **"Beni Beni"** to Beni itself.
- Ten **personalities** with their own voices, from cheeky to pirate.
- Claude can see (photos), move, film, follow, explore, map, play sounds and run Beni's commands, with risky
  commands blocked. Watch each step live, stop it, and open the photos it took.
- Quick chips: **Go to <place>**, **Look around**, **Map the room**, **Come here**, **Where are you?**,
  **Dance!**, **Sit down**.
- **Edit and resend** your last message; **New conversation** to start over.
- **Let Beni be itself:** hand over to Beni's own built-in personality for 5, 15 or 30 minutes.
- Choose how hard it thinks (**Thinking effort**).

## Sound, voice and eyes

**Drive → Sound.**

- **Intercom:** hear Beni's microphone live and talk through its speaker (hold to talk), or type **Make Beni
  say…** with a voice of your choice.
- **Soundboard:** original robot voices and effects, plus Beni's own built-in sounds.
- **Upload sound:** play any audio file on Beni.
- **Eyes:** 14 LEDs with patterns such as rainbow, police, scanner, party, breathe and pirate, or a colour.
- **Dance!** (Home): Beni dances to original music.
- Beni's speaker mutes itself while you drive; **Mute** is one tap away.

## Senses and gestures

*Experimental.* **Settings → Senses & gestures** and **Drive → Senses.**

<p align="center"><img src="assets/screenshots/web/settings-senses.webp" width="200" alt="Senses and gestures settings"></p>

- Touch (stroked, turned, pressed, picked up) and hand gestures, read from Beni's own sensing.
- Bind each one to an action: ask the brain, play a sound, flash the eyes, stop, follow or dance.
- A **gesture lab** to name your own gestures, and test buttons to try bindings.

## Maps and navigation

**Drive → Map** (2D or 3D).

<p align="center"><img src="assets/screenshots/web/drive-map.webp" width="200" alt="The 2D map in Drive"> <img src="assets/screenshots/web/drive-map-3d.webp" width="200" alt="The 3D map in Drive, with Beni's model"></p>

- **Map the walls**, **Explore & map** (Beni explores the room on its own) and **Scan for things** (Claude
  names what it sees and puts it on the map; needs a Claude key).
- **Remember** a named spot, then **go there**, or tap any point on the floor and **Drive here**.
- Route planning around obstacles from Beni's depth sensing, and position from Beni's own pose plus wheel
  odometry.
- **Go charge:** Beni drives back to its dock by itself.
- The 3D view uses Beni's official [Open-Beni](https://github.com/Mondo-Robotics/Open-Beni) model (MIT), which
  ships with the app ([details](../app/web/public/beni/README.md)).

## Games

**Home → Games.** *(Not yet tried on a real Beni.)* Treasure hunt, Motion sense, Tug of war, AR racing, Camera
battle and Hold your ground, with pause/resume and a **Play with this phone** tilt mode for the motion games.

## Firmware updates

<p align="center"><img src="assets/screenshots/web/settings-firmware.webp" width="200" alt="Firmware settings"></p>

**Settings → Firmware.** No cloud: upload a firmware package to the gateway, **Send to Beni**, then type the
version to **Install**. The gateway checks first that Beni is sitting, connected and above 25 % battery, and
resumes an unfinished job after a restart.

## Settings and device management

- **Device info**, **Audio & mics** (volume, noise reduction, Bluetooth mics, Beni's own wake word),
  **Remote & accessories**, **Network**, **Listening & driving**, **Drive feel**.
- **App & gateway:** install the app, **Dark / Light / System** theme, accent colour, and Beni's address on
  the gateway.
- **Danger zone:** factory reset, deactivate, forget paired phones. Every destructive command asks you to type
  its name first.

## Diagnostics and developer tools

**Settings → Developer** (the Lab):

<p align="center"><img src="assets/screenshots/web/lab-console.webp" width="200" alt="The command console"> <img src="assets/screenshots/web/settings-diagnostics.webp" width="200" alt="Diagnostics"> <img src="assets/screenshots/web/lab-link.webp" width="200" alt="Link health"></p>

- **Link** health and counters, a **Messages** inspector, a **Command console** that builds a form from Beni's
  schema for any of its commands, **Streams** with live sparklines, **Dossier**, **Events**, tracker internals
  and parameters.
- **Diagnostics:** active faults in plain English, what Beni's start-up beeps mean, recording sessions.
- **What Beni reports:** the telemetry Beni would send to Mondo's cloud, logged locally and never forwarded.
- **Debug bundle** download for bug reports.

## Integrations

- **MCP server** (`app/gateway/beni_mcp`): lets Claude Code or any MCP client drive and inspect Beni through
  the gateway: status, look (photo), drive, body (stand/sit/stop), stunts, record, follow, sounds, intercom,
  pre-record, commands, streams and events. Destructive commands still need confirmation.
  ```sh
  cd app/gateway
  claude mcp add beni --env BENI_GATEWAY_URL=http://127.0.0.1:8770 -- "$PWD/.venv/bin/python" -m beni_mcp
  ```
  Or over HTTP: `python -m beni_mcp --http --port 8771`.
- **REST + WebSocket API** (`/api`, `/api/ws`): everything the app does. See [api_contract.md](api_contract.md).

## Android extras

[android-app.md](android-app.md): Wi-Fi onboarding from the phone, one-tap reconnect, **away mode** (the whole
gateway running on your phone over Beni's hotspot, so Beni and its brain work away from home), and a **demo
mode** with no Beni needed.

## Try it without a Beni

- **Gateway simulator:** `BENI_GATEWAY_MODE=sim` (link, streams, commands with replies recorded from a real
  Beni, drive logic).
- **Web app mock mode:** `cd app/web && npm run dev:mock`: the whole app with a fake gateway in the browser.
- **Android demo mode:** **Try the demo (no Beni needed)**.
