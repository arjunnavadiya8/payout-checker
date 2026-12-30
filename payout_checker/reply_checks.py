"""Runs the reply investigator for the website, and records what the owner decides. Nothing is sent."""
from datetime import date

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.types.json import Jsonb

from . import review, store, tracking
from .investigator import PLACEHOLDER, AskAgent, Records, follow_up, investigate
from .notes import ServiceError, SetupError
from .review import Refused

MAX_REPLY, MAX_ANSWER = 5_000, 500


def _text(text: str, limit: int, name: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text) > limit or "\0" in text:
        raise Refused(f"{name} must be 1 to {limit:,} characters of plain text.")
    return text


def get(db, cafe_id: int, check_id: int) -> dict | None:
    return db.execute("""SELECT r.*, i.amount, i.agreed, v.ai_decision FROM reply_checks r JOIN case_view v ON v.id = r.case_id
                         JOIN approvals a ON a.id = r.approval_id
                         LEFT JOIN approval_items i ON i.case_id = r.case_id AND i.approval_id = r.approval_id
                         WHERE a.cafe_id = %s AND r.id = %s""", [cafe_id, check_id]).fetchone()


def for_claim(db, approval_id: int) -> dict[int, list[dict]]:
    """Checks by case, newest first. The caller must already know the claim belongs to the cafe."""
    found: dict[int, list[dict]] = {}
    for r in db.execute("SELECT id, case_id, status, decision FROM reply_checks WHERE approval_id = %s ORDER BY id DESC", [approval_id]):
        found.setdefault(r["case_id"], []).append(r)
    return found


def start(db, user: dict, approval_id: int, case_id: int, reply: str) -> int:
    """Save the pasted reply. An unfinished check of the same case is returned instead of a second one."""
    claim = tracking._open(db, user, approval_id)
    item = next((i for i in claim.items if i["case_id"] == case_id), None)
    if not item:
        raise Refused("That case is not in this message.")
    if item["agreed"]:
        raise Refused("The platform agreed to pay part of this, so it is not a refusal.")
    old = db.execute("SELECT id FROM reply_checks WHERE case_id = %s AND status <> 'DECIDED'", [case_id]).fetchone()
    if old:
        return old["id"]
    return db.execute("INSERT INTO reply_checks (approval_id, case_id, reply) VALUES (%s, %s, %s) RETURNING id",
                      [approval_id, case_id, _text(reply, MAX_REPLY, "The reply")]).fetchone()["id"]


def answer(db, user: dict, check_id: int, text: str) -> None:
    store.lock_cafe(db, user["cafe_id"])
    check = get(db, user["cafe_id"], check_id)
    if not check or check["status"] != "QUESTION":
        raise Refused("There is no question waiting for an answer.")
    db.execute("UPDATE reply_checks SET answer = %s, status = 'RUNNING' WHERE id = %s",
               [_text(text, MAX_ANSWER, "Your answer"), check_id])


def _records(db, cafe_id: int, first: int) -> Records:
    """The upload behind the case comes first, then the others from newest to oldest."""
    ids = [u["id"] for u in store.list_uploads(db, cafe_id)]
    return Records([review._saved_data(db, i) for i in sorted(ids, key=lambda i: (i != first, -i))])


def run(url: str, cafe_id: int, check_id: int, ask: AskAgent) -> None:
    """Start or continue a check. LangGraph saves each step, so a stopped check continues where it was."""
    with psycopg.connect(url, autocommit=True, **store.OPTIONS) as turn:    # one investigation at a time per cafe
        if not turn.execute("SELECT pg_try_advisory_lock(4603, %s) AS ok", [cafe_id]).fetchone()["ok"]:
            raise Refused("A reply is already being checked. Wait a moment, then reload.")
        with store.connect(url) as db:
            check = get(db, cafe_id, check_id)
            if not check or check["status"] != "RUNNING":
                return
            case = store.get_case(db, cafe_id, check["case_id"]) | {"amount": check["amount"]}
            records = _records(db, cafe_id, case["last_upload_id"])
            ticket = review.get_approval(db, cafe_id, check["approval_id"])["ticket"]
        # Two servers creating LangGraph's tables at the same moment would clash, so they take turns.
        turn.execute("SELECT pg_advisory_lock(4604)")
        saver = PostgresSaver(turn)
        saver.setup()
        turn.execute("SELECT pg_advisory_unlock(4604)")
        thread = f"reply-check-{check_id}"
        try:
            out = investigate(records, case, check["reply"], ask, saver, thread, check["answer"])
        except (ServiceError, SetupError) as e:
            with store.connect(url) as db:
                db.execute("UPDATE reply_checks SET problem = %s WHERE id = %s", [str(e), check_id])
            return
        message = "" if out.question else follow_up(case, out, ticket, records.terms.platform, records.terms.cafe_name)
        with store.connect(url) as db:
            db.execute("""UPDATE reply_checks SET status = %s, problem = '', question = %s, result = %s, evidence = %s,
                          steps = %s, message = %s WHERE id = %s AND status = 'RUNNING'""",
                       ["QUESTION" if out.question else "READY", out.question or check["question"], Jsonb(out.result),
                        Jsonb(out.evidence), Jsonb(out.steps), message, check_id])
        if not out.question:
            saver.delete_thread(thread)     # the result is saved, so its working copy is not needed


def discard(db, user: dict, check_id: int) -> int:
    """Delete a check that is not decided. Returns its message, to go back to."""
    store.lock_cafe(db, user["cafe_id"])
    check = get(db, user["cafe_id"], check_id)
    if not check or check["status"] == "DECIDED":
        raise Refused("This check cannot be deleted.")
    db.execute("DELETE FROM reply_checks WHERE id = %s", [check_id])
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        if db.execute("SELECT to_regclass(%s) AS t", [table]).fetchone()["t"]:
            db.execute(f"DELETE FROM {table} WHERE thread_id = %s", [f"reply-check-{check_id}"])
    return check["approval_id"]


def decide(db, user: dict, check_id: int, decision: str, text: str, today: date) -> int:
    """The owner's decision, whatever the AI suggested. Returns the message it belongs to."""
    store.lock_cafe(db, user["cafe_id"])
    check = get(db, user["cafe_id"], check_id)
    if not check or check["status"] != "READY" or decision not in ("ACCEPT", "CHALLENGE"):
        raise Refused("This check is not waiting for a decision.")
    if check["agreed"]:
        raise Refused("The platform has since agreed to pay part of this. Delete this check.")
    approval_id, case_id = check["approval_id"], check["case_id"]
    if decision == "ACCEPT":
        note = f"Refusal accepted: {' '.join((check['result'].get('reply_quote') or check['reply']).split())}"
        tracking.save_replies(db, user, approval_id, {case_id: ("0", note[:300])}, today)
        message = ""
    else:
        message = review.clean_text(text)
        if PLACEHOLDER in message:
            raise Refused(f"Replace {PLACEHOLDER} with your evidence first.")
        tracking.challenge(db, user, approval_id, case_id, today)
    db.execute("UPDATE reply_checks SET status = 'DECIDED', decision = %s, message = %s WHERE id = %s",
               [decision, message, check_id])
    return approval_id
