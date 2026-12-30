"""Step 7: what happened after a message was approved. The owner records each event; nothing is sent or guessed."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from . import review, store
from .drafts import rupees
from .review import Refused

FOLLOW_UP_DAYS = 7      # our own choice, not a platform rule
ZERO = Decimal(0)
STATES = {"send": "Ready to send", "reply": "Waiting for a reply", "money": "Waiting for the money", "done": "Finished"}


@dataclass
class Claim:
    """One approved message and everything that has happened to it."""
    approval: dict
    items: list[dict]
    receipts: list[dict]

    @property
    def flagged(self) -> Decimal:
        return sum((i["amount"] for i in self.items), ZERO)

    @property
    def agreed(self) -> Decimal:
        return sum((i["agreed"] or ZERO for i in self.items), ZERO)

    @property
    def recovered(self) -> Decimal:
        return sum((r["amount"] for r in self.receipts), ZERO)

    @property
    def owed(self) -> Decimal:
        """Agreed by the platform but not in the bank yet."""
        return max(self.agreed - self.recovered, ZERO)

    @property
    def unanswered(self) -> int:
        return sum(i["agreed"] is None for i in self.items)

    @property
    def state(self) -> str:
        if not self.approval["sent_on"]:
            return "send"
        if self.unanswered:
            return "reply"
        return "money" if self.owed else "done"

    @property
    def due(self) -> date | None:
        """When the owner should next act: the platform's deadline before sending, our reminder after."""
        if self.state == "send":
            return min((i["deadline"] for i in self.items if i["deadline"]), default=None)
        return None if self.state == "done" else self.approval["last_contact_on"] + timedelta(days=FOLLOW_UP_DAYS)


def list_claims(db, cafe_id: int) -> list[Claim]:
    approvals = review.list_approvals(db, cafe_id)
    ids = [a["id"] for a in approvals]
    items = db.execute("""SELECT i.*, c.case_type, c.order_id, c.line_id, c.deadline FROM approval_items i
                          JOIN cases c ON c.id = i.case_id WHERE i.approval_id = ANY(%s) ORDER BY i.case_id""", [ids]).fetchall()
    receipts = db.execute("SELECT * FROM receipts WHERE approval_id = ANY(%s) ORDER BY received_on, id", [ids]).fetchall()
    return [Claim(a, [i for i in items if i["approval_id"] == a["id"]], [r for r in receipts if r["approval_id"] == a["id"]])
            for a in approvals]


def get_claim(db, cafe_id: int, approval_id: int) -> Claim | None:
    return next((c for c in list_claims(db, cafe_id) if c.approval["id"] == approval_id), None)


def totals(claims: list[Claim]) -> dict[str, Decimal]:
    sent = [c for c in claims if c.approval["sent_on"]]
    return {"approved": sum((c.approval["total"] for c in claims), ZERO),
            "sent": sum((c.approval["total"] for c in sent), ZERO),
            "agreed": sum((c.agreed for c in sent), ZERO), "recovered": sum((c.recovered for c in sent), ZERO)}


def history(db, approval_id: int) -> list[dict]:
    return db.execute("""SELECT h.action, h.at, u.email FROM history h JOIN users u ON u.id = h.user_id
                         WHERE h.approval_id = %s ORDER BY h.id DESC""", [approval_id]).fetchall()


# --- recording events ---

def money(text: str) -> Decimal:
    try:
        amount = Decimal(text.replace(",", "").strip())
    except InvalidOperation:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount < 0 or amount >= 10**9 or amount != round(amount, 2):
        raise Refused(f"'{text[:30]}' is not an amount. Use rupees and paise, such as 268.00.")
    return round(amount, 2)


def short_text(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > 300 or "\0" in text:
        raise Refused("Notes and references can be up to 300 characters.")
    return text


def _open(db, user: dict, approval_id: int, sent: bool = True) -> Claim:
    """Lock the cafe and return the claim, checking that it has (or has not) been sent."""
    store.lock_cafe(db, user["cafe_id"])
    claim = get_claim(db, user["cafe_id"], approval_id)
    if not claim:
        raise Refused("There is no such approved message.")
    if bool(claim.approval["sent_on"]) != sent:
        raise Refused("Record that you sent this message first." if sent else "This message is already marked as sent.")
    return claim


def _log(db, user: dict, approval_id: int, action: str, case_id: int | None = None) -> None:
    db.execute("INSERT INTO history (approval_id, case_id, user_id, action) VALUES (%s, %s, %s, %s)",
               [approval_id, case_id, user["id"], action])


def _contact(db, approval_id: int, day: date) -> None:
    db.execute("UPDATE approvals SET last_contact_on = greatest(last_contact_on, %s) WHERE id = %s", [day, approval_id])


def mark_sent(db, user: dict, approval_id: int, sent_on: date, ticket: str, today: date) -> None:
    _open(db, user, approval_id, sent=False)
    if sent_on > today:
        raise Refused("The sending date is in the future.")
    ticket = short_text(ticket)
    db.execute("UPDATE approvals SET sent_on = %s, last_contact_on = %s, ticket = %s WHERE id = %s",
               [sent_on, sent_on, ticket, approval_id])
    _log(db, user, approval_id, f"Marked as sent on {sent_on}" + (f", ticket {ticket}" if ticket else ""))


def undo_sent(db, user: dict, approval_id: int) -> None:
    claim = _open(db, user, approval_id)
    checked = db.execute("SELECT 1 FROM reply_checks WHERE approval_id = %s", [approval_id]).fetchone()
    if claim.receipts or checked or claim.unanswered < len(claim.items):
        raise Refused("A reply or payment is already recorded, so this must have been sent.")
    db.execute("UPDATE approvals SET sent_on = NULL, last_contact_on = NULL, ticket = '' WHERE id = %s", [approval_id])
    _log(db, user, approval_id, "Marked as not sent")


def set_ticket(db, user: dict, approval_id: int, ticket: str) -> None:
    _open(db, user, approval_id)
    ticket = short_text(ticket)
    db.execute("UPDATE approvals SET ticket = %s WHERE id = %s", [ticket, approval_id])
    _log(db, user, approval_id, f"Ticket number: {ticket or 'removed'}")


def followed_up(db, user: dict, approval_id: int, today: date) -> None:
    if _open(db, user, approval_id).state == "done":
        raise Refused("This claim is finished.")
    _contact(db, approval_id, today)
    _log(db, user, approval_id, f"Followed up on {today}")


def save_replies(db, user: dict, approval_id: int, replies: dict[int, tuple[str, str]], today: date) -> int:
    """`replies` maps a case to (amount agreed, note). A blank amount means no reply. Returns how many changed."""
    items = {i["case_id"]: i for i in _open(db, user, approval_id).items}
    changed = 0
    for case_id, (text, note) in replies.items():
        item, note = items.get(case_id), short_text(note)
        if not item:
            raise Refused("That case is not in this message.")
        agreed = money(text) if text.strip() else None
        where = item["order_id"] or item["line_id"] or "this item"
        if agreed is not None and agreed > item["amount"]:
            raise Refused(f"{where}: the amount agreed cannot be more than {rupees(item['amount'])}.")
        if (agreed, note) == (item["agreed"], item["reply_note"]):
            continue
        db.execute("UPDATE approval_items SET agreed = %s, reply_note = %s WHERE case_id = %s", [agreed, note, case_id])
        said = "No reply yet" if agreed is None else f"Platform agreed to pay {rupees(agreed)}" if agreed else "Platform will not pay"
        _log(db, user, approval_id, f"{where}: {said}" + (f". {note}" if note else ""), case_id)
        changed += 1
    if changed:
        _contact(db, approval_id, today)
    return changed


def challenge(db, user: dict, approval_id: int, case_id: int, today: date) -> None:
    """The owner sent a challenge to a refusal, so the item is waiting for a reply again."""
    db.execute("UPDATE approval_items SET agreed = NULL, reply_note = '' WHERE case_id = %s AND approval_id = %s", [case_id, approval_id])
    _contact(db, approval_id, today)
    _log(db, user, approval_id, f"Sent a challenge to the refusal on {today}", case_id)


def add_receipt(db, user: dict, approval_id: int, amount: str, received_on: date, reference: str, today: date) -> None:
    claim, value, reference = _open(db, user, approval_id), money(amount), short_text(reference)
    if not value:
        raise Refused("The amount received must be more than zero.")
    if not claim.approval["sent_on"] <= received_on <= today:
        raise Refused(f"The money must have arrived between {claim.approval['sent_on']}, when you sent this, and today.")
    if any((r["amount"], r["received_on"], r["reference"]) == (value, received_on, reference) for r in claim.receipts):
        raise Refused("This payment is already recorded. If it is a second one, give its own bank reference.")
    if claim.recovered + value > claim.flagged:
        raise Refused(f"That would be more than this whole message is worth, {rupees(claim.flagged)}. "
                      "Record only the part that belongs to it.")
    db.execute("INSERT INTO receipts (approval_id, amount, received_on, reference) VALUES (%s, %s, %s, %s)",
               [approval_id, value, received_on, reference])
    _log(db, user, approval_id, f"Received {rupees(value)} on {received_on}" + (f", reference {reference}" if reference else ""))


def remove_receipt(db, user: dict, approval_id: int, receipt_id: int) -> None:
    _open(db, user, approval_id)
    gone = db.execute("DELETE FROM receipts WHERE id = %s AND approval_id = %s RETURNING amount, received_on",
                      [receipt_id, approval_id]).fetchone()
    if not gone:
        raise Refused("That payment was already removed.")
    _log(db, user, approval_id, f"Removed the payment of {rupees(gone['amount'])} received on {gone['received_on']}")
