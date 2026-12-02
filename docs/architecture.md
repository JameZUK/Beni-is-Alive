# How it works

```mermaid
flowchart LR
  subgraph you["Your devices"]
    pwa["Web app (PWA)<br/>browser or Android app"]
    mcp["Claude Code / MCP client"]
  end
  subgraph host["Gateway host (Docker)"]
    nginx["nginx<br/>HTTPS :3001, LAN only"]
    auth["Authelia<br/>login"]
    gw["Gateway<br/>Python, :8770"]
    rtc["go2rtc<br/>WebRTC :8555"]
  end
  subgraph beni["Beni"]
    ctl["control session<br/>UDP 9007"]
    media["media and firmware<br/>HTTPS 8084 / 8085"]
  end
  claude["Claude API"]
  speech["Speech server<br/>TTS + STT"]

  pwa -- "HTTPS + WebSocket" --> nginx
  nginx -- "forward auth" --> auth
  nginx --> gw
  pwa -- "live video" --> rtc
  rtc --> gw
  mcp --> gw
  gw -- "encrypted session" --> ctl
  gw --> media
  gw -. "optional" .-> claude
  gw -. "optional" .-> speech
```

## The parts

| Part | Where | What it does |
|---|---|---|
| **Gateway** | [`app/gateway`](../app/gateway) | Holds the one session Beni allows and turns it into a REST + WebSocket API ([api_contract.md](api_contract.md)). Also runs the brain, voice, senses, maps and navigation, gallery and firmware, and serves the web app. Python (FastAPI). |
| **Web app** | [`app/web`](../app/web) | The installable app ([guide](web-app.md)). React + TypeScript; talks only to the gateway. |
| **Android app** | [`android`](../android) | The web app in a native shell, plus Bluetooth onboarding and away mode, which runs the gateway's Python on the phone ([guide](android-app.md)). |
| **Deployment** | [`app/deploy`](../app/deploy) | Docker Compose: the gateway, **Authelia** (login), **nginx** (HTTPS, LAN only) and **go2rtc** (WebRTC live video). |
| **Linux tools** | [`scripts/beni`](../scripts/beni) | Pairing, Wi-Fi provisioning and the keeper, without a phone. |

## Talking to Beni

Beni has no open API. Everything here was worked out for interoperability, and the [protocol notes](README.md#protocol-reference)
document it.

1. **Pairing (Bluetooth, once).** Your device and Beni exchange X25519 keys, approved by a press of Beni's power
   button. The result is a pairing identity: a private key that stays with you. No account or cloud is
   involved. [secure_ble_pairing.md](secure_ble_pairing.md)
2. **Wi-Fi provisioning.** Over Beni's own hotspot, the same secure session carries the commands that give Beni
   your Wi-Fi details.
3. **The control session (UDP 9007).** A reliable UDP layer (UCP), Mondo's zenoh framing, a zenoh-pico session,
   an encrypted channel (HKDF-derived AES-256-GCM keys) and, inside it, protobuf commands such as
   `camera/record` or `tracking/ctrl`. [transport_lan.md](transport_lan.md) · [proto_wire.md](proto_wire.md)
4. **Commands and their meaning.** A registry of every command, its fields and what their values mean, rebuilt
   from the official app's code. [command_catalog.md](command_catalog.md) ·
   [beni_commands.md](beni_commands.md) · [command_semantics.md](command_semantics.md)
5. **Video and audio** ride the same session as separate substreams. The gateway turns HEVC video into WebRTC
   (through go2rtc), MP4 and MJPEG, and audio into two-way talkback.
6. **Media and firmware** use Beni's own HTTPS servers, which present a certificate for its serial number,
   issued by Mondo's local certificate authority (the one public certificate shipped here).

Beni allows one app session at a time: run one gateway per Beni. If the official app connects over
Bluetooth, the gateway steps aside.

## Where state lives

All gateway state is in its data folder (`app/deploy/data` with Docker): the shared pairing, brain chat log and
photos, maps and places, settings, firmware packages and caches. Nothing is stored in the browser except
display preferences.

## Privacy

- **Mondo's cloud is never contacted by the gateway.** The telemetry Beni offers for it is acknowledged, logged
  locally and dropped.
- **Claude (optional)** receives what you say or type, photos Beni takes for it and the status it reads.
- **The speech server (optional)** is yours, on your network.
- **The web app loads nothing from the internet**, except the *experimental* Body control, which downloads
  MediaPipe from public CDNs when you open it.
