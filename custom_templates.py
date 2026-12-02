"""Custom label templates: an engineer designs a label in the browser designer, saves the
template as a small JSON file on their own machine, and uploads it here when they want to
print. The station never writes the file anywhere (the SD card is read-only in the field);
the parsed template lives in memory until the service restarts.

The file is untrusted input. It is validated field by field and compiled into the same
frozen Template the built-in labels use, so the one TSPL2 engine renders every label.
Only plain text elements exist: the text may contain {field} placeholders and nothing else,
so a template file cannot reach attributes, indexes or format specs of anything.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import re
import string

from PIL import Image

from qr_tool import ECC_LEVELS
from templates_def import Field, ImageElement, QrElement, Template, TextElement
from textraster import LINE_GAP

FORMAT = "labelstation-template"
VERSION = 1
MAX_FILE_BYTES = 2 * 1024 * 1024    # a template file, embedded pictures included
MAX_IMAGE_BYTES = 400 * 1024        # one embedded picture, after decoding
MAX_IMAGE_PIXELS = 4_000_000
MAX_IMAGES = 6
MIN_IMG_MM = 2.0

# Fonts a custom label may use. Keys are what the template file stores; paths are bundled with
# the app (a template file can never name a path of its own). "sans-bold" is the label default
# and follows config.yaml's ttf_font_path.
FONTS: dict[str, tuple[str, str]] = {
    "sans-bold": ("Sans Bold (default)", ""),
    "sans": ("Sans", "assets/fonts/DejaVuSans.ttf"),
    "sans-wide-bold": ("Sans Bold, wide", "assets/fonts/DejaVuSans-Bold.ttf"),
    "serif": ("Serif", "assets/fonts/DejaVuSerif.ttf"),
    "serif-bold": ("Serif Bold", "assets/fonts/DejaVuSerif-Bold.ttf"),
    "mono": ("Monospace", "assets/fonts/DejaVuSansMono.ttf"),
    "mono-bold": ("Monospace Bold", "assets/fonts/DejaVuSansMono-Bold.ttf"),
}
DEFAULT_FONT = "sans-bold"
MIN_W_MM, MAX_W_MM = 20.0, 108.0     # TT230SM prints up to 4 in across
MIN_H_MM, MAX_H_MM = 10.0, 250.0
MAX_FIELDS, MAX_ELEMENTS = 12, 40
# "copies": the print form already has an input of that name. The rest are properties of an HTML
# <form>: an input with such a name would shadow them and break the page's scripts.
RESERVED_FIELDS = {"copies", "elements", "length", "method", "action", "target", "enctype", "encoding",
                   "submit", "reset", "dataset", "style", "children", "attributes", "id", "hidden"}
CAP_RATIO = 0.69                     # capital height / font size, Liberation Sans Bold

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class TemplateFileError(ValueError):
    """The template file is unusable; the message says what to fix."""


def _text(v, what: str, lo: int, hi: int) -> str:
    if not isinstance(v, str):
        raise TemplateFileError(f"{what} must be text")
    v = re.sub(r"\s+", " ", _CTRL.sub(" ", v)).strip()
    if not lo <= len(v) <= hi:
        raise TemplateFileError(f"{what} must be {lo}-{hi} characters" if lo else f"{what} is too long (max {hi})")
    return v


def _num(v, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise TemplateFileError(f"{what} must be a number")
    if not lo <= v <= hi:
        raise TemplateFileError(f"{what} must be between {lo:g} and {hi:g} (got {v:g})")
    return float(v)


def _only_keys(d: dict, allowed: set[str], what: str) -> None:
    extra = sorted(set(d) - allowed)
    if extra:
        raise TemplateFileError(f"{what}: unknown setting(s) {', '.join(extra)}")


def _check_placeholders(text: str, names: set[str], where: str) -> None:
    """Allow only literal text and plain {field} placeholders of known fields."""
    try:
        parts = list(string.Formatter().parse(text))
    except ValueError:
        raise TemplateFileError(f"{where}: unbalanced {{ }} braces") from None
    for literal, field, spec, conv in parts:
        if "{" in literal or "}" in literal:
            raise TemplateFileError(f"{where}: braces can only be used as {{field}} placeholders")
        if field is None:
            continue
        if field not in names or spec or conv:
            raise TemplateFileError(f"{where}: {{{field}}} is not one of this label's fields")


def _image(e: dict, where: str, width: float, height: float) -> ImageElement:
    _only_keys(e, {"type", "data", "x_mm", "y_mm", "width_mm", "dither"}, where)
    data = e.get("data")
    if not isinstance(data, str):
        raise TemplateFileError(f"{where}: the picture is missing")
    if data.startswith("data:"):
        head, _, data = data.partition(",")
        if not head.startswith(("data:image/png", "data:image/jpeg")) or not head.endswith("base64"):
            raise TemplateFileError(f"{where}: pictures must be PNG or JPEG")
    try:
        blob = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise TemplateFileError(f"{where}: the picture data is damaged") from None
    if not blob or len(blob) > MAX_IMAGE_BYTES:
        raise TemplateFileError(f"{where}: the picture is too large (max {MAX_IMAGE_BYTES // 1024} KB; "
                                f"shrink it in the designer)")
    try:
        with Image.open(io.BytesIO(blob)) as im:
            fmt, (iw, ih) = im.format, im.size
            if fmt not in ("PNG", "JPEG"):
                raise TemplateFileError(f"{where}: pictures must be PNG or JPEG")
            if iw * ih > MAX_IMAGE_PIXELS or iw < 1 or ih < 1:
                raise TemplateFileError(f"{where}: the picture has too many pixels")
            im.load()
    except TemplateFileError:
        raise
    except Exception:
        raise TemplateFileError(f"{where}: that is not a readable PNG or JPEG picture") from None
    dither = e.get("dither", False)
    if not isinstance(dither, bool):
        raise TemplateFileError(f"{where}: dither must be true or false")
    return ImageElement(
        data=blob, x_mm=_num(e.get("x_mm"), f"{where} x (mm)", 0, width),
        y_mm=_num(e.get("y_mm"), f"{where} y (mm)", 0, height),
        width_mm=_num(e.get("width_mm"), f"{where} width (mm)", MIN_IMG_MM, width), dither=dither)


def _qr(e: dict, where: str, names: set[str], width: float, height: float) -> QrElement:
    _only_keys(e, {"type", "text", "x_mm", "y_mm", "size_mm", "ecc", "url_encode"}, where)
    text = _text(e.get("text"), f"{where} content", 1, 500)
    _check_placeholders(text, names, where)
    ecc, enc = e.get("ecc", "M"), e.get("url_encode", False)
    if ecc not in ECC_LEVELS:
        raise TemplateFileError(f"{where}: error correction must be one of {', '.join(ECC_LEVELS)}")
    if not isinstance(enc, bool):
        raise TemplateFileError(f"{where}: url_encode must be true or false")
    return QrElement(
        text, x_mm=_num(e.get("x_mm"), f"{where} x (mm)", 0, width),
        y_mm=_num(e.get("y_mm"), f"{where} y (mm)", 0, height),
        size_mm=_num(e.get("size_mm"), f"{where} size (mm)", 5, min(width, height)), ecc=ecc, url_encode=enc)


def decode_template(raw: bytes | str | dict) -> dict:
    """The template file's JSON object (bytes/str JSON or an already-decoded dict); no field checks yet."""
    if isinstance(raw, (bytes, str)):
        if len(raw) > MAX_FILE_BYTES:
            raise TemplateFileError("That template file is too large")
        try:
            data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise TemplateFileError("That is not a label template file (it is not valid JSON)") from None
    else:
        data = raw
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise TemplateFileError("That is not a label template file (made with the Label Designer)")
    return data


def parse_template(raw: bytes | str | dict) -> Template:
    """Validate a template file (bytes/str JSON or an already-decoded dict) -> Template."""
    data = decode_template(raw)
    if data.get("version") != VERSION:
        raise TemplateFileError(f"Unsupported template version {data.get('version')!r}")
    _only_keys(data, {"format", "version", "title", "width_mm", "height_mm", "fields", "elements"}, "Template")

    title = _text(data.get("title"), "Title", 1, 60)
    width = _num(data.get("width_mm"), "Label width (mm)", MIN_W_MM, MAX_W_MM)
    height = _num(data.get("height_mm"), "Label height (mm)", MIN_H_MM, MAX_H_MM)

    raw_fields = data.get("fields")
    if not isinstance(raw_fields, list) or not 1 <= len(raw_fields) <= MAX_FIELDS:
        raise TemplateFileError(f"A template needs 1-{MAX_FIELDS} fields")
    fields: list[Field] = []
    for i, f in enumerate(raw_fields, start=1):
        where = f"Field {i}"
        if not isinstance(f, dict):
            raise TemplateFileError(f"{where} is malformed")
        _only_keys(f, {"name", "label", "required", "hint", "column", "aliases", "sample"}, where)
        name = f.get("name")
        if not isinstance(name, str) or not NAME_RE.match(name) or name in RESERVED_FIELDS:
            raise TemplateFileError(f"{where}: name must be lowercase letters, digits and _ "
                                    f"(starting with a letter, max 24) and not a reserved word "
                                    f"({', '.join(sorted(RESERVED_FIELDS))})")
        if any(x.name == name for x in fields):
            raise TemplateFileError(f"{where}: two fields are named {name!r}")
        label = _text(f.get("label"), f"{where} label", 1, 40)
        required = f.get("required", True)
        if not isinstance(required, bool):
            raise TemplateFileError(f"{where}: required must be true or false")
        aliases = f.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 8:
            raise TemplateFileError(f"{where}: aliases must be a short list of names")
        fields.append(Field(
            name=name, label=label, required=required,
            hint=_text(f.get("hint", ""), f"{where} hint", 0, 80),
            aliases=tuple(_text(a, f"{where} alias", 1, 40) for a in aliases),
            column=_text(f.get("column", label), f"{where} column title", 1, 40)))
    names = {f.name for f in fields}

    raw_els = data.get("elements")
    if not isinstance(raw_els, list) or not 1 <= len(raw_els) <= MAX_ELEMENTS:
        raise TemplateFileError(f"A template needs 1-{MAX_ELEMENTS} elements")
    elements: list[TextElement | ImageElement | QrElement] = []
    for i, e in enumerate(raw_els, start=1):
        kind = e.get("type", "text") if isinstance(e, dict) else None
        if kind == "image":
            if sum(isinstance(x, ImageElement) for x in elements) >= MAX_IMAGES:
                raise TemplateFileError(f"A template can hold at most {MAX_IMAGES} pictures")
            elements.append(_image(e, f"Picture {i}", width, height))
            continue
        if kind == "qr":
            elements.append(_qr(e, f"QR code {i}", names, width, height))
            continue
        where = f"Text {i}"
        if kind != "text":
            raise TemplateFileError(f"Element {i}: unknown element type {kind!r}")
        _only_keys(e, {"type", "text", "x_mm", "y_mm", "size_pt", "width_mm", "align", "max_lines", "font",
                       "value_x_mm"}, where)
        font = e.get("font", DEFAULT_FONT)
        if font not in FONTS:
            raise TemplateFileError(f"{where}: unknown font {font!r}")
        text = _text(e.get("text"), f"{where} text", 1, 200)
        _check_placeholders(text, names, where)
        x = _num(e.get("x_mm"), f"{where} x (mm)", 0, width)
        y = _num(e.get("y_mm"), f"{where} y (mm)", 0, height)
        size_pt = _num(e.get("size_pt"), f"{where} size (pt)", 4, 120)
        box = _num(e.get("width_mm", width - x), f"{where} box width (mm)", 1, width)
        align = e.get("align", "left")
        max_lines = e.get("max_lines", 1)
        if align not in ("left", "center", "right"):
            raise TemplateFileError(f"{where}: align must be left, center or right")
        if max_lines not in (1, 2) or isinstance(max_lines, bool):
            raise TemplateFileError(f"{where}: max_lines must be 1 or 2")
        cap_mm = size_pt * 25.4 / 72 * CAP_RATIO
        value_x = e.get("value_x_mm")
        if value_x is not None:
            value_x = _num(value_x, f"{where} value column x (mm)", 0, width)
            if not x < value_x <= x + box - 1:
                raise TemplateFileError(f"{where}: the value column must lie inside the text box "
                                        f"(between {x:g} and {x + box - 1:g} mm)")
            head, brace, rest = text.partition("{")
            if not head.strip() or not brace:
                raise TemplateFileError(f"{where}: a value column needs a label before the first field, "
                                        f"like 'DEVICE: {{field}}'")
            text = brace + rest
        common = dict(y_mm=y, height_mm=cap_mm, size_pt=size_pt, font="ttf", font_file=FONTS[font][1])
        if value_x is not None:
            # Like the standard Device label: the label part stays put, the value starts in its own
            # column and wraps under itself.
            elements.append(TextElement(head.strip(), x_mm=x, max_width_mm=value_x - x, **common))
            x, box = value_x, x + box - value_x
        elements.append(TextElement(
            text, x_mm=x, max_width_mm=box, align=align, max_lines=max_lines,
            band_mm=cap_mm * (2 + LINE_GAP) if max_lines == 2 else None,
            shrink_floor=1.0,   # "wrap to two lines" wraps at full size; it must not shrink first
            wrap_anchor="top", baseline=value_x is not None, **common))

    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    ident = "c" + hashlib.sha1(canonical.encode()).hexdigest()[:10]
    return Template(name=ident, title=title, fields=tuple(fields), elements=tuple(elements),
                    width_mm=width, height_mm=height)
