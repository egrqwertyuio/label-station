"""Proportional TrueType text rendered to 1-bit bitmaps for the TSPL2 BITMAP command.

The printer's built-in TEXT fonts are fixed-width bitmaps; to get a real bold
sans-serif look we draw the text here with Pillow and send it as an image.
Sizes are given as CAP HEIGHT in dots (the height of a capital 'H'), which is
what the eye reads as "text size". y positions refer to the top of the capitals.
Pure: reads the font file, nothing else.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

import logo_tool
from logo_tool import LogoBitmap

MIN_SHRINK = 0.6  # never shrink below 60% of the requested size before truncating


class FontError(RuntimeError):
    """The TrueType font file is missing or unreadable."""


class TextFitError(ValueError):
    """No horizontal room for any text."""


@lru_cache(maxsize=128)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size)
    except OSError as exc:
        raise FontError(f"Cannot load font {path!r}: {exc}") from exc


def cap_height(path: str, size: int) -> int:
    """Height in dots of a capital 'H' at this font size."""
    return -math.floor(_font(path, size).getbbox("H", anchor="ls")[1])


def size_for_cap(path: str, cap_dots: int) -> int:
    """Font size (px == dots) whose capitals are cap_dots tall."""
    size = max(4, round(cap_dots / 0.72))
    for _ in range(4):
        h = cap_height(path, size)
        if h <= 0 or h == cap_dots:
            break
        new = max(4, round(size * cap_dots / h))
        if new == size:
            break
        size = new
    return size


def text_width(path: str, size: int, text: str) -> int:
    return math.ceil(_font(path, size).getlength(text))


def fit_ttf(text: str, cap_dots: int, max_width: int, path: str,
            size: int | None = None) -> tuple[str, int, int, bool]:
    """Return (text, size, width_dots, truncated): full size if it fits, else
    shrink down to 60%, else truncate with "...". `size` (font px) overrides cap_dots."""
    full = size if size is not None else size_for_cap(path, cap_dots)
    floor = max(4, round(full * MIN_SHRINK))
    for size in range(full, floor - 1, -1):
        w = text_width(path, size, text)
        if w <= max_width:
            return text, size, w, False
    t = text
    while len(t) > 1:
        t = t[:-1]
        cand = t.rstrip() + "..."
        w = text_width(path, floor, cand)
        if w <= max_width:
            return cand, floor, w, True
    raise TextFitError("no horizontal room for any text")


LINE_GAP = 0.45      # gap between wrapped lines, as a fraction of the cap height
WRAP_FLOOR = 0.8     # wrapped text may shrink to 80% of its wrapped size before truncating
SINGLE_LINE_FLOOR = 0.6  # a single line shrinks at most to 60% (as before) before wrapping


def _truncate(text: str, size: int, max_width: int, path: str) -> str:
    t = text
    while len(t) > 1:
        t = t[:-1]
        cand = t.rstrip() + "..."
        if text_width(path, size, cand) <= max_width:
            return cand
    raise TextFitError("no horizontal room for any text")


def _best_two_line_split(text: str, size: int, max_width: int, path: str) -> list[str] | None:
    """The word-boundary split into two lines that fit and are most balanced."""
    words = text.split()
    best: tuple[int, list[str]] | None = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        wa, wb = text_width(path, size, a), text_width(path, size, b)
        if wa <= max_width and wb <= max_width and (best is None or max(wa, wb) < best[0]):
            best = (max(wa, wb), [a, b])
    return best[1] if best else None


def fit_ttf_lines(text: str, cap_dots: int, max_width: int, path: str, size: int | None = None,
                  max_lines: int = 1, band_dots: int | None = None,
                  single_floor: float = SINGLE_LINE_FLOOR
                  ) -> tuple[list[str], int, list[int], str]:
    """Fit text into a box. Returns (lines, size, widths, mode) where mode is one of
    'fit' (as requested), 'shrunk', 'wrapped' (2 lines) or 'truncated' ("..." added).

    max_lines == 1: shrink to 60%, then truncate (same as fit_ttf).
    max_lines == 2: shrink a single line to `single_floor` (default 60%); then wrap onto two lines sized to fit
    band_dots of height (shrinking to 80% of that); only then truncate the second line."""
    full = size if size is not None else size_for_cap(path, cap_dots)
    if max_lines == 1:
        t, s, w, cut = fit_ttf(text, cap_dots, max_width, path, size=size)
        return [t], s, [w], "truncated" if cut else ("shrunk" if s < full else "fit")
    if max_lines != 2:
        raise ValueError("max_lines must be 1 or 2")

    for s in range(full, max(4, round(full * single_floor)) - 1, -1):
        w = text_width(path, s, text)
        if w <= max_width:
            return [text], s, [w], "fit" if s == full else "shrunk"

    band = band_dots if band_dots else round(cap_dots * 1.25)
    wrapped_cap = int(band / (2 + LINE_GAP))
    size_w = min(full, size_for_cap(path, wrapped_cap))
    floor_w = max(4, round(size_w * WRAP_FLOOR))
    for s in range(size_w, floor_w - 1, -1):
        lines = _best_two_line_split(text, s, max_width, path)
        if lines:
            return lines, s, [text_width(path, s, ln) for ln in lines], "wrapped"

    # Last resort: fill the first line, truncate whatever is left on the second.
    words, first = text.split(), ""
    for k, word in enumerate(words):
        cand = (first + " " + word).strip()
        if text_width(path, floor_w, cand) > max_width:
            break
        first = cand
    rest = " ".join(words[len(first.split()):]) if first else text
    if not first:   # a single word wider than the box: truncate it on one line
        t = _truncate(text, floor_w, max_width, path)
        return [t], floor_w, [text_width(path, floor_w, t)], "truncated"
    if text_width(path, floor_w, rest) > max_width:
        rest = _truncate(rest, floor_w, max_width, path)
    lines = [first, rest]
    return lines, floor_w, [text_width(path, floor_w, ln) for ln in lines], "truncated"


def missing_chars(text: str, path: str) -> list[str]:
    """Characters the font cannot draw (it would print an empty box)."""
    f = _font(path, 24)

    def sig(ch: str) -> bytes:
        img = Image.new("L", (48, 48), 255)
        ImageDraw.Draw(img).text((4, 4), ch, font=f, fill=0)
        return img.tobytes()

    notdef = sig("￿")
    return sorted({ch for ch in text if not ch.isspace() and sig(ch) == notdef})


def render_text(text: str, size: int, path: str) -> tuple[LogoBitmap, int, int]:
    """Render text; returns (bitmap, left, top) where left/top are the bitmap's
    offset from the text origin (left edge, baseline). top is negative."""
    f = _font(path, size)
    l, t, r, b = f.getbbox(text, anchor="ls")
    l, t, r, b = math.floor(l), math.floor(t), math.ceil(r), math.ceil(b)
    width = max(r - l, 1)
    padded = -(-width // 8) * 8
    img = Image.new("L", (padded, max(b - t, 1)), 255)
    ImageDraw.Draw(img).text((-l, -t), text, font=f, fill=0, anchor="ls")
    bw = img.point(lambda p: 255 if p >= 128 else 0).convert("1")
    data = bw.tobytes()  # 0 = black (printed), same convention as logo_tool
    if logo_tool.INVERT:
        data = bytes(x ^ 0xFF for x in data)
    return LogoBitmap(width_bytes=padded // 8, height=img.height, data=data), l, t
