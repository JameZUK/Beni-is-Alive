# Troubleshooting

Start with the gateway's log: `docker compose logs -f gateway` (from `app/deploy`). In the app,
**Settings → Developer → Link** and **Events** show what the link is doing, and **Settings → Diagnostics**
explains Beni's active faults.

## The app

### "Gateway unreachable", or the page loads but nothing updates
The browser doesn't trust the certificate. Accepting the warning page isn't enough: the live connection
(`wss://`) is refused silently. Install `tls/cert.pem` as a trusted CA on that device
([how](quick-start.md#3-certificate-and-login)), and make sure you open exactly `https://<BENI_HOSTNAME>:3001`.

### No "Install app" option
Same cause: installing needs a trusted HTTPS certificate.

### The login page won't load, or Authelia keeps restarting
Authelia refuses to start until a user exists. Run `./add-user.sh <name>` in `app/deploy`.

### It works at home but not elsewhere
By design the app only answers private LAN addresses. Use a VPN into your network, or the Android app's
[away mode](android-app.md#away-mode).

## Beni

### Beni shows as away or offline after it was turned off and on
Beni starts as its own hotspot after a power cycle. Tap the connection chip → **Reconnect Beni with this
phone** in the Android app, or run the [keeper](../scripts/beni/README.md#keeping-beni-on-your-wi-fi).

### "Not paired with Beni yet" in the log
The gateway has no pairing: onboard Beni with the Android app (it shares the pairing), or set
`BENI_PAIR_FILE_HOST` to the file from the Linux pairing script.

### The link keeps reconnecting
Check `BENI_HOSTS` points at Beni's current address (give Beni a DHCP reservation). Only one gateway may talk
to a Beni at a time, and the official app connecting over Bluetooth takes over the session.

### Gallery, firmware, senses or the map don't work
Set `BENI_SN` to Beni's serial number ([how](configuration.md#connection-to-beni)), then `docker compose up -d`.

### The pairing asks for the button press again
Normal the first time for each new pairing identity. Press and hold the power button for about 2 seconds
(5 seconds or more puts Beni into its own pairing mode instead).

## Video

### No live video, but snapshots work
Check `BENI_WEBRTC_HOST` is the gateway machine's LAN address and port 8555 (TCP and UDP) is reachable from
your device. Tap the **LIVE** label to fall back to MJPEG meanwhile.

### Gallery videos don't play
Some browsers can't play HEVC; the app then asks the gateway for an H.264 copy, which needs ffmpeg with
libx264 (included in the gateway image, not in Android away mode).

## Claude and voice

### Talk says there's no Anthropic API key
See [ai-and-voice.md](ai-and-voice.md#add-your-claude-key). Check the key file is readable by
`BENI_UID`, then `docker compose up -d`.

### Beni answers in Talk but doesn't speak, or hold-to-talk fails
The gateway can't reach the speech server. Check `BENI_TTS_URL` / `BENI_STT_URL` from the gateway machine,
for example `curl -s http://speech.home.arpa:8880/v1/audio/voices` (use your TTS server's address).

### The wake word doesn't trigger
Use **Settings → Listening & driving → Test the wake word** and adjust the sensitivity. Without Beni's own
wake-word models the gateway uses Vosk.

## Updating

### `push-lxc.sh` refuses to deploy
It won't restart the gateway while Beni is standing or being driven. Sit Beni down, or pass `--force`.

### After an update the app looks old
It updates itself when you're not driving; tap **Update** in the top bar to do it now.

## Reporting a problem

Download a **Debug bundle** (**Settings → Developer**) and attach it to an issue, after checking it for
anything you'd rather not share.
