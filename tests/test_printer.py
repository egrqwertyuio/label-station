import dataclasses
from pathlib import Path

import pytest

import printer
import print_label
from config import Config
from legacy_layouts import DEVICE
from tspl import build_job

VALS = {"panel_name": "LP-1A", "device_name": "Main", "device_type": "Breaker"}
CFG_PATH = str(Path(__file__).resolve().parent.parent / "config.yaml")


def cfg(**kw) -> Config:
    kw.setdefault("dpi_confirmed", True)
    return dataclasses.replace(Config(), label_width_in=3.0, label_height_in=2.0, **kw)


def test_device_node_receives_exact_bytes(tmp_path):
    node = tmp_path / "lp0"
    node.write_bytes(b"")
    c = cfg(device_path=str(node))
    job = build_job(DEVICE, VALS, c)
    assert printer.send(job, c) == "device-node"
    assert node.read_bytes() == job.to_bytes()


def test_missing_node_falls_back_to_pyusb(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(printer, "send_pyusb", seen.append)
    c = cfg(device_path=str(tmp_path / "absent"))
    job = build_job(DEVICE, VALS, c)
    assert printer.send(job, c) == "pyusb"
    assert seen == [job.to_bytes()]


def test_unwritable_node_is_clear_error(tmp_path):
    c = cfg(device_path=str(tmp_path))  # a directory: open() fails
    with pytest.raises(printer.PrinterError, match="Writing to|No permission"):
        printer.send(build_job(DEVICE, VALS, c), c)


def test_real_print_refused_when_dpi_unconfirmed(tmp_path):
    node = tmp_path / "lp0"
    node.write_bytes(b"")
    c = cfg(device_path=str(node), dpi_confirmed=False)
    with pytest.raises(printer.PrinterError, match="dpi_confirmed"):
        printer.send(build_job(DEVICE, VALS, c), c)
    assert node.read_bytes() == b""


def test_mock_writes_prn_and_png(tmp_path):
    c = cfg()
    job = build_job(DEVICE, VALS, c)
    prn, png = printer.mock(job, c, tmp_path / "out", "t")
    assert prn.read_bytes() == job.to_bytes()
    assert png.stat().st_size > 0


def test_cli_mock(tmp_path, capsys):
    rc = print_label.main(["--template", "device", "--mock", "--out", str(tmp_path),
                           "--config", CFG_PATH,
                           "--set", "panel_name=LP-1A", "--set", "device_name=Main",
                           "--set", "device_type=Breaker"])
    assert rc == 0
    assert len(list(tmp_path.glob("device-*.prn"))) == 1
    assert len(list(tmp_path.glob("device-*.png"))) == 1


def test_cli_missing_field_fails_loudly(tmp_path, capsys):
    rc = print_label.main(["--template", "device", "--mock", "--out", str(tmp_path),
                           "--config", CFG_PATH, "--set", "panel_name=X"])
    assert rc == 1
    assert "Missing required" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_cli_placeholder_config_refuses_even_mock(tmp_path, capsys):
    bad = tmp_path / "c.yaml"
    bad.write_text("label_width_in: PLACEHOLDER\nlabel_height_in: PLACEHOLDER\n")
    rc = print_label.main(["--template", "device", "--mock", "--out", str(tmp_path / "o"),
                           "--config", str(bad)])
    assert rc == 1 and "PLACEHOLDER" in capsys.readouterr().err


# ---- printer status + waiting for idle
def test_status_problems_decode_the_bits():
    assert printer.status_problems(0x00) == [] and printer.status_problems(0x20) == []
    assert printer.status_problems(0x04) == ["the printer is out of labels"]
    assert printer.status_problems(0x0D) == ["the print head is open", "the printer is out of labels",
                                            "the printer is out of ribbon"]


def run_wait(statuses, **kw):
    it = iter(statuses)
    now = [0.0]
    sleeps = []
    c = cfg()
    result = printer.wait_until_ready(
        c, status_fn=lambda p: next(it), sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
        clock=lambda: now[0], **kw)
    return result, sleeps


def test_wait_returns_as_soon_as_the_printer_is_idle():
    ok, sleeps = run_wait([0x20, 0x20, 0x00])
    assert ok is True and len(sleeps) == 2                    # polled while printing, then done


def test_wait_raises_a_clear_error_for_printer_problems():
    for byte, words in ((0x04, "out of labels"), (0x08, "out of ribbon"), (0x01, "head is open"),
                        (0x02, "jam")):
        with pytest.raises(printer.PrinterError, match=words):
            run_wait([0x20, byte])


def test_wait_falls_back_to_a_fixed_pause_when_status_is_unavailable():
    ok, sleeps = run_wait([None], fallback_pause=1.5)
    assert ok is False and sleeps == [1.5]


def test_wait_times_out_and_reports_a_paused_printer():
    with pytest.raises(printer.PrinterError, match="stayed busy"):
        run_wait([0x20] * 1000, timeout=5)
    with pytest.raises(printer.PrinterError, match="paused"):
        run_wait([0x10] * 1000, timeout=60)


def test_read_status_is_none_without_a_device(tmp_path):
    assert printer.read_status(str(tmp_path / "missing")) is None


def test_cli_density_and_speed_overrides_change_only_that_print(tmp_path, capsys):
    base = ["--template", "device", "--mock", "--out", str(tmp_path), "--config", CFG_PATH,
            "--set", "device_name=A1", "--set", "panel_name=CP-1", "--set", "device_type=MOTOR"]
    assert print_label.main(base + ["--density", "12", "--speed", "2"]) == 0
    prn = next(tmp_path.glob("*.prn")).read_bytes()
    assert b"DENSITY 12\r\n" in prn and b"SPEED 2\r\n" in prn
    assert print_label.main(base + ["--density", "99"]) == 1                      # out of range is refused
    assert "density" in capsys.readouterr().err
