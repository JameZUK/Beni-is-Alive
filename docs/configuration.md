# Configuration

With Docker, all settings go in **`app/deploy/.env`** (copy it from [`.env.example`](../app/deploy/.env.example))
and take effect with `docker compose up -d`. Running the gateway directly, set the same names as environment
variables. An empty value means "use the default".

**On this page:** [Deployment](#deployment-env) · [Connection to Beni](#connection-to-beni) ·
[Claude](#claude) · [Voice](#voice) · [Sharing with phones](#sharing-with-phones) · [Advanced](#advanced) ·
[Files and secrets](#files-and-secrets) · [Ports](#ports) · [Security notes](#security-notes)

## Deployment (`.env`)

| Setting | Default | What it does |
|---|---|---|
| `BENI_HOSTNAME` | `beni-local.home.arpa` | Name phones use for the gateway. Used for the TLS certificate, the login cookie and redirects. |
| `BENI_HOST_IP` | `192.168.1.50` | Gateway machine's LAN address, put in the certificate (`make-cert.sh`). |
| `BENI_WEBRTC_HOST` | `192.168.1.50` | Where browsers send live-video (WebRTC) traffic: the gateway machine's LAN IP or name. |
| `BENI_LOGIN_PORT` | `3001` | HTTPS port of the app and login. |
| `BENI_GATEWAY_PORT` | `8770` | Gateway API port on the host, bound to 127.0.0.1 only (used by MCP and checks). |
| `BENI_UID` / `BENI_GID` | `1000` | User the gateway container runs as, so it can read your 0600 pairing and key files. |
| `BENI_SUBNET` / `BENI_PROXY_IP` | `172.27.0.0/24` / `172.27.0.10` | Internal container network. Change only if it clashes. |
| `BENI_PAIR_FILE_HOST` | *(unset)* | Pairing file from the Linux pairing script. Not needed when the Android app onboards Beni. |
| `BENI_ANTHROPIC_KEY_HOST` | *(unset)* | File holding your Claude API key ([how](ai-and-voice.md#add-your-claude-key)). |
| `BENI_GATEWAY_MODE` | `live` | `sim` runs a simulated Beni instead. |

Less common: `BENI_LOGIN_BIND` and `BENI_WEBRTC_BIND` (listen addresses, default all), `BENI_TLS_CERT` /
`BENI_TLS_KEY` (use your own certificate instead of `tls/`), and `BENI_BUILD_CONTEXT` (where the gateway
source is; [app/deploy/README.md](../app/deploy/README.md) covers remote containers).

## Connection to Beni

| Setting | Default | What it does |
|---|---|---|
| `BENI_HOSTS` | `beni.home.arpa,host-192-168-1-50.home.arpa,192.168.1.50` | Beni's names or addresses, tried in order. Also editable in the app: **Settings → App & gateway → Gateway**. |
| `BENI_SN` | placeholder | Beni's serial number. Needed for the gallery, firmware updates, senses and maps (Beni's HTTPS certificate is issued to it). Read it with `openssl s_client -connect <beni-ip>:8084 </dev/null 2>/dev/null \| openssl x509 -noout -subject`. |
| `BENI_PORT` | `9007` | Beni's control port (UDP). |
| `BENI_MEDIA_PORT` | `8084` | Beni's media server (gallery). |
| `BENI_WIFI_PERSIST` | `1` | Once per Beni boot, re-save its Wi-Fi details over the LAN so they survive the next restart. |
| `BENI_MQTT_HOST` | `cn-mqtttest.mondorobotics.com` | Broker name sent to Beni during Wi-Fi provisioning, as the official app does. |
| `BENI_POSE_TAIL` | `1` | Read Beni's own pose and sensing log (senses, maps, navigation). |

## Claude

| Setting | Default | What it does |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | The key itself (checked first). Prefer a key file. |
| `BENI_ANTHROPIC_KEY_FILE` | `/secrets/anthropic.key` | Key file inside the container (Docker mounts `BENI_ANTHROPIC_KEY_HOST` here). |
| `BENI_BRAIN_MODEL` | `claude-opus-5-5` | Claude model id. |
| `BENI_BRAIN_EFFORT` | `low` | `low` · `medium` · `high` · `xhigh` · `max`. Also changeable in the app. |
| `BENI_BRAIN_VOICE` | `bf_emma` | Default voice for replies. |

## Voice

| Setting | Default | What it does |
|---|---|---|
| `BENI_TTS_URL` | `http://stt.home.arpa:8880/v1/audio/speech` | Text-to-speech endpoint (Kokoro-compatible). |
| `BENI_TTS_VOICES_URL` | derived from `BENI_TTS_URL` | Voice list. |
| `BENI_TTS_VOICE` | `af_heart` | Default voice for **Make Beni say…**. |
| `BENI_STT_URL` | `http://stt.home.arpa:8000/v1/audio/transcriptions` | Speech-to-text endpoint (Whisper). |
| `BENI_STT_MODEL` | `Systran/faster-distil-whisper-large-v3` | STT model name. |
| `BENI_KWS_MODEL` | Vosk model in the image | Vosk wake-word model folder. |
| `BENI_OWW_MODELS` | `/data/models/kws` | Folder for Beni's own wake-word models (not included). |

## Sharing with phones

The Android app's away mode needs Beni's pairing and your Claude key on the phone. A signed-in phone fetches
them from the gateway. These are the only API calls that return secrets.

| Setting | Default | What it does |
|---|---|---|
| `BENI_ONBOARD_SHARE` | `1` | Store and share the pairing bundle (pairing private key, Beni's hotspot password, home Wi-Fi). `0` turns it off, and also the Android app's shared pairing. |
| `BENI_SHARE_CLAUDE_KEY` | `1` | Let signed-in phones fetch the Claude key. `0` turns it off (type the key on the phone instead). |

## Advanced

Mostly for running the gateway outside Docker or debugging.

| Setting | Default | What it does |
|---|---|---|
| `BENI_PAIR_FILE` | `~/.config/beni-gateway/pair.json` (Docker: `/secrets/pair.json`) | Pairing file path. |
| `BENI_DATA_DIR` | `~/.local/share/beni-gateway` (Docker: `/data`) | All gateway state. |
| `BENI_GATEWAY_BIND` | `127.0.0.1` (Docker: `0.0.0.0`) | Listen address. |
| `BENI_WEB_DIST` | `app/web/dist` (Docker: `/srv/web`) | Built web app to serve. |
| `BENI_ALLOWED_ORIGINS` | — | Extra origins allowed to make changes (cross-site requests are refused). |
| `BENI_ACCESS_TOKEN` | — | Require this token (cookie `beni_access` or header `x-beni-access`); used by away mode. |
| `BENI_FFMPEG` | `ffmpeg` on the PATH | ffmpeg binary. |
| `BENI_DEBUG`, `BENI_DEBUG_UCP` | — | Transport debug output. |
| `BENI_GATEWAY_URL` | `http://127.0.0.1:8770` | For the MCP server: where the gateway is. |

## Files and secrets

| File | Holds | Keep it |
|---|---|---|
| Pairing file (`pair.json` / `.beni_pair.json`) | Your app identity's **private key** for Beni | `chmod 600`, never commit |
| `anthropic.key` | Your Claude API key | `chmod 600`, never commit |
| `app/deploy/.env` | Settings only (no secrets) | Local |
| `app/deploy/tls/key.pem` | The HTTPS private key | `chmod 600` |
| `app/deploy/authelia/` | Login config, secrets and users | `chmod 600` files |
| `app/deploy/data/` | Gateway state: shared pairing (`onboard.json`), chat log, photos, maps, settings, firmware packages, caches | Back it up if you like your maps |

The repository's `.gitignore` already excludes these.

## Ports

| Port | Where | |
|---|---|---|
| 3001/tcp | gateway host | The app and login (HTTPS, private LAN addresses only) |
| 8555/tcp+udp | gateway host | Live video (WebRTC) |
| 8770/tcp | gateway host, 127.0.0.1 | Gateway API (MCP, checks) |
| 9007/udp | Beni | Control session |
| 8084, 8085, 8080, 8083/tcp | Beni | Media, firmware upload, recording sessions, parameters |

## Security notes

- **LAN only.** nginx accepts only private addresses (10/8, 172.16/12, 192.168/16), and every page and API call
  needs an Authelia login (one factor, rate-limited). For access away from home, use a VPN into your network,
  or the Android app's away mode.
- **Signed-in users can fetch secrets** while sharing is on: the pairing private key and the Claude key (see
  [Sharing with phones](#sharing-with-phones)). Only create logins for people you'd trust with Beni.
- **Destructive commands** (factory reset, formatting, firmware install…) need a typed confirmation, from the
  app and over the API.
- **The gateway never contacts Mondo's cloud.** The telemetry Beni offers for it is logged locally and not
  forwarded. Beni itself may still use the internet if your network allows it.
