"""Batch printing: review a parsed sheet row by row, then print it in the background.

Nothing here touches disk. A Review is the sheet validated against a template with the
real label engine (so every warning the form would show is found up front). A BatchRun
prints the chosen rows one at a time on a worker thread, waiting for the printer between
labels and stopping at the exact row if the printer has a problem.
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from config import Config
from logo_tool import LogoError
from printer import PrinterError
from sheets import MAX_FIELD_LEN, Mapping
from templates_def import Template
from textraster import FontError
from tspl import Job, LayoutError, TemplateError, build_job

OK, NOTES, WARN, DUP, ERROR = "ok", "notes", "warn", "dup", "error"
PRINTABLE = (OK, NOTES, WARN)
SETTLE_SECONDS = 0.3   # let the printer start on a label before polling its status
ROW_ERRORS = (LayoutError, TemplateError, FontError, LogoError)


@dataclass
class Row:
    n: int                      # row number as shown in the spreadsheet
    values: dict[str, str]
    status: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    selected: bool = False
    duplicate_of: int | None = None

    @property
    def messages(self) -> list[str]:
        return [*self.errors, *self.warnings, *self.notes]


@dataclass
class Review:
    token: str
    template: str
    filename: str
    mapping: Mapping
    rows: list[Row]
    blank_rows: int
    raw_rows: list[list[str]]
    created: float = field(default_factory=time.time)
    printed: set[int] = field(default_factory=set)   # row numbers already printed

    def counts(self) -> dict[str, int]:
        c = {OK: 0, NOTES: 0, WARN: 0, DUP: 0, ERROR: 0}
        for r in self.rows:
            c[r.status] += 1
        return c

    def row(self, n: int) -> Row | None:
        return next((r for r in self.rows if r.n == n), None)


def build_review(tpl: Template, cfg: Config, raw_rows: list[list[str]], mapping: Mapping,
                 filename: str, token: str | None = None) -> Review:
    """Validate every data row with the real engine. Duplicates are flagged, never dropped."""
    rows: list[Row] = []
    blank = 0
    seen: dict[tuple[str, ...], int] = {}
    for idx in range(1 if mapping.has_header else 0, len(raw_rows)):
        raw, n = raw_rows[idx], idx + 1
        if not any(raw):
            blank += 1
            continue
        values = {f.name: "" for f in tpl.fields}
        for col, name in enumerate(mapping.columns):
            if name and col < len(raw):
                values[name] = raw[col]
        errors: list[str] = []
        missing = [f.label for f in tpl.fields if f.required and not values[f.name]]
        if missing:
            errors.append("Missing: " + ", ".join(missing))
        for f in tpl.fields:
            if len(values[f.name]) > MAX_FIELD_LEN:
                errors.append(f"{f.label} is too long (max {MAX_FIELD_LEN} characters)")
        warnings: list[str] = []
        notes: list[str] = []
        if not errors:
            try:
                job = build_job(tpl, values, cfg)
                warnings, notes = job.warnings, job.notes
            except ROW_ERRORS as exc:
                errors.append(str(exc))
        # Wrapping is the label's normal way to fit a long description; only text that got
        # noticeably smaller deserves the reviewer's attention.
        shrunk = [n for n in notes if "wrapped" not in n]
        status = ERROR if errors else WARN if warnings else NOTES if shrunk else OK
        key = tuple(values[f.name] for f in tpl.fields)
        dup_of = None
        if not errors:
            if key in seen:
                dup_of = seen[key]
                status = DUP
                warnings = [f"Same as row {dup_of}", *warnings]
            else:
                seen[key] = n
        rows.append(Row(n=n, values=values, status=status, errors=errors, warnings=warnings,
                        notes=notes, selected=status in PRINTABLE, duplicate_of=dup_of))
    return Review(token or secrets.token_urlsafe(8), tpl.name, filename, mapping, rows, blank, raw_rows)


# ------------------------------------------------------------------ running
@dataclass
class Outcome:
    n: int
    label: str
    status: str            # printed | failed | not-printed
    message: str = ""


class BatchRun:
    """Print rows one at a time on a worker thread.

    send(job, cfg) writes one label job (and holds the printer lock); wait(cfg) blocks until
    the printer is idle and raises PrinterError on a printer problem. A printer problem stops
    the run at that row (nothing after it is sent); a bad row is skipped and reported."""

    def __init__(self, review: Review, tpl: Template, rows: list[Row], copies: int,
                 load_cfg: Callable[[], tuple[Config | None, str | None]],
                 send: Callable[[Job, Config], str], wait: Callable[[Config], object],
                 settle: float | None = None, sleep: Callable[[float], None] = time.sleep,
                 prior: list["Outcome"] | None = None):
        """`prior`: outcomes of an earlier run being resumed. They count towards this run's totals
        and report, so a resumed batch still shows (and reports) every label of the whole batch."""
        self.review, self.tpl, self.rows, self.copies = review, tpl, rows, copies
        self._load_cfg, self._send, self._wait = load_cfg, send, wait
        self._settle, self._sleep = SETTLE_SECONDS if settle is None else settle, sleep
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = "queued"           # queued | running | done | cancelled | stopped
        self.outcomes: list[Outcome] = list(prior or [])
        self._prior_rows = len({o.n for o in self.outcomes})
        self.current: str = ""
        self.error: str | None = None
        self.started = self.finished = 0.0

    # -- control
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"batch-{self.review.token}", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def active(self) -> bool:
        return self.state in ("queued", "running")

    # -- reporting
    def snapshot(self) -> dict:
        with self._lock:
            printed = sum(o.status == "printed" for o in self.outcomes)
            failed = [o for o in self.outcomes if o.status == "failed"]
            handled = {o.n for o in self.outcomes if o.status != "not-printed"}  # not-printed stays pending
            return {
                "state": self.state, "total": len(self.rows) + self._prior_rows, "printed": printed,
                "failed": [{"n": o.n, "label": o.label, "message": o.message} for o in failed],
                "remaining": [r.n for r in self.rows if r.n not in handled],
                "current": self.current, "error": self.error, "copies": self.copies,
                "elapsed": round((self.finished or time.time()) - self.started, 1) if self.started else 0,
            }

    def _record(self, o: Outcome) -> None:
        with self._lock:
            self.outcomes.append(o)

    # -- worker
    def _run(self) -> None:
        self.state, self.started = "running", time.time()
        cfg: Config | None = None
        try:
            for row in self.rows:
                if self._cancel.is_set():
                    self.state = "cancelled"
                    return
                label = row.values[self.tpl.fields[0].name]
                self.current = f"row {row.n}: {label}"
                cfg, err = self._load_cfg()
                if cfg is None:
                    self.error, self.state = err, "stopped"
                    return
                try:
                    job = build_job(self.tpl, row.values, cfg, copies=self.copies)
                except ROW_ERRORS as exc:
                    self._record(Outcome(row.n, label, "failed", str(exc)))
                    continue
                try:
                    self._wait(cfg)          # idle and healthy before we send
                    self._send(job, cfg)
                except PrinterError as exc:
                    self.error, self.state = str(exc), "stopped"
                    self._record(Outcome(row.n, label, "not-printed", str(exc)))
                    return
                self._record(Outcome(row.n, label, "printed"))
                self.review.printed.add(row.n)
                self._sleep(self._settle)
            if cfg is not None:
                try:
                    self._wait(cfg)          # last label really finished
                except PrinterError as exc:
                    self.error = str(exc)
            self.state = "done"
        except Exception as exc:             # a bug must not leave the run "running" forever
            self.error, self.state = f"Unexpected error: {exc}", "stopped"
        finally:
            self.current = ""
            self.finished = time.time()
