import io
import re
import time

import openpyxl
import pytest

import app as appmod
import batch
import printer
import sheets
from test_app import write_cfg

SHEET = (
    "AH32.32240-1,CP-32,ALARM HORN\r\n"
    "AXM32.32025A-1,CP-32,AC INTERFACE MODULE\r\n"
    ",,\r\n"
    "VFD33.33122A,CP-33,VARIABLE FREQUENCY DRIVE\r\n"
    "AH32.32240-1,CP-32,ALARM HORN\r\n"          # duplicate of row 1
    "BAD1,,PHOTOEYE\r\n"                          # missing panel
    "SFXT32.32045,CP-32,SOFT START\r\n"
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    (tmp_path / "lp0").write_bytes(b"")
    monkeypatch.setattr(appmod, "CONFIG_PATH", str(write_cfg(tmp_path)))
    monkeypatch.setattr(appmod, "MOCK", True)
    monkeypatch.setattr(batch, "SETTLE_SECONDS", 0)
    appmod._results.clear(); appmod._reviews.clear(); appmod._runs.clear()
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def upload(client, name="device", filename="extract.csv", data=SHEET.encode(), header="auto"):
    return client.post(f"/batch/{name}/upload", data={"file": (io.BytesIO(data), filename), "header": header},
                       content_type="multipart/form-data")


def token_of(resp):
    return resp.headers["Location"].rsplit("/", 1)[-1].split("?")[0]


def wait_done(client, token, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/batch/{token}").get_json()
        if s["state"] not in ("queued", "running"):
            return s
        time.sleep(0.02)
    raise AssertionError("batch did not finish")


# ---- upload + review
def test_upload_page_and_starter_files(client):
    html = client.get("/batch/device").get_data(as_text=True)
    assert "Device Description" in html and "starter.xlsx" in html and 'type="file"' in html
    for ext in ("csv", "xlsx"):
        with client.get(f"/batch/binder/starter.{ext}") as r:
            rows = sheets.read_rows(f"s.{ext}", r.data)
        assert rows == [["Customer Name", "City, State", "Project #", "Panel Number"]]
    assert client.get("/batch/binder/starter.pdf").status_code == 404


def test_review_page_shows_every_row_with_its_status(client):
    r = upload(client)
    assert r.status_code == 303
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "6</strong> labels found" in html and "1 blank row skipped" in html   # rows 1,2,4,5,6,7
    assert "no header row" in html and "Column 1 &rarr; <strong>Device Name</strong>" in html
    assert "Same as row 1" in html and "Missing: Panel" in html and "wrapped onto 2 lines" in html
    assert html.count('name="rows"') == 6                                   # one checkbox per label row
    assert re.search(r'value="6"[^>]*disabled', html)                       # the bad row cannot be ticked
    assert re.search(r'value="5"', html) and not re.search(r'value="5"[^>]*checked', html)   # dup unticked
    assert re.search(r'value="1"[^>]*checked', html)


def test_review_works_with_xlsx_and_a_header_row(client):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Description", "Control Panel", "Device"])
    ws.append(["MOTOR", "CP-33", "M33.1"])
    out = io.BytesIO(); wb.save(out)
    r = upload(client, filename="x.xlsx", data=out.getvalue())
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "header row found" in html and "M33.1" in html and "1</strong> label found" in html


def test_header_override_and_remap(client):
    data = b"DEVICE,CONTROL PANEL,DEVICE DESCRIPTION\r\nA1,CP-1,MOTOR\r\n"
    tok = token_of(upload(client, data=data))
    assert "header row found" in client.get(f"/batch/review/{tok}").get_data(as_text=True)
    assert client.post(f"/batch/review/{tok}/remap", data={"header": "none"}).status_code == 303
    html = client.get(f"/batch/review/{tok}").get_data(as_text=True)
    assert "no header row" in html and "2</strong> labels found" in html     # the header became a label row


@pytest.mark.parametrize("filename,data,msg", [
    ("old.xls", b"x", "Save As"), ("a.csv", b"", "empty"), ("a.xlsx", b"junk", "valid .xlsx"),
    ("a.csv", b"\r\n\r\n", "No label rows"), ("pic.png", b"x", "Upload a .xlsx or .csv"),
])
def test_bad_uploads_explain_the_problem(client, filename, data, msg):
    r = upload(client, filename=filename, data=data)
    assert r.status_code == 422 and msg in r.get_data(as_text=True)


def test_upload_without_a_file_and_too_big_files(client):
    r = client.post("/batch/device/upload", data={}, content_type="multipart/form-data")
    assert r.status_code == 422 and "Choose a" in r.get_data(as_text=True)
    import gc, warnings
    with warnings.catch_warnings():       # werkzeug leaves its spill file for the GC on a 413
        warnings.simplefilter("ignore", ResourceWarning)
        huge = upload(client, data=b"a,b,c\n" * (sheets.MAX_BYTES // 6 + 50000))
        assert huge.status_code in (413, 422)
        del huge
        gc.collect()


def test_missing_required_column_in_a_header_file_is_named(client):
    r = upload(client, data=b"Tag,Panel\r\nA1,CP-1\r\n", header="header")
    assert r.status_code == 422 and "Missing column" in r.get_data(as_text=True)


def test_row_preview_png_and_expired_tokens(client):
    tok = token_of(upload(client))
    png = client.get(f"/batch/review/{tok}/row/1.png")
    assert png.status_code == 200 and png.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/batch/review/{tok}/row/6.png").status_code == 404          # error row
    assert client.get(f"/batch/review/{tok}/row/99.png").status_code == 404
    assert client.get("/batch/review/nope").status_code == 404


# ---- printing
def test_print_selected_rows_runs_in_the_background_and_reports(client, tmp_path):
    tok = token_of(upload(client))
    r = client.post(f"/batch/review/{tok}/print", data={"rows": ["1", "2", "4", "7"], "copies": "2"})
    assert r.status_code == 303 and r.headers["Location"].endswith(f"/batch/run/{tok}")
    s = wait_done(client, tok)
    assert s["state"] == "done" and s["printed"] == 4 and s["failed"] == [] and s["total"] == 4
    prns = sorted((tmp_path / "run").glob("batch-*.prn"))
    assert len(prns) == 4 and all(b"PRINT 2,1" in p.read_bytes() for p in prns)
    assert len({p.read_bytes() for p in prns}) == 4                                  # every label unique
    page = client.get(f"/batch/run/{tok}").get_data(as_text=True)
    assert "Printing" in page and "report.csv" in page
    rep = client.get(f"/batch/run/{tok}/report.csv")
    text = rep.get_data(as_text=True).lstrip("﻿")
    lines = text.strip().splitlines()
    assert lines[0].startswith("Row,Device,Control Panel,Device Description,Result,Details")
    assert any(l.startswith("1,AH32.32240-1") and "Printed" in l for l in lines)
    assert any(l.startswith("5,") and "Not printed" in l and "Same as row 1" in l for l in lines)
    assert any(l.startswith("6,BAD1") and "Skipped (error)" in l for l in lines)


def test_error_rows_cannot_be_forced_and_nothing_selected_is_refused(client):
    tok = token_of(upload(client))
    client.post(f"/batch/review/{tok}/print", data={"rows": ["6"], "copies": "1"})   # the error row
    assert "Tick at least one" in client.get(f"/batch/review/{tok}?error=Tick%20at%20least%20one").get_data(as_text=True)
    r = client.post(f"/batch/review/{tok}/print", data={"copies": "1"})
    assert r.status_code == 303 and "error=" in r.headers["Location"]
    assert tok not in appmod._runs
    r = client.post(f"/batch/review/{tok}/print", data={"rows": ["1"], "copies": "0"})
    assert "error=" in r.headers["Location"] and tok not in appmod._runs


@pytest.fixture
def appending_device(monkeypatch):
    """A real /dev/usb/lp0 accumulates everything written to it; a plain file would be truncated."""
    def send(data, path):
        with open(path, "ab") as dev:
            dev.write(data)
    monkeypatch.setattr(printer, "send_device_node", send)


def test_real_mode_writes_each_label_to_the_device_and_waits_for_idle(client, tmp_path, monkeypatch, appending_device):
    monkeypatch.setattr(appmod, "MOCK", False)
    polls = []
    monkeypatch.setattr(printer, "read_status", lambda path: polls.append(path) or 0x00)
    tok = token_of(upload(client))
    client.post(f"/batch/review/{tok}/print", data={"rows": ["1", "2", "7"], "copies": "1"})
    s = wait_done(client, tok)
    assert s["state"] == "done" and s["printed"] == 3
    sent = (tmp_path / "lp0").read_bytes()
    assert sent.count(b"SIZE 3.000,1.750") == 3 and sent.count(b"PRINT 1,1") == 3
    assert len(polls) == 4                                                          # before each + after the last


def test_printer_out_of_labels_stops_at_that_row_and_resume_finishes(client, tmp_path, monkeypatch, appending_device):
    monkeypatch.setattr(appmod, "MOCK", False)
    statuses = iter([0x00, 0x00, 0x04])                   # ok, ok, then out of labels before label 3
    monkeypatch.setattr(printer, "read_status", lambda p: next(statuses, 0x00))
    tok = token_of(upload(client))
    client.post(f"/batch/review/{tok}/print", data={"rows": ["1", "2", "4", "7"], "copies": "1"})
    s = wait_done(client, tok)
    assert s["state"] == "stopped" and "out of labels" in s["error"] and s["printed"] == 2
    assert s["remaining"] == [4, 7] and s["resumable"]
    assert (tmp_path / "lp0").read_bytes().count(b"PRINT 1,1") == 2                 # nothing past the problem
    page = client.get(f"/batch/run/{tok}").get_data(as_text=True)
    assert "resume" in page.lower()
    assert client.post(f"/batch/run/{tok}/resume").status_code == 303
    s2 = wait_done(client, tok)
    assert s2["state"] == "done" and s2["printed"] == 4 and s2["total"] == 4        # the whole batch, not just the rest
    assert (tmp_path / "lp0").read_bytes().count(b"PRINT 1,1") == 4
    report = client.get(f"/batch/run/{tok}/report.csv").get_data(as_text=True)
    assert report.count(",Printed,") == 4                                           # incl. the two printed before the stop


def test_only_one_batch_at_a_time_and_cancel(client, monkeypatch):
    gate = {"go": False}
    real_send = appmod.send_one

    def slow(job, cfg):
        while not gate["go"]:
            time.sleep(0.01)
        return real_send(job, cfg)
    monkeypatch.setattr(appmod, "send_one", slow)
    tok = token_of(upload(client))
    client.post(f"/batch/review/{tok}/print", data={"rows": ["1", "2", "4"], "copies": "1"})
    tok2 = token_of(upload(client))
    r = client.post(f"/batch/review/{tok2}/print", data={"rows": ["1"], "copies": "1"})
    assert "still printing" in r.headers["Location"].replace("+", " ")
    assert client.get(f"/batch/review/{tok2}").get_data(as_text=True).count("printing right now") == 1
    assert client.post(f"/api/batch/{tok}/cancel").get_json()["ok"]
    gate["go"] = True
    s = wait_done(client, tok)
    assert s["state"] == "cancelled" and s["printed"] == 1 and s["remaining"] == [2, 4]


def test_report_cells_cannot_become_spreadsheet_formulas(client):
    tok = token_of(upload(client, data=b"=HYPERLINK(1),CP-1,+1-800\r\n"))
    client.post(f"/batch/review/{tok}/print", data={"rows": ["1"], "copies": "1"})
    wait_done(client, tok)
    text = client.get(f"/batch/run/{tok}/report.csv").get_data(as_text=True)
    assert "'=HYPERLINK(1)" in text and "'+1-800" in text


def test_batch_posts_are_same_origin_only(client):
    r = client.post("/batch/device/upload", data={"file": (io.BytesIO(b"a,b,c"), "a.csv")},
                    content_type="multipart/form-data", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_batch_pages_have_no_external_assets_and_escape_cell_text(client):
    tok = token_of(upload(client, data=b"<img src=x onerror=alert(1)>,CP-1,MOTOR\r\n"))
    html = client.get(f"/batch/review/{tok}").get_data(as_text=True)
    assert "<img src=x" not in html and "&lt;img" in html
    assert not re.search(r'(src|href)="https?://', html)
