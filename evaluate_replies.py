"""Measure the reply investigator on labelled refusals: python evaluate_replies.py dev --ai groq

Each platform reply is made up, but whether it is true follows from the sample records.
When the AI asks a question, the labelled owner's answer is given.
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from payout_checker.ai import cost_text
from payout_checker.checks import expected_fees, expected_net, run_checks
from payout_checker.investigator import Records, connect, investigate
from payout_checker.loader import load
from payout_checker.models import BankCredit, PayoutLine
from payout_checker.notes import ServiceError, SetupError

ROOT = Path(__file__).parent


def settle_later(data, order_id, payout_id):
    """The next month's upload, in which the platform really did pay this order late."""
    o = next(o for o in data.orders if o.order_id == order_id)
    last = max(l.payout_date for l in data.lines)
    zero = o.gross * 0
    line = PayoutLine("L9001", payout_id, last - timedelta(days=3), last + timedelta(days=7), "ORDER", order_id, "",
                      "Order settlement", o.gross, o.discount, **expected_fees(o.gross, o.discount, data.terms),
                      adjustment=zero, net=expected_net(o.gross, o.discount, data.terms))
    paid = BankCredit(line.payout_date, f"NEFT FOODAPP {payout_id}", line.net)
    return replace(data, lines=[line], credits=[paid], records=[])


def run_one(data, cases, item, ask):
    case = asdict(next(f for f in cases if (f.case_type, f.order_id, f.line_id) == (item["case_type"], item["order_id"], item["line_id"])))
    uploads = [data] + ([settle_later(data, item["order_id"], item["settled_in"])] if item["settled_in"] else [])
    saver, asked = InMemorySaver(), ""
    out = investigate(Records(uploads), case, item["reply"], ask, saver, "1")
    if out.question:
        asked = out.question
        out = investigate(Records(uploads), case, item["reply"], ask, saver, "1", item["owner_says"] or "I don't know.")
    return out, asked


def main():
    p = argparse.ArgumentParser()
    p.add_argument("split", choices=["dev", "holdout"])
    p.add_argument("--ai", choices=["gemini", "groq"], default="gemini")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--show", action="store_true", help="print every reason, not only the wrong ones")
    args = p.parse_args()
    sys.stdout.reconfigure(errors="replace")
    items = json.loads((ROOT / "answer_keys" / f"replies_{args.split}.json").read_text(encoding="utf-8"))
    data = load(ROOT / "data" / args.split)
    cases, started, tokens, scores, given_up = run_checks(data), time.perf_counter(), [0, 0], [], 0
    try:
        ask, model = connect(args.ai, Path(".env"))
        for _ in range(args.runs):
            with ThreadPoolExecutor(1 if args.ai == "groq" else 4) as pool:
                results = list(pool.map(lambda item: run_one(data, cases, item, ask), items))
            right = 0
            for item, (out, asked) in zip(items, results):
                got = out.result["suggestion"]
                tokens = [a + b for a, b in zip(tokens, out.tokens)]
                right += got == item["expected"]
                given_up += got == "ACCEPT" and item["expected"] != "ACCEPT"
                if args.show or got != item["expected"]:
                    print(f"  {'ok   ' if got == item['expected'] else 'WRONG'} {got}, expected {item['expected']}: {item['reply']}\n"
                          f"        reason: {out.result['reason']}\n        steps: {'; '.join(out.steps)}" + (f"\n        asked: {asked}" if asked else ""))
            scores.append(right)
            print(f"run {len(scores)}: {right} of {len(items)} correct", flush=True)
    except (SetupError, ServiceError) as e:
        print(f"Stopped after {len(scores)} complete run(s): {e}")
        return 2
    print(f"{args.split}, {model}: {scores} of {len(items)}. Money wrongly given up: {given_up}. "
          f"{time.perf_counter() - started:.0f} seconds, {cost_text(model, *tokens)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
