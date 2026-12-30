"""Steps 2 and 3: compare the files and list what looks wrong.

Everything here is ordinary code. Refunds that depend on a written note are
passed on as NEEDS_REVIEW instead of being guessed.
"""
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .models import CafeData, Decision, Finding, Terms, to_paise

ZERO = Decimal(0)


def expected_fees(gross: Decimal, discount: Decimal, terms: Terms) -> dict[str, Decimal]:
    base = gross - discount
    commission = to_paise(base * terms.commission_rate)
    collection = to_paise(base * terms.collection_fee_rate)
    return {"commission": commission, "collection_fee": collection,
            "gst_on_fees": to_paise((commission + collection) * terms.gst_on_fees_rate),
            "tds": to_paise(base * terms.tds_rate)}


def expected_net(gross: Decimal, discount: Decimal, terms: Terms) -> Decimal:
    return gross - discount - sum(expected_fees(gross, discount, terms).values())


def cycle_start(day: date, terms: Terms) -> date:
    return day - timedelta(days=(day.weekday() - terms.cycle_start_weekday) % 7)


def payout_due(start: date, terms: Terms) -> date:
    return start + timedelta(days=6 + terms.payout_days_after_cycle_end)


def deadline(paid_on: date, terms: Terms) -> date:
    return paid_on + timedelta(days=terms.dispute_window_days)


def check_unpaid_orders(data: CafeData) -> list[Finding]:
    """Delivered orders that the payout report does not mention."""
    terms = data.terms
    settled = {l.order_id for l in data.lines if l.row_type == "ORDER"}
    payout_ids = {l.cycle_start: l.payout_id for l in data.lines}
    unpaid = defaultdict(list)
    for o in data.orders:
        if not o.cancelled and o.order_id not in settled:
            unpaid[cycle_start(o.day, terms)].append(o)

    findings = []
    for start, orders in sorted(unpaid.items()):
        due = payout_due(start, terms)
        total = sum(expected_net(o.gross, o.discount, terms) for o in orders)
        if start in payout_ids:
            findings += [Finding("MISSING_ORDER", Decision.DISPUTE, expected_net(o.gross, o.discount, terms),
                                 f"Delivered on {o.day} but not in payout {payout_ids[start]}.",
                                 order_id=o.order_id, payout_id=payout_ids[start], deadline=deadline(due, terms))
                         for o in orders]
        elif due > terms.as_of:
            findings.append(Finding("NOT_DUE_YET", Decision.PENDING, total,
                                    f"{len(orders)} orders from the week of {start}; payout due {due}.", week=start))
        else:   # one gap in the report, not dozens of separate disputes
            findings.append(Finding("PAYOUT_REPORT_MISSING", Decision.NEED_INFO, total,
                                    f"No payout report for the week of {start}, due {due}; {len(orders)} orders.",
                                    deadline=deadline(due, terms), week=start))
    return findings


def check_order_lines(data: CafeData) -> list[Finding]:
    """Paid orders: right amounts, right fees, right total, paid once."""
    terms, pos = data.terms, {o.order_id: o for o in data.orders}
    findings, seen, small = [], set(), defaultdict(lambda: ZERO)
    due_by = {l.payout_id: l.payout_date for l in data.lines}

    for l in data.lines:
        if l.row_type != "ORDER":
            continue

        def add(case_type, decision, amount, explanation):
            findings.append(Finding(case_type, decision, amount, explanation, l.order_id, l.line_id,
                                    l.payout_id, deadline(l.payout_date, terms)))

        order = pos.get(l.order_id)
        if l.order_id in seen:
            add("ORDER_LISTED_TWICE", Decision.ASK_OWNER, ZERO, "This order was already settled on another line.")
            continue
        seen.add(l.order_id)
        if order is None:
            add("ORDER_NOT_IN_POS", Decision.ASK_OWNER, ZERO, "In the payout report but not in the cafe's sales list.")
        elif order.cancelled:
            if l.net < 0:
                add("CHARGED_FOR_CANCELLED", Decision.DISPUTE, -l.net, "Money was deducted for a cancelled order.")
            else:
                add("CANCELLED_BUT_PAID", Decision.ASK_OWNER, ZERO, "The cafe's sales list says this was cancelled.")
            continue
        else:
            short = expected_net(order.gross, order.discount, terms) - expected_net(l.gross, l.discount, terms)
            if abs(short) > terms.tolerance:
                add("SALE_AMOUNT_DIFFERS", Decision.ASK_OWNER, max(short, ZERO),
                    f"Cafe recorded Rs {order.gross} less Rs {order.discount} discount; "
                    f"report says Rs {l.gross} less Rs {l.discount}.")

        parts = l.gross - l.discount - l.commission - l.collection_fee - l.gst_on_fees - l.tds + l.adjustment
        if parts - l.net > terms.tolerance:
            add("LINE_TOTAL_WRONG", Decision.DISPUTE, parts - l.net,
                f"The line adds up to Rs {parts} but shows Rs {l.net}.")

        fees = expected_fees(l.gross, l.discount, terms)
        over = {name: getattr(l, name) - want for name, want in fees.items()}
        extra = sum(over.values())
        if extra > terms.tolerance:
            commission_wrong = over["commission"] > terms.tolerance
            name = "commission" if commission_wrong else max(over, key=over.get)
            add("COMMISSION_OVERCHARGE" if commission_wrong else "FEE_OVERCHARGE", Decision.DISPUTE, extra,
                f"{name.replace('_', ' ').capitalize()} was Rs {getattr(l, name)}; contract gives Rs {fees[name]}. "
                "Amount includes any extra tax.")
        elif extra < -terms.tolerance:
            add("CHARGED_LESS_THAN_CONTRACT", Decision.ASK_OWNER, ZERO,
                f"Fees are Rs {-extra} lower than the contract; check the contract terms are current.")
        else:
            small[l.payout_id] += extra

    # Tiny differences are ignored one by one, but not if they add up.
    for payout_id, total in small.items():
        if total > terms.tolerance:
            findings.append(Finding("SMALL_OVERCHARGES", Decision.DISPUTE, total,
                                    "Many small fee differences add up across this payout.",
                                    payout_id=payout_id, deadline=deadline(due_by[payout_id], terms)))
    return findings


def check_discounts(data: CafeData) -> list[Finding]:
    """Discounts the cafe paid for without agreeing. One finding per payout, because one offer affects many orders."""
    terms, pos = data.terms, {o.order_id: o for o in data.orders}
    if terms.discount_offers is None:
        return []
    groups, paid_on, seen = defaultdict(list), {}, set()
    for l in data.lines:
        order = pos.get(l.order_id)
        if l.row_type != "ORDER" or l.order_id in seen or not order or order.cancelled:
            continue
        seen.add(l.order_id)
        paid_on[l.payout_id] = l.payout_date
        offers = [offer for offer in terms.discount_offers if offer.covers(order.day)]
        agreed = max((offer.discount(l.gross) for offer in offers), default=ZERO)
        given = min(l.discount, order.discount)      # any more than the cafe recorded is already SALE_AMOUNT_DIFFERS
        if given - agreed > terms.tolerance:
            cost = expected_net(l.gross, agreed, terms) - expected_net(l.gross, given, terms)
            groups[l.payout_id, bool(offers)].append((order.day, l.order_id, given, agreed, cost))

    findings = []
    for (payout_id, had_offer), orders in groups.items():
        days, ids, given, agreed, cost = zip(*sorted(orders))
        count = f"{len(ids)} order{'' if len(ids) == 1 else 's'}"
        what = (f"{count} got a bigger discount than agreed: Rs {sum(given):,.2f} given, Rs {sum(agreed):,.2f} agreed." if had_offer else
                f"{count} from {days[0]} to {days[-1]} got discounts of Rs {sum(given):,.2f}, but no agreed offer covers those days.")
        findings.append(Finding("DISCOUNT_OVER_APPROVAL" if had_offer else "UNAPPROVED_DISCOUNT",
                                Decision.DISPUTE if had_offer else Decision.ASK_OWNER, sum(cost),
                                f"{what} The amount claimed is what the cafe lost after fees. Orders: {', '.join(ids)}.",
                                payout_id=payout_id, deadline=deadline(paid_on[payout_id], terms)))
    return findings


def check_deductions(data: CafeData) -> list[Finding]:
    """Refunds, ads and anything else taken outside normal order fees."""
    terms = data.terms
    approved = defaultdict(lambda: ZERO)
    notes = {}
    for r in data.records:
        if r.record_type == "AD_APPROVAL":
            approved[r.reference] += r.approved_amount
        else:
            notes[r.reference] = r.note

    findings, refunds, ad_billed = [], set(), defaultdict(lambda: ZERO)
    for l in sorted(data.lines, key=lambda l: (l.payout_date, l.line_id)):
        if l.row_type != "ADJUSTMENT" or l.net >= 0:
            continue
        amount, text = -l.net, l.description.lower()

        def add(case_type, decision, value, explanation, note=""):
            findings.append(Finding(case_type, decision, value, explanation, l.order_id, l.line_id,
                                    l.payout_id, deadline(l.payout_date, terms), note))

        if not l.reference:
            add("UNEXPLAINED_DEDUCTION", Decision.NEED_INFO, amount, f"'{l.description}' has no reference number.")
        elif "refund" in text:
            if (l.reference, l.order_id, amount) in refunds:
                add("DUPLICATE_REFUND", Decision.DISPUTE, amount, f"Complaint {l.reference} was already deducted.")
            else:
                note = notes.get(l.reference, "")
                add("COMPLAINT_REFUND", Decision.NEEDS_REVIEW, amount,
                    "Read the note to see who was at fault." if note else "No note on record for this complaint.", note)
            refunds.add((l.reference, l.order_id, amount))
        elif "advert" in text:
            before = max(ad_billed[l.reference] - approved[l.reference], ZERO)
            ad_billed[l.reference] += amount
            excess = max(ad_billed[l.reference] - approved[l.reference], ZERO) - before
            if not approved[l.reference]:
                add("UNAPPROVED_AD", Decision.ASK_OWNER, amount, f"No approval on record for ad {l.reference}.")
            elif excess > terms.tolerance:
                add("AD_OVER_APPROVAL", Decision.DISPUTE, excess,
                    f"Ad {l.reference} was approved for Rs {approved[l.reference]}; "
                    f"billed Rs {ad_billed[l.reference]} so far.")
        else:
            add("UNEXPLAINED_DEDUCTION", Decision.NEED_INFO, amount, f"Unknown deduction type: '{l.description}'.")
    return findings


def check_bank(data: CafeData) -> list[Finding]:
    """Did each payout reach the bank in full?"""
    terms, findings = data.terms, []
    totals, due = defaultdict(lambda: ZERO), {}
    for l in data.lines:
        totals[l.payout_id] += l.net
        due[l.payout_id] = l.payout_date
    for payout_id, total in totals.items():
        whole_id = re.compile(rf"(?<![\w-]){re.escape(payout_id)}(?![\w-])")   # PO1-1 must not match PO1-10
        received = sum((c.amount for c in data.credits if whole_id.search(c.narration)), ZERO)
        short = total - received
        if short <= terms.tolerance:
            continue
        case = dict(payout_id=payout_id, deadline=deadline(due[payout_id], terms))
        if received:
            findings.append(Finding("BANK_SHORT_CREDIT", Decision.DISPUTE, short,
                                    f"Report says Rs {total}; bank received Rs {received}.", **case))
        elif terms.as_of <= due[payout_id] + timedelta(days=terms.bank_credit_grace_days):
            findings.append(Finding("BANK_CREDIT_NOT_DUE", Decision.PENDING, total,
                                    f"Payout date is {due[payout_id]}.", payout_id=payout_id))
        else:
            findings.append(Finding("PAYOUT_NOT_RECEIVED", Decision.DISPUTE, total,
                                    f"Due {due[payout_id]}, but no matching bank credit.", **case))
    return findings


def run_checks(data: CafeData) -> list[Finding]:
    return in_order([*check_unpaid_orders(data), *check_order_lines(data), *check_discounts(data), *check_deductions(data),
                     *check_bank(data)])


def in_order(findings: list[Finding]) -> list[Finding]:
    """Most urgent decision first, then largest amount."""
    order = list(Decision)
    return sorted(findings, key=lambda f: (order.index(f.decision), -f.amount, f.line_id, f.order_id))
