import io
import zipfile

import openpyxl
import pytest

import sheets
from sheets import SheetError, map_columns, read_rows
from legacy_layouts import BINDER, DEVICE

CSV_NO_HEADER = "AH32.32240-1,CP-32,ALARM HORN\r\nAXM32.32025A-1,CP-32,AC INTERFACE MODULE\r\n"


def xlsx_bytes(rows, **kw):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---- reading
def test_csv_with_bom_and_crlf_like_the_real_extract():
    rows = read_rows("extract.csv", b"\xef\xbb\xbf" + CSV_NO_HEADER.encode())
    assert rows == [["AH32.32240-1", "CP-32", "ALARM HORN"], ["AXM32.32025A-1", "CP-32", "AC INTERFACE MODULE"]]


def test_excel_windows_csv_encoding_is_decoded():
    rows = read_rows("a.csv", "Café,CP-1,Moteur é\r\n".encode("cp1252"))
    assert rows == [["Café", "CP-1", "Moteur é"]]


@pytest.mark.parametrize("delim", [";", "\t", "|"])
def test_other_delimiters_are_detected(delim):
    data = f"A1{delim}CP-1{delim}MOTOR\nA2{delim}CP-1{delim}PHOTOEYE\n".encode()
    assert read_rows("a.csv", data)[1] == ["A2", "CP-1", "PHOTOEYE"]


def test_cells_are_tidied():
    rows = read_rows("a.csv", "  A  1 , CP-1​, MOTOR  DISCONNECT \n".encode())
    assert rows == [["A 1", "CP-1", "MOTOR DISCONNECT"]]


def test_xlsx_numbers_blank_rows_and_hidden_padding():
    data = xlsx_bytes([["Project", "Number"], ["24-1187", 1187.0], [None, None], ["x", 7.5], [None, None]])
    assert read_rows("a.xlsx", data) == [["Project", "Number"], ["24-1187", "1187"], ["", ""], ["x", "7.5"]]


def test_xlsx_uses_cached_formula_values_and_skips_hidden_sheets():
    wb = openpyxl.Workbook()
    wb.active.sheet_state = "hidden"
    wb.create_sheet("Real").append(["A", "B"])
    out = io.BytesIO(); wb.save(out)
    assert read_rows("a.xlsx", out.getvalue()) == [["A", "B"]]


@pytest.mark.parametrize("name,msg", [("old.xls", "Save As"), ("pic.png", "Upload a .xlsx or .csv"),
                                      ("noext", "Upload a .xlsx or .csv")])
def test_unsupported_file_types_say_what_to_do(name, msg):
    with pytest.raises(SheetError, match=msg):
        read_rows(name, b"x")


def test_corrupt_and_hostile_xlsx_files_are_rejected_politely():
    with pytest.raises(SheetError, match="valid .xlsx"):
        read_rows("a.xlsx", b"not a zip")
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/big.xml", b"0" * (sheets.MAX_UNZIPPED_BYTES + 1))
    assert len(bomb.getvalue()) < sheets.MAX_BYTES                     # tiny upload, huge expansion
    with pytest.raises(SheetError, match="unreasonable size"):
        read_rows("a.xlsx", bomb.getvalue())


def test_size_and_row_limits():
    with pytest.raises(SheetError, match="too big"):
        read_rows("a.csv", b"a,b\n" * (sheets.MAX_BYTES // 4 + 10))
    with pytest.raises(SheetError, match="Too many rows"):
        read_rows("a.csv", ("a,b,c\n" * (sheets.MAX_ROWS + 1)).encode())


# ---- mapping
def test_headerless_sheet_maps_in_the_labels_own_order():
    m = map_columns(DEVICE, read_rows("a.csv", CSV_NO_HEADER.encode()))
    assert m.columns == ("device_name", "panel_name", "device_type") and not m.has_header
    assert map_columns(BINDER, [["a", "b", "c", "d"]]).columns == (
        "company", "city", "project_number", "panel_number")


def test_the_owners_column_titles_are_recognised_as_a_header():
    rows = [["DEVICE", "CONTROL PANEL", "DEVICE DESCRIPTION"], ["AH32", "CP-32", "ALARM HORN"]]
    m = map_columns(DEVICE, rows)
    assert m.has_header and m.columns == ("device_name", "panel_name", "device_type")


def test_header_columns_may_be_in_any_order_with_extras_ignored():
    rows = [["Description", "Notes", "Tag", "Panel"], ["ALARM HORN", "x", "AH32", "CP-32"]]
    m = map_columns(DEVICE, rows)
    assert m.columns == ("device_type", None, "device_name", "panel_name") and m.ignored == ("Notes",)


def test_missing_required_column_is_named():
    with pytest.raises(SheetError, match="Missing column.*Device"):
        map_columns(DEVICE, [["Tag", "Panel"], ["a", "b"]], header="header")


def test_header_override_modes():
    rows = [["DEVICE", "CONTROL PANEL", "DEVICE DESCRIPTION"], ["a", "b", "c"]]
    assert not map_columns(DEVICE, rows, header="none").has_header     # force: first row is data
    assert map_columns(DEVICE, rows, header="header").has_header
    with pytest.raises(SheetError):
        map_columns(DEVICE, rows, header="bogus")
    with pytest.raises(SheetError, match="empty"):
        map_columns(DEVICE, [])


def test_data_that_merely_contains_a_label_word_is_not_a_header():
    rows = [["PANEL", "CP-32", "MOTOR"], ["B", "CP-32", "MOTOR"]]    # only one cell names a field
    assert not map_columns(DEVICE, rows).has_header


# ---- starter files
@pytest.mark.parametrize("tpl", [DEVICE, BINDER], ids=lambda t: t.name)
def test_starter_csv_and_xlsx_round_trip_as_headers(tpl):
    want = [f.column or f.label for f in tpl.fields]
    csv_rows = read_rows("s.csv", sheets.starter_csv(tpl))
    xlsx_rows = read_rows("s.xlsx", sheets.starter_xlsx(tpl))
    assert csv_rows == xlsx_rows == [want]
    assert map_columns(tpl, csv_rows).has_header
    assert sheets.starter_csv(tpl).startswith(b"\xef\xbb\xbf")


def test_device_starter_uses_the_owners_own_column_titles():
    assert sheets.starter_headers(DEVICE) == ["Device", "Control Panel", "Device Description"]
    assert sheets.starter_headers(BINDER) == ["Customer Name", "City, State", "Project #", "Panel Number"]
