"""PNG -> 1-bit printer bitmap (Pillow).

TSPL2 ``BITMAP`` data: one bit per dot, rows padded to whole bytes, MSB first,
and **bit value 0 = black (printed), 1 = white**. Pillow's mode "1" ``tobytes()``
already packs this way with 1 = white, so no inversion is needed.
# CONFIRM on hardware: if the first logo prints inverted, flip INVERT below.

For ``logo_mode: flash`` use ``python logo_tool.py logo.png out.bmp --width-mm 35
--dpi 300`` and download out.bmp to the printer (``DOWNLOAD "LOGO.BMP",...``).
"""
from __future__ import annotations

import argparse
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image

INVERT = False


class LogoError(RuntimeError):
    """Logo file missing or unusable."""


@dataclass(frozen=True)
class LogoBitmap:
    width_bytes: int
    height: int
    data: bytes

    @property
    def width_dots(self) -> int:
        return self.width_bytes * 8


def _to_1bit(src: Image.Image, width_dots: int, dither: bool = False) -> Image.Image:
    """Flatten onto white, scale to width (rounded up to a multiple of 8), reduce to 1 bit."""
    rgba = src.convert("RGBA")
    flat = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    flat.alpha_composite(rgba)
    width = max(8, -(-width_dots // 8) * 8)
    height = max(1, round(flat.height * width / flat.width))
    gray = flat.convert("L").resize((width, height), Image.LANCZOS)
    if dither:
        return gray.convert("1")   # Floyd-Steinberg halftone
    return gray.point(lambda p: 255 if p >= 128 else 0).convert("1")


def png_to_image(path: str | Path, width_dots: int) -> Image.Image:
    """Load a logo file and reduce it to a 1-bit image width_dots wide (hard threshold)."""
    try:
        src = Image.open(path)
        src.load()
    except OSError as exc:
        raise LogoError(f"Cannot read logo {str(path)!r}: {exc}") from exc
    return _to_1bit(src, width_dots)


@lru_cache(maxsize=16)
def image_bytes_to_bitmap(data: bytes, width_dots: int, dither: bool = False) -> LogoBitmap:
    """Same for picture bytes held in memory (custom-template images); cached for batches."""
    try:
        src = Image.open(io.BytesIO(data))
        src.load()
    except Exception as exc:   # Pillow raises many types for damaged files
        raise LogoError(f"Cannot read the embedded image: {exc}") from exc
    img = _to_1bit(src, width_dots, dither)
    return LogoBitmap(width_bytes=img.width // 8, height=img.height, data=img.tobytes())


def png_to_bitmap(path: str | Path, width_dots: int) -> LogoBitmap:
    img = png_to_image(path, width_dots)
    data = img.tobytes()
    if INVERT:
        data = bytes(b ^ 0xFF for b in data)
    return LogoBitmap(width_bytes=img.width // 8, height=img.height, data=data)


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert a PNG to a 1-bit BMP for printer flash")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--width-mm", type=float, required=True)
    ap.add_argument("--dpi", type=int, required=True)
    a = ap.parse_args()
    png_to_image(a.src, round(a.width_mm * a.dpi / 25.4)).save(a.dst, format="BMP")


if __name__ == "__main__":
    main()
