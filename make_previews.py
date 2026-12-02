"""P0 gate helper: render a .prn + preview PNG per template using TEST dimensions.

Test dimensions (4 x 2 in) are NOT the real label size; they only exercise the
engine. The logo is a synthetic stand-in generated here, not a real logo.
"""
from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

from PIL import Image, ImageDraw

from config import load_config
from logo_tool import png_to_bitmap
from preview import render_preview
from standard_templates import TEMPLATES
from tspl import build_job

SAMPLES = {
    "device": {"panel_name": "LP-1A", "device_name": "MCC-4 Main Breaker", "device_type": "Circuit Breaker 800A"},
    "binder": {"company": "Acme Industrial Corp", "city": "Cleveland, OH",
               "project_number": "24-1187", "panel_number": "MCC-4"},
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    stand_in = out / "standin_logo.png"
    im = Image.new("RGB", (400, 140), "white")
    ImageDraw.Draw(im).rectangle((4, 4, 395, 135), outline="black", width=8)
    ImageDraw.Draw(im).text((150, 60), "LOGO (stand-in)", fill="black")
    im.save(stand_in)

    cfg = dataclasses.replace(
        load_config(Path(__file__).with_name("config.yaml")),
        label_width_in=4.0, label_height_in=2.0,
        logo_mode="inline", barcode_enabled=True,
    )
    logo = png_to_bitmap(stand_in, 400)
    for name, tpl in TEMPLATES.items():
        job = build_job(tpl, SAMPLES[name], cfg, logo=logo)
        (out / f"{name}.prn").write_bytes(job.to_bytes())
        render_preview(job, cfg).save(out / f"{name}.png")
        print(name, "ok", job.warnings or "")


if __name__ == "__main__":
    main()
