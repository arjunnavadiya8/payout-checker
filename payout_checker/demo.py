"""The public demo: each visitor gets a private copy of the sample month, with limits, deleted after a few hours."""
import functools
import secrets
from collections.abc import Callable
from datetime import date
from pathlib import Path

from . import accounts, store
from .notes import ServiceError

SAMPLE = Path(__file__).parent.parent / "data" / "dev"
TODAY = date(2026, 12, 3)           # the sample month's date, so its deadlines have not passed
MAX_ACTIVE = 200                    # demos kept at one time
AI_CALLS_PER_DEMO, AI_CALLS_PER_DAY = 60, 500
MAX_BODY = 200_000                  # bytes; uploads are off, so nothing larger is needed

# A refusal to try for each kind of case. None of them is true.
REPLIES = {
    "MISSING_ORDER": "This order was cancelled by the restaurant, therefore no payout is due.",
    "COMMISSION_OVERCHARGE": "We rechecked this order. Commission was charged at 22% as per your contract.",
    "DUPLICATE_REFUND": "These are two separate customer complaints on the same order, so both refunds stand.",
    "BANK_SHORT_CREDIT": "The full payout amount was transferred to your account. Please contact your bank.",
    "AD_OVER_APPROVAL": "The campaign was billed exactly as approved by you.",
    "UNAPPROVED_AD": "This campaign was confirmed by the restaurant owner over the phone.",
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
def _sample() -> dict[str, bytes]:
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


def start(db) -> str:
    """Create a visitor's demo and return its session token."""
    db.execute("SELECT pg_advisory_xact_lock(4605)")       # so visitors arriving together cannot pass the limit
    delete_expired(db)
    if db.execute("SELECT count(*) AS n FROM cafes WHERE demo_expires_at IS NOT NULL").fetchone()["n"] >= MAX_ACTIVE:
        raise Full("The demo is busy. Please try again in an hour.")
    cafe_id = db.execute("""INSERT INTO cafes (name, key_hash, demo_expires_at)
                            VALUES ('Sample Cafe', %s, now() + make_interval(hours => %s)) RETURNING id""",
                         [secrets.token_hex(), accounts.SESSION_HOURS]).fetchone()["id"]
    user_id = db.execute("INSERT INTO users (cafe_id, email, password_hash) VALUES (%s, %s, '00:00') RETURNING id",
                         [cafe_id, f"visitor-{cafe_id}@demo.invalid"]).fetchone()["id"]    # no password can match
    store.save_upload(db, cafe_id, _sample(), {}, TODAY)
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
