"""Measure the AI on the labelled complaint notes: python evaluate_notes.py dev --ai groq

Sends each note to the AI in several separate runs, without saved answers,
because AI replies can change from one run to the next.
"""
import argparse
import csv
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from payout_checker.ai import SERVICES, connect, cost_text
from payout_checker.checks import run_checks
from payout_checker.loader import load
from payout_checker.models import Decision
from payout_checker.notes import SetupError, review_notes

ROOT = Path(__file__).parent
PASS_MARK = 13 / 14


def evaluate(split, ask, model, runs, workers=4):
    with (ROOT / "answer_keys" / f"{split}.csv").open(encoding="utf-8") as f:
        expected = {k["line_id"]: k["expected_decision"].replace("NO_FLAG", "ACCEPTED") for k in csv.DictReader(f)}
    notes = [f for f in run_checks(load(ROOT / "data" / split)) if f.decision == Decision.NEEDS_REVIEW]
    scores, answers, tokens, problem = [], defaultdict(list), [0, 0], ""
    started = time.perf_counter()
    for _ in range(runs):
        reviewed, used = review_notes(notes, ask, model, workers=workers)
        if used.problem:    # an outage is not a wrong answer, so do not score this run
            problem = used.problem
            break
        tokens = [tokens[0] + used.input_tokens, tokens[1] + used.output_tokens]
        scores.append(sum(f.decision == expected[f.line_id] for f in reviewed))
        print(f"run {len(scores)} of {runs}: {scores[-1]} of {len(notes)} correct", file=sys.stderr, flush=True)
        for f in reviewed:
            answers[f.line_id].append(f.decision.value)
    wrong = [(f.note, expected[f.line_id], dict(Counter(answers[f.line_id]))) for f in notes
             if any(a != expected[f.line_id] for a in answers[f.line_id])]
    return {"notes": len(notes), "scores": scores, "wrong": wrong, "tokens": tokens, "problem": problem,
            "seconds": time.perf_counter() - started}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("split", choices=["dev", "holdout"])
    p.add_argument("--ai", choices=list(SERVICES), default="gemini")
    p.add_argument("--runs", type=int, default=5)
    args = p.parse_args()
    sys.stdout.reconfigure(errors="replace")
    try:
        ask, model, workers = connect(args.ai, Path(".env"))
    except SetupError as e:
        print(e, file=sys.stderr)
        return 2
    r = evaluate(args.split, ask, model, args.runs, workers)
    if r["problem"]:
        print(f"Stopped after {len(r['scores'])} complete run(s): {r['problem']}")
        if not r["scores"]:
            return 2
    worst = min(r["scores"])
    print(f"{args.split}, {model}: correct per run {r['scores']} of {r['notes']}. Worst run: {worst} of {r['notes']}.")
    for note, want, got in r["wrong"]:
        print(f"  expected {want}, got {got}: {note}")
    print(f"{r['seconds']:.0f} seconds, {cost_text(model, *r['tokens'])}")
    passed = worst >= PASS_MARK * r["notes"] and len(r["scores"]) == args.runs
    print("PASS" if passed else "NOT PASSED")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
