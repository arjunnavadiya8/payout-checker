"""Step 6, part 2: AI answers, the owner's answers, and approving messages. Nothing here sends anything."""
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date

import psycopg

from . import store
from .drafts import Draft, build_drafts, rupees
from .models import CafeData, Decision, Finding
from .notes import Ask, review_notes, translate_quotes

MAX_TEXT = 20_000
CHOICES = {"CLAIM": "Claim this money back", "EXPLAIN": "Ask the platform to explain", "DROP": "Do not claim"}


class Refused(Exception):
    """The action is not allowed now. The message is shown to the owner."""


@dataclass
class Message:
    payout_id: str
    draft: Draft
    cases: list[dict]
    basis: str                      # changes whenever the cases or generated text change
    edit: dict | None = None

    @property
    def text(self) -> str:
        return self.edit["text"] if self.edit else self.draft.message

    @property
    def stale(self) -> bool:
        return bool(self.edit) and self.edit["basis"] != self.basis

    @property
    def total(self):
        return sum(f.amount for f in self.draft.claim)


# --- AI ---

def notes_to_read(db, cafe_id: int) -> list[dict]:
    """Notes nobody has judged yet, and delivery problems still waiting for a translation."""
    return [c for c in store.list_cases(db, cafe_id) if not c["approval_id"] and not c["choice"]
            and (c["decision"] == "NEEDS_REVIEW" or (c["ai_decision"] == "DISPUTE" and c["english"] is None))]


def read_notes(url: str, cafe_id: int, ask: Ask, workers: int) -> tuple[int, str]:
    """Ask the AI about unread notes. Returns (how many were judged, problem)."""
    with psycopg.connect(url, **store.OPTIONS) as turn:    # held until the AI has finished, so a double click cannot pay twice
        if not turn.execute("SELECT pg_try_advisory_xact_lock(4602, %s) AS ok", [cafe_id]).fetchone()["ok"]:
            return 0, "The notes are already being read. Wait a moment, then reload."
        rows = notes_to_read(turn, cafe_id)
        unread = [r for r in rows if r["decision"] == "NEEDS_REVIEW"]
        answers, used = review_notes([to_finding(r) for r in unread], ask, workers=workers)
        judged = [(r, f) for r, f in zip(unread, answers, strict=True) if f.decision != Decision.NEEDS_REVIEW]
        with store.connect(url) as db, db.cursor() as cur:      # saved before translating, which may fail
            cur.executemany(
                """INSERT INTO ai_answers (case_id, note, decision, explanation, quote, suspicious)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (case_id) DO UPDATE SET note = excluded.note,
                   decision = excluded.decision, explanation = excluded.explanation, quote = excluded.quote,
                   suspicious = excluded.suspicious, english = NULL""",
                [(r["id"], r["note"], str(f.decision), f.explanation, f.quote, f.suspicious) for r, f in judged])
        if used.problem:
            return len(judged), used.problem
        with store.connect(url) as db:
            waiting = [r for r in notes_to_read(db, cafe_id) if r["ai_decision"] == "DISPUTE"]
        english, more = translate_quotes([to_finding(r) for r in waiting], ask)
        done = [(english.get(r["quote"], ""), r["id"]) for r in waiting if r["quote"] in english or not more.problem]
        with store.connect(url) as db, db.cursor() as cur:
            cur.executemany("UPDATE ai_answers SET english = %s WHERE case_id = %s", done)
        return len(judged), more.problem


# --- the owner's answer on one case ---

def allowed_choices(case: dict) -> list[str]:
    if case["approval_id"] or case["cleared_at"] or case["rule_decision"] == "PENDING":
        return []
    return [c for c in CHOICES if c != "CLAIM" or case["amount"] > 0]


def _log(db, case_id: int, user_id: int, action: str) -> None:
    db.execute("INSERT INTO history (case_id, user_id, action) VALUES (%s, %s, %s)", [case_id, user_id, action])


def _save_choice(db, case: dict, user_id: int, choice: str) -> None:
    db.execute("""INSERT INTO owner_answers VALUES (%s, %s, %s, %s, %s) ON CONFLICT (case_id) DO UPDATE SET
                  choice = excluded.choice, amount = excluded.amount, decision = excluded.decision, note = excluded.note""",
               [case["id"], choice, case["amount"], case["rule_decision"], case["note"]])
    _log(db, case["id"], user_id, f"{CHOICES[choice]} ({rupees(case['amount'])})")


def choose(db, user: dict, case_id: int, choice: str) -> None:
    """Record the owner's answer. An empty choice removes it."""
    store.lock_cafe(db, user["cafe_id"])
    case = store.get_case(db, user["cafe_id"], case_id)
    if not case or (choice or "DROP") not in allowed_choices(case):
        raise Refused("This case cannot be changed now.")
    if choice:
        _save_choice(db, case, user["id"], choice)
    elif case["choice"]:
        db.execute("DELETE FROM owner_answers WHERE case_id = %s", [case_id])
        _log(db, case_id, user["id"], "Removed the answer")


def history(db, cafe_id: int, case_id: int) -> list[dict]:
    return db.execute("""SELECT h.action, h.at, u.email FROM history h JOIN users u ON u.id = h.user_id
                         JOIN cases c ON c.id = h.case_id WHERE c.cafe_id = %s AND c.id = %s ORDER BY h.id DESC""",
                      [cafe_id, case_id]).fetchall()


# --- messages ---

def to_finding(case: dict) -> Finding:
    """The AI's quote is used only if the AI blamed delivery: any other quote could argue against the cafe."""
    trusted = case["ai_decision"] == "DISPUTE"
    return Finding(case["case_type"], Decision(case["decision"]), case["amount"], case["explanation"], case["order_id"],
                   case["line_id"], case["payout_id"], case["deadline"], case["note"], case["quote"] if trusted else "",
                   bool(case["suspicious"]), case["week"])


_data: dict[tuple[str, int], CafeData] = {}


def _saved_data(db, upload_id: int) -> CafeData:
    """An upload never changes, so its files are read once and remembered."""
    key = db.info.dsn, upload_id
    if (data := _data.get(key)) is None:
        files = {r["name"]: r["content"] for r in
                 db.execute("SELECT name, content FROM upload_files WHERE upload_id = %s", [upload_id])}
        upload = db.execute("SELECT column_map, as_of FROM uploads WHERE id = %s", [upload_id]).fetchone()
        data, _ = store.check_files(files, upload["column_map"], upload["as_of"])
        if len(_data) >= 16:
            _data.clear()
        _data[key] = data
    return data


def messages(db, cafe_id: int, today: date) -> list[Message]:
    """One message per payout, from open cases that are not in an approved message."""
    groups = defaultdict(list)
    for case in store.list_cases(db, cafe_id):
        if case["decision"] in ("DISPUTE", "NEED_INFO") and not case["approval_id"]:
            groups[case["payout_id"]].append(case)
    edits = {e["payout_id"]: e for e in db.execute("SELECT * FROM message_edits WHERE cafe_id = %s", [cafe_id])}
    result = []
    for payout_id, cases in groups.items():
        data = _saved_data(db, max(c["last_upload_id"] for c in cases))
        data = replace(data, terms=replace(data.terms, as_of=today))
        english = {c["quote"]: c["english"] for c in cases if c["english"]}
        [draft] = build_drafts(data, [to_finding(c) for c in cases], english)
        facts = [draft.message, sorted([c["id"], str(c["amount"])] for c in cases)]
        basis = hashlib.sha256(json.dumps(facts).encode()).hexdigest()
        result.append(Message(payout_id, draft, cases, basis, edits.get(payout_id)))
    return result


def get_message(db, cafe_id: int, today: date, payout_id: str) -> Message | None:
    return next((m for m in messages(db, cafe_id, today) if m.payout_id == payout_id), None)


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").strip() + "\n"
    if len(text) > MAX_TEXT or "\0" in text:
        raise Refused(f"The message must be plain text of up to {MAX_TEXT:,} characters.")
    if not text.strip():
        raise Refused("The message is empty.")
    return text


def text_warnings(message: Message) -> list[str]:
    """Point out amounts the owner may have mistyped."""
    amounts = lambda text: {a.replace(",", "").rstrip(".").removesuffix(".00")
                            for a in re.findall(r"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d+)?)", text, re.IGNORECASE)}
    ours, theirs = amounts(message.draft.message), amounts(message.text)
    out = [f"Rs {a} is in your text but not in the cases." for a in sorted(theirs - ours)]
    if message.total and not amounts(rupees(message.total)) <= theirs:
        out.append(f"Your text no longer gives the total, {rupees(message.total)}.")
    return out


def save_edit(db, cafe_id: int, payout_id: str, text: str, basis: str) -> None:
    db.execute("""INSERT INTO message_edits VALUES (%s, %s, %s, %s) ON CONFLICT (cafe_id, payout_id)
                  DO UPDATE SET text = excluded.text, basis = excluded.basis""", [cafe_id, payout_id, text, basis])


def discard_edit(db, cafe_id: int, payout_id: str) -> None:
    db.execute("DELETE FROM message_edits WHERE cafe_id = %s AND payout_id = %s", [cafe_id, payout_id])


def _current(db, user, today, payout_id, basis) -> Message:
    store.lock_cafe(db, user["cafe_id"])
    message = get_message(db, user["cafe_id"], today, payout_id)
    if not message:
        raise Refused("There is nothing left to approve or reject here. It may already be done.")
    if message.basis != basis:
        raise Refused("The cases changed while this page was open, so nothing was approved or rejected. Please check it again.")
    return message


def approve(db, user: dict, today: date, payout_id: str, text: str, basis: str) -> int:
    """Freeze exactly the text the owner saw, and the cases and amounts it covers."""
    message = _current(db, user, today, payout_id, basis)
    if message.stale and text == message.edit["text"]:
        raise Refused("The cases changed after you wrote this text. Update it, or rebuild the message, before approving.")
    approval_id = db.execute(
        """INSERT INTO approvals (cafe_id, payout_id, subject, text, total, basis, approved_by)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        [user["cafe_id"], payout_id, message.draft.subject, text, message.total, basis, user["id"]]).fetchone()["id"]
    for case in message.cases:
        db.execute("INSERT INTO approval_items VALUES (%s, %s, %s)", [case["id"], approval_id, case["amount"]])
        _log(db, case["id"], user["id"], f"Approved in message {approval_id} ({rupees(case['amount'])})")
    discard_edit(db, user["cafe_id"], payout_id)
    return approval_id


def reject(db, user: dict, today: date, payout_id: str, basis: str) -> int:
    """Mark every case in the message as not to be claimed. Each can be changed back."""
    message = _current(db, user, today, payout_id, basis)
    for case in message.cases:
        _save_choice(db, case, user["id"], "DROP")
    discard_edit(db, user["cafe_id"], payout_id)
    return len(message.cases)


def list_approvals(db, cafe_id: int) -> list[dict]:
    return db.execute("""SELECT a.*, u.email, (SELECT count(*) FROM approval_items i WHERE i.approval_id = a.id) AS items
                         FROM approvals a JOIN users u ON u.id = a.approved_by
                         WHERE a.cafe_id = %s AND a.withdrawn_at IS NULL ORDER BY a.id DESC""", [cafe_id]).fetchall()


def get_approval(db, cafe_id: int, approval_id: int) -> dict | None:
    return next((a for a in list_approvals(db, cafe_id) if a["id"] == approval_id), None)


def withdraw(db, user: dict, approval_id: int) -> str:
    """Undo an approval. The wording is kept as an edit. Returns the payout."""
    store.lock_cafe(db, user["cafe_id"])
    approval = get_approval(db, user["cafe_id"], approval_id)
    if not approval:
        raise Refused("This approval was already withdrawn.")
    if approval["sent_on"]:
        raise Refused("This message was already sent, so its approval cannot be withdrawn.")
    for item in db.execute("DELETE FROM approval_items WHERE approval_id = %s RETURNING case_id", [approval_id]).fetchall():
        _log(db, item["case_id"], user["id"], f"Withdrew message {approval_id}")
    db.execute("UPDATE approvals SET withdrawn_at = now() WHERE id = %s", [approval_id])
    db.execute("INSERT INTO message_edits VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
               [user["cafe_id"], approval["payout_id"], approval["text"], approval["basis"]])
    return approval["payout_id"]
