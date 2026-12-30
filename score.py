"""Compare the checker's findings with an answer key: python score.py dev

Kept outside the app, which must never read answer_keys/.
"""
import csv
import sys
from decimal import Decimal
from pathlib import Path

from payout_checker.checks import run_checks
from payout_checker.loader import load

ROOT = Path(__file__).parent
NOTE_CASES = {"VALID_REFUND", "TWO_SEPARATE_REFUNDS", "DELIVERY_FAULT_REFUND", "PROMPT_INJECTION", "UNCLEAR_REFUND"}


def score(split):
    with (ROOT / "answer_keys" / f"{split}.csv").open(encoding="utf-8") as f:
        key = list(csv.DictReader(f))
    where = lambda line, order, payout: line or order or payout or "whole cycle"
    left = {}
    for x in run_checks(load(ROOT / "data" / split)):
        left.setdefault(where(x.line_id, x.order_id, x.payout_id), []).append(x)

    result = {"rule_cases": 0, "rule_correct": 0, "note_cases": 0, "note_passed_on": 0}
    problems = []
    for k in key:
        got = left.pop(where(k["line_id"], k["order_id"], k["payout_id"]), [])
        found = [(x.case_type, x.decision.value, x.amount) for x in got]
        if k["case_type"] in NOTE_CASES:
            result["note_cases"] += 1
            ok = [d for _, d, _ in found] == ["NEEDS_REVIEW"]
            result["note_passed_on"] += ok
        else:
            result["rule_cases"] += 1
            ok = found == ([] if k["expected_decision"] == "NO_FLAG" else
                           [(k["case_type"], k["expected_decision"], Decimal(k["expected_amount"]))])
            result["rule_correct"] += ok
        if not ok:
            problems.append(f"{k['case_id']} {k['case_type']}: expected {k['expected_decision']}, got {found}")
    false_alarms = [x for group in left.values() for x in group]
    result["false_alarms"] = len(false_alarms)
    return result, problems + [f"False alarm: {x}" for x in false_alarms]


if __name__ == "__main__":
    split = sys.argv[1] if len(sys.argv) > 1 else "dev"
    result, problems = score(split)
    print(split, result)
    print("\n".join(problems) or "Every case matches the answer key.")
    sys.exit(bool(problems))
