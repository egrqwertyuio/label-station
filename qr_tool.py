"""QR code -> 1-bit printer bitmap (pure; uses the bundled segno encoder in ./vendor).

The code is drawn as a bitmap, like the text and pictures, so the preview is exactly what
prints and no printer firmware QR support is needed. Modules are whole dots: the symbol is the
largest whole number of dots per module that fits the requested size.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

from logo_tool import LogoBitmap

_VENDOR = str(Path(__file__).resolve().parent / "vendor")
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)
import segno  # noqa: E402  (bundled: pure Python, no dependencies)

ECC_LEVELS = ("L", "M", "Q", "H")
MIN_CELL_DOTS = 2      # below this a thermal printer cannot hold the modules apart
WARN_CELL_DOTS = 3     # below this some scanners struggle (0.25 mm at 300 dpi)


class QrError(ValueError):
    """The text cannot be made into a QR code of the requested size."""


def qr_bitmap(content: str, size_dots: int, ecc: str = "M") -> tuple[LogoBitmap, int, int]:
    """Return (bitmap, side in dots, dots per module). Black modules are printed dots."""
    if ecc not in ECC_LEVELS:
        raise QrError(f"QR error correction must be one of {', '.join(ECC_LEVELS)}")
    try:
        code = segno.make(content, error=ecc, micro=False, boost_error=False)
    except segno.DataOverflowError:
        raise QrError("That is too much text for a QR code; shorten it or lower the error correction") from None
    n = code.symbol_size(border=0)[0]
    cell = size_dots // n
    if cell < MIN_CELL_DOTS:
        raise QrError(f"The QR code needs {n} modules, so it must be at least "
                      f"{n * MIN_CELL_DOTS} dots wide; make it larger or shorten the text")
    small = Image.frombytes("L", (n, n), bytes(0 if m else 255 for row in code.matrix for m in row))
    side = n * cell
    big = small.resize((side, side), Image.NEAREST)
    sheet = Image.new("L", (-(-side // 8) * 8, side), 255)   # rows padded to whole bytes, white
    sheet.paste(big, (0, 0))
    one = sheet.convert("1")
    return LogoBitmap(width_bytes=one.width // 8, height=one.height, data=one.tobytes()), side, cell
