import copy
import dataclasses

import pytest

import custom_templates as ct
import sheets
from config import load_config
from standard_templates import DEVICE, BINDER, SOURCES, TEMPLATES
from test_app import write_cfg
from tspl import build_job

DEV = {"device_name": "DXP10.10234-1", "panel_name": "CP-10", "device_type": "DISTRIBUTED CONTROL PANEL"}
BIND = {"company": "University of Cleveland", "city": "Indianapolis, IN", "project_number": "24-1187", "panel_number": "MCC-4"}
LONG_CITY = {**BIND, "city": "Indianapolis Heights Township, IN"}


@pytest.fixture
def cfg(tmp_path):
    return load_config(str(write_cfg(tmp_path)))


def test_standard_labels_are_the_designer_files_at_the_real_1_75_inch_size(cfg):
    assert set(TEMPLATES) == {"device", "binder"} and (DEVICE.title, BINDER.title) == ("Device label", "Binder label")
    for t in TEMPLATES.values():
        assert (t.width_mm, t.height_mm) == (76.2, 44.45)
        assert b"SIZE 3.000,1.750" in build_job(t, DEV if t is DEVICE else BIND, cfg).to_bytes()
    # the source the designer opens parses to exactly the template that prints
    for name, src in SOURCES.items():
        assert dataclasses.replace(ct.parse_template(copy.deepcopy(src)), name=name) == TEMPLATES[name]


def test_normal_labels_print_without_warnings(cfg):
    assert build_job(DEVICE, DEV, cfg).warnings == [] and build_job(BINDER, BIND, cfg).warnings == []


def test_two_line_city_that_runs_into_the_next_row_is_flagged_with_the_fix(cfg):
    job = build_job(BINDER, LONG_CITY, cfg)
    assert any("runs into" in w and "Adjust layout" in w for w in job.warnings)
    assert any("wrapped onto 2 lines" in n for n in job.notes)


def test_moving_the_lower_rows_down_clears_the_warning(cfg):
    src = copy.deepcopy(SOURCES["binder"])
    for e in src["elements"]:
        if e["text"].startswith(("PROJECT", "PANEL")):
            e["y_mm"] += 3.5
    job = build_job(ct.parse_template(src), LONG_CITY, cfg)
    assert not [w for w in job.warnings if "runs into" in w], job.warnings


def test_spreadsheet_columns_still_map_to_the_standard_labels():
    rows = [["Device", "Control Panel", "Device Description"], ["AXM32.1-1", "CP-32", "MOTOR"]]
    m = sheets.map_columns(DEVICE, rows, "auto")
    assert m.has_header and m.columns == ("device_name", "panel_name", "device_type")
    rows = [["Customer", "City", "Project #", "Panel"], ["Acme", "Dayton, OH", "24-1", "MCC-1"]]
    assert sheets.map_columns(BINDER, rows, "auto").columns == ("company", "city", "project_number", "panel_number")
