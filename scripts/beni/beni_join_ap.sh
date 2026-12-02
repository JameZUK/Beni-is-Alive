#!/usr/bin/env bash
# beni_join_ap.sh — join Beni's own SoftAP (Beni-<SN>, WPA2/WPA3, 192.168.7.1) on a SPARE Wi-Fi adapter
# (e.g. a USB dongle) without disturbing the host's normal network connection.
#
# - SSID/password come from $BENI_DIR/.beni_ap.json (written by beni_secure_pair.py); the password is
#   passed to NetworkManager via a 0600 passwd-file, never on argv, never printed.
# - Needs NetworkManager and passwordless `sudo nmcli` for the user running it (or run it as root).
# - The NM profile is IN-MEMORY (save no): nothing written to /etc, gone on NM restart or `down`.
# - never-default + ignore-auto-dns: only the 192.168.7.0/24 link route is added.
#
# Usage: beni_join_ap.sh up [IFACE] [sae|wpa-psk] | down [IFACE] | status [IFACE]
#        IFACE defaults to $BENI_AP_IFACE, else wlan1.
set -euo pipefail
ACTION=${1:-status}
IFACE=${2:-${BENI_AP_IFACE:-wlan1}}
KM=${3:-sae}
CON=beni-ap
BENI_DIR=${BENI_DIR:-$HOME/beni}
AP_JSON=${AP_JSON:-$BENI_DIR/.beni_ap.json}
NM=(sudo -n nmcli)

field() { python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$AP_JSON" "$1"; }

case "$ACTION" in
up)
    SSID=$(field ssid)
    "${NM[@]}" connection delete "$CON" >/dev/null 2>&1 || true
    "${NM[@]}" connection add save no type wifi ifname "$IFACE" con-name "$CON" ssid "$SSID" \
        connection.autoconnect no 802-11-wireless.mode infrastructure \
        802-11-wireless.cloned-mac-address permanent \
        wifi-sec.key-mgmt "$KM" \
        ipv4.method auto ipv4.never-default yes ipv4.ignore-auto-dns yes \
        ipv6.method disabled >/dev/null
    PW=$(mktemp "$BENI_DIR/.pwfile.XXXXXX"); chmod 600 "$PW"
    trap 'rm -f "$PW"' EXIT
    python3 -I -c 'import json,sys; print("802-11-wireless-security.psk:" + json.load(open(sys.argv[1]))["password"])' \
        "$AP_JSON" > "$PW"
    sudo -n nmcli --wait 45 connection up "$CON" ifname "$IFACE" passwd-file "$PW"
    ;;
down)
    "${NM[@]}" connection down "$CON" 2>/dev/null || true
    "${NM[@]}" connection delete "$CON" 2>/dev/null || true
    ;;
status) ;;
*) echo "usage: $0 up [IFACE] [sae|wpa-psk] | down | status" >&2; exit 2 ;;
esac

echo "--- $IFACE"; ip -br addr show "$IFACE" || true
echo "--- default route (must stay on the uplink)"; ip route show default
echo "--- 192.168.7.0/24 routes"; ip route show | grep -E "^192\.168\.7\." || echo "(none)"
