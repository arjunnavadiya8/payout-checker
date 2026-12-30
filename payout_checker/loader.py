"""Step 1: read the cafe's files, and stop with a clear message if one is wrong."""
import csv
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import BankCredit, CafeData, Order, OwnerRecord, PayoutLine, Terms

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SUPPORTED_FEE_BASE = "gross_amount minus restaurant_discount"

ORDER_COLUMNS = ["order_id", "order_time", "gross_amount", "restaurant_discount", "status"]
PAYOUT_COLUMNS = ["line_id", "payout_id", "cycle_start", "payout_date", "row_type", "order_id", "reference",
                  "description", "gross_amount", "restaurant_discount", "commission", "collection_fee",
                  "gst_on_fees", "tds", "adjustment", "net_amount"]
BANK_COLUMNS = ["date", "narration", "credit"]
RECORD_COLUMNS = ["record_type", "reference", "approved_amount", "note"]


class DataError(Exception):
    """A problem with an input file that the user can fix."""
    file, missing, unknown = "", (), ()      # set when columns are missing, so the website can offer to match them


class Row:
    """One CSV row that reports the file, row and column when a value is bad."""

    def __init__(self, values, where):
        self.values, self.where = values, where

    def text(self, column, required=False):
        value = (self.values[column] or "").strip()
        if required and not value:
            raise DataError(f"{self.where}: '{column}' is empty.")
        return value

    def choice(self, column, allowed):
        value = self.text(column).upper()
        if value not in allowed:
            raise DataError(f"{self.where}: '{column}' is '{value}'. Expected one of: {', '.join(allowed)}.")
        return value

    def money(self, column, blank_ok=False):
        raw = self.text(column)
        if not raw and blank_ok:
            return Decimal(0)
        try:
            amount = Decimal(raw.replace(",", "").replace("₹", "").strip())
        except InvalidOperation:
            amount = None
        if amount is None or not amount.is_finite():
            raise DataError(f"{self.where}: '{column}' is '{raw}', which is not an amount.")
        return amount

    def day(self, column):
        raw = self.text(column)
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            raise DataError(f"{self.where}: '{column}' is '{raw}'. Dates must look like 2026-11-30.") from None


def read_rows(path, columns, rename=None, may_be_empty=False):
    """Read a CSV. `rename` maps the file's own column names to ours."""
    try:
        with path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            header = [(rename or {}).get(h.strip(), h.strip()) for h in reader.fieldnames or []]
            reader.fieldnames = header
            raw_rows = list(reader)
    except FileNotFoundError:
        raise DataError(f"{path.name}: file not found in {path.parent}.") from None
    except UnicodeDecodeError:
        raise DataError(f"{path.name}: not a UTF-8 CSV file. If it is an Excel file, save it as CSV first.") from None
    except csv.Error as e:
        raise DataError(f"{path.name}: not a readable CSV file ({e}).") from None
    if any("\0" in str(value) for r in [header, *raw_rows] for value in (r if r is header else r.values())):
        raise DataError(f"{path.name}: contains unreadable characters. Save it again as a UTF-8 CSV.")
    if not header:
        raise DataError(f"{path.name}: the file is empty.")
    repeated = sorted({h for h in header if header.count(h) > 1})
    if repeated:
        raise DataError(f"{path.name}: column appears more than once: {', '.join(repeated)}.")
    missing = [c for c in columns if c not in header]
    if missing:
        message = f"{path.name}: missing column: {', '.join(missing)}."
        known = set(columns) | {"items", "cancelled_by", "cycle_end", "utr", "debit", "balance"}
        unknown = [h for h in header if h not in known]
        if unknown:
            message += (f" Unrecognised column: {', '.join(unknown)}."
                        f" If it holds the same data, add: --map {unknown[0]}={missing[0]}")
        error = DataError(message)
        error.file, error.missing, error.unknown = path.name, missing, unknown
        raise error
    if not raw_rows and not may_be_empty:
        raise DataError(f"{path.name}: the file has a header but no rows.")
    for n, r in enumerate(raw_rows, 2):
        if None in r or None in r.values():   # a stray comma would shift every later value
            raise DataError(f"{path.name}, row {n}: expected {len(header)} columns but found a different number.")
    return [Row(r, f"{path.name}, row {n}") for n, r in enumerate(raw_rows, 2)]


def unique(rows, id_column, name):
    """Drop exact repeats of a row. The same id with different data is an error."""
    seen = {}
    for row in rows:
        key = row.text(id_column, required=True)
        if key in seen and seen[key].values != row.values:
            raise DataError(f"{name}: {id_column} '{key}' appears twice with different details.")
        seen.setdefault(key, row)
    return seen.values()


def load_terms(path, as_of=None):
    try:
        t = json.loads(path.read_text(encoding="utf-8"))
        if t["fee_and_tds_base"] != SUPPORTED_FEE_BASE:
            raise DataError(f"{path.name}: fees can only be checked on '{SUPPORTED_FEE_BASE}' so far.")
        return Terms(
            as_of=as_of or date.fromisoformat(t["as_of_date"]),
            commission_rate=Decimal(t["commission_rate"]),
            collection_fee_rate=Decimal(t["collection_fee_rate"]),
            gst_on_fees_rate=Decimal(t["gst_on_fees_rate"]),
            tds_rate=Decimal(t["tds_rate"]),
            cycle_start_weekday=WEEKDAYS.index(t["cycle_start_weekday"]),
            payout_days_after_cycle_end=int(t["payout_days_after_cycle_end"]),
            bank_credit_grace_days=int(t["bank_credit_grace_days"]),
            dispute_window_days=int(t["dispute_window_days_from_payout"]),
            tolerance=Decimal(t["rounding_tolerance_inr"]),
            **{name: str(t[name]) for name in ("platform", "cafe_name", "restaurant_id") if t.get(name)},
        )
    except FileNotFoundError:
        raise DataError(f"{path.name}: file not found in {path.parent}.") from None
    except KeyError as e:
        raise DataError(f"{path.name}: missing setting {e}.") from None
    except (ValueError, TypeError, InvalidOperation, RecursionError) as e:
        raise DataError(f"{path.name}: a setting is not valid ({e}).") from None


def load(folder, payout_file=None, rename=None, as_of=None) -> CafeData:
    """Load one cafe's files. `rename` applies to the payout report only."""
    folder = Path(folder)
    payout_path = Path(payout_file) if payout_file else folder / "payout_report.csv"

    orders = [Order(order_id=r.text("order_id"), day=r.day("order_time"), gross=r.money("gross_amount"),
                    discount=r.money("restaurant_discount"),
                    cancelled=r.choice("status", ["DELIVERED", "CANCELLED"]) == "CANCELLED")
              for r in unique(read_rows(folder / "pos_orders.csv", ORDER_COLUMNS), "order_id", "pos_orders.csv")]

    lines = [PayoutLine(
        line_id=r.text("line_id"), payout_id=r.text("payout_id", required=True), cycle_start=r.day("cycle_start"),
        payout_date=r.day("payout_date"), row_type=r.choice("row_type", ["ORDER", "ADJUSTMENT"]),
        order_id=r.text("order_id"), reference=r.text("reference"), description=r.text("description"),
        gross=r.money("gross_amount"), discount=r.money("restaurant_discount"), commission=r.money("commission"),
        collection_fee=r.money("collection_fee"), gst_on_fees=r.money("gst_on_fees"), tds=r.money("tds"),
        adjustment=r.money("adjustment"), net=r.money("net_amount"))
        for r in unique(read_rows(payout_path, PAYOUT_COLUMNS, rename), "line_id", payout_path.name)]

    credits = [BankCredit(r.day("date"), r.text("narration"), r.money("credit", blank_ok=True))
               for r in read_rows(folder / "bank_statement.csv", BANK_COLUMNS)]
    records = [OwnerRecord(r.choice("record_type", ["COMPLAINT_NOTE", "AD_APPROVAL"]), r.text("reference", required=True),
                           r.money("approved_amount", blank_ok=True), r.text("note"))
               for r in read_rows(folder / "owner_records.csv", RECORD_COLUMNS, may_be_empty=True)]
    return CafeData(orders, lines, credits, records, load_terms(folder / "contract_terms.json", as_of))
