# Raspberry Pi setup

This is a generic outline of how the station is installed. Adjust names to your own setup.

1. Flash Raspberry Pi OS (Lite is enough) and set a hostname, a user and SSH access. Give the Pi a
   temporary internet connection **only for installation**; the finished station runs offline.
2. Copy this project to the Pi (for example to `/boot/firmware/labelstation` or with `scp`), then run once:

       sudo bash install.sh

   It installs the Python dependencies from apt and copies the app to `/opt/labelstation`. It does not
   enable the service or the access point. A re-run keeps an existing `config.yaml`.
3. Create the settings file and edit it (needs `sudo`):

       sudo cp /opt/labelstation/config.example.yaml /opt/labelstation/config.yaml
       sudo nano /opt/labelstation/config.yaml

   Set the label size in inches, `dpi`, `ap_ssid` and `ap_password` (8-63 characters). Keep `config.yaml`
   out of version control: it holds the password.
4. Try it without a printer (writes a `.prn` and a `.png` preview, nothing is printed):

       cd /opt/labelstation
       python3 print_label.py --template device --mock --out /run/labelstation \
           --set panel_name=LP-1A --set device_name="Main Brkr" --set device_type="Breaker 800A"

5. Plug in the printer over USB; the device node `/dev/usb/lp0` should appear. Print one label:

       python3 print_label.py --template binder --set company="Example Co" \
           --set city="Springfield" --set project_number=24-0001 --set panel_number=MCC-4

6. Enable the service and the access point:

       sudo systemctl enable --now labelstation
       sudo bash /opt/labelstation/deploy/softap/setup-ap.sh

   Phones and laptops join the access point (default address `192.168.4.1`) and open it in a browser.

Updating: copy the new files over `/opt/labelstation` (leave the Pi's own `config.yaml` alone) and run
`sudo systemctl restart labelstation`.

If labels feed or print wrongly, check `label_width_in`, `label_height_in`, `direction` and
`x_offset_dots` in `config.yaml`; every hardware-dependent value lives there.
