"""The public demo: each visitor gets a private copy of the sample month, with limits, deleted after a few hours."""
import functools
import secrets
from collections.abc import Callable
from datetime import date
from pathlib import Path

from . import accounts, store
from .loader import DataError
from .notes import ServiceError

SAMPLE = Path(__file__).parent.parent / "data" / "dev"
TODAY = date(2026, 12, 3)           # the sample month's date, so its deadlines have not passed
MAX_ACTIVE = 200                    # demos kept at one time
AI_CALLS_PER_DEMO, AI_CALLS_PER_DAY = 60, 500
MAX_BODY = 200_000                  # bytes in one request, except an upload
MAX_UPLOAD, MAX_ROWS, MAX_UPLOADS = 1_000_000, 2_000, 3      # bytes and rows in one upload, and uploads per visitor

# A refusal to try for each kind of case. None of them is true.
REPLIES = {
    "MISSING_ORDER": "This order was cancelled by the restaurant, therefore no payout is due.",
    "COMMISSION_OVERCHARGE": "We rechecked this order. Commission was charged at 22% as per your contract.",
    "DUPLICATE_REFUND": "These are two separate customer complaints on the same order, so both refunds stand.",
    "BANK_SHORT_CREDIT": "The full payout amount was transferred to your account. Please contact your bank.",
    "AD_OVER_APPROVAL": "The campaign was billed exactly as approved by you.",
    "UNAPPROVED_AD": "This campaign was confirmed by the restaurant owner over the phone.",
    "UNAPPROVED_DISCOUNT": "This offer was extended to the end of November with the restaurant's consent.",
    "DISCOUNT_OVER_APPROVAL": "The discount was applied exactly as set in your offer.",
    "COMPLAINT_REFUND": "The order was packed badly by the restaurant, so the refund is your cost.",
    "UNEXPLAINED_DEDUCTION": "This is the packaging material charge that you agreed to.",
}
# Every table that holds a cafe's data, in an order the foreign keys allow.
OWNED = [("receipts", "approval_id IN (SELECT id FROM approvals WHERE cafe_id = ANY(%s))"),
         ("reply_checks", "approval_id IN (SELECT id FROM approvals WHERE cafe_id = ANY(%s))"),
         ("history", "user_id IN (SELECT id FROM users WHERE cafe_id = ANY(%s))"),
         ("approval_items", "case_id IN (SELECT id FROM cases WHERE cafe_id = ANY(%s))"),
         ("owner_answers", "case_id IN (SELECT id FROM cases WHERE cafe_id = ANY(%s))"),
         ("ai_answers", "case_id IN (SELECT id FROM cases WHERE cafe_id = ANY(%s))"),
         ("message_edits", "cafe_id = ANY(%s)"), ("approvals", "cafe_id = ANY(%s)"), ("cases", "cafe_id = ANY(%s)"),
         ("upload_files", "upload_id IN (SELECT id FROM uploads WHERE cafe_id = ANY(%s))"), ("uploads", "cafe_id = ANY(%s)"),
         ("sessions", "user_id IN (SELECT id FROM users WHERE cafe_id = ANY(%s))"), ("users", "cafe_id = ANY(%s)"),
         ("ai_usage", "cafe_id = ANY(%s)"), ("cafes", "id = ANY(%s)")]


class Full(Exception):
    """Too many demos are open."""


@functools.cache
def sample() -> dict[str, bytes]:
    return {name: (SAMPLE / name).read_bytes() for name in store.FILE_NAMES}


def delete_expired(db) -> int:
    ids = [r["id"] for r in db.execute("SELECT id FROM cafes WHERE demo_expires_at < now() FOR UPDATE SKIP LOCKED")]
    if ids:
        if db.execute("SELECT to_regclass('checkpoints') AS t").fetchone()["t"]:
            threads = [f"reply-check-{r['id']}" for r in db.execute(
                "SELECT r.id FROM reply_checks r JOIN approvals a ON a.id = r.approval_id WHERE a.cafe_id = ANY(%s)", [ids])]
            for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                db.execute(f"DELETE FROM {table} WHERE thread_id = ANY(%s)", [threads])
        for table, mine in OWNED:
            db.execute(f"DELETE FROM {table} WHERE {mine}", [ids])
    db.execute("DELETE FROM ai_usage WHERE day < current_date - 30")
    return len(ids)


def end(db, cafe_id: int) -> None:
    """Delete one visitor's copy now, with any files they uploaded."""
    db.execute("UPDATE cafes SET demo_expires_at = now() - interval '1 second' WHERE id = %s AND demo_expires_at IS NOT NULL", [cafe_id])
    delete_expired(db)


def check_upload(db, cafe_id: int, files: dict[str, bytes]) -> None:
    """A visitor's own files must be small, because the free server and database are shared."""
    if sum(map(len, files.values())) > MAX_UPLOAD or max(f.count(b"\n") for f in files.values()) > MAX_ROWS:
        raise DataError(f"The demo can check up to {MAX_ROWS:,} rows in a file and {MAX_UPLOAD // 1_000_000} MB in total. Try one month.")
    store.lock_cafe(db, cafe_id)
    if len(store.list_uploads(db, cafe_id)) >= MAX_UPLOADS:
        raise DataError(f"This demo copy already has {MAX_UPLOADS} uploads. Log out and start a new one.")


def start(db, own_files: bool = False) -> str:
    """Create a visitor's copy, with the sample month or empty for their own files. Returns its session token."""
    db.execute("SELECT pg_advisory_xact_lock(4605)")       # so visitors arriving together cannot pass the limit
    delete_expired(db)
    if db.execute("SELECT count(*) AS n FROM cafes WHERE demo_expires_at IS NOT NULL").fetchone()["n"] >= MAX_ACTIVE:
        raise Full("The demo is busy. Please try again in an hour.")
    cafe_id = db.execute("""INSERT INTO cafes (name, key_hash, demo_expires_at, demo_today)
                            VALUES (%s, %s, now() + make_interval(hours => %s), %s) RETURNING id""",
                         ["My cafe" if own_files else "Sample Cafe", secrets.token_hex(), accounts.SESSION_HOURS,
                          None if own_files else TODAY]).fetchone()["id"]
    user_id = db.execute("INSERT INTO users (cafe_id, email, password_hash) VALUES (%s, %s, '00:00') RETURNING id",
                         [cafe_id, f"visitor-{cafe_id}@demo.invalid"]).fetchone()["id"]    # no password can match
    if not own_files:
        store.save_upload(db, cafe_id, sample(), {}, TODAY)
    return accounts.new_session(db, user_id)


def limited(url: str, cafe_id: int, ask: Callable) -> Callable:
    """Count each AI request before it is made, and stop at the visitor's or the day's limit."""
    def counted(*args):
        with store.connect(url) as db:
            for who, limit in ((cafe_id, AI_CALLS_PER_DEMO), (0, AI_CALLS_PER_DAY)):
                allowed = db.execute("""INSERT INTO ai_usage VALUES (current_date, %s, 1) ON CONFLICT (day, cafe_id)
                                        DO UPDATE SET calls = ai_usage.calls + 1 WHERE ai_usage.calls < %s RETURNING calls""",
                                     [who, limit]).fetchone()
                if not allowed:
                    raise ServiceError("This demo has used its AI allowance for today. Everything else still works."
                                       if who else "The demo's AI allowance for today is used up. Everything else still works.")
        return ask(*args)
    return counted
