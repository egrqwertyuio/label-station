import re

import pytest

import app as appmod
import printer

BINDER = {"company": "Acme Corp", "city": "Cincinnati, OH", "project_number": "24-1187",
          "panel_number": "MCC-4"}
DEVICE = {"device_name": "MTR", "panel_name": "ORCHARD", "device_type": "BLACKBURN"}


def write_cfg(tmp_path, **over):
    vals = {"label_width_in": "3", "label_height_in": "2", "dpi": "300", "dpi_confirmed": "true",
            "x_offset_dots": "-10", "device_path": str(tmp_path / "lp0"),
            "writable_dir": str(tmp_path / "run")}
    vals.update(over)
    f = tmp_path / "config.yaml"
    f.write_text("".join(f"{k}: {v}\n" for k, v in vals.items()))
    return f


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "lp0").write_bytes(b"")
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path)))
    monkeypatch.setattr(appmod, "MOCK", True)
    appmod._results.clear()
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def test_landing_lists_both_labels(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Device label" in html and "Binder label" in html
    assert 'name="viewport"' in html                      # phone friendly


def test_form_is_generated_from_the_template_fields(client):
    html = client.get("/label/binder").get_data(as_text=True)
    for name in BINDER:
        assert f'name="{name}"' in html
    assert 'name="copies"' in html and "Printed after CITY:" in html
    assert "Big title at the top" in client.get("/label/device").get_data(as_text=True)


def test_form_prefill_and_unknown_template(client):
    html = client.get("/label/device?device_name=MTR&copies=3").get_data(as_text=True)
    assert 'value="MTR"' in html and 'value="3"' in html
    assert client.get("/label/nope").status_code == 404


def test_app_uses_no_external_assets(client):
    for path in ("/", "/label/device"):
        html = client.get(path).get_data(as_text=True)
        assert not re.search(r'(src|href)="https?://', html)   # offline appliance
    for asset in ("/static/app.css", "/static/app.js"):
        with client.get(asset) as r:                          # closes the file handle
            assert r.status_code == 200


# ---- live preview API
def test_preview_returns_png_and_no_messages_for_short_text(client):
    j = client.post("/api/preview/device", json={"values": DEVICE}).get_json()
    assert j["ok"] and j["image"].startswith("data:image/png;base64,") and j["warnings"] == []


def test_preview_reports_wrap_and_truncation(client):
    long_ = {**BINDER, "company": "University of Cincinnati Medical Center"}
    j = client.post("/api/preview/binder", json={"values": long_}).get_json()
    assert j["ok"] and any("wrapped" in n for n in j["notes"])
    huge = {**BINDER, "city": "X" * 100}
    j = client.post("/api/preview/binder", json={"values": huge}).get_json()
    assert j["ok"] and any("truncated" in w for w in j["warnings"])


def test_preview_incomplete_and_too_long(client):
    j = client.post("/api/preview/device", json={"values": {"device_name": "MTR"}}).get_json()
    assert not j["ok"] and j["incomplete"] and "Panel" in j["error"]
    j = client.post("/api/preview/device", json={"values": {**DEVICE, "device_name": "A" * 200}}).get_json()
    assert not j["ok"] and "too long" in j["error"]


def test_preview_never_prints_or_writes(client, tmp_path):
    client.post("/api/preview/device", json={"values": DEVICE})
    assert not (tmp_path / "run").exists() and (tmp_path / "lp0").read_bytes() == b""


# ---- printing
def test_print_in_mock_mode_writes_files_and_shows_done_page(client, tmp_path):
    r = client.post("/print/device", data={**DEVICE, "copies": "2"})
    assert r.status_code == 303
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Sent 2 labels" in page and "MTR" in page and "ORCHARD" in page
    assert len(list((tmp_path / "run").glob("device-*.prn"))) == 1
    assert (tmp_path / "lp0").read_bytes() == b""            # mock never touches the printer
    assert b"PRINT 2,1" in next((tmp_path / "run").glob("*.prn")).read_bytes()


def test_print_for_real_writes_exact_bytes_to_the_device(client, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "MOCK", False)
    r = client.post("/print/binder", data={**BINDER, "copies": "1"})
    assert r.status_code == 303
    sent = (tmp_path / "lp0").read_bytes()
    assert sent.startswith(b"SIZE 3.000,2.000") and sent.endswith(b"PRINT 1,1\r\n")
    assert b"BITMAP" in sent


def test_done_page_get_does_not_print_again(client, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "MOCK", False)
    loc = client.post("/print/device", data=DEVICE).headers["Location"]
    first = (tmp_path / "lp0").read_bytes()
    client.get(loc); client.get(loc)
    assert (tmp_path / "lp0").read_bytes() == first          # refreshing cannot reprint
    assert client.get("/done/bogus").status_code == 302


def test_missing_field_is_a_clear_422_and_prints_nothing(client, tmp_path):
    r = client.post("/print/device", data={"device_name": "MTR", "copies": "1"})
    assert r.status_code == 422 and "Missing required" in r.get_data(as_text=True)
    assert 'value="MTR"' in r.get_data(as_text=True)          # what they typed is kept
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("copies", ["0", "51", "abc", ""])
def test_bad_copy_counts_rejected(client, copies):
    r = client.post("/print/device", data={**DEVICE, "copies": copies})
    assert r.status_code == 422 and "Number of labels" in r.get_data(as_text=True)


def test_printer_failure_is_reported_not_a_500(client, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "MOCK", False)
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path, device_path=str(tmp_path))))
    r = client.post("/print/device", data=DEVICE)
    assert r.status_code == 422 and "Could not print" in r.get_data(as_text=True)


def test_concurrent_prints_do_not_interleave(client, tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(appmod, "MOCK", False)
    outputs = []
    real = printer.send_device_node

    def slow(data, path):
        outputs.append(("start", len(data)))
        threading.Event().wait(0.05)
        real(data, path)
        outputs.append(("end", len(data)))
    monkeypatch.setattr(printer, "send_device_node", slow)
    ts = [threading.Thread(target=lambda: appmod.app.test_client().post("/print/device", data=DEVICE))
          for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    kinds = [k for k, _ in outputs]
    assert kinds == ["start", "end"] * 3                      # strictly one job at a time


# ---- safety banners and guards
def test_dpi_unconfirmed_banner_is_on_every_page(client, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path, dpi_confirmed="false")))
    for path in ("/", "/label/device", "/label/binder"):
        assert "DPI unverified" in client.get(path).get_data(as_text=True)


def test_placeholder_config_blocks_preview_and_print_with_a_named_error(client, tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path, label_width_in="PLACEHOLDER")))
    assert "Printing is blocked" in client.get("/").get_data(as_text=True)
    j = client.post("/api/preview/device", json={"values": DEVICE}).get_json()
    assert not j["ok"] and "label_width_in" in j["error"]
    r = client.post("/print/device", data=DEVICE)
    assert r.status_code == 422 and "label_width_in" in r.get_data(as_text=True)


def test_cross_site_post_is_refused(client, tmp_path):
    r = client.post("/print/device", data=DEVICE, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and not (tmp_path / "run").exists()
    ok = client.post("/print/device", data=DEVICE, headers={"Origin": "http://localhost"})
    assert ok.status_code == 303                              # same host is fine


def test_status_endpoint(client, monkeypatch):
    assert client.get("/api/status").get_json()["printer"] == "mock"
    monkeypatch.setattr(appmod, "MOCK", False)
    assert client.get("/api/status").get_json()["printer"] == "ready"


def test_values_are_html_escaped(client):
    r = client.post("/print/device", data={**DEVICE, "device_name": "<script>alert(1)</script>"})
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page


@pytest.mark.parametrize("probe", appmod.CAPTIVE_PROBES)
def test_captive_portal_probes_redirect_to_the_label_page(client, probe):
    r = client.get("/" + probe, headers={"Host": "captive.apple.com"})   # any name resolves to the Pi
    assert r.status_code == 302 and r.headers["Location"] == "/"


def test_unknown_paths_are_still_404(client):
    assert client.get("/definitely-not-a-page").status_code == 404


# ---- pages stay offline
def test_every_page_has_header_footer_and_stays_offline(client):
    for path in ("/", "/label/device", "/batch/binder"):
        html = client.get(path).get_data(as_text=True)
        assert 'class="brand"' in html and "Label Station" in html
        assert not re.search(r'(src|href)="https?://', html)                   # still fully offline


def test_pages_are_light_only_whatever_the_devices_dark_mode_setting(client):
    with client.get("/static/app.css") as r:
        css = r.get_data(as_text=True)
    assert "prefers-color-scheme" not in css and "color-scheme: light" in css
    assert 'name="color-scheme" content="light"' in client.get("/").get_data(as_text=True)


def test_footer_credit_comes_from_config_only(tmp_path, monkeypatch):
    (tmp_path / "lp0").write_bytes(b"")
    monkeypatch.setattr(appmod, "MOCK", True)
    appmod.app.config["TESTING"] = True
    c = appmod.app.test_client()
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path)))
    assert "by " not in c.get("/").get_data(as_text=True).split("<footer")[1]
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path, footer_credit='"by <b>Ann</b>"')))
    foot = c.get("/").get_data(as_text=True).split("<footer")[1]
    assert "by &lt;b&gt;Ann&lt;/b&gt;" in foot and "<b>Ann</b>" not in foot       # escaped, not markup
