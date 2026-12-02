import copy
import io
import json

import pytest

import app as appmod
import custom_templates as ct
from config import load_config
from tspl import build_job
from test_app import write_cfg

GOOD = {
    "format": "labelstation-template", "version": 1, "title": "Part tag",
    "width_mm": 101.6, "height_mm": 50.8,
    "fields": [{"name": "part", "label": "Part Number", "required": True, "sample": "X-100"},
               {"name": "desc", "label": "Description", "required": False}],
    "elements": [
        {"type": "text", "text": "{part}", "x_mm": 5, "y_mm": 5, "size_pt": 28, "width_mm": 90, "align": "center"},
        {"type": "text", "text": "Desc: {desc}", "x_mm": 5, "y_mm": 25, "size_pt": 12, "width_mm": 90, "max_lines": 2},
    ],
}


def mod(**over):
    d = copy.deepcopy(GOOD)
    d.update(over)
    return d


def test_good_file_becomes_a_template():
    tpl = ct.parse_template(json.dumps(GOOD))
    assert tpl.title == "Part tag" and (tpl.width_mm, tpl.height_mm) == (101.6, 50.8)
    assert [f.name for f in tpl.fields] == ["part", "desc"] and not tpl.fields[1].required
    assert len(tpl.elements) == 2 and tpl.elements[1].max_lines == 2
    assert tpl.name == ct.parse_template(json.dumps(GOOD)).name          # same file -> same id
    assert tpl.name != ct.parse_template(mod(title="Other")).name


def test_template_size_overrides_the_config_size(tmp_path):
    cfg = load_config(str(write_cfg(tmp_path)))                            # config says 3x2 in
    job = build_job(ct.parse_template(GOOD), {"part": "X-100", "desc": ""}, cfg)
    assert job.to_bytes().startswith(b"SIZE 4.000,2.000")
    assert (job.width_dots, job.height_dots) == (1200, 600)


@pytest.mark.parametrize("bad, msg", [
    (b"not json", "not valid JSON"),
    (b"[1,2]", "not a label template"),
    (json.dumps(mod(version=2)), "Unsupported"),
    (json.dumps(mod(width_mm=500)), "width"),
    (json.dumps(mod(width_mm=float("nan"))), "number"),
    (json.dumps(mod(title="")), "Title"),
    (json.dumps(mod(extra=1)), "unknown"),
    (json.dumps(mod(fields=[])), "1-12 fields"),
    (json.dumps(mod(elements=[])), "1-40 elements"),
])
def test_bad_files_are_rejected_with_a_reason(bad, msg):
    with pytest.raises(ct.TemplateFileError, match=msg):
        ct.parse_template(bad)


def test_field_rules():
    for bad in ("Part", "1part", "copies", "a" * 30, "has space"):
        d = mod(); d["fields"][0]["name"] = bad
        with pytest.raises(ct.TemplateFileError):
            ct.parse_template(d)
    d = mod(); d["fields"][1]["name"] = "part"
    with pytest.raises(ct.TemplateFileError, match="two fields"):
        ct.parse_template(d)


@pytest.mark.parametrize("text", [
    "{part.__class__}", "{part[0]}", "{part!r}", "{part:>10}", "{nope}", "{{part}}", "oops {", "}",
    "{0}", "{}",
])
def test_text_can_only_hold_plain_known_placeholders(text):
    d = mod(); d["elements"][0]["text"] = text
    with pytest.raises(ct.TemplateFileError):
        ct.parse_template(d)


def test_element_rules():
    for key, val in (("x_mm", -1), ("y_mm", 999), ("size_pt", 2), ("size_pt", True), ("align", "top"),
                     ("max_lines", 3), ("width_mm", 0), ("type", "image"), ("font", "x")):
        d = mod(); d["elements"][0][key] = val
        with pytest.raises(ct.TemplateFileError):
            ct.parse_template(d)


# ---- through the web app
@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "lp0").write_bytes(b"")
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path)))
    monkeypatch.setattr(appmod, "MOCK", True)
    appmod._custom.clear(); appmod._results.clear(); appmod._reviews.clear()
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def upload(client, data, **kw):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return client.post("/custom/upload", data={"file": (io.BytesIO(body), "t.labeltpl.json")},
                       content_type="multipart/form-data", **kw)


def test_upload_registers_the_template_and_opens_its_form(client):
    r = upload(client, GOOD)
    assert r.status_code == 303
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert 'name="part"' in page and 'name="desc"' in page and "Part tag" in page
    assert "Part tag" in client.get("/").get_data(as_text=True)
    assert upload(client, GOOD).headers["Location"] == r.headers["Location"]   # idempotent
    assert len(appmod._custom) == 1


def test_upload_errors_are_shown_and_nothing_is_registered(client):
    r = upload(client, b"garbage")
    assert r.status_code == 422 and "not valid JSON" in r.get_data(as_text=True)
    j = upload(client, b"garbage", headers={"Accept": "application/json"})
    assert j.status_code == 422 and not j.get_json()["ok"]
    assert not appmod._custom
    assert client.post("/custom/upload").status_code == 422                    # no file


def test_unknown_custom_template_asks_to_upload_again(client):
    r = client.get("/label/cdeadbeef00")
    assert r.status_code == 404 and "Upload the template file again" in r.get_data(as_text=True)


def test_custom_label_prints_at_its_own_size_and_never_touches_disk(client, tmp_path, monkeypatch):
    name = upload(client, GOOD).headers["Location"].rsplit("/", 1)[1]
    r = client.post(f"/print/{name}", data={"part": "X-100", "desc": "Bracket", "copies": "2"})
    assert r.status_code == 303
    prn = next((tmp_path / "run").glob(f"{name}-*.prn")).read_bytes()
    assert prn.startswith(b"SIZE 4.000,2.000") and b"PRINT 2,1" in prn
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.yaml", "lp0", "run"]


def test_custom_template_works_with_the_spreadsheet_batch(client, tmp_path):
    name = upload(client, GOOD).headers["Location"].rsplit("/", 1)[1]
    starter = client.get(f"/batch/{name}/starter.csv").get_data(as_text=True)
    assert "Part Number" in starter and "Description" in starter
    csv_ = b"Part Number,Description\r\nA-1,First\r\nB-2,Second\r\n"
    r = client.post(f"/batch/{name}/upload", data={"file": (io.BytesIO(csv_), "p.csv"), "header": "auto"},
                    content_type="multipart/form-data")
    assert r.status_code == 303
    review = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "A-1" in review and "B-2" in review


def test_designer_page_and_live_preview(client):
    page = client.get("/designer").get_data(as_text=True)
    assert "Label Designer" in page and "designer.js" in page
    j = client.post("/api/designer/preview", json={"template": GOOD, "values": {"part": "X-100"}}).get_json()
    assert j["ok"] and j["image"].startswith("data:image/png;base64,")
    bad = client.post("/api/designer/preview", json={"template": mod(title="")}).get_json()
    assert not bad["ok"] and "Title" in bad["error"]
    assert not appmod._custom                                                  # previews store nothing


def test_template_that_does_not_fit_is_refused_on_upload(client):
    d = mod(); d["elements"][0].update(x_mm=100, width_mm=1.6, y_mm=50, size_pt=60)
    r = upload(client, d, headers={"Accept": "application/json"})
    assert r.status_code == 422 and not appmod._custom


def test_custom_cap_evicts_the_oldest(client):
    for i in range(appmod.MAX_CUSTOM + 3):
        assert upload(client, mod(title=f"T{i}")).status_code == 303
    assert len(appmod._custom) == appmod.MAX_CUSTOM


# ---- fonts and pictures
import base64

from PIL import Image


def png_b64(size=(40, 20), color=(0, 0, 0, 255), fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size, color if fmt == "PNG" else color[:3]).save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode()


def with_image(**over):
    d = mod()
    d["elements"].append({"type": "image", "data": "data:image/png;base64," + png_b64(),
                          "x_mm": 60, "y_mm": 30, "width_mm": 20, **over})
    return d


def render(tmp_path, d, values):
    cfg = load_config(str(write_cfg(tmp_path)))
    return build_job(ct.parse_template(d), values, cfg)


def test_every_listed_font_exists_and_the_choice_changes_the_print(tmp_path):
    import os
    for key, (_, path) in ct.FONTS.items():
        assert not path or os.path.exists(os.path.join(os.path.dirname(ct.__file__), path)), key
    outs = set()
    for key in ct.FONTS:
        d = mod(); d["elements"][0]["font"] = key
        outs.add(render(tmp_path, d, {"part": "X-100", "desc": ""}).to_bytes())
    assert len(outs) == len(ct.FONTS)                      # each font really draws differently
    d = mod(); d["elements"][0]["font"] = "comic"
    with pytest.raises(ct.TemplateFileError, match="unknown font"):
        ct.parse_template(d)
    d = mod(); d["elements"][0]["font"] = "../../etc/passwd"
    with pytest.raises(ct.TemplateFileError):
        ct.parse_template(d)


def test_default_font_is_the_configured_one(tmp_path):
    a = render(tmp_path, mod(), {"part": "X-100", "desc": ""}).to_bytes()
    d = mod(); d["elements"][0]["font"] = "sans-bold"
    assert render(tmp_path, d, {"part": "X-100", "desc": ""}).to_bytes() == a


def test_picture_becomes_a_bitmap_at_the_requested_width(tmp_path):
    job = render(tmp_path, with_image(), {"part": "X-100", "desc": ""})
    bm = [c for c in job.commands if type(c).__name__ == "Bitmap"][-1]
    assert bm.bitmap.width_dots >= 236 and bm.bitmap.width_dots <= 244      # 20 mm @300 dpi, padded to bytes
    assert bm.x == 709 + (-10) and bm.y == 354                            # 60 mm / 30 mm, plus the trim
    assert bm.bitmap.height == round(20 * bm.bitmap.width_dots / 40)       # keeps the 2:1 proportions
    assert set(bm.bitmap.data) == {0}                                      # solid black picture -> all black dots


def test_picture_dither_and_jpeg(tmp_path):
    jpg = with_image(); jpg["elements"][-1]["data"] = "data:image/jpeg;base64," + png_b64(fmt="JPEG", color=(128, 128, 128))
    flat = render(tmp_path, jpg, {"part": "A", "desc": ""}).to_bytes()
    jpg["elements"][-1]["dither"] = True
    assert render(tmp_path, jpg, {"part": "A", "desc": ""}).to_bytes() != flat   # grey: halftone differs from threshold


@pytest.mark.parametrize("patch, msg", [
    ({"data": "not base64!!"}, "damaged"),
    ({"data": base64.b64encode(b"GIF89a....").decode()}, "readable"),
    ({"data": "data:image/svg+xml;base64," + png_b64()}, "PNG or JPEG"),
    ({"data": "data:image/png;base64," + base64.b64encode(b"x" * (500 * 1024)).decode()}, "too large"),
    ({"data": 5}, "missing"),
    ({"width_mm": 0.5}, "width"),
    ({"x_mm": -3}, "x"),
    ({"dither": "yes"}, "dither"),
    ({"url": "http://x"}, "unknown"),
])
def test_bad_pictures_are_rejected(patch, msg):
    with pytest.raises(ct.TemplateFileError, match=msg):
        ct.parse_template(with_image(**patch))


def test_too_many_and_too_big_pictures():
    d = mod()
    for _ in range(ct.MAX_IMAGES + 1):
        d["elements"].append(with_image()["elements"][-1])
    with pytest.raises(ct.TemplateFileError, match="at most"):
        ct.parse_template(d)
    big = with_image(); big["elements"][-1]["data"] = "data:image/png;base64," + png_b64(size=(3000, 3000))
    with pytest.raises(ct.TemplateFileError, match="too many pixels|too large"):
        ct.parse_template(big)


def test_picture_that_runs_off_the_label_is_refused_on_upload(client):
    r = upload(client, with_image(x_mm=100, width_mm=20), headers={"Accept": "application/json"})
    assert r.status_code == 422 and not appmod._custom


def test_font_files_are_served_for_the_designer_canvas(client):
    for key in ct.FONTS:
        r = client.get(f"/fonts/{key}.ttf")
        assert r.status_code == 200 and r.data[:4] in (bytes([0, 1, 0, 0]), b"true", b"OTTO"), key
        r.close()
    assert client.get("/fonts/nope.ttf").status_code == 404
    assert client.get("/fonts/..%2fconfig.ttf").status_code == 404


def test_picture_template_survives_upload_and_preview(client):
    j = client.post("/api/designer/preview", json={"template": with_image(), "values": {"part": "X"}}).get_json()
    assert j["ok"], j
    assert upload(client, with_image()).status_code == 303


def test_wrap_to_two_lines_wraps_at_full_size_instead_of_shrinking_first(tmp_path):
    long = "Bracket assembly with mounting hardware kit"
    wrap = render(tmp_path, mod(), {"part": "X-100", "desc": long})
    assert any("wrapped" in n for n in wrap.notes) and not any("shrunk" in n for n in wrap.notes)
    assert not wrap.warnings


def test_done_page_works_when_a_field_is_called_name(client):
    d = mod(fields=[{"name": "name", "label": "Name", "required": True}],
            elements=[{"type": "text", "text": "{name}", "x_mm": 5, "y_mm": 5, "size_pt": 20, "width_mm": 90}])
    tpl = upload(client, d).headers["Location"].rsplit("/", 1)[1]
    r = client.post(f"/print/{tpl}", data={"name": "Pump & Motor", "copies": "2"})
    assert r.status_code == 303
    page = client.get(r.headers["Location"])
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert f"/label/{tpl}?copies=2&amp;name=Pump+%26+Motor" in html
    again = client.get(f"/label/{tpl}?copies=2&name=Pump+%26+Motor").get_data(as_text=True)
    assert 'value="Pump &amp; Motor"' in again


@pytest.mark.parametrize("bad", ["elements", "dataset", "submit", "action", "method", "length", "copies"])
def test_field_names_that_shadow_html_form_properties_are_refused(bad):
    d = mod(fields=[{"name": bad, "label": "X", "required": True}],
            elements=[{"type": "text", "text": "{" + bad + "}", "x_mm": 5, "y_mm": 5, "size_pt": 12, "width_mm": 50}])
    with pytest.raises(ct.TemplateFileError, match="reserved word"):
        ct.parse_template(d)


def test_errors_are_friendly_pages_or_json_not_bare_server_text(client):
    r = client.get("/label/cdeadbeef00")
    assert r.status_code == 404 and "All labels" in r.get_data(as_text=True) and "<h1>Not found</h1>" in r.get_data(as_text=True)
    j = client.get("/api/batch/nope")
    assert j.status_code == 404 and j.get_json()["ok"] is False
    big = client.post("/custom/upload", data={"file": (io.BytesIO(b"x" * (3 * 1024 * 1024)), "t.json")},
                      content_type="multipart/form-data", headers={"Accept": "application/json"})
    assert big.status_code == 413 and "too large" in big.get_json()["error"]


def test_security_headers_do_not_break_same_origin_form_posts(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["Referrer-Policy"] == "same-origin"            # "no-referrer" would make Chrome send Origin: null
    assert client.post("/custom/cabc/forget", headers={"Origin": "null"}).status_code == 403
    assert client.post("/custom/cabc/forget", headers={"Origin": "http://localhost"}).status_code == 303


def test_deeply_nested_json_is_a_clean_answer_not_a_crash(client):
    r = client.post("/api/designer/preview", data=b"[" * 200000, content_type="application/json")
    assert r.status_code == 200 and r.get_json()["ok"] is False
    r = client.post("/api/preview/device", data=b'{"values": "x"}', content_type="application/json")
    assert r.status_code == 200 and r.get_json()["ok"] is False


# ---- value column: "DEVICE: {field}" keeps its label put and wraps the value under itself
def vc(**over):
    d = mod(fields=[{"name": "desc", "label": "Description", "required": False}],
            elements=[{"type": "text", "text": "DEVICE: {desc}", "x_mm": 5.9, "y_mm": 24, "size_pt": 12.7, "width_mm": 64.4,
                       "max_lines": 2, "font": "sans-bold", "value_x_mm": 31.4, **over}])
    return d


def test_value_column_splits_label_and_value_like_the_standard_device_label():
    tpl = ct.parse_template(vc())
    label, value = tpl.elements
    assert (label.text, label.x_mm, label.max_lines) == ("DEVICE:", 5.9, 1)
    assert (value.text, value.x_mm, value.max_lines, value.wrap_anchor, value.baseline) == ("{desc}", 31.4, 2, "top", True)
    assert abs((value.x_mm + value.max_width_mm) - (5.9 + 64.4)) < 1e-9           # same right edge as the box


def test_value_column_wrapped_lines_line_up_under_the_value(tmp_path):
    from tspl import Bitmap
    job = render(tmp_path, vc(), {"desc": "DISTRIBUTED CONTROL PANEL"})
    bm = [c for c in job.commands if isinstance(c, Bitmap)]
    assert len(bm) == 3 and any("wrapped" in n for n in job.notes)
    label, l1, l2 = bm
    assert abs(l1.x - l2.x) < 20 and l1.x - label.x > 250      # both value lines start in the value column (31.4 mm)
    plain = render(tmp_path, mod(fields=[{"name": "desc", "label": "D", "required": False}],
                                 elements=[{"type": "text", "text": "DEVICE: {desc}", "x_mm": 5.9, "y_mm": 24, "size_pt": 12.7,
                                            "width_mm": 64.4, "max_lines": 2}]), {"desc": "DISTRIBUTED CONTROL PANEL"})
    pl = [c for c in plain.commands if isinstance(c, Bitmap)]
    assert abs(pl[1].x - pl[0].x) < 20                          # without a value column the 2nd line returns to the left edge


@pytest.mark.parametrize("over, msg", [
    ({"value_x_mm": 5.9}, "inside the text box"), ({"value_x_mm": 70.0}, "inside the text box"),
    ({"value_x_mm": "far"}, "must be a number"), ({"text": "{desc}"}, "needs a label"),
    ({"text": "No fields here"}, "needs a label")])
def test_bad_value_column_is_refused_with_a_reason(over, msg):
    with pytest.raises(ct.TemplateFileError, match=msg):
        ct.parse_template(vc(**over))


# ---- "Adjust layout": open a standard or loaded label in the designer without export/import
def test_adjust_layout_opens_the_standard_label_in_the_designer(client):
    page = client.get("/designer?template=binder").get_data(as_text=True)
    assert 'id="d-start"' in page and "Adjusting the standard Binder label" in page
    assert '"city"' in page and "CITY: {city}" in page and "Customer, City" not in page
    assert client.get("/designer").get_data(as_text=True).count('id="d-start"') == 0      # a plain designer starts empty


def test_adjust_layout_for_unknown_and_hostile_names_is_a_clean_404(client):
    for n in ("nope", "../app", "c" * 500, "%00", "<script>"):
        r = client.get("/designer", query_string={"template": n})
        assert r.status_code == 404 and "not loaded" in r.get_data(as_text=True), n


def test_adjust_layout_buttons_are_on_the_home_and_form_pages(client):
    home = client.get("/").get_data(as_text=True)
    assert home.count("Adjust layout") >= 3 and "/designer?template=device" in home and "/designer?template=binder" in home
    assert "/designer?template=binder" in client.get("/label/binder").get_data(as_text=True)
    name = upload(client, GOOD).headers["Location"].rsplit("/", 1)[1]
    assert f"/designer?template={name}" in client.get("/").get_data(as_text=True)
    page = client.get(f"/designer?template={name}").get_data(as_text=True)
    assert "Adjusting the Part tag" in page and "standard Part tag" not in page
    client.post(f"/custom/{name}/forget")
    assert client.get(f"/designer?template={name}").status_code == 404                  # forgotten with the label


def test_adjusted_standard_label_keeps_its_spreadsheet_columns(client):
    from standard_templates import SOURCES
    src = json.loads(json.dumps(SOURCES["binder"]))
    for e in src["elements"]:
        if e["text"].startswith(("PROJECT", "PANEL")):
            e["y_mm"] += 4                                       # the engineer made room for a two-line city
    src["title"] = "Binder label (adjusted)"
    name = upload(client, src).headers["Location"].rsplit("/", 1)[1]
    csv_ = b"Customer,City,Project #,Panel\r\nAcme,Indianapolis Heights Township IN,24-1,MCC-1\r\nBeta,Dayton OH,24-2,MCC-2\r\n"
    r = client.post(f"/batch/{name}/upload", data={"file": (io.BytesIO(csv_), "b.csv"), "header": "auto"},
                    content_type="multipart/form-data")
    assert r.status_code == 303
    review = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Acme" in review and "Indianapolis Heights Township IN" in review and "Can't print" not in review
    assert "Binder label (adjusted)" in client.get("/").get_data(as_text=True)
