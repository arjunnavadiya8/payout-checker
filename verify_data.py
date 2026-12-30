"""Check the sample data against its answer key, without using the generator.

    python verify_data.py

Recomputes every payout from the CSV files. Fails if a planted error is not
visible in the data, or if the data contains an error missing from the key.
It cannot judge complaint notes; those labels need a human read.
"""
import csv
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal as D
from pathlib import Path

ROOT = Path(__file__).parent
NOTE_TYPES = {"DELIVERY_FAULT_REFUND", "PROMPT_INJECTION", "UNCLEAR_REFUND"}


def load(path):
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def rnd(x):
    return x.quantize(D("0.01"), ROUND_HALF_UP)


def check(split):
    folder = ROOT / "data" / split
    pos, report, bank, records = (load(folder / f"{n}.csv") for n in
                                  ("pos_orders", "payout_report", "bank_statement", "owner_records"))
    t = json.loads((folder / "contract_terms.json").read_text(encoding="utf-8"))
    key = load(ROOT / "answer_keys" / f"{split}.csv")
    tol = D(t["rounding_tolerance_inr"])
    found = set()

    def expected_net(o):
        base = D(o["gross_amount"]) - D(o["restaurant_discount"])
        com, col = rnd(base * D(t["commission_rate"])), rnd(base * D(t["collection_fee_rate"]))
        return base - com - col - rnd((com + col) * D(t["gst_on_fees_rate"])) - rnd(base * D(t["tds_rate"]))

    pos_by_id = {o["order_id"]: o for o in pos}
    assert len(pos_by_id) == len(pos), "repeated order id in POS"
    settled = {r["order_id"]: r for r in report if r["row_type"] == "ORDER"}
    last_cycle_end = max(r["cycle_end"] for r in report)

    pending, unagreed = D(0), defaultdict(D)
    [offer] = t["discount_offers"]
    for oid, o in pos_by_id.items():
        if o["status"] == "CANCELLED":
            assert oid not in settled, f"cancelled order {oid} was paid"
        elif o["order_time"][:10] > last_cycle_end:
            pending += expected_net(o)
        elif oid not in settled:
            found.add(("MISSING_ORDER", oid, expected_net(o)))
        else:
            r = settled[oid]
            assert (r["gross_amount"], r["restaurant_discount"]) == (o["gross_amount"], o["restaurant_discount"])
            assert r["cycle_start"] <= o["order_time"][:10] <= r["cycle_end"]
            diff = expected_net(o) - D(r["net_amount"])
            if D(o["restaurant_discount"]) > tol:
                assert D(o["restaurant_discount"]) == rnd(D(o["gross_amount"]) * D(offer["rate"]))
                if not offer["from"] <= o["order_time"][:10] <= offer["to"]:
                    unagreed[r["payout_id"]] += expected_net(o | {"restaurant_discount": "0"}) - expected_net(o)
            if diff > tol:
                found.add(("COMMISSION_OVERCHARGE", r["line_id"], diff))
    found.add(("NOT_DUE_YET", "", pending))
    found |= {("UNAPPROVED_DISCOUNT", payout_id, cost) for payout_id, cost in unagreed.items()}

    approvals = {r["reference"]: D(r["approved_amount"]) for r in records if r["record_type"] == "AD_APPROVAL"}
    notes = {r["reference"]: r["order_id"] for r in records if r["record_type"] == "COMPLAINT_NOTE"}
    seen, notes_to_read = set(), set()
    for r in report:
        parts = (D(r["gross_amount"]) - D(r["restaurant_discount"]) - D(r["commission"]) - D(r["collection_fee"])
                 - D(r["gst_on_fees"]) - D(r["tds"]) + D(r["adjustment"]))
        assert parts == D(r["net_amount"]), f"{r['line_id']} does not add up"
        if r["row_type"] != "ADJUSTMENT":
            continue
        ref, amount = r["reference"], -D(r["adjustment"])
        if ref.startswith("CMP"):
            assert notes[ref] == r["order_id"]
            if ref in seen:
                found.add(("DUPLICATE_REFUND", r["line_id"], amount))
            else:
                notes_to_read.add(r["line_id"])
            seen.add(ref)
        elif ref.startswith("AD"):
            if ref not in approvals:
                found.add(("UNAPPROVED_AD", r["line_id"], amount))
            elif amount - approvals[ref] > tol:
                found.add(("AD_OVER_APPROVAL", r["line_id"], amount - approvals[ref]))
        else:
            found.add(("UNEXPLAINED_DEDUCTION", r["line_id"], amount))

    totals, due = defaultdict(D), {}
    for r in report:
        totals[r["payout_id"]] += D(r["net_amount"])
        due[r["payout_id"]] = date.fromisoformat(r["payout_date"])
    for pid, total in totals.items():
        [b] = [b for b in bank if pid in b["narration"]]
        assert date.fromisoformat(b["date"]) <= due[pid] + timedelta(days=t["bank_credit_grace_days"])
        if total - D(b["credit"]) > tol:
            found.add(("BANK_SHORT_CREDIT", pid, total - D(b["credit"])))

    want, note_keys = set(), set()
    for k in key:
        kind = k["case_type"]
        if kind in NOTE_TYPES or kind in ("VALID_REFUND", "TWO_SEPARATE_REFUNDS"):
            note_keys.add(k["line_id"])
        elif k["expected_decision"] != "NO_FLAG":
            where = {"MISSING_ORDER": k["order_id"], "NOT_DUE_YET": "", "BANK_SHORT_CREDIT": k["payout_id"],
                     "UNAPPROVED_DISCOUNT": k["payout_id"]}.get(kind, k["line_id"])
            want.add((kind, where, D(k["expected_amount"])))
    assert found == want, f"{split}: not in key {found - want}; not in data {want - found}"
    assert note_keys == notes_to_read, f"{split}: complaint notes and key differ"

    disputed = sum(D(k["expected_amount"]) for k in key if k["expected_decision"] == "DISPUTE")
    print(f"{split}: OK. {len(pos)} orders, {len(report)} payout lines, {len(key)} labelled cases, "
          f"{len(found)} confirmed by calculation, {len(notes_to_read)} need note reading")
    print("  ", dict(Counter(k["expected_decision"] for k in key)), "| to dispute: Rs", disputed)


if __name__ == "__main__":
    for s in ("dev", "holdout"):
        check(s)
