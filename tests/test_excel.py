"""Excel files give the same result as the CSV they came from, and unusable ones are refused with a reason."""
import csv
import io
import shutil
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from payout_checker import excel
from payout_checker.excel import ExcelError, cell_text, to_csv
from payout_checker.loader import COLUMNS, DataError, load

DEV = Path(__file__).parent.parent / "data" / "dev"
WANTED = ["date", "narration", "credit"]


def book(*sheets) -> bytes:
    """Each sheet is a list of rows."""
    wb = Workbook()
    wb.remove(wb.active)
    for rows in sheets:
        sheet = wb.create_sheet()
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def typed(text):
    """What Excel does when it opens a CSV: amounts become numbers and dates become dates."""
    for convert in (float, datetime.fromisoformat):
        try:
            return convert(text)
        except ValueError:
            pass
    return text or None


def from_csv(content: bytes) -> bytes:
    return book([[typed(v) for v in row] for row in csv.reader(io.StringIO(content.decode("utf-8")))])


@pytest.fixture
def cafe(tmp_path):
    return Path(shutil.copytree(DEV, tmp_path / "cafe"))


def test_the_sample_month_in_excel_loads_exactly_the_same(cafe):
    for name in COLUMNS:
        (cafe / name).with_suffix(".xlsx").write_bytes(from_csv((cafe / name).read_bytes()))
        (cafe / name).unlink()
    assert load(cafe) == load(DEV)


def test_title_rows_other_sheets_and_empty_rows_are_skipped():
    content = book([["Summary"], ["Total", 5]],
                   [["My Bank"], [], ["Statement", "for", "November", "2026"], ["date", "narration", None, "credit"],
                    [datetime(2026, 11, 11), "NEFT PO1", "x", 357.9], [None, None], [date(2026, 11, 12), "Café, tea", None, 0.1 + 0.2]])
    assert to_csv(content, WANTED).decode() == 'date,narration,credit\n2026-11-11,NEFT PO1,357.9\n2026-11-12,"Café, tea",0.3\n'


def test_other_column_names_still_find_the_headings():
    content = book([["Report"], ["when", "what", "amount"], [datetime(2026, 11, 11, 9, 5), 4103.0, True]])
    assert to_csv(content, WANTED).decode() == "when,what,amount\n2026-11-11 09:05:00,4103,True\n"
    assert to_csv(book([]), WANTED) == b""


def test_long_ids():
    ids = lambda value: to_csv(book([["date"], [value]]), WANTED).decode().split("\n")[1]
    assert ids(211234567890123.0) == "211234567890123" and ids("2112345678901234567") == "2112345678901234567"
    with pytest.raises(ExcelError, match="lost its last digits"):
        ids(2.11234567890123e18)


def test_ids_shortened_by_saving_a_csv_in_excel_are_refused(cafe):
    path = cafe / "pos_orders.csv"
    path.write_text(path.read_text(encoding="utf-8").replace("FA410001", "2.11E+14"), encoding="utf-8")
    with pytest.raises(DataError, match="row 2: 'order_id' is '2.11E.14', because Excel shortened"):
        load(cafe)


def zipped(name, content):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, content)
    return out.getvalue()


@pytest.mark.parametrize("content, message", [
    (excel.OLD_EXCEL + b"old", "save it as .xlsx without a password"),
    (excel.ZIP + b"cut off", "could not be read"),
    (zipped("hello.txt", "hi"), "could not be read"),
    (zipped("xl/sharedStrings.xml", b"0" * (excel.max_unzipped(excel.MAX_ROWS) + 1)), "too large")])
def test_unusable_files(cafe, content, message):
    (cafe / "bank_statement.csv").write_bytes(content)
    with pytest.raises(DataError, match="bank_statement.csv: .*" + message):
        load(cafe)


def test_xml_that_expands_itself_is_refused():
    good, out = zipfile.ZipFile(io.BytesIO(book([["date"], ["hi"]]))), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in good.namelist():
            text = good.read(name).decode()
            if name == "xl/worksheets/sheet1.xml":
                text = '<!DOCTYPE x [<!ENTITY a "aaaa">]>' + text.replace("<v>0</v>", "<v>&a;</v>")
            z.writestr(name, text)
    with pytest.raises(ExcelError, match="could not be read"):
        to_csv(out.getvalue(), WANTED)


def test_too_many_rows():
    assert to_csv(book([["date"], *[["2026-11-01"]] * 3]), WANTED, 3).count(b"\n") == 4
    with pytest.raises(ExcelError, match="more than 3 rows"):
        to_csv(book([["date"], *[["2026-11-01"]] * 4]), WANTED, 3)


def test_amounts_keep_their_paise():
    assert cell_text(0.1 + 0.2) == "0.3"        # Excel files hold 0.30000000000000004
    for text in ("0.01", "225.47", "37398.40", "99999.99", "-184.00"):
        [_, value, _] = to_csv(book([["credit"], [float(text)]]), WANTED).decode().split("\n")
        assert Decimal(value) == Decimal(text)
