# Pairing and provisioning from a Linux host

These scripts pair with Beni over BLE and put it on your Wi-Fi from a Linux machine instead of the Android
app. They are optional: the Android app (`android/`) does the same from a phone.

| Script | What it does |
|---|---|
| `beni_secure_pair.py` | BLE secure pairing ([`docs/secure_ble_pairing.md`](../../docs/secure_ble_pairing.md)). Writes the pairing identity (`.beni_pair.json`, which is the gateway's `pair.json`) and Beni's hotspot credentials (`.beni_ap.json`). |
| `beni_join_ap.sh` | Joins Beni's hotspot on a spare Wi-Fi adapter (NetworkManager, in-memory profile, never the default route). |
| `beni_ap_session.py` | Talks to Beni over its hotspot (UCP + zenoh + the secure session) and provisions your Wi-Fi network. Run it with no arguments for an offline self-test. |
| `beni_keeper.sh` + `systemd/` | Optional timer that puts Beni back on your Wi-Fi when it boots into its hotspot. |
| `genvectors.py`, `genvectors_ap.py` | Regenerate the byte-exact test vectors the Android port is checked against. |
| `obj2json.py` | Rebuilds the 3D view's model file from an [Open-Beni](https://github.com/Mondo-Robotics/Open-Beni) checkout ([details](../../app/web/public/beni/README.md)). |

All state lives in `$BENI_DIR` (default `~/beni`), and the secrets in it are written 0600. Never commit them.
The scripts use the gateway's secure-session module (`app/gateway/beni/secure_session.py`), so run them
from a checkout of this repository, or copy that module next to them as `beni_secure_session.py`.

## Requirements

- Python 3.10+ with `cryptography`, plus `bleak` for the BLE pairing: `pip install bleak cryptography`.
- BlueZ and a Bluetooth adapter for pairing; NetworkManager and a second Wi-Fi adapter (a USB dongle is fine)
  for joining Beni's hotspot without dropping your own connection. `beni_join_ap.sh` uses `sudo -n nmcli`,
  so allow that for your user or run it as root.

## First-time setup

```sh
# 1. Pair (first time: press and hold Beni's power button for 2-3 s when it says "pending")
python3 scripts/beni/beni_secure_pair.py hci0

# 2. Join Beni's hotspot on the spare adapter (wlan1 here)
scripts/beni/beni_join_ap.sh up wlan1

# 3. Provision your Wi-Fi. Credentials file (0600): {"ssid": "...", "psk": "...", "security": "wpa2"}.
#    Use WPA2 even on a WPA2/WPA3 network: WPA3 fails on Beni. --mqtt takes a bare broker hostname.
python3 scripts/beni/beni_ap_session.py live --creds ~/beni/.home_wifi.json \
    --mqtt cn-mqtttest.mondorobotics.com --yes

# 4. Leave the hotspot; Beni joins your network
scripts/beni/beni_join_ap.sh down wlan1

# 5. Give the gateway its pairing identity
install -d -m 700 ~/.config/beni-gateway
install -m 600 ~/beni/.beni_pair.json ~/.config/beni-gateway/pair.json
```

Read-only checks over the hotspot: `beni_ap_session.py live --only-session` (secure session only) and
`beni_ap_session.py live --diag` (last provisioning result and the network Beni has saved; the passphrase is
never printed).

## Keeping Beni on your Wi-Fi

Beni boots into its own hotspot after a power cycle. `beni_keeper.sh` checks every minute: if Beni doesn't
answer on your LAN but its hotspot is visible, it joins the hotspot, re-provisions Beni with the network Beni
itself saved (`--recent`, with `.home_wifi.json` as the fallback) and leaves again. Set `BENI_IP` in
`~/beni/keeper.env`, set `ExecStart` in `systemd/beni-keeper.service` to your checkout, then install the
units as described at the top of that file.
