"""What the owner's website asks for: login, answers, AI notes, and approving messages. test_browser.py uses the real pages."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from payout_checker import accounts, review, store
from payout_checker.notes import Reply, ServiceError
from payout_checker.web import create_app

DATA = Path(__file__).parent.parent / "data"
DEV = {name: (DATA / "dev" / name).read_bytes() for name in store.FILE_NAMES}
PASSWORD, TODAY = "correct horse battery", date(2026, 12, 3)
ORIGIN = {"Origin": "http://testserver"}


class Owner:
    count = 0

    def __init__(self, app, url):
        Owner.count += 1
        self.url, self.email = url, f"owner{Owner.count}@example.com"
        with store.connect(url) as db:
            self.cafe_id = store.find_or_add_cafe(db, f"Cafe {Owner.count}")
            accounts.set_login(db, self.cafe_id, self.email, PASSWORD)
        self.web = TestClient(app, base_url="http://testserver/app", headers=ORIGIN)
        assert self.log_in().json()["go"] == "/"

    def log_in(self, password=PASSWORD):
        return self.web.post("/login", data={"email": self.email, "password": password})

    def upload(self, files=DEV, as_of="2026-12-03", **form):
        parts = {name.split(".")[0]: (name, content) for name, content in files.items()}
        return self.web.post("/upload", files=parts, data=form | {"as_of": as_of})

    def cases(self, **wanted):
        with store.connect(self.url) as db:
            return [c for c in store.list_cases(db, self.cafe_id) if all(c[k] == v for k, v in wanted.items())]

    def answer(self, case, choice):
        return self.web.post(f"/cases/{case['id']}", data={"choice": choice})

    def messages(self):
        with store.connect(self.url) as db:
            return {m.payout_id: m for m in review.messages(db, self.cafe_id, TODAY)}

    def act(self, message, action, text=None, basis=None):
        data = {"action": action, "basis": basis or message.basis, "text": message.text if text is None else text}
        return self.web.post("/messages/draft", params={"payout": message.payout_id}, data=data)

    def approvals(self):
        with store.connect(self.url) as db:
            return review.list_approvals(db, self.cafe_id)


@pytest.fixture
def new_owner(client, url):
    return lambda: Owner(client.app, url)


@pytest.fixture
def owner(new_owner):
    o = new_owner()
    assert o.upload().status_code == 200
    return o


# --- login ---

@pytest.mark.parametrize("path", ["/overview", "/upload", "/cases", "/cases/1", "/messages", "/messages/draft?payout=PO41-1", "/messages/1", "/messages/1/text"])
def test_pages_need_a_login(client, path):
    r = client.get("/app" + path)
    assert (r.status_code, r.json()) == (401, {"error": "Please log in."})


@pytest.mark.parametrize("path", ["/upload", "/read-notes", "/cases/1", "/messages/draft", "/messages/1/withdraw"])
def test_actions_need_a_login(client, path):
    assert client.post("/app" + path, headers=ORIGIN).status_code in (401, 422)     # 422: the form was refused before looking


def test_wrong_logins_look_the_same_and_then_pause(new_owner):
    o = new_owner()
    unknown = o.web.post("/login", data={"email": "nobody@example.com", "password": PASSWORD})
    wrong = [o.log_in("wrong password") for _ in range(accounts.MAX_FAILURES)]
    assert unknown.status_code == wrong[0].status_code == 400
    assert unknown.text == wrong[0].text
    assert o.log_in().status_code == 400        # right password, but paused
    with store.connect(o.url) as db:
        db.execute("UPDATE users SET locked_until = now() - interval '1 second' WHERE email = %s", [o.email])
    assert o.log_in().status_code == 200


def test_cookie_and_database_protect_the_session(new_owner):
    o = new_owner()
    cookie = o.log_in().headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    token = re.match(r"session=([^;]+)", cookie)[1]
    with store.connect(o.url) as db:
        saved = str(db.execute("SELECT * FROM sessions").fetchall()) + str(db.execute("SELECT * FROM users").fetchall())
    assert token not in saved and PASSWORD not in saved


def test_session_ends_on_logout_expiry_and_new_password(new_owner):
    o = new_owner()
    token = o.web.cookies["session"]
    o.web.post("/logout")
    o.web.cookies.set("session", token)
    assert o.web.get("/overview").status_code == 401 and o.web.get("/me").json()["user"] is None

    for change in (lambda db: db.execute("UPDATE sessions SET expires_at = now()"),
                   lambda db: accounts.set_login(db, o.cafe_id, o.email.upper(), PASSWORD)):
        o.web.cookies.clear()
        o.log_in()
        assert o.web.get("/overview").status_code == 200
        with store.connect(o.url) as db:
            change(db)
        assert o.web.get("/overview").status_code == 401 and o.web.get("/me").json()["user"] is None


def test_real_password_cost():
    source = Path(accounts.__file__).read_text(encoding="utf-8")
    assert "COST = dict(n=2**14, r=8, p=5)" in source


def test_login_rules(new_owner, url):
    one, two = new_owner(), new_owner()
    with store.connect(url) as db:
        for email, password, message in [("bad", PASSWORD, "email"), ("a@b.c", "short", "10 to"), (one.email, PASSWORD, "another cafe")]:
            with pytest.raises(ValueError, match=message):
                accounts.set_login(db, two.cafe_id, email, password)


@pytest.mark.parametrize("origin", [{"Origin": "http://evil.example"}, {"Origin": "null"}, {"Origin": ""}])
def test_forms_from_other_websites_are_refused(owner, origin):
    case = owner.cases(decision="ASK_OWNER")[0]
    r = owner.web.post(f"/cases/{case['id']}", data={"choice": "DROP"}, headers=origin)
    assert r.status_code == 403 and owner.cases(id=case["id"], choice=None)


def test_safety_headers(client):
    for path in ("/login", "/app/me", "/app/nothing"):
        h = client.get(path).headers
        assert "frame-ancestors 'none'" in h["content-security-policy"] and h["cache-control"] == "no-store"
        assert "script-src 'self';" in h["content-security-policy"] and "unsafe" not in h["content-security-policy"]


def test_one_page_is_served_for_every_screen(url, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("the website")
    (tmp_path / "assets" / "a.js").write_text("code")
    web = TestClient(create_app(url, website=tmp_path))
    assert [web.get(p).text for p in ("/", "/cases/1", "/messages/draft?payout=x")] == ["the website"] * 3
    assert "immutable" in web.get("/assets/a.js").headers["cache-control"] and web.get("/").headers["cache-control"] == "no-store"
    assert [web.get(p).status_code for p in ("/assets/b.js", "/api/nothing", "/app/nothing", "/assets/..%2f..%2fmanage.py")] == [404] * 4
    assert web.get("/api/cases").status_code == 401
    assert "npm run build" in TestClient(create_app(url, website=tmp_path / "missing")).get("/").text


# --- upload and cases ---

def test_upload_page_shows_results_and_errors(new_owner):
    o = new_owner()
    assert o.web.get("/overview").json()["uploads"] == [] and o.web.get("/upload").json()["terms"] is None
    renamed = DEV | {"payout_report.csv": (DATA / "broken" / "payout_report_renamed_column.csv").read_bytes()}
    r = o.upload(renamed)
    assert r.status_code == 422 and r.json() == {
        "error": "payout_report.csv: missing column: commission. Unrecognised column: comm_amt.",
        "file": "payout_report.csv", "missing": ["commission"], "unknown": ["comm_amt"]}
    assert "34 new cases" in o.upload(renamed, column_map="comm_amt=commission").json()["notice"]
    assert o.web.get("/upload").json()["terms"]["commission_rate"] == "0.22"       # filled in for next time
    assert "nothing changed" in o.upload(renamed, column_map="comm_amt=commission").text


def test_notes_are_optional_and_strange_files_are_refused(new_owner):
    o = new_owner()
    without = {n: b for n, b in DEV.items() if n != "owner_records.csv"}
    assert o.upload(without).status_code == 200
    assert not o.cases(case_type="AD_OVER_APPROVAL") and all(not c["note"] for c in o.cases())
    nested = o.upload(DEV | {"contract_terms.json": b"[" * 200_000})
    assert nested.status_code == 422 and "not valid" in nested.json()["error"]
    assert o.web.post("/upload", files={"pos_orders": ("x", b"x")}).json()["error"].startswith("Something is missing")


def test_every_screen_has_its_data(new_owner):
    o = new_owner()
    records = DEV["owner_records.csv"].replace(b"Sealed bag handed over", b"<script>alert(1)</script> bag")
    o.upload(DEV | {"owner_records.csv": records})
    groups = o.web.get("/cases").json()
    assert sorted(c["id"] for g in groups for c in g["cases"]) == sorted(c["id"] for c in o.cases())
    pages = [o.web.get(f"/cases/{c['id']}") for c in o.cases()]
    assert all(p.status_code == 200 and p.headers["content-type"] == "application/json" for p in pages)
    assert any("<script>alert(1)</script> bag" in p.json()["note"] for p in pages)      # shown as text: see test_browser.py
    assert all(isinstance(p.json()["amount"], str) and "." in p.json()["amount"] for p in pages)     # no paise lost
    assert "PO41-1" in o.web.get("/messages").text
    assert o.web.get("/cases/999999999").status_code == 404


def test_answers_move_a_case_and_are_recorded(owner):
    ad = owner.cases(case_type="UNAPPROVED_AD")[0]
    assert owner.answer(ad, "CLAIM").status_code == 200
    assert owner.cases(id=ad["id"])[0]["decision"] == "DISPUTE"
    assert ad["id"] in [c["id"] for c in owner.messages()[ad["payout_id"]].cases]
    owner.answer(ad, "DROP")
    assert owner.cases(id=ad["id"])[0]["decision"] == "DROPPED"
    owner.answer(ad, "")
    assert owner.cases(id=ad["id"])[0]["decision"] == "ASK_OWNER"
    page = owner.web.get(f"/cases/{ad['id']}").text
    assert page.index("Removed the answer") < page.index("Do not claim (") < page.index("Claim this money back (")
    assert owner.email in page


def test_choices_that_make_no_sense_are_refused(owner):
    waiting = owner.cases(decision="PENDING")[0]
    assert owner.answer(waiting, "CLAIM").status_code == 409
    assert owner.answer(owner.cases(decision="ASK_OWNER")[0], "NONSENSE").status_code == 409
    assert review.allowed_choices(waiting | {"rule_decision": "ASK_OWNER", "amount": 0}) == ["EXPLAIN", "DROP"]


def test_answer_survives_reupload_until_the_facts_change(owner):
    ad = owner.cases(case_type="UNAPPROVED_AD")[0]
    owner.answer(ad, "DROP")
    owner.upload(as_of="2026-12-04")
    assert owner.cases(id=ad["id"])[0]["decision"] == "DROPPED"
    line = next(l for l in DEV["payout_report.csv"].decode().splitlines() if l.startswith(ad["line_id"] + ","))
    bigger = DEV["payout_report.csv"].replace(line.encode(), line.replace(str(ad["amount"]), "9999.00").encode())
    owner.upload(DEV | {"payout_report.csv": bigger})
    [now] = owner.cases(id=ad["id"])
    assert (str(now["amount"]), now["decision"]) == ("9999.00", "ASK_OWNER")


# --- AI ---

def verdict(fault, quote="", tricked=False):
    return Reply(json.dumps({"fault": fault, "quote": quote, "contains_instructions": tricked}))


def delivery_for_rider_notes(prompt):
    if prompt.startswith("Words:"):
        return Reply('{"english": "The rider dropped it on the way."}')
    note = json.loads(prompt.removeprefix("Note:\n"))
    return verdict("DELIVERY", "Rider ne raste mein gira diya") if "gira diya" in note else verdict("UNCLEAR")


def test_ai_answers_are_saved_and_not_paid_for_twice(owner, ai):
    ai.prompts, ai.answer = [], delivery_for_rider_notes
    assert "AI read 14 notes" in owner.web.post("/read-notes").text
    assert len(ai.prompts) == 15 and not owner.cases(decision="NEEDS_REVIEW")
    [case] = owner.cases(ai_decision="DISPUTE")
    assert case["english"] == "The rider dropped it on the way." and case["english"] in owner.messages()[case["payout_id"]].text
    owner.web.post("/read-notes")
    owner.upload(as_of="2026-12-04")
    owner.web.post("/read-notes")
    assert len(ai.prompts) == 15 and owner.cases(ai_decision="DISPUTE")

    changed = DEV["owner_records.csv"].replace(b"Rider ne raste mein gira diya", b"Ab yaad nahi")
    owner.upload(DEV | {"owner_records.csv": changed})      # a new note needs a new reading
    assert [c["id"] for c in owner.cases(decision="NEEDS_REVIEW")] == [case["id"]]


def test_ai_failure_keeps_finished_answers(owner, ai):
    def fail_later(prompt):
        if len(ai.prompts) > 5:
            raise ServiceError("The AI is busy.")
        return verdict("UNCLEAR")
    ai.prompts, ai.answer = [], fail_later
    page = owner.web.post("/read-notes").text
    left = len(owner.cases(decision="NEEDS_REVIEW"))
    assert "The AI is busy." in page and 0 < left < 14

    ai.answer = delivery_for_rider_notes
    owner.web.post("/read-notes")
    assert not owner.cases(decision="NEEDS_REVIEW")


def test_failed_translation_is_tried_again(owner, ai):
    def no_english(prompt):
        if prompt.startswith("Words:"):
            raise ServiceError("Translation is busy.")
        return delivery_for_rider_notes(prompt)
    ai.prompts, ai.answer = [], no_english
    assert "Translation is busy." in owner.web.post("/read-notes").text
    assert owner.cases(ai_decision="DISPUTE")[0]["english"] is None
    ai.answer = delivery_for_rider_notes
    owner.web.post("/read-notes")
    assert owner.cases(ai_decision="DISPUTE")[0]["english"]


def test_two_clicks_read_the_notes_once(owner, ai):
    def slowly(prompt):
        time.sleep(0.2)         # long enough for the second click to arrive while the first is working
        return verdict("UNCLEAR")
    ai.prompts, ai.answer = [], slowly
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: owner.web.post("/read-notes"), range(2)))
    assert len(ai.prompts) == 14


def test_note_that_blames_the_cafe_is_never_quoted_in_a_claim(owner, ai):
    ai.prompts, ai.answer = [], lambda prompt: verdict("RESTAURANT", json.loads(prompt.removeprefix("Note:\n"))[:20])
    owner.web.post("/read-notes")
    case = owner.cases(ai_decision="ACCEPTED")[0]
    owner.answer(case, "CLAIM")
    m = owner.messages()[case["payout_id"]]
    assert "do not accept this refund" in m.text and case["quote"] not in m.text and case["note"] not in m.text
    assert any("gives no reason" in c for c in m.draft.checks)
    owner.answer(case, "EXPLAIN")
    assert "send the evidence for this refund" in owner.messages()[case["payout_id"]].text


# --- messages ---

def test_approve_freezes_the_text_and_locks_the_cases(owner):
    m = owner.messages()["PO41-1"]
    r = owner.act(m, "approve", m.text + "Thank you.\r\n")
    path = r.json()["go"]
    assert r.status_code == 200 and "Nothing has been sent" in r.json()["notice"]
    assert owner.web.get(path).json()["text"] == m.text + "Thank you.\n"
    assert owner.web.get(path + "/text").text == m.text + "Thank you.\n"
    [a] = owner.approvals()
    assert (a["total"], a["items"]) == (m.total, len(m.cases))
    assert "PO41-1" not in owner.messages()
    case = m.cases[0]
    assert owner.answer(case, "DROP").status_code == 409
    assert owner.cases(id=case["id"])[0]["decision"] == case["decision"]
    assert "Approved in message" in owner.web.get(f"/cases/{case['id']}").text


def test_approving_twice_makes_one_claim(owner):
    m = owner.messages()["PO41-1"]
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: owner.act(m, "approve"), range(4)))
    assert codes == [200, 409, 409, 409] and len(owner.approvals()) == 1
    owner.upload(as_of="2026-12-04")
    assert "PO41-1" not in owner.messages()         # not claimed again after a new upload


def test_cannot_approve_if_the_cases_changed_since_the_page_opened(owner):
    m = owner.messages()["PO41-1"]
    owner.answer(m.cases[0], "DROP")
    r = owner.act(m, "approve", "My own words\n")
    assert r.status_code == 409 and "nothing was approved" in r.text
    assert owner.approvals() == [] and owner.act(m, "reject").status_code == 409


def test_edits_are_kept_and_marked_when_cases_change(owner):
    m = owner.messages()["PO41-1"]
    owner.act(m, "save", m.text.replace("Dear", "Hello"))
    edited = owner.messages()["PO41-1"]
    assert "Hello FoodApp" in edited.text and not edited.stale
    owner.answer(m.cases[0], "DROP")
    stale = owner.messages()["PO41-1"]
    page = owner.web.get("/messages/draft?payout=PO41-1").json()
    assert stale.stale and page["stale"] and page["draft"] != page["text"]
    assert owner.act(stale, "approve").status_code == 409 and owner.approvals() == []
    owner.act(stale, "reset")
    fresh = owner.messages()["PO41-1"]
    assert "Dear FoodApp" in fresh.text and owner.act(fresh, "approve").status_code == 200


def test_mistyped_amounts_are_pointed_out(owner):
    m = owner.messages()["PO41-1"]
    owner.act(m, "save", m.text.replace("1,000.00", "10,000.00"))
    assert "Rs 10000 is in your text but not in the cases." in owner.web.get("/messages/draft?payout=PO41-1").text
    owner.act(m, "save", "Please pay.")
    assert "no longer gives the total" in owner.web.get("/messages/draft?payout=PO41-1").text
    assert review.text_warnings(m) == []


@pytest.mark.parametrize("text", ["  ", "x" * 20_001, "a\0b"])
def test_unusable_text_is_refused(owner, text):
    assert owner.act(owner.messages()["PO41-1"], "approve", text).status_code == 409
    assert owner.approvals() == []


def test_reject_claims_nothing_and_can_be_undone(owner):
    m = owner.messages()["PO41-1"]
    assert owner.act(m, "reject").json()["go"] == "/messages"
    assert "PO41-1" not in owner.messages() and owner.approvals() == []
    owner.answer(m.cases[0], "")
    assert [c["id"] for c in owner.messages()["PO41-1"].cases] == [m.cases[0]["id"]]


def test_withdraw_brings_the_cases_and_wording_back(owner):
    m = owner.messages()["PO41-1"]
    owner.act(m, "approve", m.text + "Thank you.\n")
    [a] = owner.approvals()
    assert owner.web.post(f"/messages/{a['id']}/withdraw").json()["payout"] == "PO41-1"
    back = owner.messages()["PO41-1"]
    assert back.text.endswith("Thank you.\n") and not back.stale and back.total == m.total
    assert owner.web.post(f"/messages/{a['id']}/withdraw").status_code == 409
    assert owner.web.get(f"/messages/{a['id']}/text").status_code == 404
    assert owner.act(back, "approve").status_code == 200


def test_new_case_after_approval_gets_its_own_message(owner):
    ad = owner.cases(case_type="UNAPPROVED_AD")[0]
    first = owner.messages()[ad["payout_id"]]
    owner.act(first, "approve")
    owner.answer(ad, "CLAIM")
    second = owner.messages()[ad["payout_id"]]
    assert [c["id"] for c in second.cases] == [ad["id"]] and second.total == ad["amount"]


def test_approved_case_shows_a_later_change(owner):
    m = owner.messages()["PO41-1"]
    owner.act(m, "approve")
    short = next(c for c in m.cases if c["case_type"] == "BANK_SHORT_CREDIT")
    owner.upload(DEV | {"bank_statement.csv": DEV["bank_statement.csv"].replace(b"36398.40", b"36498.40")})
    page = owner.web.get(f"/cases/{short['id']}").json()
    assert (page["amount"], page["approved_amount"]) == ("900.00", "1000.00") and owner.approvals()[0]["total"] == m.total


def test_owner_cannot_reach_another_cafe(owner, new_owner):
    m = owner.messages()["PO41-1"]
    owner.act(m, "approve")
    [a] = owner.approvals()
    other, case = new_owner(), owner.cases(decision="ASK_OWNER")[0]
    assert other.web.get(f"/cases/{case['id']}").status_code == 404
    assert other.answer(case, "DROP").status_code == 404
    assert other.web.get(f"/messages/{a['id']}").status_code == other.web.get(f"/messages/{a['id']}/text").status_code == 404
    assert other.web.post(f"/messages/{a['id']}/withdraw").status_code == 409
    assert other.act(owner.messages()["PO41-2"], "approve").status_code == 409
    assert other.cases() == [] and len(owner.approvals()) == 1 and owner.cases(id=case["id"], choice=None)


def test_missing_report_message_has_no_payout_id(owner):
    owner.upload(as_of="2026-12-10")
    m = owner.messages()[""]
    assert owner.web.get("/messages/draft?payout=").json()["payout_id"] == ""
    assert owner.act(m, "approve").status_code == 200
