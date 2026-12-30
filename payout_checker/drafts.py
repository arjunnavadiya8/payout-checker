"""Step 5: draft one message to the platform for each payout. Nothing is sent.

Code writes every order number, amount, reason and date. The AI may only
translate the owner's own words, which always appear beside the translation.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .models import CafeData, Decision, Finding

TITLES = {
    "MISSING_ORDER": "Order not paid",
    "COMMISSION_OVERCHARGE": "Commission above our contract rate",
    "FEE_OVERCHARGE": "Fee above our contract rate",
    "SMALL_OVERCHARGES": "Repeated small overcharges",
    "LINE_TOTAL_WRONG": "Line total is wrong",
    "CHARGED_FOR_CANCELLED": "Charge on a cancelled order",
    "DUPLICATE_REFUND": "Same refund deducted twice",
    "COMPLAINT_REFUND": "Refund for a delivery problem",
    "AD_OVER_APPROVAL": "Advertising billed above the approved amount",
    "DISCOUNT_OVER_APPROVAL": "Discount bigger than we agreed",
    "BANK_SHORT_CREDIT": "Bank credit lower than the payout report",
    "PAYOUT_NOT_RECEIVED": "Payout not received",
    "UNEXPLAINED_DEDUCTION": "Deduction without an explanation",
    "PAYOUT_REPORT_MISSING": "Payout report missing",
    "UNAPPROVED_AD": "Advertising we did not approve",
    "UNAPPROVED_DISCOUNT": "Discounts we did not approve",
    "SALE_AMOUNT_DIFFERS": "Sale value differs from our record",
    "ORDER_NOT_IN_POS": "Order not in our sales records",
    "ORDER_LISTED_TWICE": "Order listed twice",
    "CANCELLED_BUT_PAID": "Cancelled order was paid",
    "CHARGED_LESS_THAN_CONTRACT": "Fees lower than our contract",
    "NOT_DUE_YET": "Payout not due yet",
    "BANK_CREDIT_NOT_DUE": "Bank credit not due yet",
}
ATTACH = {
    "MISSING_ORDER": "the order from your billing system",
    "COMMISSION_OVERCHARGE": "the contract page showing the agreed rate",
    "FEE_OVERCHARGE": "the contract page showing the agreed rate",
    "SMALL_OVERCHARGES": "the contract page showing the agreed rate",
    "AD_OVER_APPROVAL": "your ad approval",
    "DISCOUNT_OVER_APPROVAL": "the offer you agreed to, showing its rate and dates",
    "BANK_SHORT_CREDIT": "the bank statement line, with other entries hidden",
    "PAYOUT_NOT_RECEIVED": "the bank statement for that week, with other entries hidden",
}


@dataclass
class Draft:
    name: str
    subject: str
    message: str
    claim: list[Finding]
    explain: list[Finding]
    checks: list[str] = field(default_factory=list)     # for the owner, never in the message


def rupees(amount) -> str:
    return f"Rs {amount:,.2f}"


def _item(number: int, f: Finding, reference: str, english: str) -> str:
    where = [f"order {f.order_id}"] if f.order_id else []
    where += [f"report line {f.line_id}"] if f.line_id else []
    title = TITLES.get(f.case_type, f.case_type.replace("_", " ").capitalize())
    if f.case_type == "COMPLAINT_REFUND" and not (f.decision == Decision.DISPUTE and f.quote):
        title = "Customer refund"
    text = f"{number}. {title}: {rupees(f.amount)}" + (f" ({', '.join(where)})" if where else "")
    if f.case_type != "COMPLAINT_REFUND":
        return f"{text}\n   {f.explanation}"
    if f.decision == Decision.NEED_INFO:
        return f"{text}\n   Complaint {reference}. Please send the evidence for this refund."
    if not f.quote:
        return f"{text}\n   Complaint {reference}. We have checked this order and do not accept this refund."
    text += f"\n   Complaint {reference}. Our record says the problem happened after the order left us:\n   \"{f.quote}\""
    return text + (f"\n   In English: \"{english}\"" if english else "")


def _owner_checks(f: Finding, english: str) -> list[str]:
    where = f.order_id or f.line_id or f.payout_id
    checks = [f"{where}: attach {ATTACH[f.case_type]}."] if f.case_type in ATTACH else []
    if f.case_type == "COMPLAINT_REFUND" and f.decision == Decision.DISPUTE and not f.quote:
        checks.append(f"{where}: you chose to claim this, but the message gives no reason. Add yours.")
    if f.case_type == "COMPLAINT_REFUND" and f.decision == Decision.DISPUTE and f.quote:
        checks.append(f"{where}: AI judged this a delivery problem. Read your full note and confirm: \"{f.note}\"")
        if re.search(r"photo|cctv|video", f.note, re.IGNORECASE):
            checks.append(f"{where}: your note mentions a photo or video. Attach it if you have it.")
        if english:
            checks.append(f"{where}: AI wrote the English line. Check that it matches your note.")
        if f.suspicious:
            checks.append(f"{where}: this note contains instructions to a computer. Check who wrote it.")
    return checks


def build_drafts(data: CafeData, findings: list[Finding], english: dict[str, str] | None = None) -> list[Draft]:
    """`english` maps an owner's quote to its translation."""
    english, terms = english or {}, data.terms
    references = {l.line_id: l.reference for l in data.lines}
    groups = defaultdict(list)
    for f in findings:
        if f.decision in (Decision.DISPUTE, Decision.NEED_INFO):
            groups[f.payout_id].append(f)

    drafts = []
    for payout_id, group in groups.items():
        claim = [f for f in group if f.decision == Decision.DISPUTE]
        explain = [f for f in group if f.decision == Decision.NEED_INFO]
        total = sum(f.amount for f in claim)
        name = f"Payout {payout_id}" if payout_id else "Missing payout reports"
        wants = [f"claim of {rupees(total)}"] if claim else []
        wants += [f"{len(explain)} item(s) to explain"] if explain else []
        subject = f"{name}: {' and '.join(wants)}"

        lines = [f"Subject: {subject}", "", f"Dear {terms.platform} partner support,", "",
                 f"We checked {name[0].lower() + name[1:]} for {terms.cafe_name} (restaurant ID {terms.restaurant_id})"
                 " against our sales records, contract and bank statement.", ""]
        number = 0
        for heading, items in ((f"PLEASE CORRECT - total {rupees(total)}", claim), ("PLEASE EXPLAIN", explain)):
            if not items:
                continue
            lines += [heading, ""]
            for f in items:
                number += 1
                lines += [_item(number, f, references.get(f.line_id, ""), english.get(f.quote, "")), ""]
        ask = []
        if claim:
            ask.append(f"Please credit {rupees(total)}, or reply with the reason for each item you do not accept.")
        if explain:
            ask.append("For the items under PLEASE EXPLAIN, please send the reason and supporting details.")
        lines += [" ".join(ask), "Please also share a ticket number for this request.", "", "Regards,", terms.cafe_name]

        checks = []
        due = min((f.deadline for f in group if f.deadline), default=None)
        if due:
            late = due < terms.as_of
            checks.append(f"{'DEADLINE PASSED' if late else 'Send by'} {due}" + (". Ask the platform if it will still accept this." if late else "."))
        for f in group:
            checks += _owner_checks(f, english.get(f.quote, ""))
        drafts.append((due, Draft(re.sub(r"[^\w-]+", "_", payout_id) or "missing_reports", subject, "\n".join(lines) + "\n",
                                  claim, explain, list(dict.fromkeys(checks)))))
    return [d for _, d in sorted(drafts, key=lambda x: (x[0] is None, x[0], x[1].name))]


def review_sheet(drafts: list[Draft], findings: list[Finding]) -> str:
    """What the owner should check. Kept apart from the messages so it is never sent by mistake."""
    out = ["# Check before sending", "", "These are drafts. **Nothing has been sent.**", ""]
    for d in drafts:
        out += [f"## {d.name}.txt", "", d.subject, ""] + [f"- [ ] {c}" for c in d.checks] + [""]
    waiting = [f for f in findings if f.decision == Decision.ASK_OWNER]
    if waiting:
        out += ["## Not in any draft: your answer is needed", ""]
        out += [f"- [ ] {f.order_id or f.line_id or f.payout_id}, {rupees(f.amount)}: {f.explanation}"
                + (f' Note: "{f.note}"' if f.note else "") for f in waiting] + [""]
    unread = sum(f.decision == Decision.NEEDS_REVIEW for f in findings)
    if unread:
        out += [f"## Not in any draft: {unread} complaint note(s) not read yet", "",
                "Run again with `--ai`, or read them in the findings file.", ""]
    return "\n".join(out)


def save(folder: Path, name: str, text: str) -> None:
    """Write a file, first setting aside any earlier version the owner may have edited."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if path.exists():
        if path.read_text(encoding="utf-8") == text:
            return
        n = 1
        while (old := path.with_name(f"{path.stem}.old{n}{path.suffix}")).exists():
            n += 1
        path.rename(old)
    path.write_text(text, encoding="utf-8")


def save_drafts(folder: Path, drafts: list[Draft], findings: list[Finding]) -> None:
    for d in drafts:
        save(folder, f"{d.name}.txt", d.message)
    save(folder, "review.md", review_sheet(drafts, findings))
