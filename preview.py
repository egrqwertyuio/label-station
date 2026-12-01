"""Mock PNG preview, rendered from the same Job objects that become TSPL2 bytes.

It is an approximation (Pillow font stands in for the printer's bitmap fonts;
barcodes and flash logos are drawn as labelled boxes) but positions, sizes and
bitmap pixels are exact, so it catches scale and overflow mistakes.
Refuses to render on an unprintable config (constraint 5).
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from config import Config
from tspl import FONTS, Barcode, Bitmap, Job, PutBmp, Text, code128_width_dots

_FONT_CANDIDATES = ("consola.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf")


def _mono(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def render_preview(job: Job, cfg: Config) -> Image.Image:
    """Render a Job to an RGB image, 1 pixel = 1 printer dot."""
    cfg.ensure_printable()
    img = Image.new("RGB", (job.width_dots, job.height_dots), "white")
    d = ImageDraw.Draw(img)
    for c in job.commands:
        if isinstance(c, Text):
            cw, ch = FONTS[c.font]
            font = _mono(max(6, round(ch * c.ymul * 0.85)))
            for i, glyph in enumerate(c.content):
                d.text((c.x + i * cw * c.xmul, c.y), glyph, fill="black", font=font)
        elif isinstance(c, Bitmap):
            b = c.bitmap
            bits = Image.frombytes("1", (b.width_dots, b.height), b.data)
            img.paste(bits.convert("RGB"), (c.x, c.y))
        elif isinstance(c, PutBmp):
            d.rectangle((c.x, c.y, c.x + 200, c.y + 60), outline="gray")
            d.text((c.x + 6, c.y + 6), f"[flash logo {c.name}]", fill="gray", font=_mono(14))
        elif isinstance(c, Barcode):
            w = code128_width_dots(len(c.content), c.narrow)
            d.rectangle((c.x, c.y, c.x + w, c.y + c.height), outline="black")
            for k in range(c.x + 4, c.x + w - 4, c.narrow * 3):
                d.rectangle((k, c.y + 3, k + c.narrow, c.y + c.height - 3), fill="black")
            d.text((c.x, c.y + c.height + 2), c.content, fill="black", font=_mono(20))
    d.rectangle((0, 0, job.width_dots - 1, job.height_dots - 1), outline=(160, 160, 160))
    return img
