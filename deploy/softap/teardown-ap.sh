#!/usr/bin/env bash
# Undo setup-ap.sh: remove the access point and let wlan0 rejoin the temporary setup WiFi.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "ERROR: run with sudo"; exit 1; }
nmcli con down LabelStation-AP >/dev/null 2>&1 || true
nmcli con delete LabelStation-AP >/dev/null 2>&1 || true
rm -f /etc/NetworkManager/dnsmasq-shared.d/labelstation.conf
nmcli con modify setup-wifi connection.autoconnect yes >/dev/null 2>&1 || true
echo "Access point removed; wlan0 will rejoin 'setup-wifi' when its hotspot is on."
