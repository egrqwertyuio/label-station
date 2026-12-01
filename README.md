# Label Station

A small web appliance that prints labels on a **TSC-style TSPL2 thermal printer** (developed against a
HellermannTyton TT230SM) from a Raspberry Pi. People join the Pi's own Wi-Fi network, open a web page on a
phone or laptop, fill in a form (or upload a spreadsheet) and the labels print. No printer driver, no CUPS,
no internet: the app builds raw TSPL2 and writes it straight to the USB device node.

## Features

- **Print one label** from a form with a live preview rendered by the same engine that prints.
- **Batch printing** from `.xlsx` / `.csv`: column mapping, per-row review (errors, duplicates, text that had
  to shrink), background printing with printer-status polling, resume after a printer fault, CSV report.
- **Label Designer**: design a label of any size in the browser (text in several fonts, pictures, QR codes
  with `{field}` placeholders), save it as a small template file **on your own computer** and load it into
  the station when you need it. The station never writes the template to disk (the SD card can stay read-only);
  it is held in memory until the service restarts. Custom templates work with the form and with batch printing.
- **Offline island**: no CDN, no NTP, no cloud. Fonts, the QR encoder and all assets are bundled.
- **Mock mode** (`MOCK=1`): nothing touches the printer; `.prn` and `.png` files are written instead.

## Layout

| File | Role |
| --- | --- |
| `tspl.py` | Pure engine: template + values + config -> TSPL2 bytes (no I/O) |
| `printer.py` | Transport only: write bytes to the device node (pyusb fallback) |
| `templates_def.py` | The two built-in labels (device, binder) as data |
| `custom_templates.py` | Validates uploaded template files into the same `Template` objects |
| `qr_tool.py`, `vendor/segno` | QR codes drawn as bitmaps (bundled pure-Python encoder, BSD licence) |
| `textraster.py`, `logo_tool.py` | TrueType text and pictures rendered to 1-bit bitmaps |
| `app.py`, `batch.py`, `sheets.py` | Flask web app, batch runner, spreadsheet reading |
| `config.example.yaml` | All hardware-dependent settings (copy to `config.yaml`) |

Text, pictures and QR codes are sent as bitmaps, so what the preview shows is what prints.

## Quick start (development, no printer)

    pip install -r requirements.txt
    cp config.example.yaml config.yaml      # set label_width_in / label_height_in
    MOCK=1 PORT=8080 python app.py          # http://localhost:8080
    python -m pytest -q

On Windows PowerShell use `$env:MOCK=1; $env:PORT=8080; py app.py`.

See [README_PI.md](README_PI.md) for installing on a Raspberry Pi.

## Template file format

A template is JSON: `format: "labelstation-template"`, `version: 1`, `title`, `width_mm`, `height_mm`,
`fields` (name, label, required) and `elements`: `text` (font, size in pt, box width, alignment, one or two
lines), `qr` (content with `{field}` placeholders, size, error correction, optional URL-encoding of field
values) and `image` (embedded PNG/JPEG, width, optional halftone). Files are validated strictly on load; see
`custom_templates.py` for the limits.

## Security notes

- There are no user accounts: anyone who can join the station's network can print and see loaded templates.
  Protect the access point with a strong `ap_password`.
- Put the password only in `config.yaml` (git-ignored), never in the repository.
- Uploaded spreadsheets and template files are treated as untrusted input (size and row limits, zip-expansion
  limit, strict validation, no formula injection in the CSV report, no format-string access in templates).

## Licence

No licence has been chosen yet. Bundled third-party components keep their own licences: `vendor/segno`
(BSD), the DejaVu fonts and Liberation Sans (see `assets/fonts`).
