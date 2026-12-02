"""Pure TSPL2 engine: (template, field values, config) -> bytes.

No USB, no files written, no globals mutated. Transport lives in printer.py.

Text encoding: TSPL2 text is single-byte. We emit ``CODEPAGE 850`` and encode
user text as cp850 (covers Western European accents); anything else becomes '?'
and is reported in ``Job.warnings``. Commands end in CRLF.
# CONFIRM on hardware: that the TT230SM firmware honours CODEPAGE 850.

Escaping inside TEXT/BARCODE strings: a double quote is written ``\\["]``;
backslashes are replaced by '/' (so user text can never forge an escape);
control characters become spaces.
"""
from __future__ import annotations

import dataclasses
import string
from dataclasses import dataclass, field
from urllib.parse import quote

from config import Config, resolve_path
from logo_tool import LogoBitmap, png_to_bitmap
from textraster import (
    LINE_GAP, TextFitError, cap_height, fit_ttf_lines, missing_chars, render_text, size_for_cap,
)
from logo_tool import image_bytes_to_bitmap
from qr_tool import WARN_CELL_DOTS, QrError, qr_bitmap
from templates_def import BarcodeElement, ImageElement, LogoElement, QrElement, Template, TextElement

CRLF = b"\r\n"
ENCODING = "cp850"
CODEPAGE = "850"
MAX_COPIES = 999
MAX_QR_CHARS = 1000       # longest QR message after fields are filled in

# TSPL2 built-in bitmap fonts: name -> (cell width, cell height) in DOTS.
# They are dot-sized, so physical size scales with DPI; we pick font and
# multiplier from the requested height in mm instead.
FONTS: dict[str, tuple[int, int]] = {
    "1": (8, 12), "2": (12, 20), "3": (16, 24), "4": (24, 32), "5": (32, 48),
}
MAX_MULTIPLIER = 10
RIGHT_MARGIN_MM = 3       # text never runs closer than this to the right edge
SHRINK_NOTE_BELOW = 0.8   # only mention shrunk text when it got noticeably smaller
MIN_SHRINK = 0.6          # never shrink text below 60% of requested height
BARCODE_NARROW_MM = 0.25  # narrow-bar width of Code 128
BARCODE_HUMAN_MM = 3.5    # room reserved below bars for the human-readable text


class TemplateError(ValueError):
    """Bad field values for a template (unknown / missing / blank required)."""


class LayoutError(ValueError):
    """An element does not fit on the label."""


# ---------------------------------------------------------------- units
def in_to_dots(inches: float, dpi: int) -> int:
    """Inches -> printer dots."""
    return round(inches * dpi)


def mm_to_dots(mm: float, dpi: int) -> int:
    """Millimetres -> printer dots (1 mm = dpi/25.4 dots)."""
    return round(mm * dpi / 25.4)


# ---------------------------------------------------------------- text
def _strip_controls(s: str) -> str:
    return "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in s)


def sanitize_text(s: str) -> tuple[str, bool]:
    """Make text safe for a TSPL2 string. Returns (text, had_unencodable_chars)."""
    s = _strip_controls(s)
    s = s.replace("\\", "/")
    enc = s.encode(ENCODING, errors="replace")
    return enc.decode(ENCODING), enc.decode(ENCODING) != s


def _q(s: str) -> bytes:
    """Encode a string body for use between TSPL2 double quotes."""
    return s.replace('"', '\\["]').encode(ENCODING, errors="replace")


# ---------------------------------------------------------------- commands
class Cmd:
    """One TSPL2 command line."""

    def encode(self) -> bytes:
        raise NotImplementedError


@dataclass(frozen=True)
class Size(Cmd):
    w_in: float
    h_in: float

    def encode(self) -> bytes:
        # SIZE w,h : label dimensions in inches.
        return f"SIZE {self.w_in:.3f},{self.h_in:.3f}".encode() + CRLF


@dataclass(frozen=True)
class Gap(Cmd):
    gap_in: float

    def encode(self) -> bytes:
        # GAP distance,offset : gap-sense media; gap between labels in inches, offset 0.
        return f"GAP {self.gap_in:.3f},0.000".encode() + CRLF


@dataclass(frozen=True)
class Direction(Cmd):
    direction: int

    def encode(self) -> bytes:
        # DIRECTION n,mirror : print orientation (0/1), no mirroring.
        return f"DIRECTION {self.direction},0".encode() + CRLF


@dataclass(frozen=True)
class Density(Cmd):
    density: int

    def encode(self) -> bytes:
        # DENSITY n : print darkness 0-15.
        return f"DENSITY {self.density}".encode() + CRLF


@dataclass(frozen=True)
class Speed(Cmd):
    speed: float

    def encode(self) -> bytes:
        # SPEED n : print speed in inches/second.
        return f"SPEED {self.speed:g}".encode() + CRLF


@dataclass(frozen=True)
class Codepage(Cmd):
    def encode(self) -> bytes:
        # CODEPAGE n : single-byte character set used by TEXT/BARCODE strings.
        return f"CODEPAGE {CODEPAGE}".encode() + CRLF


@dataclass(frozen=True)
class Cls(Cmd):
    def encode(self) -> bytes:
        # CLS : clear the image buffer before composing a new label.
        return b"CLS" + CRLF


@dataclass(frozen=True)
class Text(Cmd):
    x: int
    y: int
    font: str
    xmul: int
    ymul: int
    content: str

    def encode(self) -> bytes:
        # TEXT x,y,"font",rotation,x-mul,y-mul,"content"
        #   x,y = top-left in dots; rotation 0; mul = integer magnification.
        head = f'TEXT {self.x},{self.y},"{self.font}",0,{self.xmul},{self.ymul},"'
        return head.encode() + _q(self.content) + b'"' + CRLF


@dataclass(frozen=True)
class Bitmap(Cmd):
    x: int
    y: int
    bitmap: LogoBitmap

    def encode(self) -> bytes:
        # BITMAP x,y,width_bytes,height,mode,data : raw 1-bit image, mode 0 = overwrite.
        b = self.bitmap
        head = f"BITMAP {self.x},{self.y},{b.width_bytes},{b.height},0,"
        return head.encode() + b.data + CRLF


@dataclass(frozen=True)
class PutBmp(Cmd):
    x: int
    y: int
    name: str

    def encode(self) -> bytes:
        # PUTBMP x,y,"name" : draw a BMP previously downloaded to printer flash.
        return f'PUTBMP {self.x},{self.y},"{self.name}"'.encode() + CRLF


@dataclass(frozen=True)
class Barcode(Cmd):
    x: int
    y: int
    height: int
    narrow: int
    content: str

    def encode(self) -> bytes:
        # BARCODE x,y,"type",height,human-readable,rotation,narrow,wide,"content"
        #   type 128 = Code 128; human-readable 1 = print the text under the bars.
        head = f'BARCODE {self.x},{self.y},"128",{self.height},1,0,{self.narrow},{self.narrow},"'
        return head.encode() + _q(self.content) + b'"' + CRLF


@dataclass(frozen=True)
class Print(Cmd):
    copies: int
    sets: int = 1

    def encode(self) -> bytes:
        # PRINT copies,sets : print the composed label.
        return f"PRINT {self.copies},{self.sets}".encode() + CRLF


@dataclass
class Job:
    commands: list[Cmd]
    width_dots: int
    height_dots: int
    dpi: int
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # informational: text shrunk / wrapped

    def to_bytes(self) -> bytes:
        return b"".join(c.encode() for c in self.commands)


# ---------------------------------------------------------------- layout
def code128_width_dots(n_chars: int, narrow: int) -> int:
    """Code 128-B width: 11 modules per char + start(11) + check(11) + stop(13)."""
    return (11 * n_chars + 35) * narrow


def fit_text(text: str, height_dots: int, max_width_dots: int) -> tuple[str, str, int, bool]:
    """Pick (text, font, multiplier, truncated) for the requested glyph height.

    Prefers the tallest font/multiplier <= height_dots; shrinks (down to 60%)
    before truncating with "..." so long text stays legible.
    """
    cands = sorted(
        ((ch * m, -m, font, cw, m)
         for font, (cw, ch) in FONTS.items()
         for m in range(1, MAX_MULTIPLIER + 1) if ch * m <= height_dots),
        reverse=True,
    )
    if not cands:
        cw, ch = FONTS["1"]
        cands = [(ch, -1, "1", cw, 1)]
    allowed = [c for c in cands if c[0] >= MIN_SHRINK * height_dots] or cands[:1]
    for _, _, font, cw, m in allowed:
        if len(text) * cw * m <= max_width_dots:
            return text, font, m, False
    _, _, font, cw, m = allowed[-1]
    n = max_width_dots // (cw * m)
    if n < 1:
        raise LayoutError("no horizontal room for any text")
    cut = text[: n - 3] + "..." if n > 3 else text[:n]
    return cut, font, m, True


def _box_width(el: TextElement, x: int, W: int, dpi: int) -> int:
    """Width of an element's text box: default runs to the right margin; an explicit
    max_width_mm wins but never extends past the label edge."""
    if el.max_width_mm is None:
        return W - x - mm_to_dots(RIGHT_MARGIN_MM, dpi)
    return min(W - x, mm_to_dots(el.max_width_mm, dpi))


def _check_bounds(what: str, x: int, y: int, w: int, h: int, W: int, H: int) -> None:
    if x < 0 or y < 0 or x + w > W or y + h > H:
        raise LayoutError(
            f"{what} occupies x={x}..{x + w}, y={y}..{y + h} dots "
            f"but the label is only {W}x{H} dots"
        )


def validate_values(template: Template, values: dict[str, str]) -> dict[str, str]:
    """Strip values; reject unknown fields and blank required fields."""
    known = {f.name for f in template.fields}
    unknown = sorted(set(values) - known)
    if unknown:
        raise TemplateError(f"Unknown field(s) for {template.name}: {', '.join(unknown)}")
    clean = {f.name: str(values.get(f.name, "") or "").strip() for f in template.fields}
    missing = [f.label for f in template.fields if f.required and not clean[f.name]]
    if missing:
        raise TemplateError(f"Missing required field(s): {', '.join(missing)}")
    return clean


def effective_cfg(template: Template, cfg: Config) -> Config:
    """Config with the template's own label size, when it has one (custom labels)."""
    if template.width_mm is None or template.height_mm is None:
        return cfg
    return dataclasses.replace(cfg, label_width_in=template.width_mm / 25.4,
                               label_height_in=template.height_mm / 25.4)


def _overlap_warnings(boxes: list[tuple[int, str, int, int, int, int, int]]) -> list[str]:
    """Text of different elements that runs into each other (e.g. a two-line city over the next row)."""
    out: list[str] = []
    for i, (ea, ta, ax0, ay0, ax1, ay1, capa) in enumerate(boxes):
        for eb, tb, bx0, by0, bx1, by1, capb in boxes[i + 1:]:
            if ea == eb:
                continue
            if min(ax1, bx1) - max(ax0, bx0) > 2 and min(ay1, by1) - max(ay0, by0) > 0.1 * min(capa, capb):
                out.append(f"{ta!r} runs into {tb!r}. Use Adjust layout to make room for it.")
    return out


def build_job(
    template: Template,
    values: dict[str, str],
    cfg: Config,
    copies: int = 1,
    logo: LogoBitmap | None = None,
) -> Job:
    """Compile one label job. Refuses to run on an unprintable config."""
    cfg.ensure_printable()
    cfg = effective_cfg(template, cfg)
    if not isinstance(copies, int) or isinstance(copies, bool) or not 1 <= copies <= MAX_COPIES:
        raise TemplateError(f"copies must be an integer 1-{MAX_COPIES} (got {copies!r})")
    vals = validate_values(template, values)

    dpi = cfg.dpi
    W = in_to_dots(cfg.width_in, dpi)
    H = in_to_dots(cfg.height_in, dpi)
    warnings: list[str] = []
    notes: list[str] = []
    dx = cfg.x_offset_dots  # printer alignment trim, applied after layout so wrapping is unchanged
    cmds: list[Cmd] = [
        Size(cfg.width_in, cfg.height_in), Gap(cfg.gap_in), Direction(cfg.direction),
        Density(cfg.density), Speed(cfg.speed), Codepage(), Cls(),
    ]

    path = resolve_path(cfg.ttf_font_path)

    def font_of(el: TextElement) -> str:
        """The element's own font (custom labels) or the configured default."""
        return resolve_path(el.font_file) if el.font_file else path

    requests: dict[int, tuple[str, int, int | None]] = {}
    text_boxes: list[tuple[int, str, int, int, int, int, int]] = []   # (element, line, x0, y0, x1, y1, cap)

    def ttf_request(el: TextElement) -> tuple[str, int, int | None]:
        """(text, box width, forced font px) for a ttf element; computed once per element."""
        if id(el) not in requests:
            raw = _strip_controls(el.text.format(**vals)).strip()
            bad = missing_chars(raw, font_of(el)) if raw else []
            for ch in bad:
                raw = raw.replace(ch, "?")
            if bad:
                warnings.append(f"Characters the font cannot print were replaced with '?': {''.join(bad)}")
            px = round(el.size_pt * dpi / 72) if el.size_pt else None
            requests[id(el)] = (raw, _box_width(el, mm_to_dots(el.x_mm, dpi), W, dpi), px)
        return requests[id(el)]

    for el in template.elements:
        x, y = mm_to_dots(el.x_mm, dpi), mm_to_dots(el.y_mm, dpi)

        if isinstance(el, TextElement) and el.font == "ttf":
            raw, max_w, px = ttf_request(el)
            fp = font_of(el)
            if not raw:
                continue
            cap_req = mm_to_dots(el.height_mm, dpi)
            band = mm_to_dots(el.band_mm, dpi) if el.band_mm else None
            try:
                lines, size, widths, mode = fit_ttf_lines(
                    raw, cap_req, max_w, fp, size=px, max_lines=el.max_lines, band_dots=band,
                    single_floor=el.shrink_floor)
            except TextFitError as exc:
                raise LayoutError(f"Text {raw!r}: {exc}") from exc
            full_px = px if px is not None else size_for_cap(fp, cap_req)
            if mode == "truncated":
                warnings.append(f"Text too long, truncated to {' / '.join(lines) if len(lines) > 1 else lines[0]!r}")
            elif mode == "wrapped":
                notes.append(f"{raw!r} wrapped onto 2 lines")
            elif mode == "shrunk" and size < SHRINK_NOTE_BELOW * full_px:
                notes.append(f"{raw!r} shrunk to {round(100 * size / full_px)}% to fit")
            cap = cap_height(fp, size)
            gap = round(LINE_GAP * cap) if len(lines) > 1 else 0
            top_y = y  # y = top of the capitals
            if len(lines) > 1 and el.wrap_anchor == "center":  # centre the block on the line
                top_y = y + cap_height(fp, full_px) // 2 - (len(lines) * cap + gap) // 2
            elif len(lines) == 1 and el.baseline:  # a shrunk value keeps its full-size baseline
                top_y = y + cap_height(fp, full_px) - cap
            for i, (line, text_w) in enumerate(zip(lines, widths)):
                lx = x
                if el.align == "center":
                    lx += (max_w - text_w) // 2
                elif el.align == "right":
                    lx += max_w - text_w
                bmp, left, top = render_text(line, size, fp)
                bx, by = lx + left + dx, top_y + i * (cap + gap) + cap + top
                line_top = top_y + i * (cap + gap)
                text_boxes.append((id(el), line, lx + dx, line_top, lx + dx + text_w, line_top + cap + cap // 4, cap))   # + room for descenders
                _check_bounds(f"Text {line!r}", bx, by, text_w, bmp.height, W, H)  # not the padding
                # BITMAP draws the pre-rendered text image (see textraster.py)
                cmds.append(Bitmap(bx, by, bmp))

        elif isinstance(el, TextElement):
            raw, lossy = sanitize_text(el.text.format(**vals))
            raw = raw.strip()
            if not raw:
                continue
            if lossy:
                warnings.append(f"Characters not in {ENCODING} replaced with '?': {raw!r}")
            max_w = _box_width(el, x, W, dpi)
            txt, font, m, cut = fit_text(raw, mm_to_dots(el.height_mm, dpi), max_w)
            if cut:
                warnings.append(f"Text too long, truncated to {txt!r}")
            cw, ch = FONTS[font]
            text_w = len(txt) * cw * m
            if el.align == "center":
                x += (max_w - text_w) // 2
            elif el.align == "right":
                x += max_w - text_w
            _check_bounds(f"Text {txt!r}", x + dx, y, text_w, ch * m, W, H)
            cmds.append(Text(x + dx, y, font, m, m, txt))

        elif isinstance(el, LogoElement):
            if cfg.logo_mode == "disabled":
                continue  # roll is pre-printed with the logo
            if cfg.logo_mode == "flash":
                cmds.append(PutBmp(x + dx, y, cfg.logo_flash_name))  # size unknown to engine
                continue
            bmp = logo or png_to_bitmap(resolve_path(cfg.logo_path), mm_to_dots(el.width_mm, dpi))
            _check_bounds("Logo", x + dx, y, bmp.width_dots, bmp.height, W, H)
            cmds.append(Bitmap(x + dx, y, bmp))

        elif isinstance(el, QrElement):
            used = {name for _, name, _, _ in string.Formatter().parse(el.text) if name}
            if used and not any(vals[n] for n in used):
                continue                                   # every field it uses is blank: no code
            shown = {k: quote(v, safe="") if el.url_encode else v for k, v in vals.items()}
            content = _strip_controls(el.text.format(**shown)).strip()
            if not content:
                continue
            if len(content) > MAX_QR_CHARS:
                raise TemplateError(f"The QR code text is too long (max {MAX_QR_CHARS} characters)")
            try:
                bmp, side, cell = qr_bitmap(content, mm_to_dots(el.size_mm, dpi), el.ecc)
            except QrError as exc:
                raise LayoutError(str(exc)) from exc
            if cell < WARN_CELL_DOTS:
                warnings.append(f"QR code modules are only {cell} dots wide; it may not scan "
                                f"reliably (make it larger or use less text)")
            _check_bounds("QR code", x + dx, y, side, side, W, H)
            cmds.append(Bitmap(x + dx, y, bmp))            # BITMAP draws the pre-rendered QR code

        elif isinstance(el, ImageElement):
            bmp = image_bytes_to_bitmap(el.data, mm_to_dots(el.width_mm, dpi), el.dither)
            _check_bounds("Image", x + dx, y, bmp.width_dots, bmp.height, W, H)
            cmds.append(Bitmap(x + dx, y, bmp))   # BITMAP draws the pre-rendered picture

        elif isinstance(el, BarcodeElement):
            if not cfg.barcode_enabled or not vals[el.field]:
                continue
            code, _ = sanitize_text(vals[el.field])
            if not code.isascii():
                raise TemplateError(f"Barcode field {el.field!r} must be plain ASCII")
            narrow = max(1, mm_to_dots(BARCODE_NARROW_MM, dpi))
            h = mm_to_dots(el.height_mm, dpi)
            _check_bounds(
                f"Barcode {code!r}", x + dx, y, code128_width_dots(len(code), narrow),
                h + mm_to_dots(BARCODE_HUMAN_MM, dpi), W, H,
            )
            cmds.append(Barcode(x + dx, y, h, narrow, code))

    warnings.extend(_overlap_warnings(text_boxes))
    cmds.append(Print(copies))
    return Job(cmds, W, H, dpi, warnings, notes)
