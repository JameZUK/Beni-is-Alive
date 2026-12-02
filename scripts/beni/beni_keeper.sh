#!/usr/bin/env bash
# beni_keeper.sh — keep Beni on your home Wi-Fi. Runs every minute from a systemd user timer
# (systemd/beni-keeper.*) on a Linux host on your LAN that has a spare Wi-Fi adapter.
#
# Why: after a power cycle Beni comes back as its own hotspot (Beni-<SN>) instead of rejoining your network,
# even though wifi_provision_result says success and wifi_scan lists it as Beni's saved network (2026-11-17).
#
#   1. Beni answers on the LAN                -> nothing to do (the common case; one ping).
#   2. Not on the LAN, its hotspot is visible -> join the hotspot on the spare adapter, log diagnostics
#      (why it fell back: provision result, whether the saved network survived), re-provision it
#      (WPA2, the proven path), leave the hotspot, confirm Beni is back on the LAN.
#   3. Neither (off, asleep, away)            -> nothing.
# After a failed heal it waits BACKOFF_MIN minutes before trying again.
#
# Setup: pair once with beni_secure_pair.py (writes $BENI_DIR/.beni_pair.json and .beni_ap.json), then put
# BENI_IP=<Beni's LAN address> in $BENI_DIR/keeper.env (read by the systemd unit). Optional fallback
# credentials: $BENI_DIR/.home_wifi.json = {"ssid": ..., "psk": ..., "security": "wpa2"} (0600).
# (No python3 -I, so cryptography can come from the user site-packages.)
# Secrets: neither the Wi-Fi passphrase nor the hotspot password is printed. Logs: journalctl --user -u beni-keeper
#
#   beni_keeper.sh            one check (what the timer runs)
#   beni_keeper.sh --force    heal even if Beni answers on the LAN (only if its hotspot is up)
set -euo pipefail
DIR=${BENI_DIR:-$HOME/beni}                 # pairing + state files
HERE=$(dirname "$(readlink -f "$0")")       # the other scripts (this directory of the repository)
BENI_IP=${BENI_IP:?set BENI_IP to the LAN address of Beni}
# Spare Wi-Fi adapter used to join Beni's AP. Auto-detected as the Wi-Fi device that is NOT the uplink
# (the one holding the default route), so a USB re-enumeration renaming it (e.g. wlx... <-> wlan0) can't
# silently stop healing. Override with BENI_AP_IFACE.
PRIMARY_IF=$(ip -4 route show default 2>/dev/null | awk '/default/{print $5; exit}')
IFACE=${BENI_AP_IFACE:-$(nmcli -t -f DEVICE,TYPE device 2>/dev/null | awk -F: -v p="$PRIMARY_IF" '$2=="wifi" && $1!=p {print $1; exit}')}
IFACE=${IFACE:-wlan0}
# The app sends a BARE broker hostname (validator 0x7029bc in the app). Beni uses
# cn-mqtttest.mondorobotics.com (seen in its DNS lookups at boot, 2026-11-17).
MQTT=${BENI_MQTT:-cn-mqtttest.mondorobotics.com}
BACKOFF_MIN=${BENI_BACKOFF_MIN:-10}
FAIL_MARK=$DIR/.keeper_failed_at
FORCE=${1:-}

exec 9>"$DIR/.keeper.lock"
flock -n 9 || exit 0                       # a heal is already running

log() { echo "beni-keeper: $*"; }
on_lan() { ping -c 3 -W 1 -q "$BENI_IP" >/dev/null 2>&1; }

if [ "$FORCE" != "--force" ] && on_lan; then
    rm -f "$FAIL_MARK"; exit 0
fi

if [ -f "$FAIL_MARK" ] && [ "$FORCE" != "--force" ]; then
    age=$(( $(date +%s) - $(stat -c %Y "$FAIL_MARK") ))
    [ "$age" -lt $(( BACKOFF_MIN * 60 )) ] && exit 0
fi

AP_SSID=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["ssid"])' "$DIR/.beni_ap.json")
if ! sudo -n nmcli -t -f SSID dev wifi list ifname "$IFACE" --rescan yes 2>/dev/null | grep -qxF "$AP_SSID"; then
    exit 0                                 # Beni is off / asleep / out of range: nothing we can do
fi

log "Beni is not on the LAN ($BENI_IP) and its hotspot $AP_SSID is up: healing"
cleanup() { "$HERE/beni_join_ap.sh" down "$IFACE" >/dev/null 2>&1 || true; }
trap cleanup EXIT
if ! "$HERE/beni_join_ap.sh" up "$IFACE" sae >/dev/null 2>&1; then
    log "could not join $AP_SSID on $IFACE"; touch "$FAIL_MARK"; exit 1
fi

cd "$DIR"
# --recent: reconnect with the network Beni itself saved (the official app's "recent Wi-Fi" flow); the
# credentials file is only a fallback for a Beni that lost its passphrase.
CREDS=()
[ -f "$DIR/.home_wifi.json" ] && CREDS=(--creds "$DIR/.home_wifi.json")
python3 "$HERE/beni_ap_session.py" live --pair "$DIR/.beni_pair.json" --diag --recent "${CREDS[@]}" --mqtt "$MQTT" --yes 2>&1 |
    grep -E "^diag |using Beni|falling back|no saved|wifi_connect |wifi_provision_(start|commit) |provisioning |secure session not READY|uuid=" |
    sed 's/^/  /' || true
cleanup; trap - EXIT

for i in $(seq 1 60); do
    if ping -c 1 -W 1 -q "$BENI_IP" >/dev/null 2>&1; then
        log "Beni is back on the LAN after ${i} s"; rm -f "$FAIL_MARK"; exit 0
    fi
    sleep 1
done
log "Beni did not come back on the LAN within 60 s; next attempt in $BACKOFF_MIN min"
touch "$FAIL_MARK"; exit 1
