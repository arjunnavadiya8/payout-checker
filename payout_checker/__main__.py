"""Command line: python -m payout_checker data/dev"""
import argparse
import csv
import sys
from datetime import date
from pathlib import Path

from .checks import in_order, run_checks
from .drafts import build_drafts, rupees, save_drafts
from .loader import DataError, load
from .models import Decision

LABELS = {
    Decision.DISPUTE: "Dispute with the platform",
    Decision.ASK_OWNER: "Owner must confirm",
    Decision.NEED_INFO: "Ask the platform to explain",
    Decision.NEEDS_REVIEW: "Read the complaint note",
    Decision.PENDING: "Not due yet",
    Decision.ACCEPTED: "Cafe's own mistake, nothing to claim",
}
FIELDS = ["case_type", "decision", "amount", "order_id", "line_id", "payout_id", "deadline", "explanation", "note"]


def safe_cell(value):
    """Stop spreadsheet apps from running text such as =HYPERLINK(...) as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def write_findings(path, findings):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        w.writerows([safe_cell(getattr(x, name)) for name in FIELDS] for x in findings)


def summary(data, findings):
    out = [f"Checked {len(data.orders)} orders and {len(data.lines)} payout lines as of {data.terms.as_of}.", ""]
    for decision, label in LABELS.items():
        group = [f for f in findings if f.decision == decision]
        if not group:
            continue
        out.append(f"{label}: {len(group)} case(s), Rs {sum(f.amount for f in group):,.2f}")
        for f in group:
            where = f.order_id or f.line_id or f.payout_id or "-"
            by = f"  [by {f.deadline}]" if f.deadline else ""
            out.append(f"  Rs {f.amount:>10,.2f}  {f.case_type:<22} {where:<12} {f.explanation}{by}")
        out.append("")
    return "\n".join(out if findings else out + ["No problems found."])


def add_ai_decisions(findings, service, folder, translate):
    """Imported here so that everything else works without the AI packages installed."""
    try:
        from .ai import connect, cost_text
        from .notes import SetupError, review_notes, translate_quotes
        ask, model, workers = connect(service, Path(".env"))
    except ImportError as e:
        raise DataError(f"--ai needs extra packages ({e}). Run: python -m pip install -r requirements.txt") from None
    except SetupError as e:
        raise DataError(str(e)) from None
    findings, used = review_notes(findings, ask, model, folder / "note_answers.json", workers)
    english, problems = {}, []
    if used.problem:
        left = sum(f.decision == Decision.NEEDS_REVIEW for f in findings)
        problems.append(f"AI had a problem: {used.problem} {left} note(s) still need reading; run again to continue.")
    elif translate:
        english, more = translate_quotes(findings, ask, model, folder / "translations.json")
        for name in ("requests", "from_cache", "input_tokens", "output_tokens"):
            setattr(used, name, getattr(used, name) + getattr(more, name))
        if more.problem:
            problems.append(f"Some English translations are missing: {more.problem}")
    line = (f"AI: {model}, {used.requests} requests, {used.from_cache} saved answers reused, "
            + cost_text(model, used.input_tokens, used.output_tokens))
    return in_order(findings), english, "\n".join([line, *problems])


def parse_map(text):
    theirs, _, ours = text.partition("=")
    if not theirs or not ours:
        raise argparse.ArgumentTypeError("use THEIR_COLUMN=OUR_COLUMN")
    return theirs, ours


def main(argv=None):
    p = argparse.ArgumentParser(prog="payout_checker", description="Find payout errors for one cafe.")
    p.add_argument("folder", type=Path, help="folder holding the cafe's files")
    p.add_argument("--payout-file", type=Path, help="use this payout report instead of the one in the folder")
    p.add_argument("--map", type=parse_map, action="append", default=[], metavar="THEIRS=OURS",
                   help="rename a payout report column; repeat for more")
    p.add_argument("--as-of", type=date.fromisoformat, help="check as of this date (YYYY-MM-DD)")
    p.add_argument("--ai", nargs="?", const="gemini", choices=["gemini", "groq"],
                   help="send complaint notes to an AI service to judge who was at fault (default: gemini)")
    p.add_argument("--drafts", action="store_true", help="also write draft messages to the platform; nothing is sent")
    p.add_argument("--out", type=Path, default=Path("output/findings.csv"), help="where to save the findings")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")
    ai_line, english = "", {}
    try:
        data = load(args.folder, args.payout_file, dict(args.map), args.as_of)
        findings = run_checks(data)
        if args.ai:
            findings, english, ai_line = add_ai_decisions(findings, args.ai, args.out.parent, args.drafts)
    except DataError as e:
        print(f"Cannot check these files. {e}", file=sys.stderr)
        return 2
    write_findings(args.out, findings)
    print(summary(data, findings))
    if ai_line:
        print(ai_line)
    print(f"Saved to {args.out}")
    if args.drafts:
        drafts, folder = build_drafts(data, findings, english), args.out.parent / "drafts"
        save_drafts(folder, drafts, findings)
        print(f"\n{len(drafts)} draft(s) in {folder}. Nothing has been sent. Read review.md first.")
        for d in drafts:
            print(f"  {d.name}.txt: {len(d.claim)} to correct, {rupees(sum(f.amount for f in d.claim))}; {len(d.explain)} to explain")
    return 0


if __name__ == "__main__":
    sys.exit(main())
