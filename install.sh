#!/usr/bin/env bash
# Run ONCE on the Pi over SSH:   sudo bash /boot/firmware/labelstation/install.sh
# Safe to re-run. Needs internet (the temporary setup WiFi) for apt.
# Installs dependencies and the app; does NOT enable the service or the access point.
# Then:  sudo systemctl enable --now labelstation   and   sudo bash /opt/labelstation/deploy/softap/setup-ap.sh
set -euo pipefail

SRC=/boot/firmware/labelstation
DEST=/opt/labelstation
APP_USER="${SUDO_USER:-pi}"

[[ $EUID -eq 0 ]] || { echo "ERROR: run with sudo"; exit 1; }
[[ -d $SRC ]] || { echo "ERROR: $SRC not found (is the boot partition mounted?)"; exit 1; }
id "$APP_USER" >/dev/null 2>&1 || { echo "ERROR: user $APP_USER does not exist"; exit 1; }

if python3 -c "import yaml, PIL, usb, flask, waitress" 2>/dev/null; then
  echo "==> python deps already present, skipping apt"
else
  echo "==> apt: system packages (no pip; Pillow from apt needs no compiler)"
  apt-get update
  apt-get install -y python3-yaml python3-pil python3-usb python3-flask python3-waitress
fi

echo "==> copy $SRC -> $DEST"
mkdir -p "$DEST"
if [[ -f $DEST/config.yaml ]]; then
  cp "$DEST/config.yaml" /tmp/config.yaml.keep   # keep Pi-side edits across re-runs
fi
cp -r "$SRC"/. "$DEST"/
if [[ -f /tmp/config.yaml.keep ]]; then
  mv /tmp/config.yaml.keep "$DEST/config.yaml"
  echo "    kept existing $DEST/config.yaml (new default is the one on the boot partition)"
fi
# FAT has no exec bit and Windows may have added CRLFs
find "$DEST" -type f \( -name '*.sh' -o -name '*.py' -o -name '*.yaml' -o -name '*.service' -o -name '*.conf' -o -name '*.txt' \) \
  -exec sed -i 's/\r$//' {} +
chmod +x "$DEST"/install.sh "$DEST"/print_label.py 2>/dev/null || true

echo "==> persistent dir for layouts (NOT tmpfs): /var/lib/labelstation"
install -d -o "$APP_USER" -g "$APP_USER" /var/lib/labelstation

echo "==> tmpfs runtime dir /run/labelstation (recreated every boot)"
cat > /etc/tmpfiles.d/labelstation.conf <<EOF
d /run/labelstation 0775 $APP_USER lp -
EOF
systemd-tmpfiles --create /etc/tmpfiles.d/labelstation.conf

echo "==> USB printer access: usblp module + lp group"
modprobe usblp 2>/dev/null || echo "    WARNING: usblp module not available; pyusb fallback will be used"
echo usblp > /etc/modules-load.d/usblp.conf
usermod -aG lp "$APP_USER"
cat > /etc/udev/rules.d/99-labelstation-usb.rules <<'EOF'
# raw USB access (pyusb fallback) for printer-class devices, group lp
SUBSYSTEM=="usb", ENV{ID_USB_INTERFACES}=="*:0701*:*", GROUP="lp", MODE="0660"
EOF
udevadm control --reload-rules

echo "==> systemd unit installed but not enabled yet"
sed "s/@APP_USER@/$APP_USER/" "$DEST/deploy/labelstation.service" > /etc/systemd/system/labelstation.service
systemctl daemon-reload
systemctl disable labelstation.service 2>/dev/null || true

echo "==> SoftAP: set ap_password in $DEST/config.yaml, then run deploy/softap/setup-ap.sh (NetworkManager AP, no hostapd)"

python3 -c "import yaml, PIL, usb, flask, waitress; print('imports ok')"

cat <<EOF

==================== INSTALL DONE ====================
Log out and back in (or reboot) so the new 'lp' group applies to $APP_USER.

1) Mock test (no printer needed):
   cd $DEST
   python3 print_label.py --template device --mock --out /run/labelstation \\
       --set panel_name=LP-1A --set device_name="Main Brkr" --set device_type="Breaker 800A"
   python3 print_label.py --template binder --mock --out /run/labelstation \\
       --set company="Acme Corp" --set city="Cincinnati, OH" \\
       --set project_number=24-1187 --set panel_number=MCC-4
   ls /run/labelstation

2) Plug in the printer, power it on, then check:   ls -l /dev/usb/lp0
   (if missing: dmesg | tail -20   - the pyusb fallback is used automatically)

3) Real test:
   python3 print_label.py --template device \\
       --set panel_name=LP-1A --set device_name="Main Brkr" --set device_type="Breaker 800A"
   python3 print_label.py --template binder \\
       --set company="Acme Corp" --set city="Cincinnati, OH" \\
       --set project_number=24-1187 --set panel_number=MCC-4

Config: sudo nano $DEST/config.yaml   (label size, dpi, direction, density)
EOF
