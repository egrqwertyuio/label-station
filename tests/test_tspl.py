import dataclasses

import pytest
from PIL import Image

from config import Config, ConfigError
from logo_tool import LogoBitmap, LogoError, png_to_bitmap
from preview import render_preview
from legacy_layouts import BINDER, DEVICE, TEMPLATES
from templates_def import BarcodeElement, LogoElement, Template, TextElement
from tspl import (
    LayoutError, TemplateError, build_job, in_to_dots, mm_to_dots, sanitize_text,
)

# The pre-font device layout using the printer's built-in fixed-width fonts: kept so the
# TEXT-command behaviour (cp850, quoting, truncation, ...) stays covered.
BUILTIN_DEVICE = Template(
    name="device", title="Device label (built-in font)", fields=DEVICE.fields,
    elements=(
        TextElement("{device_type}", 5.4, 3.3, 8.1, max_width_mm=64.4, align="center"),
        TextElement("PANEL:", 5.3, 15.7, 4.2),
        TextElement("{panel_name}", 30.8, 15.7, 4.2, max_width_mm=38.4),
        TextElement("DEVICE:", 5.3, 23.9, 4.2),
        TextElement("{device_name}", 30.8, 23.9, 4.2, max_width_mm=38.4),
        TextElement("Support: +1-555-010-0199", 23.9, 38, 2.1, max_width_mm=52.5, align="right"),
    ),
)

# The pre-font binder layout (4 in label, built-in font, logo, barcode): kept so the logo
# (BITMAP/PUTBMP) and barcode behaviour of the engine stays covered.
BUILTIN_BINDER = Template(
    name="binder", title="Binder label (built-in font)", fields=BINDER.fields,
    elements=(
        LogoElement(x_mm=5, y_mm=3, width_mm=35),
        TextElement("{company}", x_mm=5, y_mm=19, height_mm=6),
        TextElement("{city}", x_mm=5, y_mm=26, height_mm=5),
        TextElement("Project # {project_number}", x_mm=5, y_mm=33, height_mm=5, max_width_mm=50),
        TextElement("Panel {panel_number}", x_mm=5, y_mm=40, height_mm=5),
        BarcodeElement("project_number", x_mm=60, y_mm=33, height_mm=10),
    ),
)

DEVICE_VALS = {"panel_name": "LP-1A", "device_name": "Main Breaker", "device_type": "Breaker 800A"}
BINDER_VALS = {"company": "Acme Corp", "city": "Cleveland, OH",
               "project_number": "24-1187", "panel_number": "MCC-4"}

PREAMBLE = (
    b"SIZE 4.000,2.000\r\nGAP 0.120,0.000\r\nDIRECTION 1,0\r\nDENSITY 8\r\n"
    b"SPEED 3\r\nCODEPAGE 850\r\nCLS\r\n"
)


def cfg(**kw) -> Config:
    kw.setdefault("label_width_in", 4.0)
    return dataclasses.replace(Config(), label_height_in=2.0, **kw)


# ---- units
def test_units():
    assert mm_to_dots(25.4, 300) == 300
    assert mm_to_dots(25.4, 203) == 203
    assert mm_to_dots(5, 300) == 59
    assert in_to_dots(4.0, 300) == 1200
    assert in_to_dots(2.0, 203) == 406


# ---- exact output
SUPPORT = b'TEXT 518,449,"3",0,1,1,"Support: +1-555-010-0199"\r\n'


SUPPORT_3X2 = SUPPORT.replace(b"TEXT 518,", b"TEXT 516,")  # box is clamped to the label edge: 282+618-384


def test_device_label_exact_bytes():
    job = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg())
    assert job.to_bytes() == PREAMBLE + (
        b'TEXT 108,39,"1",0,7,7,"Breaker 800A"\r\n'
        b'TEXT 63,185,"5",0,1,1,"PANEL:"\r\n'
        b'TEXT 364,185,"5",0,1,1,"LP-1A"\r\n'
        b'TEXT 63,282,"5",0,1,1,"DEVICE:"\r\n'
        b'TEXT 364,282,"5",0,1,1,"Main Breaker"\r\n'
        + SUPPORT
        + b"PRINT 1,1\r\n"
    )
    assert (job.width_dots, job.height_dots) == (1200, 600)
    assert job.warnings == []


def test_device_label_on_production_3x2_label():
    c = cfg(label_width_in=3.0)
    vals = {"panel_name": "LP-1A", "device_name": "Main Brkr", "device_type": "Circuit Breaker"}
    job = build_job(BUILTIN_DEVICE, vals, c)
    assert (job.width_dots, job.height_dots) == (900, 600)
    assert job.to_bytes() == PREAMBLE.replace(b"4.000", b"3.000") + (
        b'TEXT 84,39,"2",0,4,4,"Circuit Breaker"\r\n'  # centered in a 761-dot box
        b'TEXT 63,185,"5",0,1,1,"PANEL:"\r\n'
        b'TEXT 364,185,"5",0,1,1,"LP-1A"\r\n'
        b'TEXT 63,282,"5",0,1,1,"DEVICE:"\r\n'
        b'TEXT 364,282,"5",0,1,1,"Main Brkr"\r\n'
        + SUPPORT_3X2
        + b"PRINT 1,1\r\n"
    )
    assert job.warnings == []


def test_value_column_truncates_with_warning_not_silently():
    c = cfg(label_width_in=3.0)
    vals = {"panel_name": "LP-1A", "device_name": "Main Breaker 800A Feeder", "device_type": "X"}
    job = build_job(BUILTIN_DEVICE, vals, c)
    assert b'"Main Breaker 80..."' in job.to_bytes()
    assert job.warnings == ["Text too long, truncated to 'Main Breaker 80...'"]


def test_binder_label_exact_bytes_logo_disabled_no_barcode():
    job = build_job(BUILTIN_BINDER, BINDER_VALS, cfg())
    assert job.to_bytes() == PREAMBLE + (
        b'TEXT 59,224,"4",0,2,2,"Acme Corp"\r\n'
        b'TEXT 59,307,"5",0,1,1,"Cleveland, OH"\r\n'
        b'TEXT 59,390,"5",0,1,1,"Project # 24-1187"\r\n'
        b'TEXT 59,472,"5",0,1,1,"Panel MCC-4"\r\n'
        b"PRINT 1,1\r\n"
    )


def test_copies():
    assert build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(), copies=7).to_bytes().endswith(b"PRINT 7,1\r\n")


def test_engine_is_pure_and_deterministic():
    a = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg()).to_bytes()
    assert a == build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg()).to_bytes()


def test_dpi_scales_geometry_not_content():
    a = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(dpi=300))
    b = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(dpi=203))
    assert (b.width_dots, b.height_dots) == (812, 406)
    assert b'TEXT 42,125,"4",0,1,1,"PANEL:"' in b.to_bytes()  # 5.3 mm, 15.7 mm, 4.2 mm tall at 203 dpi
    assert a.to_bytes() != b.to_bytes()


# ---- logo modes
def test_logo_inline_uses_bitmap():
    logo = LogoBitmap(width_bytes=2, height=2, data=b"\x00\xff\xaa\x55")
    out = build_job(BUILTIN_BINDER, BINDER_VALS, cfg(logo_mode="inline"), logo=logo).to_bytes()
    assert b"BITMAP 59,35,2,2,0," + b"\x00\xff\xaa\x55" + b"\r\n" in out


def test_logo_flash_uses_putbmp():
    out = build_job(BUILTIN_BINDER, BINDER_VALS, cfg(logo_mode="flash")).to_bytes()
    assert b'PUTBMP 59,35,"LOGO.BMP"\r\n' in out
    assert b"BITMAP" not in out


def test_logo_disabled_emits_nothing():
    out = build_job(BUILTIN_BINDER, BINDER_VALS, cfg(logo_mode="disabled")).to_bytes()
    assert b"BITMAP" not in out and b"PUTBMP" not in out


def test_logo_oversized_is_layout_error():
    logo = LogoBitmap(width_bytes=200, height=2, data=b"\x00" * 400)
    with pytest.raises(LayoutError, match="Logo"):
        build_job(BUILTIN_BINDER, BINDER_VALS, cfg(logo_mode="inline"), logo=logo)


def test_logo_missing_file_is_clear_error():
    with pytest.raises(LogoError, match="Cannot read logo"):
        build_job(BUILTIN_BINDER, BINDER_VALS, cfg(logo_mode="inline", logo_path="nope.png"))


def test_png_to_bitmap_polarity(tmp_path):
    p = tmp_path / "l.png"
    im = Image.new("RGB", (16, 2), "white")
    im.putpixel((0, 0), (0, 0, 0))  # one black dot top-left
    im.save(p)
    bm = png_to_bitmap(p, 16)
    assert (bm.width_bytes, bm.height) == (2, 2)
    assert bm.data == b"\x7f\xff\xff\xff"  # 0 bit = black, 1 = white


# ---- barcode
def test_barcode_only_when_enabled():
    assert b"BARCODE" not in build_job(BUILTIN_BINDER, BINDER_VALS, cfg()).to_bytes()
    out = build_job(BUILTIN_BINDER, BINDER_VALS, cfg(barcode_enabled=True)).to_bytes()
    assert b'BARCODE 709,390,"128",118,1,0,3,3,"24-1187"\r\n' in out


def test_barcode_non_ascii_rejected():
    vals = {**BINDER_VALS, "project_number": "Ü-1"}
    with pytest.raises(TemplateError, match="ASCII"):
        build_job(BUILTIN_BINDER, vals, cfg(barcode_enabled=True))


# ---- text safety
def test_quote_escaping():
    out = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "panel_name": 'A"B'}, cfg()).to_bytes()
    assert b'"A\\["]B"' in out


def test_backslash_cannot_forge_escape():
    assert sanitize_text('a\\["]b')[0] == 'a/["]b'


def test_control_chars_become_spaces():
    assert sanitize_text("a\r\nb\x00c")[0] == "a  b c"
    out = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "panel_name": "A\r\nPRINT 99"}, cfg()).to_bytes()
    assert b"PRINT 99" not in out.replace(b"A  PRINT 99", b"")  # stays inside the string


def test_cp850_accents_encoded_single_byte():
    out = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "device_name": "Café"}, cfg()).to_bytes()
    assert b'"Caf\x82"' in out


def test_unencodable_char_replaced_and_warned():
    job = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "device_name": "10€"}, cfg())
    assert b'"10?"' in job.to_bytes()
    assert any("replaced" in w for w in job.warnings)


def test_long_text_shrinks_then_truncates_with_warning():
    long = "X" * 80
    job = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "device_type": long}, cfg())
    assert any("truncated" in w for w in job.warnings)
    line = [c for c in job.to_bytes().split(b"\r\n") if long[:5].encode() in c][0]
    assert line.endswith(b'..."')


def test_medium_text_shrinks_without_truncating():
    # 14 chars can't use the 96-dot size (>= 64 dots/char > 761-dot box); shrinks to font 2 x4.
    job = build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "device_type": "P" * 14}, cfg())
    assert job.warnings == []
    assert b'TEXT 108,39,"2",0,4,4,"' + b"P" * 14 + b'"' in job.to_bytes()


# ---- validation
def test_missing_required_field():
    with pytest.raises(TemplateError, match="Panel"):
        build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "panel_name": "  "}, cfg())


def test_unknown_field_rejected():
    with pytest.raises(TemplateError, match="bogus"):
        build_job(BUILTIN_DEVICE, {**DEVICE_VALS, "bogus": "x"}, cfg())


@pytest.mark.parametrize("n", [0, -1, 1000, "2", True])
def test_bad_copies(n):
    with pytest.raises(TemplateError, match="copies"):
        build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(), copies=n)


def test_label_too_small_is_layout_error():
    small = dataclasses.replace(cfg(), label_width_in=1.0, label_height_in=0.5)
    with pytest.raises(LayoutError):
        build_job(BUILTIN_DEVICE, DEVICE_VALS, small)


# ---- constraint 5: placeholders block everything, mock/preview included
def test_engine_refuses_placeholder_config():
    ph = Config(label_width_in="PLACEHOLDER", label_height_in="PLACEHOLDER")
    for tpl in TEMPLATES.values():
        with pytest.raises(ConfigError, match="PLACEHOLDER"):
            build_job(tpl, DEVICE_VALS if tpl is DEVICE else BINDER_VALS, ph)


def test_preview_refuses_placeholder_config():
    job = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg())
    with pytest.raises(ConfigError, match="label_width_in"):
        render_preview(job, Config())


def test_preview_size_matches_dots():
    job = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg())
    assert render_preview(job, cfg()).size == (1200, 600)


# ---- x_offset_dots: alignment trim applied after layout
def test_x_offset_shifts_every_element_by_exactly_that_many_dots():
    base = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg()).to_bytes().split(b"\r\n")
    moved = build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(x_offset_dots=-5)).to_bytes().split(b"\r\n")
    texts = [(a, b) for a, b in zip(base, moved) if a.startswith(b"TEXT")]
    assert len(texts) == 6
    for a, b in texts:
        xa, rest_a = a[5:].split(b",", 1)
        xb, rest_b = b[5:].split(b",", 1)
        assert int(xb) == int(xa) - 5 and rest_a == rest_b  # y, font, text unchanged


def test_x_offset_does_not_change_wrapping():
    vals = {**DEVICE_VALS, "device_name": "Main Breaker 800A Feeder"}
    a = build_job(BUILTIN_DEVICE, vals, cfg(label_width_in=3.0)).warnings
    b = build_job(BUILTIN_DEVICE, vals, cfg(label_width_in=3.0, x_offset_dots=-5)).warnings
    assert a == b


def test_x_offset_pushing_text_off_the_label_is_layout_error():
    with pytest.raises(LayoutError):
        build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(x_offset_dots=-100))


def test_x_offset_must_be_integer():
    with pytest.raises(ConfigError, match="x_offset_dots"):
        build_job(BUILTIN_DEVICE, DEVICE_VALS, cfg(x_offset_dots=2.5))


# ---- TrueType text (font="ttf"): proportional bold sans rendered to BITMAP
from textraster import FontError, cap_height, fit_ttf, size_for_cap  # noqa: E402
from config import resolve_path, ROOT  # noqa: E402
from tspl import Bitmap, Text  # noqa: E402

FONT = resolve_path("./assets/fonts/LiberationSans-Bold.ttf")
REAL_VALS = {"panel_name": "LP-1A", "device_name": "Main Brkr", "device_type": "Circuit Breaker"}


def bitmaps(job):
    return [c for c in job.commands if isinstance(c, Bitmap)]


def test_device_template_uses_ttf_bitmaps_not_text_commands():
    job = build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0))
    assert not any(isinstance(c, Text) for c in job.commands)
    assert len(bitmaps(job)) == 6
    assert job.warnings == []
    assert job.to_bytes().count(b"BITMAP ") == 6


def test_ttf_positions_follow_layout_in_dots():
    # PANEL: (5.9 mm, cap top 16.15 mm) and the value column (31.4 mm) at 300 dpi
    bms = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))
    panel, value = bms[1], bms[2]
    assert 70 <= panel.x <= 74
    assert abs(panel.y - 191) <= 2  # cap top at 16.15 mm
    assert 371 <= value.x <= 375
    assert abs(panel.y - value.y) <= 1  # same row


def test_ttf_x_offset_shifts_every_bitmap_exactly():
    a = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))
    b = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0, x_offset_dots=-15)))
    assert [(p.x - q.x, p.y - q.y) for p, q in zip(a, b)] == [(15, 0)] * 6


def test_ttf_cap_height_matches_request():
    for mm in (2.4, 3.6, 8.0):
        want = mm_to_dots(mm, 300)
        assert abs(cap_height(FONT, size_for_cap(FONT, want)) - want) <= 1


def test_ttf_text_is_proportional_and_has_ink():
    narrow = fit_ttf("iiiiii", 40, 2000, FONT)[2]
    wide = fit_ttf("WWWWWW", 40, 2000, FONT)[2]
    assert wide > 2 * narrow  # fixed-width fonts would be equal
    bm = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))[0].bitmap
    assert len(bm.data) == bm.width_bytes * bm.height
    assert any(byte != 0xFF for byte in bm.data)   # some black (0) bits


def test_ttf_shrinks_before_truncating_then_truncates_with_warning():
    t, size, w, cut = fit_ttf("Main Breaker", 43, 453, FONT)
    assert not cut and w <= 453
    t, size, w, cut = fit_ttf("Main Breaker 800A Feeder Panel", 43, 453, FONT)
    assert cut and t.endswith("...") and w <= 453
    job = build_job(BINDER, {**SHORT_BINDER, "city": "X" * 70},
                    cfg(label_width_in=3.0))  # binder rows never wrap
    assert len(job.warnings) == 1 and "truncated" in job.warnings[0]


def test_ttf_right_and_center_align_inside_their_box():
    def one(align):
        t = Template(name="t", title="t", fields=DEVICE.fields, elements=(
            TextElement("Hi", x_mm=10, y_mm=5, height_mm=4, max_width_mm=30, align=align, font="ttf"),))
        return bitmaps(build_job(t, REAL_VALS, cfg(label_width_in=3.0)))[0]
    left, mid, right = one("left"), one("center"), one("right")
    box_l, box_r = mm_to_dots(10, 300), mm_to_dots(10, 300) + mm_to_dots(30, 300)
    assert abs(left.x - box_l) <= 4
    assert abs((right.x + right.bitmap.width_dots) - box_r) <= 8   # bitmap padded to 8
    assert left.x < mid.x < right.x
    assert abs((mid.x + mid.bitmap.width_dots / 2) - (box_l + box_r) / 2) <= 8


def test_device_block_is_centered_and_edges_line_up():
    left = mm_to_dots(DEVICE.elements[0].x_mm, 300)
    right = left + mm_to_dots(DEVICE.elements[0].max_width_mm, 300)
    assert abs(left - (in_to_dots(3.0, 300) - right)) <= 1          # equal side margins
    support = DEVICE.elements[-1]
    # support is right-aligned in a box owner-tuned to end 50 dots past the block's right edge
    assert support.align == "right" and mm_to_dots(support.x_mm, 300) == left
    assert abs(mm_to_dots(support.x_mm, 300) + mm_to_dots(support.max_width_mm, 300) - (right + 50)) <= 1
    for el in (DEVICE.elements[1], DEVICE.elements[3]):             # PANEL:/DEVICE: on left edge
        assert mm_to_dots(el.x_mm, 300) == left
    for el in (DEVICE.elements[2], DEVICE.elements[4]):             # value column ends on right edge
        assert abs(mm_to_dots(el.x_mm, 300) + mm_to_dots(el.max_width_mm, 300) - right) <= 1


def test_support_line_is_exactly_10_6_pt():
    from textraster import text_width
    sup = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))[-1]
    assert round(10.6 * 300 / 72) == 44
    assert abs(sup.bitmap.width_dots - text_width(FONT, 44, "Support: +1-555-010-0199")) <= 8


def test_ttf_missing_font_is_clear_error():
    with pytest.raises(FontError, match="Cannot load font"):
        build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0, ttf_font_path="nope.ttf"))


def test_resolve_path_is_relative_to_app_dir_not_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert resolve_path("./assets/fonts/LiberationSans-Bold.ttf") == str(
        ROOT / "assets" / "fonts" / "LiberationSans-Bold.ttf")
    build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0))  # still finds the font from another CWD


def test_ttf_preview_draws_the_bitmaps():
    c = cfg(label_width_in=3.0)
    img = render_preview(build_job(DEVICE, REAL_VALS, c), c)
    assert img.size == (900, 600)
    assert img.crop((50, 30, 800, 120)).convert("L").getextrema()[0] < 50  # black ink present


def ink_right(b):
    """Absolute x of the rightmost black pixel of a Bitmap command."""
    from PIL import Image, ImageOps
    img = Image.frombytes("1", (b.bitmap.width_dots, b.bitmap.height), b.bitmap.data).convert("L")
    return b.x + ImageOps.invert(img).getbbox()[2]


def test_explicit_box_beats_right_margin_but_not_the_label_edge():
    def one(width_mm):
        t = Template(name="t", title="t", fields=DEVICE.fields, elements=(
            TextElement("Hello", x_mm=40, y_mm=5, height_mm=4, max_width_mm=width_mm,
                        align="right", font="ttf"),))
        return build_job(t, REAL_VALS, cfg(label_width_in=3.0))
    inside_margin = mm_to_dots(40, 300) + mm_to_dots(35, 300)   # box ends 1.2 mm from the edge
    assert inside_margin > 900 - mm_to_dots(3, 300)              # beyond the old 3 mm guard
    assert ink_right(bitmaps(one(35))[0]) > 900 - mm_to_dots(3, 300) - 20  # really uses that room
    assert ink_right(bitmaps(one(35))[0]) <= 900                 # ...ink still on the label
    assert ink_right(bitmaps(one(200))[0]) <= 900                # absurdly wide box is clamped


def test_panel_and_device_rows_are_12_7_pt_and_keep_their_centre_line():
    from textraster import cap_height, size_for_cap
    rows = DEVICE.elements[1:5]
    assert [e.size_pt for e in rows] == [12.7] * 4
    old_px = size_for_cap(FONT, mm_to_dots(3.3, 300))             # the previous cap-based size
    assert (old_px, round(12.7 * 300 / 72)) == (57, 53)           # 13.68 pt -> 12.7 pt (-1 pt)
    bms = bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))
    panel = bms[1]                                                # all-caps text: bitmap top = cap top
    centre = panel.y + cap_height(FONT, 53) / 2
    assert abs(centre - (mm_to_dots(16.15, 300) + 39 / 2)) <= 1.5  # same centre line as before
    assert abs(panel.y - bms[2].y) <= 1 and abs(bms[3].y - bms[4].y) <= 1


# ---- binder label (from the original label spec) and size groups
SHORT_BINDER = {"company": "Acme Corp", "city": "Cleveland, OH",
                "project_number": "24-1187", "panel_number": "MCC-4"}


def ink_box(b):
    from PIL import Image, ImageOps
    img = Image.frombytes("1", (b.bitmap.width_dots, b.bitmap.height), b.bitmap.data).convert("L")
    l, t, r, bt = ImageOps.invert(img).getbbox()
    return b.x + l, b.y + t, b.x + r, b.y + bt


def test_binder_copies_the_device_label_formatting():
    import dataclasses as dc
    layout = lambda el: (el.x_mm, el.max_width_mm, el.align, el.max_lines, el.band_mm, el.font)
    assert layout(BINDER.elements[0]) == layout(DEVICE.elements[0])    # big centred title, same box
    assert DEVICE.elements[0].size_pt == 23.2 and BINDER.elements[0].size_pt is None  # fixed vs dynamic
    assert BINDER.elements[-1] == DEVICE.elements[-1]                 # identical support line
    rows = BINDER.elements[1:7]
    assert all(e.font == "ttf" and e.size_pt == 12.7 for e in rows)    # device row size
    assert [e.x_mm for e in rows] == [5.9, 31.4] * 3                   # label col / value col
    ys = [rows[i].y_mm for i in (0, 2, 4)]
    dev = [DEVICE.elements[1].y_mm, DEVICE.elements[3].y_mm]
    assert abs((ys[1] - ys[0]) - (dev[1] - dev[0])) < 0.05           # same pitch as the device rows
    assert abs((dev[0] - ys[0]) - 2.0) < 0.05                        # owner: rows moved up 2 mm
    assert abs((ys[2] - ys[1]) - (ys[1] - ys[0])) < 0.05              # even pitch
    assert not any(isinstance(e, (LogoElement, BarcodeElement)) for e in BINDER.elements)


def test_binder_renders_title_three_rows_and_support():
    c = cfg(label_width_in=3.0)
    job = build_job(BINDER, SHORT_BINDER, c)
    bms = bitmaps(job)
    assert len(bms) == 8 and not any(isinstance(x, Text) for x in job.commands)
    assert job.warnings == []
    boxes = [ink_box(b) for b in bms]
    assert all(b[3] <= 600 - 40 for b in boxes)                       # nothing near the bottom edge
    row_tops = [boxes[i][1] for i in (1, 3, 5)]
    assert all(abs((b - a) - mm_to_dots(8.1, 300)) <= 6 for a, b in zip(row_tops, row_tops[1:]))
    assert boxes[6][3] < boxes[7][1]                                  # last row clear of support line
    support_dev = ink_box(bitmaps(build_job(DEVICE, REAL_VALS, c))[-1])
    assert boxes[7] == support_dev or abs(boxes[7][1] - support_dev[1]) <= 1


def test_a_long_city_staggers_without_touching_any_other_text():
    c = cfg(label_width_in=3.0)
    a = bitmaps(build_job(BINDER, SHORT_BINDER, c))
    job = build_job(BINDER, {**SHORT_BINDER, "city": "Indianapolis Heights Township, IN"}, c)
    b = bitmaps(job)
    assert len(b) == len(a) + 1 and job.warnings == []        # the city became two lines
    assert job.notes == ["'Indianapolis Heights Township, IN' wrapped onto 2 lines"]
    for i in (0, 1):                                         # title and CITY: label
        assert b[i] == a[i]
    for i in range(3, 8):                                    # PROJECT/PANEL rows and the support line
        assert b[i + 1] == a[i], i                           # same pixels at the same position
    l1, l2, project = ink_box(b[2]), ink_box(b[3]), ink_box(b[4])
    assert l2[1] > l1[3] - 6 and l2[3] < project[1] - 8      # two lines, clear of the PROJECT row
    assert (l1[3] - l1[1]) < (ink_box(a[1])[3] - ink_box(a[1])[1])   # smaller than the CITY: label


def title_boxes(job):
    return [ink_box(b) for b in bitmaps(job)[:2]]


def test_normal_names_are_untouched_by_wrapping_and_have_no_notes():
    c = cfg(label_width_in=3.0)
    for name in ("LUK", "Acme Corp"):
        job = build_job(BINDER, {**SHORT_BINDER, "company": name}, c)
        assert job.warnings == [] and job.notes == []
        assert len(bitmaps(job)) == 8                       # one bitmap per text element


def test_medium_name_shrinks_on_one_line_and_says_so():
    job = build_job(BINDER, {**SHORT_BINDER, "company": "Acme Industrial Corp"}, cfg(label_width_in=3.0))
    assert len(bitmaps(job)) == 8 and job.warnings == []
    assert len(job.notes) == 1 and "shrunk" in job.notes[0]


def test_long_name_wraps_onto_two_centred_lines_inside_the_title_band():
    c = cfg(label_width_in=3.0)
    job = build_job(BINDER, {**SHORT_BINDER, "company": "University of Cleveland Medical Center"}, c)
    assert len(bitmaps(job)) == 9 and job.warnings == []     # title became two bitmaps
    assert job.notes == ["'University of Cleveland Medical Center' wrapped onto 2 lines"]
    (l1, t1, r1, b1), (l2, t2, r2, b2) = title_boxes(job)
    assert t2 > b1 - 6                                        # second line below the first
    assert abs((l1 + r1) / 2 - (l2 + r2) / 2) <= 6 and abs((l1 + r1) / 2 - 450) <= 8   # centred on the 900-dot label (test cfg has no trim)
    rows_top = ink_box(bitmaps(job)[2])[1]
    assert b2 < rows_top - 20                                 # wrapped title stays above the CITY row


def test_overlong_name_truncates_last_line_with_a_warning():
    long_ = "Cleveland Children Hospital Medical Center North Campus Building"
    job = build_job(BINDER, {**SHORT_BINDER, "company": long_}, cfg(label_width_in=3.0))
    assert len(job.warnings) == 1 and "truncated" in job.warnings[0] and "..." in job.warnings[0]
    assert all(ink_box(b)[2] <= 900 for b in bitmaps(job))


def test_one_huge_word_truncates_on_a_single_line():
    job = build_job(BINDER, {**SHORT_BINDER, "company": "X" * 60}, cfg(label_width_in=3.0))
    assert len(bitmaps(job)) == 8 and "truncated" in job.warnings[0]


def test_characters_the_font_cannot_draw_are_replaced_and_warned():
    from textraster import missing_chars
    assert missing_chars("Café ñ Ω A-1", FONT) == []        # Latin-1 and Greek are covered
    assert missing_chars("A日✓", FONT) == ["✓", "日"]
    job = build_job(BINDER, {**SHORT_BINDER, "city": "Z日rich"}, cfg(label_width_in=3.0))
    assert any("cannot print" in w and "日" in w for w in job.warnings)


def test_device_title_wraps_too():
    vals = {**REAL_VALS, "device_name": "Main Distribution Switchboard Incoming Feeder"}
    job = build_job(DEVICE, vals, cfg(label_width_in=3.0))
    assert len(bitmaps(job)) == 7 and job.warnings == [] and "wrapped" in job.notes[0]


def test_only_the_city_value_can_wrap():
    job = build_job(BINDER, {**SHORT_BINDER, "project_number": "ABCDEFGHIJKLMNOPQRSTU"},
                    cfg(label_width_in=3.0))
    assert len(bitmaps(job)) == 8                              # project number never wraps
    assert job.notes == ["'ABCDEFGHIJKLMNOPQRSTU' shrunk to 60% to fit"]


def test_a_shrunk_value_stays_on_its_labels_baseline():
    bms = bitmaps(build_job(BINDER, {**SHORT_BINDER, "project_number": "ABCDEFGHIKLMNOPRSTUVWX"},
                            cfg(label_width_in=3.0)))        # no J/Q: nothing dips below the baseline
    label, value = ink_box(bms[3]), ink_box(bms[4])            # PROJECT: and its (shrunk) value
    assert (value[3] - value[1]) < (label[3] - label[1]) - 8   # the value really is smaller
    assert abs(value[3] - label[3]) <= 3                       # ...and sits on the same baseline


# ---- device row: long descriptions wrap at full size instead of shrinking or truncating
def test_long_device_description_wraps_at_full_row_size_beside_its_label():
    c = cfg(label_width_in=3.0)
    short = bitmaps(build_job(DEVICE, REAL_VALS, c))
    job = build_job(DEVICE, {**REAL_VALS, "device_type": "VARIABLE FREQUENCY DRIVE"}, c)
    assert job.warnings == [] and "wrapped" in job.notes[0]
    bms = bitmaps(job)
    assert len(bms) == len(short) + 1                              # the description became 2 lines
    label, line1, line2 = ink_box(bms[3]), ink_box(bms[4]), ink_box(bms[5])
    assert abs(line1[1] - label[1]) <= 2                           # first line level with DEVICE:
    assert line2[1] > line1[3] and line2[3] < ink_box(bms[-1])[1] - 20   # 2nd line clear of support
    assert abs((line1[3] - line1[1]) - (label[3] - label[1])) <= 6      # same size as the label


def test_short_descriptions_stay_on_one_line_and_longer_ones_wrap():
    c = cfg(label_width_in=3.0)
    one = build_job(DEVICE, {**REAL_VALS, "device_type": "PHOTOEYE"}, c)
    assert len(bitmaps(one)) == 6 and not any("PHOTOEYE" in n for n in one.notes)
    two = build_job(DEVICE, {**REAL_VALS, "device_type": "PULLCORD SWITCH"}, c)   # needs < 90% on one line
    assert len(bitmaps(two)) == 7 and any("PULLCORD SWITCH" in n and "wrapped" in n for n in two.notes)


def test_text_element_validates_new_options():
    with pytest.raises(ValueError):
        TextElement("x", 0, 0, 3, max_lines=2, shrink_floor=0.1)
    with pytest.raises(ValueError):
        TextElement("x", 0, 0, 3, wrap_anchor="bottom")


# ---- device titles are one fixed size; binder titles stay dynamic
WIDEST_REAL_IDS = ["PEV32.32025A-1", "AXM32.32025A-1", "INTE33.33135-1", "VFD33.33307B", "AH32.32240-1"]


def title_ink_height(template, vals, c):
    box = ink_box(bitmaps(build_job(template, vals, c))[0])
    return box[3] - box[1]


def test_every_device_title_has_the_same_size_whatever_the_text():
    c = cfg(label_width_in=3.0)
    heights = {name: title_ink_height(DEVICE, {**REAL_VALS, "device_name": name}, c)
               for name in ["LUK", "X1", "A", *WIDEST_REAL_IDS]}
    assert max(heights.values()) - min(heights.values()) <= 3, heights   # round glyphs overshoot a little
    assert abs(heights["LUK"] - 67) <= 3                              # 23.2 pt caps, 5.7 mm


def test_the_widest_real_tags_fit_at_that_size_with_no_note_or_warning():
    c = cfg(label_width_in=3.0)
    for name in WIDEST_REAL_IDS:
        job = build_job(DEVICE, {**REAL_VALS, "device_name": name}, c)
        assert job.warnings == [] and not [n for n in job.notes if name in n], name
        l, _, r, _ = ink_box(bitmaps(job)[0])
        assert l >= mm_to_dots(5.9, 300) - 4 and r <= mm_to_dots(5.9 + 64.4, 300) + 4   # inside the box


def test_only_a_tag_longer_than_the_data_shrinks_and_it_says_so():
    c = cfg(label_width_in=3.0)
    job = build_job(DEVICE, {**REAL_VALS, "device_name": "PEV32.32025A-1-EXTRA"}, c)   # 19 chars
    assert any("PEV32.32025A-1-EXTRA" in n and "shrunk" in n for n in job.notes)
    assert title_ink_height(DEVICE, {**REAL_VALS, "device_name": "PEV32.32025A-1-EXTRA"}, c) < 67


def test_title_stays_on_its_old_centre_line_at_the_new_size():
    box = ink_box(bitmaps(build_job(DEVICE, REAL_VALS, cfg(label_width_in=3.0)))[0])
    centre = (box[1] + box[3]) / 2
    assert abs(centre - mm_to_dots(7.6, 300)) <= 6                    # 4.0 mm top + 3.6 mm half-cap


def test_binder_titles_stay_dynamic():
    c = cfg(label_width_in=3.0)
    short = title_ink_height(BINDER, {**SHORT_BINDER, "company": "Acme"}, c)
    long_ = title_ink_height(BINDER, {**SHORT_BINDER, "company": "Acme Industrial Corp"}, c)
    assert short > long_ + 8                                           # fits the box, so size follows text


@pytest.mark.parametrize("tpl_name, values", [
    ("device", {"device_name": "AXM32.1-1", "panel_name": "CP-32", "device_type": "MOTOR PULLCORD SWITCH ASSEMBLY"}),
    ("binder", {"company": "University of Cleveland Medical Center", "city": "Indianapolis Heights Township, IN",
                "project_number": "24-1187", "panel_number": "MCC-4"})])
def test_builtin_labels_fit_the_real_1_75_inch_stock(tpl_name, values):
    job = build_job(TEMPLATES[tpl_name], values, dataclasses.replace(cfg(), label_height_in=1.75))
    assert b"SIZE 4.000,1.750" in job.to_bytes()          # every element stays inside the shorter label (else LayoutError)
    assert not [w for w in job.warnings if "too long" not in w]
