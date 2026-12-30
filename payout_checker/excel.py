"""Turn an Excel file into the CSV that the loader reads, so everything after this works the same for both."""
import csv
import io
import zipfile
from datetime import datetime, time

ZIP, OLD_EXCEL = b"PK\x03\x04", b"\xd0\xcf\x11\xe0"
MAX_ROWS, MAX_COLUMNS, MAX_SHEETS = 20_000, 100, 20
HEADINGS_WITHIN = 30            # reports often have a title and dates above the column names


def max_unzipped(max_rows: int) -> int:
    """Bytes. A small file can unpack into a huge one, so this is checked before opening it."""
    return 2_000_000 + 1_500 * max_rows


class ExcelError(ValueError):
    """The file cannot be used, and why, in words for the owner."""


def is_excel(content: bytes) -> bool:
    return content.startswith((ZIP, OLD_EXCEL))


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ") if value.time() != time() else value.date().isoformat()
    if isinstance(value, float):
        if abs(value) >= 1e15:      # Excel keeps 15 digits, so an order ID this long is already wrong
            raise ExcelError(f"the long number {value:.0f} has lost its last digits in Excel. "
                             "Use the file as you downloaded it, or a CSV that was never opened in Excel.")
        return str(int(value)) if value.is_integer() else format(value, ".15g")     # as Excel shows it: 0.3, not 0.30000000000000004
    return str(value).strip()


def to_csv(content: bytes, columns: list[str], max_rows: int = MAX_ROWS) -> bytes:
    """Read the sheet whose headings best match `columns`, from its headings down."""
    if content.startswith(OLD_EXCEL):
        raise ExcelError("this is an old Excel file (.xls) or has a password. Open it in Excel and save it as .xlsx without a password.")
    try:
        from openpyxl import load_workbook      # slow to load, and only Excel files need it
    except ImportError:
        raise ExcelError("reading Excel files needs an extra package. Run: python -m pip install -r requirements.txt") from None
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            if sum(f.file_size for f in z.infolist()) > max_unzipped(max_rows):
                raise ExcelError("this Excel file is too large. Try one month.")
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        best, found = (0, 0), None
        for sheet in book.worksheets[:MAX_SHEETS]:
            sheet.reset_dimensions()        # some programs write the wrong size, which would hide rows
            for n, row in enumerate(sheet.iter_rows(max_row=HEADINGS_WITHIN, max_col=MAX_COLUMNS, values_only=True), 1):
                names = [str(v).strip() for v in row if v is not None]
                score = (len(set(names) & set(columns)), len(names))
                if score > best:
                    best, found = score, (sheet, n)
        out = io.StringIO()
        if found:
            sheet, start = found
            rows = sheet.iter_rows(min_row=start, max_row=start + max_rows + 1, max_col=MAX_COLUMNS, values_only=True)
            headings = [cell_text(v) for v in next(rows)]
            used = [i for i, name in enumerate(headings) if name]
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow([headings[i] for i in used])
            for n, row in enumerate(rows, 1):
                values = [cell_text(row[i]) if i < len(row) else "" for i in used]
                if any(values):
                    if n > max_rows:
                        raise ExcelError(f"this Excel file has more than {max_rows:,} rows. Try one month.")
                    writer.writerow(values)
        return out.getvalue().encode()
    except ExcelError:
        raise
    except Exception:       # a damaged file can fail anywhere inside the library
        raise ExcelError("this Excel file could not be read. Open it in Excel, save it again as .xlsx and retry.") from None
