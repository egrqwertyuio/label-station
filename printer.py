"""Transport: moves finished TSPL2 bytes to the printer (or a mock sink).

Order of attempts for real printing:
  1. write the bytes to the device node (cfg.device_path, normally /dev/usb/lp0)
  2. if that node does not exist, pyusb bulk transfer to the first USB device
     exposing a printer-class (7) interface.
No CUPS, no driver. Engine code never imports this module.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

from config import Config
from preview import render_preview
from tspl import Job

CHUNK = 4096
USB_TIMEOUT_MS = 10_000


class PrinterError(RuntimeError):
    """Printing failed; the message says why and what to check."""


def _require_real_print_allowed(cfg: Config) -> None:
    cfg.ensure_printable()
    if cfg.dpi_confirmed is not True:
        raise PrinterError(
            "Refusing to print to real hardware while dpi_confirmed is false "
            "(use --mock, or confirm DPI from the printer self-test and set it in config.yaml)"
        )


def send_device_node(data: bytes, path: str) -> None:
    try:
        with open(path, "wb", buffering=0) as dev:
            dev.write(data)
    except PermissionError as exc:
        raise PrinterError(
            f"No permission to write {path}: add the service user to the 'lp' group "
            f"(sudo usermod -aG lp $USER) and log in again"
        ) from exc
    except OSError as exc:
        raise PrinterError(
            f"Writing to {path} failed: {exc}. Is the printer on, the cable in, and paper loaded?"
        ) from exc


def send_pyusb(data: bytes) -> None:
    try:
        import usb.core
        import usb.util
    except ImportError as exc:
        raise PrinterError(
            "Device node missing and pyusb is not installed (pip install pyusb)"
        ) from exc
    dev = usb.core.find(custom_match=lambda d: any(
        i.bInterfaceClass == 7 for c in d for i in c))
    if dev is None:
        raise PrinterError("No USB printer found (checked device node and USB printer-class devices)")
    try:
        for cfg_ in dev:
            for intf in cfg_:
                if intf.bInterfaceClass == 7:
                    if dev.is_kernel_driver_active(intf.bInterfaceNumber):
                        dev.detach_kernel_driver(intf.bInterfaceNumber)
                    dev.set_configuration()
                    ep = usb.util.find_descriptor(
                        intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress)
                        == usb.util.ENDPOINT_OUT and usb.util.endpoint_type(e.bmAttributes)
                        == usb.util.ENDPOINT_TYPE_BULK)
                    if ep is None:
                        raise PrinterError("USB printer has no bulk OUT endpoint")
                    for i in range(0, len(data), CHUNK):
                        ep.write(data[i:i + CHUNK], timeout=USB_TIMEOUT_MS)
                    return
    except usb.core.USBError as exc:
        raise PrinterError(f"USB transfer failed: {exc}") from exc
    raise PrinterError("USB device has no printer-class interface")


def send(job: Job, cfg: Config) -> str:
    """Print for real. Returns which path was used ('device-node' or 'pyusb')."""
    _require_real_print_allowed(cfg)
    data = job.to_bytes()
    if os.path.exists(cfg.device_path):
        send_device_node(data, cfg.device_path)
        return "device-node"
    send_pyusb(data)
    return "pyusb"


def mock(job: Job, cfg: Config, out_dir: str | Path, stem: str) -> tuple[Path, Path]:
    """Mock sink: write <stem>.prn and <stem>.png into out_dir (a writable dir)."""
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
        prn, png = out / f"{stem}.prn", out / f"{stem}.png"
        prn.write_bytes(job.to_bytes())
        render_preview(job, cfg).save(png)
    except OSError as exc:
        raise PrinterError(f"Cannot write mock output to {out}: {exc}") from exc
    return prn, png


# ---------------------------------------------------------------- status (TSPL "ESC !?")
STATUS_QUERY = b"\x1b!?"
# Status byte bits. 0x00 = ready. Verified on the TT230SM: replies 0x00 when idle.
STATUS_PROBLEMS = (
    (0x01, "the print head is open"),
    (0x02, "there is a label jam"),
    (0x04, "the printer is out of labels"),
    (0x08, "the printer is out of ribbon"),
    (0x80, "the printer reports an error"),
)
STATUS_PAUSED = 0x10
STATUS_PRINTING = 0x20


def read_status(path: str, timeout: float = 0.5) -> int | None:
    """Ask the printer for its status byte; None if it cannot be read (no node, no
    reply, or a platform without non-blocking device I/O)."""
    if not hasattr(os, "O_NONBLOCK") or not os.path.exists(path):
        return None
    import select
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        while select.select([fd], [], [], 0)[0]:   # drop stale replies
            if not os.read(fd, 64):
                break
        os.write(fd, STATUS_QUERY)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if select.select([fd], [], [], 0.05)[0]:
                data = os.read(fd, 64)
                if data:
                    return data[0]
        return None
    except OSError:
        return None
    finally:
        os.close(fd)


def status_problems(status: int) -> list[str]:
    return [text for bit, text in STATUS_PROBLEMS if status & bit]


def wait_until_ready(
    cfg: Config, timeout: float = 60.0, poll: float = 0.2, fallback_pause: float = 1.5,
    status_fn: Callable[[str], int | None] | None = None,
    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Block until the printer is idle. Returns True if it confirmed idle, False if it
    cannot report status (a fixed pause was used instead). Raises PrinterError for a real
    printer problem (open head, jam, out of labels/ribbon, paused) or a timeout."""
    status_fn = status_fn or read_status
    deadline = clock() + timeout
    paused_since: float | None = None
    while True:
        st = status_fn(cfg.device_path)
        if st is None:
            sleep(fallback_pause)
            return False
        problems = status_problems(st)
        if problems:
            raise PrinterError("Printer problem: " + ", ".join(problems) + ". Fix it and resume.")
        if st & STATUS_PAUSED:
            paused_since = paused_since or clock()
            if clock() - paused_since > 3:
                raise PrinterError("The printer is paused. Press its pause button, then resume.")
        elif not st & STATUS_PRINTING:
            return True
        if clock() > deadline:
            raise PrinterError(f"The printer stayed busy for more than {int(timeout)} seconds")
        sleep(poll)
