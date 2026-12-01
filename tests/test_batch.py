import dataclasses

import pytest

import batch
import printer
from batch import BatchRun, build_review
from config import Config
from sheets import Mapping, map_columns
from templates_def import BINDER, DEVICE
from tspl import build_job

HEADERLESS = Mapping(("device_name", "panel_name", "device_type"), False, ())


def cfg():
    return dataclasses.replace(Config(), label_width_in=3.0, label_height_in=2.0, dpi_confirmed=True)


def review(rows, mapping=HEADERLESS, tpl=DEVICE):
    return build_review(tpl, cfg(), rows, mapping, "x.csv")


# ---- review
def test_review_classifies_rows_and_numbers_them_like_the_sheet():
    rows = [["DEVICE", "PANEL", "DESC"],                      # row 1 = header
            ["AX12.34560-1", "CP-32", "ALARM HORN"],           # 2 ok
            ["", "", ""],                                      # 3 blank
            ["AIM32.1-1", "CP-32", "VARIABLE FREQUENCY DRIVE"],  # 4 wrapped -> notes
            ["AX12.34560-1", "CP-32", "ALARM HORN"],           # 5 duplicate of row 2
            ["X1", "", "MOTOR"],                               # 6 missing panel
            ["Y" * 200, "CP-1", "MOTOR"]]                      # 7 too long
    r = review(rows, Mapping(HEADERLESS.columns, True, ()))
    assert [x.n for x in r.rows] == [2, 4, 5, 6, 7] and r.blank_rows == 1
    assert [x.status for x in r.rows] == [batch.OK, batch.OK, batch.DUP, batch.ERROR, batch.ERROR]
    assert "wrapped onto 2 lines" in r.rows[1].notes[0]       # wrapping is normal: ready, with a note
    assert r.rows[2].duplicate_of == 2 and "Same as row 2" in r.rows[2].warnings
    assert "Missing: Panel" in r.rows[3].errors[0] and "too long" in r.rows[4].errors[0]
    assert [x.selected for x in r.rows] == [True, True, False, False, False]   # dup/errors off by default
    assert r.counts() == {"ok": 2, "notes": 0, "warn": 0, "dup": 1, "error": 2}


def test_review_flags_truncation_as_a_warning_but_still_selects_it():
    r = review([["A", "CP-1", "X" * 90]])
    assert r.rows[0].status == batch.WARN and r.rows[0].selected and "truncated" in r.rows[0].warnings[0]


def test_review_works_for_the_binder_template_by_position():
    m = map_columns(BINDER, [["Acme", "Cincinnati, OH", "24-1187", "MCC-4"]])
    r = review([["Acme", "Cincinnati, OH", "24-1187", "MCC-4"]], m, BINDER)
    assert r.rows[0].status == batch.OK and r.rows[0].values["panel_number"] == "MCC-4"


def test_short_rows_report_the_missing_cells():
    r = review([["AX12", "CP-32"]])
    assert r.rows[0].status == batch.ERROR and "Device" in r.rows[0].errors[0]


# ---- running
class Rig:
    """Fake printer: records jobs, can fail or cancel at chosen labels."""
    def __init__(self, fail_at=None, cancel_at=None, boom_at=None):
        self.sent, self.waits = [], 0
        self.fail_at, self.cancel_at, self.boom_at = fail_at, cancel_at, boom_at
        self.run = None

    def send(self, job, cfg):
        k = len(self.sent) + 1
        if k == self.fail_at:
            raise printer.PrinterError("Printer problem: the printer is out of labels. Fix it and resume.")
        if k == self.boom_at:
            raise RuntimeError("kaboom")
        self.sent.append(job.to_bytes())
        if k == self.cancel_at:
            self.run.cancel()
        return "device-node"

    def wait(self, cfg):
        self.waits += 1


def start(rig, rev, rows=None, copies=1, load_cfg=None):
    rows = rows if rows is not None else [r for r in rev.rows if r.selected]
    run = BatchRun(rev, DEVICE, rows, copies, load_cfg or (lambda: (cfg(), None)), rig.send, rig.wait,
                   settle=0, sleep=lambda s: None)
    rig.run = run
    run.start(); run.join(10)
    return run


ROWS = [[f"T{i}", "CP-32", "MOTOR"] for i in range(1, 6)]


def test_all_selected_rows_print_in_order_with_the_right_content_and_copies():
    rig, rev = Rig(), review(ROWS)
    run = start(rig, rev, copies=3)
    s = run.snapshot()
    assert s["state"] == "done" and s["printed"] == 5 and s["failed"] == [] and s["remaining"] == []
    assert len(rig.sent) == 5 and all(b.endswith(b"PRINT 3,1\r\n") for b in rig.sent)
    assert rig.sent[0] == build_job(DEVICE, rev.rows[0].values, cfg(), copies=3).to_bytes()
    assert rig.sent[0] != rig.sent[1]                         # each label is different
    assert rig.waits == 6                                     # before every label + after the last
    assert rev.printed == {1, 2, 3, 4, 5}


def test_a_printer_problem_stops_at_that_row_and_leaves_the_rest_unsent():
    rig, rev = Rig(fail_at=3), review(ROWS)
    run = start(rig, rev)
    s = run.snapshot()
    assert s["state"] == "stopped" and "out of labels" in s["error"]
    assert s["printed"] == 2 and len(rig.sent) == 2 and s["remaining"] == [3, 4, 5]
    assert run.outcomes[-1].status == "not-printed" and run.outcomes[-1].n == 3
    assert rev.printed == {1, 2}                              # resume knows where to continue


def test_resume_continues_with_only_the_unprinted_rows():
    rig, rev = Rig(fail_at=3), review(ROWS)
    start(rig, rev)
    rest = [r for r in rev.rows if r.selected and r.n not in rev.printed]
    rig2 = Rig()
    run2 = start(rig2, rev, rows=rest)
    assert run2.snapshot()["state"] == "done" and len(rig2.sent) == 3 and rev.printed == {1, 2, 3, 4, 5}


def test_cancel_stops_between_labels():
    rig, rev = Rig(cancel_at=2), review(ROWS)
    run = start(rig, rev)
    s = run.snapshot()
    assert s["state"] == "cancelled" and s["printed"] == 2 and s["remaining"] == [3, 4, 5]


def test_a_bad_row_is_skipped_and_reported_not_fatal():
    rig, rev = Rig(), review(ROWS)
    rev.rows[1].values["panel_name"] = ""                      # becomes invalid after review
    s = start(rig, rev).snapshot()
    assert s["state"] == "done" and s["printed"] == 4 and len(s["failed"]) == 1
    assert s["failed"][0]["n"] == 2 and "Missing required" in s["failed"][0]["message"]


def test_config_becoming_invalid_mid_run_stops_cleanly():
    rig, rev = Rig(), review(ROWS)
    calls = iter([(cfg(), None), (None, "label_width_in is still PLACEHOLDER")])
    s = start(rig, rev, load_cfg=lambda: next(calls)).snapshot()
    assert s["state"] == "stopped" and "PLACEHOLDER" in s["error"] and len(rig.sent) == 1


def test_an_unexpected_bug_ends_the_run_instead_of_hanging():
    rig, rev = Rig(boom_at=2), review(ROWS)
    s = start(rig, rev).snapshot()
    assert s["state"] == "stopped" and "kaboom" in s["error"] and s["printed"] == 1


def test_a_problem_after_the_last_label_is_reported_but_the_batch_is_done():
    rig, rev = Rig(), review(ROWS[:2])
    n = {"k": 0}

    def wait(cfg_):
        n["k"] += 1
        if n["k"] == 3:                                       # the final "is it finished?" check
            raise printer.PrinterError("Printer problem: there is a label jam. Fix it and resume.")
    run = BatchRun(rev, DEVICE, list(rev.rows), 1, lambda: (cfg(), None), rig.send, wait,
                   settle=0, sleep=lambda s: None)
    run.start(); run.join(10)
    s = run.snapshot()
    assert s["state"] == "done" and s["printed"] == 2 and "jam" in s["error"]


def test_text_that_shrank_a_lot_is_flagged_for_attention_but_wrapping_is_not():
    m = map_columns(BINDER, [["Acme", "c", "1", "2"]])
    wrapped = review([["Acme", "Indianapolis Heights Township, IN", "24-1187", "MCC-4"]], m, BINDER)
    assert wrapped.rows[0].status == batch.OK and "wrapped onto 2 lines" in wrapped.rows[0].notes[0]
    shrunk = review([["Acme", "Dayton, OH", "ABCDEFGHIJKLMNOPQRSTU", "MCC-4"]], m, BINDER)
    assert shrunk.rows[0].status == batch.NOTES and shrunk.rows[0].selected
    assert "shrunk to 60%" in shrunk.rows[0].notes[0]
