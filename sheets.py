"""Read a spreadsheet (.csv / .xlsx) into rows and map its columns to a label template.

Uploaded files are untrusted input: size, row and zip-expansion limits apply, and nothing
here executes or writes anything; it only returns text.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass

from templates_def import Template

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 1000
MAX_UNZIPPED_BYTES = 40 * 1024 * 1024   # zip-bomb guard for .xlsx
MAX_FIELD_LEN = 120
HEADER_MODES = ("auto", "header", "none")


class SheetError(ValueError):
    """The file cannot be used; the message says what to fix."""


@dataclass(frozen=True)
class Mapping:
    columns: tuple[str | None, ...]   # field name per sheet column (None = ignored)
    has_header: bool
    ignored: tuple[str, ...]          # header titles that matched no field


# ------------------------------------------------------------------ reading
def read_rows(filename: str, data: bytes) -> list[list[str]]:
    """Return the sheet as a list of rows of cleaned strings (blank rows included)."""
    if len(data) > MAX_BYTES:
        raise SheetError(f"File is too big ({len(data) // 1024} KB; the limit is {MAX_BYTES // 1024} KB)")
    name = (filename or "").lower()
    if name.endswith((".csv", ".txt", ".tsv")):
        rows = _read_csv(data)
    elif name.endswith(".xlsx"):
        rows = _read_xlsx(data)
    elif name.endswith((".xls", ".xlsm", ".xlsb")):
        raise SheetError("Only .xlsx and .csv files are supported. In Excel use File > Save As > "
                         "'Excel Workbook (.xlsx)' or 'CSV'.")
    else:
        raise SheetError("Upload a .xlsx or .csv file")
    if len(rows) > MAX_ROWS:
        raise SheetError(f"Too many rows ({len(rows)}; the limit is {MAX_ROWS}). Split the file and upload it in parts.")
    return rows


def clean_cell(v: object) -> str:
    """Excel/CSV cell -> tidy text: whole numbers lose '.0', odd spaces collapse."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v).upper()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("​", "").replace("﻿", "")
    return re.sub(r"\s+", " ", s).strip()


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):   # cp1252 = Excel's "CSV (Comma delimited)" on Windows
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise SheetError("Could not read the file's text encoding; save it as CSV UTF-8")


def _read_csv(data: bytes) -> list[list[str]]:
    text = _decode(data)
    lines = [ln for ln in text.splitlines() if ln.strip()][:20]
    delim = max((",", ";", "\t", "|"), key=lambda d: sum(ln.count(d) for ln in lines))
    if not any(delim in ln for ln in lines):
        delim = ","
    try:
        return [[clean_cell(c) for c in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delim)]
    except csv.Error as exc:
        raise SheetError(f"Could not parse the CSV: {exc}") from exc


def _read_xlsx(data: bytes) -> list[list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_BYTES:
                raise SheetError("The workbook expands to an unreasonable size")
    except zipfile.BadZipFile:
        raise SheetError("That isn't a valid .xlsx file") from None
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportError:
        raise SheetError("This station cannot read .xlsx files (openpyxl is not installed); use CSV") from None
    except Exception as exc:   # openpyxl raises many types for corrupt files
        raise SheetError(f"Could not open the workbook: {exc}") from exc
    try:
        ws = next((w for w in wb.worksheets if w.sheet_state == "visible"), None)
        if ws is None:
            raise SheetError("The workbook has no visible sheet")
        rows: list[list[str]] = []
        for r in ws.iter_rows(values_only=True):
            rows.append([clean_cell(c) for c in r])
            if len(rows) > MAX_ROWS + 1000:   # cap work on huge sheets; caller reports the count
                break
        while rows and not any(rows[-1]):    # Excel pads sheets with empty trailing rows
            rows.pop()
        return rows
    finally:
        wb.close()


# ------------------------------------------------------------------ mapping
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _titles(tpl: Template) -> dict[str, str]:
    """normalized title -> field name, from field name, label and aliases."""
    out: dict[str, str] = {}
    for f in tpl.fields:
        for t in (f.name, f.label, f.column, *f.aliases):
            out.setdefault(_norm(t), f.name)
    return out


def map_columns(tpl: Template, rows: list[list[str]], header: str = "auto") -> Mapping:
    """Work out which sheet column feeds which field.

    header="auto": the first row is a header if at least two of its cells name different
    fields (any of the usual names: "DEVICE", "Control Panel", "device_type", ...).
    Without a header the columns are taken in the label's own order (see the starter file)."""
    if header not in HEADER_MODES:
        raise SheetError(f"header must be one of {HEADER_MODES}")
    if not rows:
        raise SheetError("The file is empty")
    titles = _titles(tpl)
    first = rows[0]
    hits = {titles[_norm(c)] for c in first if _norm(c) in titles}
    has_header = header == "header" or (header == "auto" and len(hits) >= min(2, len(tpl.fields)))
    if not has_header:
        names = [f.name for f in tpl.fields]
        width = max(len(r) for r in rows)
        return Mapping(tuple(names[i] if i < len(names) else None for i in range(width)), False, ())
    cols: list[str | None] = []
    ignored: list[str] = []
    for c in first:
        field = titles.get(_norm(c))
        if field is None or field in cols:   # unknown or repeated title
            if c:
                ignored.append(c)
            cols.append(None)
        else:
            cols.append(field)
    missing = [f for f in tpl.fields if f.required and f.name not in cols]
    if missing:
        raise SheetError("Missing column(s): " + ", ".join(
            f"{f.label} (also accepted: {', '.join(f.aliases) or 'none'})" for f in missing))
    return Mapping(tuple(cols), True, tuple(ignored))


def starter_headers(tpl: Template) -> list[str]:
    return [f.column or f.label for f in tpl.fields]


def starter_csv(tpl: Template) -> bytes:
    """Header-only CSV (UTF-8 with BOM so Excel shows accents correctly)."""
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\r\n").writerow(starter_headers(tpl))
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def starter_xlsx(tpl: Template) -> bytes:
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = tpl.title[:31]
    ws.append(starter_headers(tpl))
    for i, f in enumerate(tpl.fields, start=1):
        ws.cell(row=1, column=i).font = Font(bold=True)
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(18, len(f.label) + 6)
    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
