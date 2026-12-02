"""Label template data classes (Field, TextElement, ...). The standard labels themselves are the
Designer files in assets/templates/, loaded by standard_templates.py.

Layout units are millimetres (resolution independent); tspl.py compiles them to dots using the
config DPI. Positions are from the label's top-left corner; the engine raises LayoutError if
anything falls outside the label.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    required: bool = True
    hint: str = ""     # short help shown under the input in the web form
    aliases: tuple[str, ...] = ()  # other column titles a spreadsheet may use for this field
    column: str = ""   # title used for this field in starter spreadsheets (default: label)


@dataclass(frozen=True)
class TextElement:
    """One line of text. `text` is a str.format template over field names;
    the element is skipped when the result is blank (optional fields)."""
    text: str
    x_mm: float
    y_mm: float
    height_mm: float            # desired glyph height; engine picks font+multiplier
    max_width_mm: float | None = None  # box width; default: label width minus 2*x
    align: str = "left"         # left | center | right, inside the box [x, x+max_width]
    font: str = "builtin"       # builtin = printer's fixed-width font; ttf = proportional bitmap.
    # For ttf, height_mm is the CAP height and y_mm is the top of the capitals.
    size_pt: float | None = None  # ttf only: font size in points; overrides height_mm
    max_lines: int = 1            # ttf only: 2 = may wrap onto two lines before shrinking hard
    band_mm: float | None = None  # ttf, max_lines=2: vertical room for the wrapped block
    shrink_floor: float = 0.6     # ttf, max_lines=2: shrink a single line this far before wrapping
    baseline: bool = False        # ttf, single line: a shrunk line keeps the baseline of a full-size
                                  # one, so a value that had to shrink still lines up with its label
    wrap_anchor: str = "center"   # ttf: wrapped block centred on the line position, or "top" =
                                  # first line stays on the line position (for rows with a label)
    font_file: str = ""           # ttf: font file (relative to the app dir); "" = config ttf_font_path

    def __post_init__(self) -> None:
        if self.align not in ("left", "center", "right"):
            raise ValueError(f"align must be left/center/right (got {self.align!r})")
        if self.font not in ("builtin", "ttf"):
            raise ValueError(f"font must be builtin/ttf (got {self.font!r})")
        if self.max_lines not in (1, 2):
            raise ValueError(f"max_lines must be 1 or 2 (got {self.max_lines!r})")
        if not 0.3 <= self.shrink_floor <= 1.0:
            raise ValueError(f"shrink_floor must be between 0.3 and 1.0 (got {self.shrink_floor!r})")
        if self.wrap_anchor not in ("center", "top"):
            raise ValueError(f"wrap_anchor must be center/top (got {self.wrap_anchor!r})")


@dataclass(frozen=True)
class LogoElement:
    x_mm: float
    y_mm: float
    width_mm: float


@dataclass(frozen=True)
class BarcodeElement:
    """Code 128 barcode of a field; only printed when config barcode_enabled."""
    field: str
    x_mm: float
    y_mm: float
    height_mm: float


@dataclass(frozen=True)
class ImageElement:
    """A fixed picture embedded in a custom template (PNG/JPEG bytes, validated on load).
    Scaled to width_mm, height follows the picture's proportions."""
    data: bytes
    x_mm: float
    y_mm: float
    width_mm: float
    dither: bool = False     # False = hard black/white (logos); True = halftone (photos, shading)


@dataclass(frozen=True)
class QrElement:
    """A QR code whose message is a str.format template over field names, e.g.
    "https://example.com/p/{part}". Skipped when every field it uses is blank."""
    text: str
    x_mm: float
    y_mm: float
    size_mm: float             # side of the square symbol; the engine fits whole dots per module
    ecc: str = "M"             # error correction: L 7% | M 15% | Q 25% | H 30%
    url_encode: bool = False   # percent-encode field VALUES (not the template text), for links

    def __post_init__(self) -> None:
        if self.ecc not in ("L", "M", "Q", "H"):
            raise ValueError(f"ecc must be L/M/Q/H (got {self.ecc!r})")


Element = TextElement | LogoElement | BarcodeElement | ImageElement | QrElement


@dataclass(frozen=True)
class Template:
    name: str
    title: str
    fields: tuple[Field, ...]
    elements: tuple[Element, ...]
    width_mm: float | None = None   # custom labels carry their own stock size; None = use config.yaml
    height_mm: float | None = None
