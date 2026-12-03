# Documentation

## Getting started

| | |
|---|---|
| [Quick start](quick-start.md) | From unboxed Beni to driving it from your phone |
| [Troubleshooting](troubleshooting.md) | Common problems and fixes |

## Using Beni

| | |
|---|---|
| [Features](features.md) | Everything it can do, by area |
| [The web app](web-app.md) | Every screen, tab by tab |
| [Screenshots](screenshots.md) | The web app on phone, tablet and computer, and the Android app |
| [The Android app](android-app.md) | Onboarding, one-tap reconnect, away mode |
| [Claude and voice](ai-and-voice.md) | Add a Claude key, a TTS/STT server and the wake word |

## Running it

| | |
|---|---|
| [Configuration](configuration.md) | Every setting, file and port, plus security notes |
| [How it works](architecture.md) | The parts, how they talk to Beni, privacy |
| [Deployment details](../app/deploy/README.md) | Docker Compose, certificates, logins, remote containers |
| [Linux pairing tools](../scripts/beni/README.md) | Pair and provision Beni without a phone; the keeper |

## For developers

| | |
|---|---|
| [Web app](../app/web/README.md) | Build, mock mode, code layout |
| [Android app](../android/README.md) | Build, away mode internals, the onboarding protocol port |
| [API contract](api_contract.md) | The gateway's REST + WebSocket API |

## Protocol reference

How Beni talks, worked out for interoperability.

| | |
|---|---|
| [Secure BLE pairing](secure_ble_pairing.md) | The Bluetooth handshake and key schedule |
| [LAN transport](transport_lan.md) | UCP, zenoh framing and the session |
| [Protobuf wire format](proto_wire.md) | Message encoding |
| [Command catalog](command_catalog.md) · [command list](beni_commands.md) | Every command and topic |
| [Command semantics](command_semantics.md) | What the field values mean |
| [Schema extraction](schema_extraction.md) | How the command registry was rebuilt |
| [Live zenoh key expressions](zenoh_keyexprs_live.txt) | Topics seen on a real Beni |
