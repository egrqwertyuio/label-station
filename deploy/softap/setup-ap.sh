#!/usr/bin/env bash
# Make wlan0 the label station's WiFi access point (NetworkManager "shared" mode:
# NetworkManager runs the AP and the DHCP/DNS server itself; no hostapd/dnsmasq service).
# Usage: sudo bash setup-ap.sh        (reads ap_ssid / ap_password from config.yaml)
# Undo:  sudo bash teardown-ap.sh
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/labelstation}"
CFG="$APP_DIR/config.yaml"
CON="LabelStation-AP"
IP="192.168.4.1"

[[ $EUID -eq 0 ]] || { echo "ERROR: run with sudo"; exit 1; }
[[ -f $CFG ]] || { echo "ERROR: $CFG not found"; exit 1; }

cfgval() { python3 -c "import sys, yaml; print((yaml.safe_load(open('$CFG')) or {}).get(sys.argv[1], '') or '')" "$1"; }
SSID="$(cfgval ap_ssid)"
PASS="$(cfgval ap_password)"

[[ -n $SSID && ${#SSID} -le 32 ]] || { echo "ERROR: ap_ssid must be 1-32 characters"; exit 1; }
if [[ ${#PASS} -lt 8 || ${#PASS} -gt 63 ]]; then
  echo "ERROR: ap_password in $CFG must be 8-63 characters."
  echo "       (An open network would let anyone nearby print labels.)"
  exit 1
fi

echo "==> creating access point '$SSID' on wlan0 ($IP)"
nmcli con delete "$CON" >/dev/null 2>&1 || true
nmcli con add type wifi ifname wlan0 con-name "$CON" autoconnect yes ssid "$SSID" \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
  wifi-sec.psk "$PASS" \
  ipv4.method shared ipv4.addresses "$IP/24" ipv6.method disabled \
  connection.autoconnect-priority 100 >/dev/null

# wlan0 cannot be the AP and a client at once: stop the temporary setup WiFi auto-joining.
nmcli con modify setup-wifi connection.autoconnect no >/dev/null 2>&1 || true

# Every name resolves to the Pi, so a phone's "is there internet?" probe lands on the label
# page and the phone offers to open it (captive portal behaviour; see app.py).
install -d /etc/NetworkManager/dnsmasq-shared.d
cat > /etc/NetworkManager/dnsmasq-shared.d/labelstation.conf <<DNS
address=/#/$IP
DNS

nmcli con up "$CON"
sleep 2
echo "==> status"
nmcli -t -f GENERAL.STATE con show "$CON" | head -1
ip -4 -br addr show wlan0
echo "Join WiFi '$SSID' and open http://$IP/"
