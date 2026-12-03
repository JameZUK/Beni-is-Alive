# The web app

The app you use every day. It runs in any modern browser on a phone, tablet or computer, and installs like a
native app. The Android app shows the same screens inside its own window. It talks only to your gateway.
More pictures: [Screenshots](screenshots.md).

**On this page:** [Install it](#install-it) · [Layout](#layout) · [Home](#home) · [Talk](#talk) ·
[Drive](#drive) · [Gallery](#gallery) · [Games](#games) · [Settings](#settings) ·
[Keyboard shortcuts](#keyboard-shortcuts) · [Updates and offline](#updates-and-offline)

## Install it

Open `https://<your gateway>:3001` and sign in. Then:

- **Android (Chrome):** menu → **Install app**, or **Settings → App & gateway → Install Beni Local**.
- **iPhone / iPad (Safari):** Share → **Add to Home Screen**.
- **Desktop (Chrome, Edge):** the install icon in the address bar.

Installing needs the gateway's certificate to be trusted on that device ([quick start, step 3](quick-start.md#3-certificate-and-login)).
Long-press the installed icon for shortcuts straight to **Drive** and **Talk**.

## Layout

<p align="center"><img src="assets/screenshots/web/tablet-drive.webp" width="820" alt="Drive on a tablet: the tabs are a rail on the left, with the map beside the live view"></p>

Five tabs: **Home**, **Talk**, **Drive**, **Gallery** and **Settings**. On a phone they sit along the
bottom; on a tablet, a computer or a phone turned sideways they become a rail on the left.

The **bar at the top** is the same on every page: Beni's animated face and mood, the page title, and only what
needs attention: a **STOP** or **Sit** button while Beni is standing, an **Update** button when a new version
is ready, an alerts chip, and a connection chip when something is wrong (**Connecting**, **Offline** with
Retry, **Beni away**, **No Beni**, **Signed out**).

Theme follows your device by default. Pick **Dark**, **Light** or **System** and an accent colour in
**Settings → App & gateway**.

## Home

<p align="center"><img src="assets/screenshots/web/home.webp" width="200" alt="Home in the dark theme"> <img src="assets/screenshots/web/light-home.webp" width="200" alt="Home in the light theme"></p>

- **Status:** Beni's face and mood, battery, recording, following and listening, with **Talk to Beni** and
  **Drive** buttons.
- **Camera peek:** a fresh picture every few seconds; tap it for Drive.
- **Things to do:** Record, Follow me, Tricks, Dance!, Go charge, Games, Gallery, Sounds.
- **Behind the scenes:** firmware, link, storage and gateway status, **Sync time**, **Ping**, **Reconnect**, and
  recent events.

## Talk

<p align="center"><img src="assets/screenshots/web/talk.webp" width="200" alt="A conversation in Talk, with a photo Beni took and a sound it played"> <img src="assets/screenshots/web/talk-personality.webp" width="200" alt="Personality and voice, from Talk's More menu"></p>

Chat with Beni's Claude brain ([set up a key](ai-and-voice.md)).

- **Type**, or **hold the mic button** and speak (transcribed on your speech server).
- **Ear button:** Beni listens on its own microphone for "Beni Beni".
- **Camera button:** a small live picture while you chat.
- **Quick chips:** Go to <place>, Look around, Map the room, Come here, Where are you?, Dance!, Sit down.
- Each turn shows the steps Beni takes, with a **Stop** button. Tap a photo Beni took to see it full size.
- **More:** **Personality & voice** (personality, voice with preview, mood eyes, hello when connected, look when
  blocked, Let Beni be itself, thinking effort), what Beni senses and its map right now, and **New
  conversation**.

Replies are spoken on Beni's speaker, not your phone's.

## Drive

<p align="center"><img src="assets/screenshots/web/drive.webp" width="200" alt="Drive with Beni standing: live view, tiles, STOP and the two sticks"> <img src="assets/screenshots/web/drive-tricks.webp" width="200" alt="The Tricks menu"> <img src="assets/screenshots/web/drive-map.webp" width="200" alt="The Map tool"></p>

Four layouts (phone or tablet, upright or sideways), all with the controls in the same places.

- **Live video**, with tracking boxes: tap a person to pick them. Tap the **LIVE** label to switch video
  engine, or go full screen.
- **The main button:** hold **Stand up** for 2 seconds; it then becomes **STOP**, and **Resume** after a stop.
  Next to it: **Sit** and the **L/M/H** gear.
- **Two sticks:** Drive and Camera (Beni's head).
- **Tiles:** **Tricks** (jump and flips), **Record**, **Speak** (hold to talk through Beni) and **Mute**.
- **Tools** (keys 1–8):

| Tool | What's in it |
|---|---|
| **Options** | Sticks, tilt phone or gamepad; height; top speed; head behaviour; omni; nudge mode; mute; telemetry |
| **Follow** | Off, Watch, Follow or Side; distance, circle and speed |
| **Map** | 2D or 3D map: tap to go, map the walls, explore, scan for things, remember places |
| **Camera** | Grid, video mode, zoom, stabilisation, Mark highlight, RAW frame, pre-record, exposure |
| **Shots** | One-tap shots and *experimental* custom moves |
| **Sound** | Eye patterns, soundboard, intercom, Make Beni say…, Beni's sounds, upload a sound |
| **Senses** | Touches and gestures as they happen |
| **Body** | *Experimental:* drive with your body pose through your camera |

Messages about driving (an e-stop, who has control, follow and navigation progress, low battery) gather in
one chip in the top bar.

## Gallery

<p align="center"><img src="assets/screenshots/web/gallery.webp" width="200" alt="The gallery, grouped by day"> <img src="assets/screenshots/web/gallery-clip.webp" width="200" alt="A recording opened, with download and delete"></p>

Your recordings, newest first and grouped by day (**All / Today / Week**). Open one to play it with sound,
swipe between them, **Download** the original or the preview, or **Delete** it. **Storage** shows the SD card
and storage tools.

## Games

<p align="center"><img src="assets/screenshots/web/games.webp" width="200" alt="The games list"></p>

From **Home → Games**: Treasure hunt, Motion sense, Tug of war, AR racing, Camera battle and Hold ground.
**Hold to stand & play**, then pause, resume or exit from the **Now playing** bar. Motion sense and Hold ground
can use your phone's tilt (**Play with this phone**).

## Settings

<p align="center"><img src="assets/screenshots/web/settings.webp" width="200" alt="The settings list"> <img src="assets/screenshots/web/settings-firmware.webp" width="200" alt="Firmware: versions and local update packages"> <img src="assets/screenshots/web/settings-diagnostics.webp" width="200" alt="Diagnostics: link, safety, position and Beni's faults"></p>

On a tablet or computer, the list and the page sit side by side.

| Group | Pages |
|---|---|
| **Beni** | Device info · Diagnostics · Audio & mics · Remote & accessories · Network (Beni's Wi-Fi, scan, move it to another network) · Firmware |
| **Voice, brain & play** | Personality & voice · Listening & driving (wake word engine, sensitivity, test, chimes, the brain's top speed) · Senses & gestures · Drive feel · Games |
| **App** | App & gateway (install, theme, accent, Beni's address) · Phone app (in the Android app only) |
| **Developer** | Link · Messages · Command console · Streams · Dossier · Events · Tracker internals · What Beni reports · Parameters · Debug bundle |
| **Danger zone** | Device management: factory reset, deactivate, forget paired phones |

Anything destructive asks you to type the command's name before it runs.

## Keyboard shortcuts

In Drive: **W A S D** drive (hold **Shift** for full speed) · **arrows** move the head · **Space** STOP ·
**Enter** Resume (hold 2 s to stand up) · **R** record · **1–8** tools · **Esc** closes panels.

## Updates and offline

The app updates itself in the background when you're not driving, or straight away with the **Update** button.
If the gateway can't be reached you get a "Beni Local is offline" page with **Try again**.

## For developers

Building, mock mode and the code layout: [app/web/README.md](../app/web/README.md).
