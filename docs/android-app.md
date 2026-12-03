# The Android app

The Android app is the web app plus three things a browser can't do:

1. **Set Beni up on your Wi-Fi** over Bluetooth, from the phone (the official app won't let you choose a
   network).
2. **Reconnect Beni with one tap** after it restarts as a hotspot.
3. **Away mode:** take Beni anywhere. The phone runs the whole gateway itself over Beni's hotspot, brain
   included.

It needs Android 8 or newer, and Android 10+ for onboarding and away mode. More pictures:
[Screenshots](screenshots.md#android-app).

<p align="center"><img src="assets/screenshots/android/cant-reach-gateway.webp" width="200" alt="Can't reach Beni's gateway, with away mode and the demo"> <img src="assets/screenshots/android/set-up-wifi.webp" width="200" alt="Set up Beni's Wi-Fi"> <img src="assets/screenshots/android/demo-drive.webp" width="200" alt="Drive in demo mode"></p>

**On this page:** [Get the app](#get-the-app) · [First run](#first-run) · [Set up Beni](#set-up-beni-on-your-wi-fi) ·
[Reconnect](#reconnect-after-beni-restarts) · [Away mode](#away-mode) · [Demo mode](#demo-mode) ·
[Settings](#settings) · [Permissions](#permissions)

## Get the app

**Download the APK from the [Releases page](https://github.com/JameZUK/Beni-is-Alive/releases/latest)** on your phone and open it. Android
asks you to allow installs from your browser the first time. The APK is for arm64 phones (nearly all current
ones).

- **Check the download** (optional): each release lists the APK's SHA-256 and the signing certificate's
  fingerprint. Every release is signed with the same key.
- **Updating:** install the newer APK over the old one; your settings and pairing stay.
- **Build it yourself** instead: see [android/README.md](../android/README.md#build). You need the Android SDK,
  JDK 17, Python 3.13 and the Android NDK. To bake in your gateway address:
  `./gradlew installDebug -PbeniUrl=https://<BENI_HOSTNAME>:3001`. A self-built app is signed with your own key,
  so uninstall the release version before installing it (and the other way round).

## First run

1. Install your gateway's certificate on the phone first: Settings → Security → Encryption & credentials →
   Install a certificate → CA certificate ([why](quick-start.md#3-certificate-and-login)).
2. Open **Beni**. It loads your gateway (default `https://beni-local.home.arpa:3001`) and shows the login.
   Sign in; it stays signed in.
3. If it can't reach the gateway you get **Can't reach Beni's gateway** with **Try again**, **Use away mode**,
   **Try the demo (no Beni needed)** and **Change gateway address**.

Long-press the app icon for shortcuts: **Away mode**, **App settings** and **Set up Beni**.

## Set up Beni on your Wi-Fi

<p align="center"><img src="assets/screenshots/android/app-settings.webp" width="200" alt="App settings: gateway, home Wi-Fi and Beni's hotspot"> <img src="assets/screenshots/android/set-up-wifi.webp" width="200" alt="Set up Beni's Wi-Fi: put Beni next to your phone and tap Start"></p>

1. In the app's **Settings**, under **Home Wi-Fi (for onboarding Beni)**, enter your **Network name (SSID)** and
   **Password**. Tap **Set up Beni on this Wi-Fi**.
2. Allow Bluetooth (and location on older Android) when asked.
3. The app finds Beni and pairs. The first time, it asks you to **press and hold Beni's power button for about
   2 seconds**.
4. Android asks to connect to Beni's hotspot: allow it.
5. The phone sends your Wi-Fi details to Beni and goes back to your network: **Beni is on your Wi-Fi 🎉**.

The app shares the pairing with your gateway (it's saved there, private to signed-in users), so:

- the gateway connects to Beni without a pairing file of its own;
- other phones skip the Bluetooth step and the button press;
- the app's **Settings → Beni's hotspot** shows the hotspot name and password, with **Copy** buttons.

## Reconnect after Beni restarts

After a power cycle Beni comes back as its own hotspot rather than rejoining your Wi-Fi. When that happens the
connection chip in the top bar shows **Beni away**: tap it and choose **Reconnect Beni with this phone**. The
app joins Beni's hotspot, puts it back on your Wi-Fi and returns to yours. Only one phone does this at a time.

Prefer it automatic? Run the [keeper script](../scripts/beni/README.md#keeping-beni-on-your-wi-fi) on a Linux
machine with a spare Wi-Fi adapter.

## Away mode

At a friend's house, in the park, on holiday: no home network or gateway needed.

**Before you go**, open the app once at home while signed in. It saves what it needs, encrypted on the phone:
Beni's pairing and hotspot details, and your Claude key if the gateway shares it. **Settings → Away from home**
shows **Ready** when it's set (or tap **Refresh from home gateway**).

**When you're out**, turn Beni on and tap **Start away mode** (in Settings, on the error screen, or from the
icon's shortcut). The phone joins Beni's hotspot just for Beni's traffic, so your mobile data still works for
Claude. A notification shows away mode is running; **Stop** ends it.

| | Away mode |
|---|---|
| Drive, tricks, follow, maps, gallery, games, senses | ✓ the same gateway code, on the phone |
| Live video | ✓ HEVC decoded by the phone's hardware (MJPEG as a fallback) |
| Talk and the brain | ✓ with a Claude key on the phone (synced or typed in **Settings → Claude API key**) |
| Spoken replies | ✓ the phone's own text-to-speech voices |
| Hold-to-talk and wake word | Android's speech recognition (Android 13+). The wake word needs Beni's own models, which aren't included; there's no spoken "stop" |
| H.264 gallery copies | ✗ the bundled ffmpeg has no H.264 encoder |

## Demo mode

**Try the demo (no Beni needed)** runs the phone's gateway with a simulated Beni: a safe way to look around.

<p align="center"><img src="assets/screenshots/android/demo-home.webp" width="200" alt="Home in demo mode"> <img src="assets/screenshots/android/demo-drive.webp" width="200" alt="Drive in demo mode"> <img src="assets/screenshots/android/demo-settings.webp" width="200" alt="Settings in demo mode"></p>

<p align="center"><img src="assets/screenshots/android/demo-notification.webp" width="400" alt="The demo mode notification, with Stop"></p>

## Settings

The app's own settings (separate from the web app's):

<p align="center"><img src="assets/screenshots/android/app-settings.webp" width="200" alt="App settings, top"> <img src="assets/screenshots/android/app-settings-away.webp" width="200" alt="App settings: away from home"></p>

- **Gateway:** Gateway URL.
- **Home Wi-Fi (for onboarding Beni):** network name, password, **Set up Beni on this Wi-Fi**.
- **Beni's hotspot:** its name and password once paired.
- **Away from home:** status, **Claude API key**, **Refresh from home gateway**, **Remove key**, **Start away
  mode**, **Try the demo**.

Inside the web app, **Settings → Phone app** opens them.

## Permissions

| Permission | Used for |
|---|---|
| Bluetooth (scan, connect); location on Android 11 and older | Finding and pairing with Beni |
| Wi-Fi and network state | Joining Beni's hotspot |
| Microphone | Hold-to-talk |
| Notifications, foreground service | The away mode notification |
| Internet | Your gateway, and Claude in away mode |

For developers: build steps, the protocol port and its tests are in [android/README.md](../android/README.md).
