"""Step 6: keep uploads and cases in PostgreSQL.

Every function that reads or writes a cafe's data needs its cafe_id.
"""
import hashlib
import json
import secrets
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .checks import cycle_start, run_checks
from .loader import DataError, load
from .models import CafeData, Finding

MIGRATIONS = Path(__file__).parent / "migrations"
FILE_NAMES = ("pos_orders.csv", "payout_report.csv", "bank_statement.csv", "owner_records.csv", "contract_terms.json")


OPTIONS = dict(row_factory=dict_row, connect_timeout=5)
_pools: dict[str, ConnectionPool] = {}


@contextmanager
def pooled(url: str):
    """While the web service runs, reuse connections: opening one takes about a tenth of a second."""
    with ConnectionPool(url, kwargs=OPTIONS, min_size=2, max_size=10, timeout=10,
                        check=ConnectionPool.check_connection) as _pools[url]:
        try:
            yield
        finally:
            del _pools[url]


def connect(url: str):
    """Used in a `with` block, this saves everything at the end, or nothing if there was an error.

    Never open a second one inside the first: if every request did, the pool could run out and they would all wait.
    """
    return _pools[url].connection() if url in _pools else psycopg.connect(url, **OPTIONS)


def migrate(url: str) -> None:
    """Bring the tables up to date by running each new file in migrations/ once."""
    with connect(url) as db:
        db.execute("SELECT pg_advisory_xact_lock(4601)")     # two servers starting together take turns
        db.execute("CREATE TABLE IF NOT EXISTS migrations (name text PRIMARY KEY)")
        done = {r["name"] for r in db.execute("SELECT name FROM migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                db.execute(path.read_text(encoding="utf-8"))
                db.execute("INSERT INTO migrations VALUES (%s)", [path.name])


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()     # keys are long and random, so a plain hash is enough


def add_cafe(db, name: str) -> str:
    """Create a cafe and return its access key. The key cannot be looked up later."""
    key = secrets.token_urlsafe(32)
    db.execute("INSERT INTO cafes (name, key_hash) VALUES (%s, %s)", [name.strip(), _hash(key)])
    return key


def find_or_add_cafe(db, name: str) -> int:
    name = name.strip()
    found = db.execute("SELECT id FROM cafes WHERE name = %s", [name]).fetchall()
    if not name or len(found) > 1:
        raise ValueError(f"{len(found)} cafes are called '{name}', so I cannot tell which one you mean." if name else "The cafe needs a name.")
    if not found:
        add_cafe(db, name)
        return find_or_add_cafe(db, name)
    return found[0]["id"]


def cafe_for_key(db, key: str) -> int | None:
    row = db.execute("SELECT id FROM cafes WHERE key_hash = %s", [_hash(key)]).fetchone()
    return row and row["id"]


def lock_cafe(db, cafe_id: int) -> None:
    """Uploads, answers and approvals for one cafe take turns until the transaction ends."""
    db.execute("SELECT 1 FROM cafes WHERE id = %s FOR UPDATE", [cafe_id])


def check_files(files: dict[str, bytes], column_map: dict[str, str], as_of: date | None) -> tuple[CafeData, list[Finding]]:
    with tempfile.TemporaryDirectory() as folder:
        for name in FILE_NAMES:
            (Path(folder) / name).write_bytes(files[name])
        try:
            data = load(folder, rename=column_map, as_of=as_of)
            return data, run_checks(data)
        except ArithmeticError:
            raise DataError("An amount, rate or date in these files is too large to use.") from None


def save_upload(db, cafe_id: int, files: dict[str, bytes], column_map: dict[str, str] | None = None,
                as_of: date | None = None) -> dict:
    """Check the files, then save them and their cases. Sending the same files again changes nothing."""
    column_map = column_map or {}
    data, findings = check_files(files, column_map, as_of)
    as_of = data.terms.as_of
    fingerprint = _hash(json.dumps([{n: hashlib.sha256(files[n]).hexdigest() for n in FILE_NAMES},
                                    column_map, as_of.isoformat()], sort_keys=True))

    lock_cafe(db, cafe_id)
    old = db.execute("SELECT id FROM uploads WHERE cafe_id = %s AND fingerprint = %s", [cafe_id, fingerprint]).fetchone()
    if old:
        return {"upload_id": old["id"], "already_saved": True, "cases_found": len(findings), "new": 0, "cleared": 0}

    upload_id = db.execute(
        "INSERT INTO uploads (cafe_id, fingerprint, as_of, column_map, orders, payout_lines)"
        " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        [cafe_id, fingerprint, as_of, Jsonb(column_map), len(data.orders), len(data.lines)]).fetchone()["id"]
    with db.cursor() as cur:
        cur.executemany("INSERT INTO upload_files VALUES (%s, %s, %s)", [(upload_id, n, files[n]) for n in FILE_NAMES])
        cur.executemany(
            """INSERT INTO cases (cafe_id, case_type, payout_id, week, order_id, line_id, decision, amount,
                                  explanation, note, deadline, first_upload_id, last_upload_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (cafe_id, case_type, payout_id, week, order_id, line_id) DO UPDATE SET
                   decision = excluded.decision, amount = excluded.amount, explanation = excluded.explanation,
                   note = excluded.note, deadline = excluded.deadline,
                   last_upload_id = excluded.last_upload_id, cleared_at = NULL""",
            [(cafe_id, f.case_type, f.payout_id, f.week, f.order_id, f.line_id, str(f.decision), f.amount,
              f.explanation, f.note, f.deadline, upload_id, upload_id) for f in findings])

    # An older case is cleared only if these files cover its payout or week. Other months are left alone.
    payouts = sorted({l.payout_id for l in data.lines})
    weeks = sorted({l.cycle_start for l in data.lines} | {cycle_start(o.day, data.terms) for o in data.orders})
    cleared = db.execute(
        """UPDATE cases SET cleared_at = now()
           WHERE cafe_id = %s AND cleared_at IS NULL AND last_upload_id <> %s
             AND (payout_id = ANY(%s) OR week = ANY(%s))""", [cafe_id, upload_id, payouts, weeks]).rowcount
    new = db.execute("SELECT count(*) AS n FROM cases WHERE cafe_id = %s AND first_upload_id = %s",
                     [cafe_id, upload_id]).fetchone()["n"]
    return {"upload_id": upload_id, "already_saved": False, "cases_found": len(findings), "new": new, "cleared": cleared}


def list_uploads(db, cafe_id: int) -> list[dict]:
    return db.execute("SELECT id, as_of, column_map, orders, payout_lines, created_at FROM uploads"
                      " WHERE cafe_id = %s ORDER BY id DESC", [cafe_id]).fetchall()


def list_cases(db, cafe_id: int, decision: str | None = None, cleared: bool = False) -> list[dict]:
    """Nearest deadline first, then largest amount."""
    return db.execute(
        """SELECT * FROM case_view
            WHERE cafe_id = %s AND (cleared_at IS NOT NULL) = %s AND (%s::text IS NULL OR decision = %s)
            ORDER BY deadline NULLS LAST, amount DESC, id""", [cafe_id, cleared, decision, decision]).fetchall()


def get_case(db, cafe_id: int, case_id: int) -> dict | None:
    return db.execute("SELECT * FROM case_view WHERE cafe_id = %s AND id = %s", [cafe_id, case_id]).fetchone()
