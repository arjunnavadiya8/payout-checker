"""Reading files, clear errors, saved output, and the full sample month."""
import csv
import shutil
from pathlib import Path

import pytest

from payout_checker.__main__ import main, safe_cell
from payout_checker.loader import DataError, load
from score import score

ROOT = Path(__file__).parent.parent
DEV, BROKEN = ROOT / "data" / "dev", ROOT / "data" / "broken"


@pytest.fixture
def cafe(tmp_path):
    return Path(shutil.copytree(DEV, tmp_path / "cafe"))


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_dev_month_matches_its_answer_key():
    result, problems = score("dev")
    assert problems == []
    assert result["rule_correct"] == result["rule_cases"] == 39


def test_renamed_column_is_reported_then_mapped():
    file = BROKEN / "payout_report_renamed_column.csv"
    with pytest.raises(DataError, match="--map comm_amt=commission"):
        load(DEV, file)
    assert load(DEV, file, {"comm_amt": "commission"}) == load(DEV)


def test_missing_column_is_named():
    with pytest.raises(DataError, match="missing column: net_amount"):
        load(DEV, BROKEN / "payout_report_missing_column.csv")


@pytest.mark.parametrize("content, message", [("", "empty"), ("line_id,payout_id\n", "missing column")])
def test_empty_file(cafe, content, message):
    (cafe / "payout_report.csv").write_text(content)
    with pytest.raises(DataError, match=message):
        load(cafe)


def test_header_without_rows(cafe):
    path = cafe / "bank_statement.csv"
    path.write_text(path.read_text().splitlines()[0] + "\n")
    with pytest.raises(DataError, match="no rows"):
        load(cafe)


@pytest.mark.parametrize("old, new, message", [
    (",60.00,", ",sixty,", "row 2: 'gross_amount' is 'sixty'"),
    (",60.00,", ",NaN,", "not an amount"),
    (",60.00,", ",1e40,", "too large"),
    ("2026-11-01 09:06", "01/11/2026", "Dates must look like"),
    ("DELIVERED", "DONE", "'status' is 'DONE'"),
    ("1 x Masala Chai", "1 x Masala, Chai", "row 2: expected 7 columns"),
])
def test_bad_value_names_the_row(cafe, old, new, message):
    edit(cafe / "pos_orders.csv", old, new)
    with pytest.raises(DataError, match=message):
        load(cafe)


def test_rupee_signs_and_commas_are_accepted(cafe):
    edit(cafe / "pos_orders.csv", ",60.00,", ',"₹ 1,060.00",')
    assert str(load(cafe).orders[0].gross) == "1060.00"


def test_same_rows_twice_change_nothing(cafe):
    path = cafe / "payout_report.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines + lines[1:]) + "\n", encoding="utf-8")
    assert load(cafe) == load(DEV)


def test_same_id_with_different_data_is_refused(cafe):
    path = cafe / "pos_orders.csv"
    first = path.read_text(encoding="utf-8").splitlines()[1]
    path.write_text(path.read_text(encoding="utf-8") + first.replace("60.00", "99.00") + "\n", encoding="utf-8")
    with pytest.raises(DataError, match="appears twice with different details"):
        load(cafe)


def test_missing_setting_is_named(cafe):
    edit(cafe / "contract_terms.json", '"commission_rate"', '"commision_rate"')
    with pytest.raises(DataError, match="missing setting 'commission_rate'"):
        load(cafe)


@pytest.mark.parametrize("new, message", [
    ('"rate": "10"', "not more than 100%"), ('"rate": "0"', "more than 0%"), ('"rate": "NaN"', "not valid"), ('"rat": "0.10"', "missing setting 'rate'"),
    ('"rate": "0.10", "max_amount": "-5"', "largest amount"), ('"rate": "0.10", "max_amount": "1e40"', "largest amount")])
def test_bad_discount_offer(cafe, new, message):
    edit(cafe / "contract_terms.json", '"rate": "0.10"', new)
    with pytest.raises(DataError, match=message):
        load(cafe)


def test_discount_offer_that_ends_before_it_starts(cafe):
    edit(cafe / "contract_terms.json", "2026-11-21", "2026-10-21")
    with pytest.raises(DataError, match="ends before it starts"):
        load(cafe)


def test_command_line_saves_findings(tmp_path, capsys):
    out = tmp_path / "findings.csv"
    assert main([str(DEV), "--out", str(out)]) == 0
    with out.open(encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == 34   # 19 rule cases + 14 notes + 1 pending
    assert "Rs 3,771.79" in capsys.readouterr().out


def test_command_line_reports_bad_files(tmp_path, capsys):
    out = tmp_path / "findings.csv"
    assert main([str(tmp_path), "--out", str(out)]) == 2
    assert "file not found" in capsys.readouterr().err
    assert not out.exists()


def test_formulas_are_not_written_to_spreadsheets():
    assert safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert safe_cell("rider dropped it") == "rider dropped it"


def test_app_never_mentions_the_answer_keys():
    assert not [p for p in (ROOT / "payout_checker").glob("*.py") if "answer_key" in p.read_text(encoding="utf-8")]
