"""The original hand-coded Device/Binder layouts. They are no longer the standard labels (those are
assets/templates/*.labeltpl.json); the engine tests keep using them as fixtures for wrapping, shrinking and
row alignment."""
from templates_def import Field, Template, TextElement

# Layout traced from the owner's reference image (3 x 1.75 in landscape label), turned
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
        # widest tag in the owner's extract, PEV32.32025A-1, still fits the box). Only a tag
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
        TextElement("Support: +1-555-010-0199", x_mm=5.9, y_mm=38.94, height_mm=2.5,
                    size_pt=10.6, max_width_mm=68.67, align="right", font="ttf"),  # +50 dots past block edge
    ),
)

# Binder label, from the owner's reference image (3 x 1.75 in, upside-down in the image):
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
        TextElement("Support: +1-555-010-0199", x_mm=5.9, y_mm=38.94, height_mm=2.5,
                    size_pt=10.6, max_width_mm=68.67, align="right", font="ttf"),
    ),
)

TEMPLATES: dict[str, Template] = {t.name: t for t in (DEVICE, BINDER)}
