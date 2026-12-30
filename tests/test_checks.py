"""Each check, on small hand-made data with amounts worked out by hand.

A Rs 500 order at 22% commission, 2% collection fee, 18% GST on both and 0.1% TDS:
110 + 10 + 21.60 + 0.50 = 142.10 in fees, so the cafe should get Rs 357.90.
"""
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from payout_checker.checks import run_checks
from payout_checker.models import BankCredit, CafeData, DiscountOffer, Order, OwnerRecord, PayoutLine, Terms

SUNDAY, PAYDAY = date(2026, 11, 1), date(2026, 11, 11)
TERMS = Terms(date(2026, 12, 3), D("0.22"), D("0.02"), D("0.18"), D("0.001"), 6, 4, 1, 30, D("1.00"))
ORDER = Order("A1", date(2026, 11, 3), D(500), D(0), False)
LINE = PayoutLine("L1", "PO1-1", SUNDAY, PAYDAY, "ORDER", "A1", "", "Order settlement", D(500), D(0),
                  D(110), D(10), D("21.60"), D("0.50"), D(0), D("357.90"))


def deduction(line_id, amount, ref="", text="Other adjustment", order_id=""):
    zero = dict.fromkeys(["gross", "discount", "commission", "collection_fee", "gst_on_fees", "tds"], D(0))
    return replace(LINE, line_id=line_id, row_type="ADJUSTMENT", order_id=order_id, reference=ref,
                   description=text, adjustment=-D(amount), net=-D(amount), **zero)


def run(orders=(ORDER,), lines=(LINE,), credits=None, records=(), terms=TERMS):
    if credits is None:   # by default the bank received exactly what was reported
        ids = {l.payout_id for l in lines}
        credits = [BankCredit(PAYDAY, f"NEFT {i}", sum(l.net for l in lines if l.payout_id == i)) for i in ids]
    found = run_checks(CafeData(list(orders), list(lines), list(credits), list(records), terms))
    return [(f.case_type, f.decision.value, f.amount) for f in found]


def test_correct_payout_has_no_findings():
    assert run() == []


def test_missing_order():
    assert run(orders=[ORDER, replace(ORDER, order_id="A2")]) == [("MISSING_ORDER", "DISPUTE", D("357.90"))]


def test_cancelled_order_is_not_missing():
    assert run(orders=[ORDER, replace(ORDER, order_id="A2", cancelled=True)]) == []


def test_order_waits_until_its_payday():
    late = replace(ORDER, order_id="A2", day=date(2026, 11, 29))
    assert run(orders=[ORDER, late]) == [("NOT_DUE_YET", "PENDING", D("357.90"))]


def test_whole_week_without_a_report_is_one_finding():
    week2 = [replace(ORDER, order_id=f"B{i}", day=date(2026, 11, 10)) for i in range(3)]
    assert run(orders=[ORDER, *week2]) == [("PAYOUT_REPORT_MISSING", "NEED_INFO", D("1073.70"))]


@pytest.mark.parametrize("day, week_is_reported", [
    (date(2026, 11, 1), True), (date(2026, 11, 7), True), (date(2026, 10, 31), False), (date(2026, 11, 8), False)])
def test_cycle_runs_sunday_to_saturday(day, week_is_reported):
    kind = run(orders=[ORDER, replace(ORDER, order_id="A2", day=day)])[0][0]
    assert kind == ("MISSING_ORDER" if week_is_reported else "PAYOUT_REPORT_MISSING")


def test_commission_overcharge_includes_extra_gst():
    bad = replace(LINE, commission=D(140), gst_on_fees=D(27), net=D("322.50"))
    assert run(lines=[bad]) == [("COMMISSION_OVERCHARGE", "DISPUTE", D("35.40"))]


def test_other_fee_overcharge():
    assert run(lines=[replace(LINE, tds=D(5), net=D("353.40"))]) == [("FEE_OVERCHARGE", "DISPUTE", D("4.50"))]


def test_difference_of_exactly_the_tolerance_is_ignored():
    assert run(lines=[replace(LINE, commission=D(111), net=D("356.90"))]) == []


def test_small_overcharges_are_caught_when_they_add_up():
    orders = [replace(ORDER, order_id=f"A{i}") for i in range(10)]
    lines = [replace(LINE, line_id=f"L{i}", order_id=f"A{i}", commission=D("110.50"), net=D("357.40")) for i in range(10)]
    assert run(orders, lines) == [("SMALL_OVERCHARGES", "DISPUTE", D("5.00"))]


def test_line_that_does_not_add_up():
    assert run(lines=[replace(LINE, net=D("300.00"))]) == [("LINE_TOTAL_WRONG", "DISPUTE", D("57.90"))]


def test_sale_amount_lower_than_the_cafe_recorded():
    # Rs 400: 88 + 8 + 17.28 + 0.40 in fees leaves 286.32, which is 71.58 less than 357.90.
    low = replace(LINE, gross=D(400), commission=D(88), collection_fee=D(8), gst_on_fees=D("17.28"),
                  tds=D("0.40"), net=D("286.32"))
    assert run(lines=[low]) == [("SALE_AMOUNT_DIFFERS", "ASK_OWNER", D("71.58"))]


def test_order_the_cafe_does_not_know():
    assert run(orders=[ORDER], lines=[LINE, replace(LINE, line_id="L2", order_id="X")]) == [("ORDER_NOT_IN_POS", "ASK_OWNER", 0)]


def test_order_settled_twice():
    assert run(lines=[LINE, replace(LINE, line_id="L2")]) == [("ORDER_LISTED_TWICE", "ASK_OWNER", 0)]


@pytest.mark.parametrize("net, expected", [
    ("-20", ("CHARGED_FOR_CANCELLED", "DISPUTE", D(20))), ("357.90", ("CANCELLED_BUT_PAID", "ASK_OWNER", 0))])
def test_cancelled_order_in_the_report(net, expected):
    found = run(orders=[replace(ORDER, cancelled=True)], lines=[replace(LINE, net=D(net))],
                credits=[BankCredit(PAYDAY, "PO1-1", D(net))])
    assert found == [expected]


REFUND = "Customer complaint refund"


def test_refund_is_passed_on_with_its_note():
    data = CafeData([ORDER], [LINE, deduction("L2", 50, "C1", REFUND, "A1")], [BankCredit(PAYDAY, "PO1-1", D("307.90"))],
                    [OwnerRecord("COMPLAINT_NOTE", "C1", D(0), "rider dropped it")], TERMS)
    [f] = run_checks(data)
    assert (f.decision, f.amount, f.note) == ("NEEDS_REVIEW", D(50), "rider dropped it")


def test_same_refund_twice_is_disputed_once():
    found = run(lines=[LINE, deduction("L2", 50, "C1", REFUND, "A1"), deduction("L3", 50, "C1", REFUND, "A1")])
    assert found == [("DUPLICATE_REFUND", "DISPUTE", D(50)), ("COMPLAINT_REFUND", "NEEDS_REVIEW", D(50))]


def test_two_complaints_on_one_order_are_not_duplicates():
    found = run(lines=[LINE, deduction("L2", 50, "C1", REFUND, "A1"), deduction("L3", 50, "C2", REFUND, "A1")])
    assert found == [("COMPLAINT_REFUND", "NEEDS_REVIEW", D(50))] * 2


AD, APPROVAL = "Advertising campaign", OwnerRecord("AD_APPROVAL", "AD1", D(100), "")


def test_ads():
    assert run(lines=[LINE, deduction("L2", 100, "AD1", AD)], records=[APPROVAL]) == []
    assert run(lines=[LINE, deduction("L2", 150, "AD1", AD)], records=[APPROVAL]) == [("AD_OVER_APPROVAL", "DISPUTE", D(50))]
    assert run(lines=[LINE, deduction("L2", 100, "AD1", AD)]) == [("UNAPPROVED_AD", "ASK_OWNER", D(100))]


def test_ad_split_over_two_lines_counts_against_one_approval():
    found = run(lines=[LINE, deduction("L2", 80, "AD1", AD), deduction("L3", 80, "AD1", AD)], records=[APPROVAL])
    assert found == [("AD_OVER_APPROVAL", "DISPUTE", D(60))]


def test_later_ad_lines_only_add_their_own_excess():
    ads = [deduction(f"L{i}", 80, "AD1", AD) for i in (2, 3, 4)]
    found = run(lines=[LINE, *ads], records=[APPROVAL])
    assert found == [("AD_OVER_APPROVAL", "DISPUTE", D(80)), ("AD_OVER_APPROVAL", "DISPUTE", D(60))]


@pytest.mark.parametrize("ref, text", [("", REFUND), ("X9", "Service recovery")])
def test_deduction_that_cannot_be_explained(ref, text):
    assert run(lines=[LINE, deduction("L2", 70, ref, text)]) == [("UNEXPLAINED_DEDUCTION", "NEED_INFO", D(70))]


# With 10% off, fees are 99 + 9 + 19.44 + 0.45, so the cafe gets 322.11: a Rs 50 discount costs it 35.79 after fees.
OFFER = DiscountOffer(D("0.10"), date(2026, 11, 1), date(2026, 11, 7))
SOLD = replace(ORDER, discount=D(50))
OFF10 = replace(LINE, discount=D(50), commission=D(99), collection_fee=D(9), gst_on_fees=D("19.44"), tds=D("0.45"), net=D("322.11"))


def discounts(*offers, orders=(SOLD,), lines=(OFF10,)):
    return run(orders, lines, terms=replace(TERMS, discount_offers=offers))


def test_discounts_are_checked_only_if_the_owner_said_what_they_agreed_to():
    assert run([SOLD], [OFF10]) == []
    assert discounts() == [("UNAPPROVED_DISCOUNT", "ASK_OWNER", D("35.79"))]
    assert discounts(OFFER) == [] and discounts(orders=[ORDER], lines=[LINE]) == []


@pytest.mark.parametrize("day, last_day, agreed", [
    (1, 7, True), (7, 7, True), (3, 2, False), (3, None, True)])
def test_an_offer_covers_its_first_and_last_day(day, last_day, agreed):
    offer = replace(OFFER, last_day=last_day and date(2026, 11, last_day))
    assert (discounts(offer, orders=[replace(SOLD, day=date(2026, 11, day))]) == []) == agreed


def test_a_bigger_discount_than_agreed_claims_only_the_extra():
    # Rs 20 agreed: fees on 480 are 105.60 + 9.60 + 20.74 + 0.48, leaving 343.58, which is 21.47 more than 322.11.
    assert discounts(replace(OFFER, max_amount=D(20))) == [("DISCOUNT_OVER_APPROVAL", "DISPUTE", D("21.47"))]
    assert discounts(replace(OFFER, rate=D("0.04"))) == [("DISCOUNT_OVER_APPROVAL", "DISPUTE", D("21.47"))]
    assert discounts(replace(OFFER, max_amount=D(20)), OFFER) == []           # the best offer that day counts
    assert discounts(replace(OFFER, rate=D(1), max_amount=D(50))) == []       # a flat Rs 50 off
    assert discounts(replace(OFFER, max_amount=D(49))) == []                  # Rs 1 is only rounding


def test_one_discount_finding_per_payout_names_every_order():
    orders = [replace(SOLD, order_id=f"A{i}") for i in range(3)]
    lines = [replace(OFF10, line_id=f"L{i}", order_id=f"A{i}") for i in range(3)]
    assert discounts(orders=orders, lines=lines) == [("UNAPPROVED_DISCOUNT", "ASK_OWNER", D("107.37"))]
    data = CafeData(orders, lines, [BankCredit(PAYDAY, "PO1-1", D("966.33"))], [], replace(TERMS, discount_offers=()))
    [f] = run_checks(data)
    assert "3 orders" in f.explanation and "Rs 150.00" in f.explanation and "Orders: A0, A1, A2." in f.explanation
    assert (f.payout_id, f.deadline) == ("PO1-1", date(2026, 12, 11))


def test_a_discount_is_never_claimed_twice():
    # The cafe recorded no discount: that whole difference is already SALE_AMOUNT_DIFFERS.
    assert discounts(orders=[ORDER]) == [("SALE_AMOUNT_DIFFERS", "ASK_OWNER", D("35.79"))]
    assert discounts(lines=[OFF10, replace(OFF10, line_id="L2")]) == [
        ("UNAPPROVED_DISCOUNT", "ASK_OWNER", D("35.79")), ("ORDER_LISTED_TWICE", "ASK_OWNER", 0)]
    assert [f[0] for f in discounts(orders=[replace(SOLD, cancelled=True)])] == ["CANCELLED_BUT_PAID"]


def test_bank_short_missing_and_not_due():
    assert run(credits=[BankCredit(PAYDAY, "PO1-1", D("300"))]) == [("BANK_SHORT_CREDIT", "DISPUTE", D("57.90"))]
    assert run(credits=[]) == [("PAYOUT_NOT_RECEIVED", "DISPUTE", D("357.90"))]
    assert run(credits=[], terms=replace(TERMS, as_of=PAYDAY)) == [("BANK_CREDIT_NOT_DUE", "PENDING", D("357.90"))]


@pytest.mark.parametrize("as_of, expected", [
    (date(2026, 11, 12), "BANK_CREDIT_NOT_DUE"), (date(2026, 11, 13), "PAYOUT_NOT_RECEIVED")])
def test_bank_gets_one_day_of_grace(as_of, expected):
    assert run(credits=[], terms=replace(TERMS, as_of=as_of))[0][0] == expected


def test_similar_payout_ids_are_not_mixed_up():
    assert run(credits=[BankCredit(PAYDAY, "NEFT PO1-10", D("357.90"))]) == [("PAYOUT_NOT_RECEIVED", "DISPUTE", D("357.90"))]


def test_deadline_is_counted_from_the_payout_date():
    [f] = run_checks(CafeData([ORDER], [LINE], [], [], TERMS))
    assert f.deadline == date(2026, 12, 11)
