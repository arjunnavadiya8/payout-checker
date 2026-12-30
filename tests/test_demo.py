"""The public demo: private copies, limits, clean-up, and what is turned off."""

import pytest
from fastapi.testclient import TestClient

import manage
from payout_checker import demo, review, store
from payout_checker.web import create_app
from tests.test_investigator import Script, call, finish
from tests.test_screens import DEV, PASSWORD, Owner, verdict

ORIGIN = {"Origin": "https://testserver"}


@pytest.fixture(scope="module")
def site(url, client, ai, agent):      # `client` keeps the shared connection pool open
    app = create_app(url, ai.connect, "Test AI", lambda: demo.TODAY, lambda: (agent.script, "stand-in"), is_demo=True)
    return app


@pytest.fixture
def visit(site, url):
    def new():
        web = TestClient(site, base_url="https://testserver", follow_redirects=False, headers=ORIGIN)
        r = web.post("/demo")
        assert (r.status_code, r.headers["location"]) == (303, "/")
        web.cookie = r.headers["set-cookie"]
        with store.connect(url) as db:
            web.cafe_id = db.execute("SELECT max(id) AS id FROM cafes WHERE demo_expires_at IS NOT NULL").fetchone()["id"]
        return web
    yield new
    with store.connect(url) as db:
        db.execute("UPDATE cafes SET demo_expires_at = now() - interval '1 hour' WHERE demo_expires_at IS NOT NULL")
        demo.delete_expired(db)
        db.execute("DELETE FROM ai_usage")


def count(url, table, where="true"):
    with store.connect(url) as db:
        return db.execute(f"SELECT count(*) AS n FROM {table} WHERE {where}").fetchone()["n"]


def send_first_message(web, url):
    """Approve PO41-1, mark it sent, and return (message id, a case in it)."""
    with store.connect(url) as db:
        m = review.get_message(db, web.cafe_id, demo.TODAY, "PO41-1")
    path = web.post("/messages/draft?payout=PO41-1", data={"action": "approve", "basis": m.basis, "text": m.text}).headers["location"]
    number = path.split("/")[2].split("?")[0]
    web.post(f"/messages/{number}/sent", data={"sent_on": "2026-12-03"})
    return number, next(c["id"] for c in m.cases if c["case_type"] == "MISSING_ORDER")


def test_landing_page_and_private_copies(site, visit, url):
    page = TestClient(site, base_url="https://testserver").get("/").text
    assert "Start the demo" in page and "password" not in page.lower()
    one, two = visit(), visit()
    assert "Secure" in one.cookie and "HttpOnly" in one.cookie
    assert "4 message(s) to check" in one.get("/").text and "Your copy is deleted" in one.get("/").text
    number, case = send_first_message(one, url)
    assert two.get(f"/messages/{number}").status_code == 404 and two.get(f"/cases/{case}").status_code == 404
    assert "4 message(s) to check" in two.get("/").text


def test_uploads_and_passwords_are_off(visit):
    web = visit()
    parts = {n.split(".")[0]: (n, b) for n, b in DEV.items()}
    assert "turned off" in web.get("/upload").text and "<input type=\"file\"" not in web.get("/upload").text
    small = {n: (f, b"x") for n, (f, _) in parts.items()}
    assert web.post("/upload", files=small).status_code == 403
    assert web.post("/upload", files=parts | {"pos_orders": ("x", b"x" * demo.MAX_BODY)}).status_code in (403, 413)
    assert web.post("/login", data={"email": "a@b.c", "password": PASSWORD}).status_code == 403


def test_cookie_is_https_only_even_though_the_host_forwards_plain_http(site):
    web = TestClient(site, follow_redirects=False)
    assert "Secure" in web.post("/demo", headers={"Origin": "http://testserver"}).headers["set-cookie"]


def test_demo_page_does_not_exist_on_a_normal_site(client):
    assert client.post("/demo", headers={"Origin": "http://testserver"}).status_code in (404, 405)


def test_other_websites_cannot_start_demos(site, url):
    before = count(url, "cafes")
    web = TestClient(site, base_url="https://testserver")
    assert web.post("/demo", headers={"Origin": "https://evil.example"}).status_code == 403 and count(url, "cafes") == before


def test_large_requests_are_stopped_even_without_a_length(visit):
    web = visit()

    def chunks():
        for _ in range(30):
            yield b"x" * 10_000
    r = web.post("/cases/1", content=chunks(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413


def test_ai_limit_for_one_visitor(visit, ai, url, monkeypatch):
    monkeypatch.setattr(demo, "AI_CALLS_PER_DEMO", 5)
    ai.prompts, ai.answer = [], lambda prompt: verdict("UNCLEAR")
    one, two = visit(), visit()
    assert "used its AI allowance" in one.post("/read-notes").text and len(ai.prompts) == 5
    two.post("/read-notes")
    assert len(ai.prompts) == 10


def test_ai_limit_for_everyone_survives_clean_up(visit, ai, url, monkeypatch):
    monkeypatch.setattr(demo, "AI_CALLS_PER_DAY", 14)
    ai.prompts, ai.answer = [], lambda prompt: verdict("UNCLEAR")
    visit().post("/read-notes")
    with store.connect(url) as db:
        db.execute("UPDATE cafes SET demo_expires_at = now() - interval '1 hour' WHERE demo_expires_at IS NOT NULL")
    assert "AI allowance for today is used up" in visit().post("/read-notes").text.replace("The demo's", "").replace("&#39;", "'")
    assert len(ai.prompts) == 14


def test_refusal_check_has_a_sample_and_is_limited(visit, agent, url, monkeypatch):
    web = visit()
    number, case = send_first_message(web, url)
    path = f"/messages/{number}/check/{case}"
    assert demo.REPLIES["MISSING_ORDER"] in web.get(path).text
    agent.script = Script(call("look_up_order", order_id="FA410107"), finish(quote="cancelled by the restaurant", reason="It was delivered."))
    monkeypatch.setattr(demo, "AI_CALLS_PER_DEMO", 1)
    check = web.post(path, data={"reply": demo.REPLIES["MISSING_ORDER"]}).headers["location"]
    assert "used its AI allowance" in web.get(check).text and len(agent.script.seen) == 1
    monkeypatch.setattr(demo, "AI_CALLS_PER_DEMO", 9)
    web.post(check + "/continue")
    assert "Challenge the refusal" in web.get(check).text


def test_expired_demo_is_deleted_completely_and_nothing_else(visit, new_owner, ai, agent, url):
    owner = new_owner()
    owner.upload()
    tables = [t for t, _ in demo.OWNED if t != "ai_usage"]
    before = {t: count(url, t) for t in tables}
    old = visit()
    ai.prompts, ai.answer = [], lambda prompt: verdict("UNCLEAR")
    old.post("/read-notes")
    number, case = send_first_message(old, url)
    ask_case = next(c["id"] for c in _cases(url, old.cafe_id) if c["decision"] == "ASK_OWNER")
    old.post(f"/cases/{ask_case}", data={"choice": "DROP"})
    old.post("/messages/draft?payout=PO41-2", data={"action": "save", "basis": "x", "text": "hello"})
    old.post(f"/messages/{number}/received", data={"amount": "5", "received_on": "2026-12-03"})
    agent.script = Script([call("look_up_order", order_id="FA410107"), call("ask_owner", question="Did you cancel?")])
    check = old.post(f"/messages/{number}/check/{case}", data={"reply": "Cancelled by you"}).headers["location"].split("/")[-1]
    assert all(count(url, t) > n for t, n in before.items())        # it left something in every table
    assert count(url, "checkpoints", f"thread_id = 'reply-check-{check}'")

    with store.connect(url) as db:
        db.execute("UPDATE cafes SET demo_expires_at = now() - interval '1 second' WHERE id = %s", [old.cafe_id])
        assert demo.delete_expired(db) == 1
    assert {t: count(url, t) for t in tables} == before
    assert not count(url, "checkpoints", f"thread_id = 'reply-check-{check}'")
    assert old.get("/").headers["location"] == "/login" and len(owner.cases()) == 33


def _cases(url, cafe_id):
    with store.connect(url) as db:
        return store.list_cases(db, cafe_id)


@pytest.fixture
def new_owner(client, url):
    return lambda: Owner(client.app, url)


def test_every_table_with_cafe_data_is_cleaned(url, client):
    with store.connect(url) as db:
        tables = {r["t"] for r in db.execute("SELECT table_name AS t FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")}
    known = {t for t, _ in demo.OWNED} | {"migrations"} | {t for t in tables if t.startswith("checkpoint")}
    assert tables == known


def test_too_many_demos(site, visit, monkeypatch, url):
    visit()
    monkeypatch.setattr(demo, "MAX_ACTIVE", 1)
    r = TestClient(site, base_url="https://testserver").post("/demo", headers=ORIGIN)
    assert r.status_code == 503 and "The demo is busy" in r.text


def test_health_does_not_wake_the_database(site, monkeypatch):
    monkeypatch.setattr(store, "connect", lambda url: pytest.fail("used the database"))
    assert TestClient(site).get("/health").json() == {"ok": True}


def test_pooled_neon_address_is_refused(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@ep-x-pooler.example.com/db")
    monkeypatch.setattr(store, "migrate", lambda url: None)
    with pytest.raises(SystemExit, match="Connection pooling"):
        manage.main(["serve", "--demo"])
