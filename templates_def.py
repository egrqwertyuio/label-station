"""Label templates as DATA. Adding a template = adding one entry to TEMPLATES.

Layout units are millimetres (resolution independent); tspl.py compiles them to
dots using the config DPI. Positions are from the label's top-left corner.
The layouts below are sized for roughly a 4x2 in label and are PROVISIONAL
until the real label is measured; the engine raises LayoutError if anything
falls outside the label.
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


# Layout traced from the owner's reference image (3 x 2 in landscape label), turned
# upright. Field mapping (owner's wording): big line = device_name, PANEL = panel_name,
# DEVICE = device_type.
DEVICE = Template(
    name="device",
    title="Device label",
    fields=(
        Field("device_name", "Device Name", hint="Big title at the top",
              aliases=("device", "tag", "device tag", "name"), column="Device"),
        Field("panel_name", "Panel", hint="Printed after PANEL:",
              aliases=("control panel", "panel name", "cp"), column="Control Panel"),
        Field("device_type", "Device", hint="Printed after DEVICE:",
              aliases=("device description", "device desc", "description", "device type", "type"),
              column="Device Description"),
    ),
    elements=(
        # Block edges: left 5.9 mm, right 70.3 mm = equal 5.9 mm margins on the 76.2 mm label.
        # One fixed title size for EVERY device label (23.2 pt = the largest size at which the
        # widest tag in the owner's extract, PXP12.34567A-1, still fits the box). Only a tag
        # longer than that shrinks or wraps, and the web form / batch review says so.
        TextElement("{device_name}", x_mm=5.9, y_mm=4.77, height_mm=5.67, size_pt=23.2,
                    max_width_mm=64.4, align="center", max_lines=2, band_mm=8.6, font="ttf"),
        # PANEL/DEVICE rows: 12.7 pt (owner: 1 pt below the previous 13.7 pt), same centre line
        TextElement("PANEL:", x_mm=5.9, y_mm=16.28, height_mm=3.05, size_pt=12.7, font="ttf"),
        TextElement("{panel_name}", x_mm=31.4, y_mm=16.28, height_mm=3.05, size_pt=12.7,
                    max_width_mm=38.9, font="ttf"),
        TextElement("DEVICE:", x_mm=5.9, y_mm=24.38, height_mm=3.05, size_pt=12.7, font="ttf"),
        # Long descriptions wrap onto 2 lines at full size (never tiny, never truncated)
        TextElement("{device_type}", x_mm=31.4, y_mm=24.38, height_mm=3.05, size_pt=12.7,
                    max_width_mm=38.9, max_lines=2, band_mm=7.5, shrink_floor=0.9,
                    wrap_anchor="top", baseline=True, font="ttf"),
        TextElement("Support: +1-800-555-0100", x_mm=5.9, y_mm=38.94, height_mm=2.5,
                    size_pt=10.6, max_width_mm=68.67, align="right", font="ttf"),  # +50 dots past block edge
    ),
)

# Binder label, from the owner's reference image (3 x 2 in, upside-down in the image):
# big customer name, CITY / PROJECT / PANEL rows, support line. Formatting is copied from
# the device label (same fonts, sizes, block edges, row pitch, support line). The roll is
# pre-printed with the logo and the reference shows none, so there is no logo or barcode slot.
# Row labels never change size; a long value adapts on its own and stays on the label's baseline.
_ROW = dict(height_mm=3.05, size_pt=12.7, baseline=True, font="ttf")  # 12.7 pt rows
BINDER = Template(
    name="binder",
    title="Binder label",
    fields=(
        Field("company", "Customer Name", hint="Big title at the top",
              aliases=("customer", "company", "company name", "client")),
        Field("city", "City, State", hint="Printed after CITY:",
              aliases=("city", "location")),
        Field("project_number", "Project #", hint="Printed after PROJECT:",
              aliases=("project", "project number", "project no", "job", "job number")),
        Field("panel_number", "Panel Number", hint="Printed after PANEL:",
              aliases=("panel", "panel no", "panel num")),
    ),
    elements=(
        TextElement("{company}", x_mm=5.9, y_mm=4.0, height_mm=7.2,
                    max_width_mm=64.4, align="center", max_lines=2, band_mm=8.6, font="ttf"),
        TextElement("CITY:", x_mm=5.9, y_mm=14.28, **_ROW),
        # A long city shrinks a little, then staggers onto two smaller lines; nothing else moves.
        TextElement("{city}", x_mm=31.4, y_mm=14.28, max_width_mm=38.9, max_lines=2, band_mm=6.0,
                    shrink_floor=0.7, wrap_anchor="top", **_ROW),
        TextElement("PROJECT:", x_mm=5.9, y_mm=22.38, **_ROW),
        TextElement("{project_number}", x_mm=31.4, y_mm=22.38, max_width_mm=38.9, **_ROW),
        TextElement("PANEL:", x_mm=5.9, y_mm=30.48, **_ROW),
        TextElement("{panel_number}", x_mm=31.4, y_mm=30.48, max_width_mm=38.9, **_ROW),
        TextElement("Support: +1-800-555-0100", x_mm=5.9, y_mm=38.94, height_mm=2.5,
                    size_pt=10.6, max_width_mm=68.67, align="right", font="ttf"),
    ),
)

TEMPLATES: dict[str, Template] = {t.name: t for t in (DEVICE, BINDER)}
