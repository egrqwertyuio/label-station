import copy
import io
import json

import pytest

import app as appmod
import custom_templates as ct
import qr_tool
import tspl
from config import load_config
from tspl import LayoutError, build_job
from test_app import write_cfg

BASE = {
    "format": "labelstation-template", "version": 1, "title": "QR tag", "width_mm": 76.2, "height_mm": 50.8,
    "fields": [{"name": "part", "label": "Part", "required": True},
               {"name": "rev", "label": "Rev", "required": False}],
    "elements": [{"type": "qr", "text": "https://example.com/p/{part}", "x_mm": 10, "y_mm": 8, "size_mm": 30}],
}


def tpl(**qr):
    d = copy.deepcopy(BASE)
    d["elements"][0].update(qr)
    return d


@pytest.fixture
def cfg(tmp_path):
    return load_config(str(write_cfg(tmp_path)))


@pytest.fixture
def seen(monkeypatch):
    """Capture the message handed to the QR encoder."""
    calls = []
    real = tspl.qr_bitmap

    def spy(content, size, ecc):
        calls.append((content, size, ecc))
        return real(content, size, ecc)
    monkeypatch.setattr(tspl, "qr_bitmap", spy)
    return calls


def bitmap_modules(bm, side, cell):
    """Read a printed QR bitmap back into a module matrix (1 = black dot)."""
    rows = []
    for r in range(side // cell):
        row = bm.data[r * cell * bm.width_bytes:(r * cell + 1) * bm.width_bytes]
        rows.append([0 if row[(c * cell) // 8] & (0x80 >> ((c * cell) % 8)) else 1 for c in range(side // cell)])
    return rows


@pytest.mark.parametrize("ecc", "LMQH")
@pytest.mark.parametrize("text", ["https://example.com/p/X-100", "PN:123-456|rev A", "héllo ✓ wörld"])
def test_bitmap_is_exactly_the_encoders_matrix(text, ecc):
    bm, side, cell = qr_tool.qr_bitmap(text, 354, ecc)
    code = qr_tool.segno.make(text, error=ecc, micro=False, boost_error=False)
    n = code.symbol_size(border=0)[0]
    assert side == n * cell and cell == 354 // n and side <= 354
    assert bitmap_modules(bm, side, cell) == [list(map(int, row)) for row in code.matrix]
    assert bm.width_bytes * 8 >= side and len(bm.data) == bm.width_bytes * bm.height


def test_finder_patterns_are_black_in_three_corners():
    bm, side, cell = qr_tool.qr_bitmap("X", 300, "M")
    m = bitmap_modules(bm, side, cell)
    n = len(m)
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        assert all(m[r0][c0 + i] == 1 for i in range(7)) and all(m[r0 + 6][c0 + i] == 1 for i in range(7))


def test_placeholders_fill_in_and_url_encoding_touches_only_values(cfg, seen):
    build_job(ct.parse_template(tpl()), {"part": "A B/C&d=é", "rev": ""}, cfg)
    assert seen[-1][0] == "https://example.com/p/A B/C&d=é"                 # message as typed
    build_job(ct.parse_template(tpl(url_encode=True)), {"part": "A B/C&d=é", "rev": ""}, cfg)
    assert seen[-1][0] == "https://example.com/p/A%20B%2FC%26d%3D%C3%A9"      # value encoded, template text not
    build_job(ct.parse_template(tpl(text="static text", ecc="H")), {"part": "x", "rev": ""}, cfg)
    assert seen[-1][0] == "static text" and seen[-1][2] == "H"


def test_no_qr_when_every_field_it_uses_is_blank(cfg, seen):
    job = build_job(ct.parse_template(tpl(text="https://x/r/{rev}")), {"part": "P", "rev": ""}, cfg)
    assert not seen and not any(type(c).__name__ == "Bitmap" for c in job.commands)
    build_job(ct.parse_template(tpl(text="https://x/{part}?r={rev}")), {"part": "P", "rev": ""}, cfg)
    assert seen[-1][0] == "https://x/P?r="                                      # one field filled: still printed


def test_qr_is_placed_with_the_alignment_trim(cfg):
    job = build_job(ct.parse_template(tpl()), {"part": "X-100", "rev": ""}, cfg)
    bm = [c for c in job.commands if type(c).__name__ == "Bitmap"][0]
    assert (bm.x, bm.y) == (118 - 10, 94)                                       # 10 mm / 8 mm @300 dpi, -10 trim


def test_too_small_or_too_much_text_or_off_label(cfg):
    with pytest.raises(LayoutError, match="at least"):
        build_job(ct.parse_template(tpl(size_mm=5, text="x" * 200)), {"part": "x", "rev": ""}, cfg)
    with pytest.raises(LayoutError, match="too much text"):
        build_job(ct.parse_template(tpl(text="😀" * 500, size_mm=40, ecc="H")), {"part": "x", "rev": ""}, cfg)
    with pytest.raises(LayoutError):
        build_job(ct.parse_template(tpl(x_mm=60)), {"part": "x", "rev": ""}, cfg)
    job = build_job(ct.parse_template(tpl(size_mm=14, text="x" * 200)), {"part": "x", "rev": ""}, cfg)
    assert any("may not scan" in w for w in job.warnings)                      # modules of only 2 dots


@pytest.mark.parametrize("patch, msg", [
    ({"text": "{nope}"}, "not one of"), ({"text": "{part.x}"}, "not one of"), ({"text": ""}, "content"),
    ({"ecc": "Z"}, "error correction"), ({"size_mm": 2}, "size"), ({"size_mm": 80}, "size"),
    ({"url_encode": "yes"}, "url_encode"), ({"width_mm": 5}, "unknown"), ({"x_mm": -1}, "x"),
])
def test_bad_qr_settings_are_rejected(patch, msg):
    with pytest.raises(ct.TemplateFileError, match=msg):
        ct.parse_template(tpl(**patch))


def test_qr_label_through_the_web_app(tmp_path, monkeypatch):
    (tmp_path / "lp0").write_bytes(b"")
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path)))
    monkeypatch.setattr(appmod, "MOCK", True)
    appmod._custom.clear()
    appmod.app.config["TESTING"] = True
    c = appmod.app.test_client()
    j = c.post("/api/designer/preview", json={"template": tpl(), "values": {"part": "X-100"}}).get_json()
    assert j["ok"] and j["image"].startswith("data:image/png")
    r = c.post("/custom/upload", data={"file": (io.BytesIO(json.dumps(tpl()).encode()), "q.json")},
               content_type="multipart/form-data")
    name = r.headers["Location"].rsplit("/", 1)[1]
    assert c.post(f"/print/{name}", data={"part": "X-100", "rev": "", "copies": "1"}).status_code == 303
    assert b"BITMAP" in next((tmp_path / "run").glob("*.prn")).read_bytes()
