# Quick start

From a Beni in its box to driving it from your phone. Budget about an hour the first time; most of it is the
one-off setup of the gateway host.

**On this page:** [What you need](#what-you-need) · [1. Get the code](#1-get-the-code) ·
[2. Configure](#2-configure-the-gateway) · [3. Certificate and login](#3-certificate-and-login) ·
[4. Start it](#4-start-the-gateway) · [5. Pair Beni](#5-pair-beni-and-put-it-on-your-wi-fi) ·
[6. Point the gateway at Beni](#6-point-the-gateway-at-beni) · [7. Open the app](#7-open-the-app) ·
[8. Optional extras](#8-optional-extras)

## What you need

| | Why |
|---|---|
| **A Beni** | Charged, and within reach for the first pairing (you'll press its power button once). |
| **An always-on Linux machine on your home network** with Docker and Docker Compose | Runs the gateway. A mini PC, a VM or an LXC container is plenty. |
| **Node.js 20.19 or newer** (on that machine or any other) | Builds the web app once. |
| **One of these, for the first pairing:** an Android phone (Android 10+) with the Beni Local app, **or** a Linux machine with Bluetooth and a spare Wi-Fi adapter | Pairs with Beni over Bluetooth and puts it on your Wi-Fi. |
| *Optional:* an [Anthropic API key](https://console.anthropic.com/) | Lets Claude be Beni's brain (chat, voice commands, autonomy). |
| *Optional:* a speech server on your network | Lets Beni speak and understand speech. |

> [!TIP]
> The Android app is on the [Releases page](https://github.com/JameZUK/Beni-is-Alive/releases/latest) as a ready-made APK.

## 1. Get the code

```sh
git clone https://github.com/JameZUK/Beni-is-Alive.git
cd Beni-is-Alive
cd app/web && npm ci && npm run build && cd ../..     # the web app, baked into the gateway image
```

## 2. Configure the gateway

```sh
cd app/deploy
cp .env.example .env
```

Edit `.env`. For a first start you only need these:

| Setting | Set it to |
|---|---|
| `BENI_HOSTNAME` | The name your phones will use for the gateway, e.g. `beni-local.home.arpa` (the Android app's default). Make it resolve to the gateway machine: a DNS entry on your router, or a hosts-file line. |
| `BENI_HOST_IP` | The gateway machine's LAN address. |
| `BENI_WEBRTC_HOST` | The same address (live video is sent there). |
| `BENI_UID` / `BENI_GID` | Your user's `id -u` / `id -g`, so the gateway can read your files. |

Leave `BENI_HOSTS` and `BENI_SN` for step 6. Every setting is described in [configuration.md](configuration.md).

## 3. Certificate and login

The app is served over HTTPS with a login in front of it (LAN only).

```sh
./make-cert.sh                    # self-signed certificate for BENI_HOSTNAME, in tls/
./init-authelia.sh                # login service config with fresh random secrets
./add-user.sh alice "Alice"       # create your login (it asks for a password)
```

**Trust `tls/cert.pem` on every phone and computer that will use Beni**, before you open the app. Browsers
refuse the app's live connection to an untrusted certificate, and won't install it as an app.

- **Android:** Settings → Security → Encryption & credentials → Install a certificate → CA certificate.
- **iPhone/iPad:** send yourself the file, install the profile, then Settings → General → About → Certificate
  Trust Settings → turn it on.
- **macOS:** `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain tls/cert.pem`
- **Windows / Linux desktops:** import it as a trusted root certificate authority.

## 4. Start the gateway

```sh
docker compose up -d --build
docker compose logs -f gateway       # Ctrl+C to stop watching
```

The gateway now serves the app at `https://<BENI_HOSTNAME>:3001`, and keeps trying to reach Beni. Until Beni
is paired and on your Wi-Fi, the app shows it as offline. That's expected.

> [!TIP]
> Want to look around first? Set `BENI_GATEWAY_MODE=sim` in `.env` and run `docker compose up -d` again: the
> gateway then runs a simulated Beni.

## 5. Pair Beni and put it on your Wi-Fi

Out of the box Beni is its own hotspot. This step pairs with it over Bluetooth and moves it onto your Wi-Fi,
with no Mondo account or cloud involved. Pick one route.

### Route A: the Android app

1. Install the app: download the APK from [Releases](https://github.com/JameZUK/Beni-is-Alive/releases/latest) on your phone and open it
   ([details](android-app.md#get-the-app)).
2. Open it. If the gateway address isn't `https://beni-local.home.arpa:3001`, tap **Change gateway address**
   (or open **Settings → Gateway URL**) and enter `https://<BENI_HOSTNAME>:3001`. Sign in.
3. In the app's **Settings**, under **Home Wi-Fi (for onboarding Beni)**, enter your network name and password,
   then tap **Set up Beni on this Wi-Fi**.
4. When the app says so, **press and hold Beni's power button for about 2 seconds**. That's the only
   approval Beni needs, and only the first time.
5. Android asks to join Beni's hotspot: allow it. The app then puts Beni on your Wi-Fi and comes back to yours.

The app shares the pairing with your gateway, and the gateway uses it straight away. More in
[android-app.md](android-app.md).

### Route B: a Linux machine with Bluetooth

Follow [scripts/beni/README.md](../scripts/beni/README.md): pair, join Beni's hotspot, provision your Wi-Fi.
Then copy the pairing file to the gateway machine (keep it `chmod 600`), uncomment `BENI_PAIR_FILE_HOST` in
`.env` and point it at the file, and run `docker compose up -d`.

## 6. Point the gateway at Beni

Beni is now on your Wi-Fi. In your router:

1. Find Beni's address (it shows up as a new device).
2. **Give it a fixed address (DHCP reservation)**, and ideally a name such as `beni.home.arpa`.

Then in `.env`:

- `BENI_HOSTS`: Beni's name and/or address, e.g. `beni.home.arpa,192.168.1.50` (tried in order).
- `BENI_SN`: Beni's serial number. The gallery, firmware updates, senses and maps need it. Read it from Beni:
  ```sh
  openssl s_client -connect <beni-ip>:8084 </dev/null 2>/dev/null | openssl x509 -noout -subject
  ```
  The `CN=` value is the serial.

Apply with `docker compose up -d`. The link comes up within a few seconds: Beni chimes and its eyes flash.

## 7. Open the app

Open `https://<BENI_HOSTNAME>:3001` on your phone, sign in, and **install it** (Android Chrome: menu → Install
app; iPhone Safari: Share → Add to Home Screen). The Android app shows the same app inside its own window.

Try it out:

- **Drive:** hold **Stand up** for 2 seconds, then use the **Drive** stick to move and the **Camera** stick to
  look around. While Beni is standing, the big button is **STOP**.
- **Home → Follow me** opens the Follow tool: pick **Follow** and Beni comes after you.
- **Gallery:** your recordings, with sound, ready to download.

The [web app guide](web-app.md) walks through every screen.

## 8. Optional extras

- **Claude as Beni's brain**, and **voice** (speech in and out): [ai-and-voice.md](ai-and-voice.md).
- **Beni restarts as a hotspot after a power cycle.** Bring it back with the Android app's one-tap
  **Reconnect Beni with this phone**, or keep it on your Wi-Fi automatically with the
  [keeper script](../scripts/beni/README.md#keeping-beni-on-your-wi-fi).
- **Claude Code / MCP:** let an AI assistant drive Beni through the gateway's MCP server (see
  [features.md](features.md#integrations)).

Stuck? See [troubleshooting.md](troubleshooting.md).
