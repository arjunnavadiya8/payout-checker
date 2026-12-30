"""Step 7: sent messages, replies, reminders and money received."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal as D

import psycopg
import pytest

from payout_checker import store, tracking
from tests.test_screens import DEV, Owner

PAGES = ["sent", "not-sent", "ticket", "followed-up", "reply", "received", "received/1/remove", "withdraw"]


@pytest.fixture
def new_owner(client, url):
    return lambda: Owner(client.app, url)


@pytest.fixture
def owner(new_owner):
    """An owner with one approved message, for payout PO41-1."""
    o = new_owner()
    o.upload()
    o.act(o.messages()["PO41-1"], "approve")
    o.path = f"/messages/{o.approvals()[0]['id']}"
    return o


@pytest.fixture
def sent(owner):
    assert post(owner, "sent", sent_on="2026-12-01", ticket="T-77").status_code == 200
    return owner


def post(o, action, path=None, **form):
    return o.web.post(f"{path or o.path}/{action}", data=form)


def claim(o):
    with store.connect(o.url) as db:
        return tracking.list_claims(db, o.cafe_id)[-1]


def reply(o, *agreed, note=""):
    """Blank for any item without an amount given."""
    items = claim(o).items
    amounts = [*map(str, agreed), *[""] * (len(items) - len(agreed))]
    return post(o, "reply", case=[i["case_id"] for i in items], agreed=amounts, note=[note] * len(items))


def pay(o, amount, on="2026-12-03", reference="UTR1"):
    return post(o, "received", amount=amount, received_on=on, reference=reference)


def overview(o):
    return o.web.get("/overview").json()


def test_a_claim_from_sending_to_the_bank(owner):
    c = claim(owner)
    assert (c.state, c.due) == ("send", date(2026, 12, 11))
    assert len(overview(owner)["to_send"]) == 1
    post(owner, "sent", sent_on="2026-12-01", ticket="T-77")
    c = claim(owner)
    assert (c.state, c.due, c.approval["ticket"]) == ("reply", date(2026, 12, 8), "T-77")

    assert reply(owner, *[i["amount"] for i in c.items]).status_code == 200
    c = claim(owner)
    assert (c.state, c.agreed, c.due) == ("money", c.flagged, date(2026, 12, 10))
    assert pay(owner, "1,000.50").status_code == 200
    c = claim(owner)
    assert (c.state, c.owed) == ("money", c.flagged - D("1000.50"))
    pay(owner, c.owed, reference="UTR2")
    c = claim(owner)
    assert (c.state, c.owed, c.due, c.recovered) == ("done", 0, None, c.flagged)
    page = owner.web.get(owner.path)
    assert page.json()["state"] == "done" and "Received Rs 1,000.50 on 2026-12-03, reference UTR1" in page.text


def test_refused_items_finish_without_money(sent):
    items = claim(sent).items
    reply(sent, *[0] * len(items), note="Outside our policy")
    c = claim(sent)
    assert (c.state, c.agreed, c.unanswered) == ("done", 0, 0)
    assert "Platform will not pay. Outside our policy" in sent.web.get(f"/cases/{items[0]['case_id']}").text


def test_partly_answered_claim_still_waits(sent):
    first = claim(sent).items[0]
    reply(sent, "10.50")
    c = claim(sent)
    assert (c.state, c.agreed, c.items[0]["agreed"], c.unanswered) == ("reply", D("10.50"), D("10.50"), len(c.items) - 1)
    reply(sent)         # cleared again by mistake or on purpose
    assert claim(sent).unanswered == len(c.items) and first["agreed"] is None


def test_overview_totals(sent):
    o = sent
    o.act(o.messages()["PO41-2"], "approve")        # approved but never sent
    c = claim(o)
    reply(o, "100")
    pay(o, "40")
    with store.connect(o.url) as db:
        claims = tracking.list_claims(db, o.cafe_id)
    assert tracking.totals(claims) == {"approved": sum(x.approval["total"] for x in claims), "sent": c.approval["total"],
                                       "agreed": D(100), "recovered": D(40)}
    assert overview(o)["totals"] == {"approved": str(sum(x.approval["total"] for x in claims)), "sent": str(c.approval["total"]),
                                     "agreed": "100.00", "recovered": "40.00"}


def test_reminder_after_a_week_until_followed_up(owner):
    post(owner, "sent", sent_on="2026-11-26")       # exactly seven days before the test's today
    assert len(overview(owner)["to_chase"]) == 1 and overview(owner)["waiting"] == []
    assert post(owner, "followed-up").status_code == 200
    assert claim(owner).due == date(2026, 12, 10) and overview(owner)["to_chase"] == [] and len(overview(owner)["waiting"]) == 1


def test_no_reminder_a_day_early(owner):
    post(owner, "sent", sent_on="2026-11-27")
    assert overview(owner)["to_chase"] == [] and len(overview(owner)["waiting"]) == 1


def test_sent_message_cannot_be_withdrawn_or_sent_twice(sent):
    assert post(sent, "withdraw").status_code == 409
    assert post(sent, "sent", sent_on="2026-12-02").status_code == 409
    assert claim(sent).approval["sent_on"] == date(2026, 12, 1) and "PO41-1" not in sent.messages()


def test_sent_can_be_undone_only_before_a_reply(sent):
    assert post(sent, "not-sent").status_code == 200 and claim(sent).state == "send"
    post(sent, "sent", sent_on="2026-12-01")
    reply(sent, "0")
    assert post(sent, "not-sent").status_code == 409
    reply(sent)
    pay(sent, "5")
    assert post(sent, "not-sent").status_code == 409


def test_nothing_can_be_recorded_before_sending(owner):
    assert [reply(owner, "1").status_code, pay(owner, "1").status_code, post(owner, "followed-up").status_code,
            post(owner, "ticket", ticket="x").status_code, post(owner, "not-sent").status_code] == [409] * 5
    assert claim(owner).agreed == claim(owner).recovered == 0


def test_same_payment_clicked_four_times_counts_once(sent):
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: pay(sent, "100"), range(4)))
    assert codes == [200, 409, 409, 409] and claim(sent).recovered == 100
    assert pay(sent, "100", reference="UTR2").status_code == 200 and claim(sent).recovered == 200


def test_cannot_recover_more_than_the_message_is_worth(sent):
    worth = claim(sent).flagged
    assert pay(sent, worth + D("0.01")).status_code == 409
    assert pay(sent, worth).status_code == 200 and pay(sent, "0.01", reference="more").status_code == 409


@pytest.mark.parametrize("amount", ["", "abc", "-5", "0", "1.234", "NaN", "Infinity", "1e30", "sNaN"])
def test_bad_amounts_received(sent, amount):
    assert pay(sent, amount).status_code in (409, 422) and claim(sent).recovered == 0


def test_bad_dates(owner):
    assert post(owner, "sent", sent_on="2026-12-04").status_code == 409     # tomorrow
    post(owner, "sent", sent_on="2026-12-01")
    assert pay(owner, "5", on="2026-11-30").status_code == pay(owner, "5", on="2026-12-04").status_code == 409


def test_a_bad_reply_saves_none_of_the_items(sent):
    items = claim(sent).items
    r = reply(sent, "1", items[1]["amount"] + 1)
    assert r.status_code == 409 and "cannot be more than" in r.text
    assert claim(sent).unanswered == len(items)
    assert reply(sent, "1", note="x" * 301).status_code == 409


def test_reply_for_a_case_in_another_message_is_refused(sent):
    other = sent.messages()["PO41-2"].cases[0]["id"]
    assert post(sent, "reply", case=[other], agreed=["1"], note=[""]).status_code == 409


def test_removed_payment_and_new_ticket_are_recorded(sent):
    pay(sent, "50")
    receipt = claim(sent).receipts[0]["id"]
    assert post(sent, f"received/{receipt}/remove").status_code == 200 and claim(sent).recovered == 0
    assert post(sent, f"received/{receipt}/remove").status_code == 409
    post(sent, "ticket", ticket="<b>T-88</b>")
    page = sent.web.get(sent.path)
    assert "Removed the payment of Rs 50.00" in page.text and page.json()["ticket"] == "<b>T-88</b>"


def test_new_upload_keeps_the_claim(sent):
    reply(sent, "10")
    before = claim(sent)
    sent.upload(DEV, as_of="2026-12-04")
    assert claim(sent) == before


@pytest.mark.parametrize("action", PAGES)
def test_other_cafes_and_strangers_cannot_record_anything(sent, new_owner, client, action):
    pay(sent, "5")
    path = action.replace("/1/", f"/{claim(sent).receipts[0]['id']}/")
    form = dict(sent_on="2026-12-01", ticket="x", case=[claim(sent).items[0]["case_id"]], agreed=["1"], note=[""],
                amount="1", received_on="2026-12-03")
    before = claim(sent)
    assert post(new_owner(), path, path=sent.path, **form).status_code in (404, 409)
    assert client.post(f"/app{sent.path}/{path}", data=form, headers={"Origin": "http://testserver"}).status_code == 401
    assert claim(sent) == before


def test_database_refuses_impossible_amounts(sent, url):
    for sql in ("UPDATE approval_items SET agreed = amount + 1 WHERE approval_id = %s",
                "INSERT INTO receipts (approval_id, amount, received_on, reference) VALUES (%s, 0, now(), '')"):
        with pytest.raises(psycopg.errors.CheckViolation), store.connect(url) as db:
            db.execute(sql, [claim(sent).approval["id"]])
