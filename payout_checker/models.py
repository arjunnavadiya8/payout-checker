"""The records the checker works with. Money is always Decimal, never float."""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum


def to_paise(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), ROUND_HALF_UP)


class Decision(StrEnum):
    DISPUTE = "DISPUTE"              # the evidence shows money is owed
    ASK_OWNER = "ASK_OWNER"          # only the owner can settle it
    NEED_INFO = "NEED_INFO"          # the platform must explain it
    NEEDS_REVIEW = "NEEDS_REVIEW"    # someone must read the complaint note
    PENDING = "PENDING"              # not due yet
    ACCEPTED = "ACCEPTED"            # the cafe's own mistake, nothing to claim
    DROPPED = "DROPPED"              # the owner chose not to claim


@dataclass(frozen=True)
class Order:
    order_id: str
    day: date
    gross: Decimal
    discount: Decimal
    cancelled: bool


@dataclass(frozen=True)
class PayoutLine:
    line_id: str
    payout_id: str
    cycle_start: date
    payout_date: date
    row_type: str                    # ORDER or ADJUSTMENT
    order_id: str
    reference: str
    description: str
    gross: Decimal
    discount: Decimal
    commission: Decimal
    collection_fee: Decimal
    gst_on_fees: Decimal
    tds: Decimal
    adjustment: Decimal
    net: Decimal


@dataclass(frozen=True)
class BankCredit:
    day: date
    narration: str
    amount: Decimal


@dataclass(frozen=True)
class OwnerRecord:
    record_type: str                 # COMPLAINT_NOTE or AD_APPROVAL
    reference: str
    approved_amount: Decimal
    note: str


@dataclass(frozen=True)
class Terms:
    as_of: date
    commission_rate: Decimal
    collection_fee_rate: Decimal
    gst_on_fees_rate: Decimal
    tds_rate: Decimal
    cycle_start_weekday: int         # Monday is 0
    payout_days_after_cycle_end: int
    bank_credit_grace_days: int
    dispute_window_days: int
    tolerance: Decimal
    platform: str = "[platform name]"
    cafe_name: str = "[cafe name]"
    restaurant_id: str = "[restaurant ID]"


@dataclass(frozen=True)
class CafeData:
    orders: list[Order]
    lines: list[PayoutLine]
    credits: list[BankCredit]
    records: list[OwnerRecord]
    terms: Terms


@dataclass(frozen=True)
class Finding:
    case_type: str
    decision: Decision
    amount: Decimal
    explanation: str
    order_id: str = ""
    line_id: str = ""
    payout_id: str = ""
    deadline: date | None = None
    note: str = ""
    quote: str = ""                  # the owner's words that support an AI answer
    suspicious: bool = False         # the note tries to instruct a computer
    week: date | None = None         # start of the week, when there is no payout ID
