"""The LangGraph reply investigator: its lookups, checks on the AI, pausing, and the website around it."""
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from evaluate_replies import settle_later
from payout_checker import store, tracking
from payout_checker.checks import run_checks
from payout_checker.investigator import INSTRUCTIONS, MAX_TURNS, PLACEHOLDER, Records, investigate
from payout_checker.loader import load
from payout_checker.notes import ServiceError
from tests.test_screens import DEV, Owner

DATA = load(Path(__file__).parent.parent / "data" / "dev")
FINDINGS = run_checks(DATA)
REPLY = "This order was already settled in payout PO41-3. Call 98765 43210."
MISSING = asdict(next(f for f in FINDINGS if f.order_id == "FA410339"))


def call(name, **args):
    return {"name": name, "args": args, "id": f"{name}-{time.perf_counter_ns()}"}


def finish(suggestion="CHALLENGE", evidence=("E1",), reason="It is not in that payout.", quote="already settled in payout PO41-3"):
    return call("finish", suggestion=suggestion, evidence=list(evidence), reason=reason, reply_quote=quote)


class Script:
    """A stand-in AI that makes the given tool calls in order. An exception in the list is raised once."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def __call__(self, messages):
        self.seen.append(messages)
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return AIMessage("", tool_calls=turn if isinstance(turn, list) else [turn],
                         usage_metadata={"input_tokens": 10, "output_tokens": 1, "total_tokens": 11})

    def last_tool_answer(self):
        return self.seen[-1][-1].content


def check(ai, case=MISSING, reply=REPLY, saver=None, answer="", records=None):
    return investigate(records or Records([DATA]), case, reply, ai, saver or InMemorySaver(), "t", answer)


ORDER = call("look_up_order", order_id="FA410339")


# --- lookups ---

def facts(name, *args, records=None):
    return [f for f, _ in getattr(records or Records([DATA]), name)(*args)]


def test_order_lookup_follows_it_into_other_payouts():
    assert facts("look_up_order", "FA410339") == [
        "Our sales list shows order FA410339 on 2026-11-22, Rs 820.00, delivered.",
        "None of the payout reports we have settles order FA410339."]
    late = facts("look_up_order", "FA410339", records=Records([DATA, settle_later(DATA, "FA410339", "PO41-5")]))
    assert len(late) == 2 and late[1].startswith("Payout PO41-5, dated 2026-12-09, line L9001: settles order FA410339")
    assert facts("look_up_order", "nope")[0] == "Order nope is not in our sales list."


def test_line_payout_and_contract_facts():
    [line] = facts("look_up_line", "L0308", "PO41-3")
    assert "Commission charged Rs 221.20 (28%); our contract gives Rs 173.80" in line
    assert facts("look_up_payout", "PO41-1") == [
        "Payout report PO41-1 is dated 2026-11-11, has " + str(sum(l.payout_id == "PO41-1" for l in DATA.lines)) + " lines and totals Rs 37,398.40.",
        "Our bank received Rs 36,398.40 for PO41-1 on 2026-11-11."]
    assert facts("look_up_payout", "PO41") == ["We have no payout report PO41."]
    assert "commission 22%, collection fee 2%, GST on those fees 18%, TDS 0.1%" in facts("contract_terms")[0]
    assert facts("contract_terms")[1].startswith("Discounts we agreed to pay for: 10% from 2026-11-01 to 2026-11-21. We have no record")
    not_said = replace(DATA, terms=replace(DATA.terms, discount_offers=None))
    assert not any("Discounts" in f for f in facts("contract_terms", records=Records([not_said])))


def test_reference_facts_and_private_notes():
    found = list(Records([DATA]).look_up_reference("CMP41001"))
    assert ("Reference CMP41001 was deducted 2 times, Rs 568.00 in all.", False) in found
    assert [private for text, private in found if "own note" in text] == [True]
    assert any("can be charged only once" in text for text, _ in found)
    assert not any("only once" in f for f in facts("look_up_reference", "CMP41007"))
    assert "We approved Rs 1,500.00 for ad AD4103." in facts("look_up_reference", "AD4103")
    assert "We have no approval on record for ad AD4104." in facts("look_up_reference", "AD4104")
    assert facts("look_up_reference", "") == ["The payout reports we have show no deduction for ."]


def test_same_upload_twice_does_not_double_anything():
    once, twice = Records([DATA]), Records([DATA, DATA])
    for args in (("look_up_payout", "PO41-1"), ("look_up_reference", "AD4103"), ("look_up_order", "FA410360")):
        assert facts(*args, records=once) == facts(*args, records=twice)


# --- the graph ---

def test_looks_things_up_then_suggests():
    ai = Script([ORDER, call("look_up_payout", payout_id="PO41-3")], finish(evidence=["E2"]))
    out = check(ai)
    assert out.result["suggestion"] == "CHALLENGE" and out.steps == ["Look up order FA410339", "Look up payout PO41-3"]
    assert [e["id"] for e in out.evidence] == ["E1", "E2", "E3", "E4"] and out.tokens == [20, 2]
    assert ai.seen[0][0].content == INSTRUCTIONS
    sent = str(ai.seen)
    assert "98765" not in sent and "[phone]" in sent


@pytest.mark.parametrize("bad, complaint", [
    (finish(quote="settled in PO41-9"), "copied exactly"),
    (finish(quote="in"), "copied exactly"),
    (finish(evidence=["E9"]), "no evidence E9"),
    (finish(evidence=[]), "at least one fact"),
    (finish(reason="They still owe Rs 9,999.00."), "not in the evidence: 9999.00"),
    (finish(reason=" "), "one or two sentences"),
    (call("finish", suggestion="MAYBE"), "not valid"),
    (call("send_message", text="hi"), "not valid"),
    (call("look_up_order"), "not valid")])
def test_unusable_answers_go_back_to_the_ai(bad, complaint):
    ai = Script(ORDER, bad, finish())
    assert check(ai).result["suggestion"] == "CHALLENGE"
    assert complaint in ai.last_tool_answer()


def test_cannot_decide_on_facts_it_has_not_read_yet():
    ai = Script([ORDER, finish()], finish())
    check(ai)
    assert "no evidence E1" in ai.last_tool_answer()


def test_reply_without_a_tool_call_is_corrected():
    ai = Script([], ORDER, finish())
    assert check(ai).result and isinstance(ai.seen[1][-1], HumanMessage)


def test_gives_up_with_unsure_instead_of_looping():
    ai = Script(*[ORDER] * 50)
    out = check(ai)
    assert out.result["suggestion"] == "UNSURE" and len(ai.seen) == MAX_TURNS and len(out.evidence) == 2


def test_note_quoted_in_a_finding_is_not_given_away_as_a_fact():
    refund = asdict(next(f for f in FINDINGS if f.line_id == "L0180")) | {"explanation": 'Delivery problem: "secret words"'}
    ai = Script(ORDER, finish())
    check(ai, case=refund)
    assert "secret words" not in str(ai.seen) and "reference CMP41006" in ai.seen[0][1].content


def test_pauses_for_the_owner_and_carries_on_later():
    saver, ai = InMemorySaver(), Script([ORDER, call("ask_owner", question="Did you cancel it?")])
    out = check(ai, saver=saver)
    assert out.question == "Did you cancel it?" and not out.result
    assert check(Script(), saver=saver).question == "Did you cancel it?"      # reopening asks the AI nothing

    later = Script(call("ask_owner", question="Really?"), finish(evidence=["E3"]))      # a new process
    out = check(later, saver=saver, answer="No, call me on 98765 43210")
    assert out.result and out.steps == ["Look up order FA410339", "Asked you a question"]
    assert out.evidence[2] == {"id": "E3", "private": True, "fact": 'The owner was asked "Did you cancel it?" and said: "No, call me on [phone]"'}
    assert "only one short question" in later.last_tool_answer()
    assert "98765" not in str(later.seen)


def test_outage_continues_from_the_last_step():
    saver = InMemorySaver()
    with pytest.raises(ServiceError):
        check(Script(ORDER, ServiceError("busy")), saver=saver)
    ai = Script(finish())
    out = check(ai, saver=saver)
    assert out.result and out.steps == ["Look up order FA410339"] and isinstance(ai.seen[0][-1], ToolMessage)
    assert check(Script(), saver=saver) == out      # finished: nothing is asked again


# --- the website ---

@pytest.fixture
def new_owner(client, url):
    return lambda: Owner(client.app, url)


@pytest.fixture
def owner(new_owner, agent):
    """Message PO41-4 is sent, and holds the unpaid order FA410339."""
    o = new_owner()
    o.upload()
    o.act(o.messages()["PO41-4"], "approve")
    o.claim_id, o.agent = o.approvals()[0]["id"], agent
    o.web.post(f"/messages/{o.claim_id}/sent", data={"sent_on": "2026-11-20", "ticket": "T-9"})
    o.case = o.cases(order_id="FA410339")[0]
    agent.script = Script(ORDER, finish())
    return o


def start(o, reply=REPLY, case=None):
    return o.web.post(f"/messages/{o.claim_id}/check/{(case or o.case)['id']}", data={"reply": reply})


def item(o):
    with store.connect(o.url) as db:
        claim = tracking.get_claim(db, o.cafe_id, o.claim_id)
    return next(i for i in claim.items if i["case_id"] == o.case["id"]), claim


def rows(o, table="reply_checks"):
    with store.connect(o.url) as db:
        return db.execute(f"SELECT * FROM {table}").fetchall()


def test_challenge_from_reply_to_waiting_again(owner):
    o = owner
    o.web.post(f"/messages/{o.claim_id}/reply", data={"case": [o.case["id"]], "agreed": ["0"], "note": ["Already settled"]})
    assert o.web.get(f"/messages/{o.claim_id}/check/{o.case['id']}").json()["reply"] == "Already settled"
    path = start(o).json()["go"]
    check = o.web.get(path).json()
    page = check["message"]
    assert (check["status"], check["result"]["suggestion"]) == ("READY", "CHALLENGE") and "(ticket T-9)" in page
    assert "- Our sales list shows order FA410339 on 2026-11-22, Rs 820.00, delivered." in page
    assert ["READY"] in [[k["status"] for k in i["checks"]] for i in o.web.get(f"/messages/{o.claim_id}").json()["items"]]
    r = o.web.post(path + "/decide", data={"decision": "CHALLENGE", "text": "Please look again.\n"})
    assert r.json()["go"] == f"/messages/{o.claim_id}"
    i, claim = item(o)
    assert i["agreed"] is None and str(claim.approval["last_contact_on"]) == "2026-12-03"
    assert "Please look again." in o.web.get(path).text and "Sent a challenge" in o.web.get(f"/cases/{o.case['id']}").text
    assert o.web.post(path + "/decide", data={"decision": "ACCEPT"}).status_code == 409
    assert o.web.post(f"/messages/{o.claim_id}/not-sent").status_code == 409     # it was clearly sent
    assert item(o)[0]["agreed"] is None


def test_accept_records_zero_and_the_reason(owner):
    path = start(owner).json()["go"]
    owner.web.post(path + "/decide", data={"decision": "ACCEPT"})
    i, _ = item(owner)
    assert i["agreed"] == 0 and i["reply_note"] == "Refusal accepted: already settled in payout PO41-3"


def test_question_survives_and_can_be_answered(owner):
    owner.agent.script = Script([ORDER, call("ask_owner", question="Did <b>you</b> cancel it?")], finish(evidence=["E1", "E3"]))
    path = start(owner).json()["go"]
    page = owner.web.get(path).json()
    assert (page["status"], page["question"]) == ("QUESTION", "Did <b>you</b> cancel it?")
    assert owner.web.post(path + "/decide", data={"decision": "ACCEPT"}).status_code == 409
    assert owner.web.post(path + "/answer", data={"text": " "}).status_code == 409
    owner.web.post(path + "/answer", data={"text": "No, I did not"})
    page = owner.web.get(path).json()
    [private] = [e["fact"] for e in page["evidence"] if e.get("private") and "I did not" in e["fact"]]
    assert 'said: "No, I did not"' in private and "I did not" not in page["message"]
    assert owner.web.post(path + "/answer", data={"text": "Again"}).status_code == 409


def test_outage_is_shown_and_continues(owner):
    owner.agent.script = Script(ORDER, ServiceError("Gemini's rate limit was reached."), finish())
    path = start(owner).json()["go"]
    assert "rate limit was reached" in owner.web.get(path).json()["problem"]
    owner.web.post(path + "/continue")
    assert owner.web.get(path).json()["status"] == "READY" and len(owner.agent.script.seen) == 3


def test_finished_check_leaves_no_working_copy(owner):
    path = start(owner).json()["go"]
    thread = "reply-check-" + path.split("/")[-1]
    assert thread not in str(rows(owner, "checkpoints")) + str(rows(owner, "checkpoint_writes")) + str(rows(owner, "checkpoint_blobs"))


def test_deleted_check_leaves_nothing_and_can_be_redone(owner):
    owner.agent.script = Script(ORDER, ServiceError("busy"))
    path = start(owner).json()["go"]
    number = path.split("/")[-1]
    assert f"reply-check-{number}" in str(rows(owner, "checkpoints"))
    owner.web.post(path + "/discard")
    assert f"reply-check-{number}" not in str(rows(owner, "checkpoints")) and owner.web.get(path).status_code == 404
    owner.agent.script = Script(ORDER, finish())
    assert start(owner).json()["go"] != path


def test_two_clicks_make_one_check(owner):
    script = owner.agent.script

    class Slow(Script):
        def __call__(self, messages):
            time.sleep(0.2)
            return super().__call__(messages)
    owner.agent.script = Slow(*script.turns)
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: start(owner), range(2)))
    assert codes in ([200, 200], [200, 409]) and len(owner.agent.script.seen) == 2
    assert sum(r["case_id"] == owner.case["id"] for r in rows(owner)) == 1


def test_challenge_needs_real_evidence(owner):
    owner.agent.script = Script([ORDER, call("ask_owner", question="Did you cancel it?")], finish(evidence=["E3"]))
    path = start(owner).json()["go"]
    owner.web.post(path + "/answer", data={"text": "No"})
    assert PLACEHOLDER in owner.web.get(path).text
    r = owner.web.post(path + "/decide", data={"decision": "CHALLENGE", "text": f"Hello {PLACEHOLDER}"})
    assert r.status_code == 409 and item(owner)[1].approval["last_contact_on"].day == 20


def test_warns_when_the_note_was_read_the_other_way(owner):
    path = start(owner).json()["go"]
    with store.connect(owner.url) as db:
        db.execute("UPDATE reply_checks SET result = result || '{\"suggestion\": \"ACCEPT\"}' WHERE id = %s", [path.split("/")[-1]])
        assert owner.web.get(path).json()["ai_decision"] is None
        db.execute("INSERT INTO ai_answers VALUES (%s, '', 'DISPUTE', '', '', false, '')", [owner.case["id"]])
        db.commit()
    page = owner.web.get(path).json()       # the website warns when these two disagree
    assert (page["result"]["suggestion"], page["ai_decision"]) == ("ACCEPT", "DISPUTE")


@pytest.mark.parametrize("reply", ["", "   ", "x" * 5001, "a\0b"])
def test_unusable_reply(owner, reply):
    assert start(owner, reply).status_code == 409 and owner.agent.script.seen == []


def test_only_refused_items_of_sent_messages(owner):
    owner.web.post(f"/messages/{owner.claim_id}/reply", data={"case": [owner.case["id"]], "agreed": ["5"], "note": [""]})
    assert start(owner).status_code == 409
    other = owner.messages()["PO41-1"]
    assert start(owner, case=other.cases[0]).status_code == 404
    owner.act(other, "approve")
    unsent = max(a["id"] for a in owner.approvals())
    assert owner.web.post(f"/messages/{unsent}/check/{other.cases[0]['id']}", data={"reply": REPLY}).status_code == 409


def test_other_cafes_and_strangers_see_nothing(owner, new_owner, client):
    path = start(owner).json()["go"]
    other = new_owner()
    before = [r for r in rows(owner) if r["case_id"] == owner.case["id"]]
    assert other.web.get(path).status_code == 404
    assert other.web.get(f"/messages/{owner.claim_id}/check/{owner.case['id']}").status_code == 404
    assert start_as(other, owner).status_code == 404
    for action in ("decide", "answer", "discard", "continue"):
        form = {"decision": "ACCEPT", "text": "x"}
        assert other.web.post(f"{path}/{action}", data=form).status_code == 404
        assert client.post(f"/app{path}/{action}", data=form, headers={"Origin": "http://testserver"}).status_code == 401
    assert [r for r in rows(owner) if r["case_id"] == owner.case["id"]] == before and item(owner)[0]["agreed"] is None


def start_as(other, owner):
    return other.web.post(f"/messages/{owner.claim_id}/check/{owner.case['id']}", data={"reply": REPLY})


def test_ai_reads_only_this_cafes_uploads(owner, new_owner):
    stranger = new_owner()
    stranger.upload({n: b.replace(b"FA410339", b"FA999999") for n, b in DEV.items()})
    owner.agent.script = Script(call("look_up_order", order_id="FA999999"), finish())
    page = owner.web.get(start(owner).json()["go"]).text
    assert "Order FA999999 is not in our sales list." in page
