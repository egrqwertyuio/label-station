# Label Station

Raspberry Pi appliance: SoftAP + Flask form -> raw TSPL2 over USB to a HellermannTyton TT230SM. Build in phases P0-P4 (see spec); stop at each gate.

## Invariants
1. No printer driver / no CUPS: generate TSPL2, write bytes to the device node (pyusb only as fallback).
2. Offline island: no internet, NTP, CDN or cloud anywhere.
3. Mock-first: every print path supports mock mode (.prn + PNG preview); hardware is the last step.
4. Root FS may be read-only: runtime writes go only to `writable_dir` (default `/run/labelstation`), never the app dir.
5. `tspl.py` is pure (template, values, config -> bytes); transport lives only in `printer.py`.
6. All hardware-dependent unknowns live in `config.yaml`, marked `CONFIRM`; no geometry magic numbers in code.
7. Output language is TSPL2 only (not ESC/POS, PCL, ZPL). Comment every TSPL2 command emitted.
8. **No placeholder prints.** If label W×H is the PLACEHOLDER sentinel or any geometry is missing/non-positive, refuse all print AND preview with a clear error. If dpi_confirmed is false, allow operation but show a persistent "DPI unverified" warning in the UI. A guessed scale never silently reaches a label.

## Commands
- Tests: `py -m pytest -q` (Windows dev) / `python3 -m pytest -q` (Pi)
- Preview gate: `py make_previews.py --out preview_out`
