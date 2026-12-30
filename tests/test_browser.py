"""The real website in a real browser, on a phone-sized and a desktop screen. Needs Chrome or Edge, and `npm run build`."""
import re
import socket
import threading
import time
import tempfile
from pathlib import Path

import pytest
import uvicorn

from payout_checker import demo
from payout_checker.web import WEBSITE, create_app
from tests.test_excel import from_csv
from tests.test_investigator import Script, call, finish
from tests.test_screens import DEV, PASSWORD, Owner, delivery_for_rider_notes

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
SIZES = {"desktop": (1280, 900), "phone": (390, 800)}


@pytest.fixture(scope="module", autouse=True)
def built():
    if not (WEBSITE / "index.html").exists():
        pytest.skip("the website is not built")


def serve(app):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return server, f"http://localhost:{port}"      # browsers accept Secure cookies on localhost


@pytest.fixture(scope="module")
def site(url, client, ai, agent):
    app = create_app(url, ai.connect, "Test AI", lambda: demo.TODAY, lambda: (agent.script, "stand-in"), is_demo=True)
    server, address = serve(app)
    yield address
    server.should_exit = True


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        for channel in ("chrome", "msedge"):
            try:
                b = p.chromium.launch(channel=channel)
                break
            except sync_api.Error:
                continue
        else:
            pytest.skip("Chrome or Edge is not installed")
        yield b
        b.close()


@pytest.fixture(params=SIZES)
def page(browser, request):
    width, height = SIZES[request.param]
    context = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.set_default_timeout(8000)
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    page.on("dialog", lambda d: d.accept())
    yield page
    context.close()
    assert problems == []       # includes anything the safety rules blocked


def fits(page):
    """Nothing is cut off sideways."""
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"), page.url


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def test_sample_month_from_start_to_money(page, site, ai, agent):
    ai.prompts, ai.answer = [], delivery_for_rider_notes
    page.goto(site)
    expect(page.get_by_role("heading", level=1)).to_contain_text("Find the money")
    fits(page)
    button(page, "Try it with sample data").click()
    expect(page.get_by_role("heading", name="Let AI read 14 complaint notes")).to_be_visible()
    fits(page)
    button(page, "Read notes with AI").click()
    expect(page.get_by_text("AI read 14 notes.")).to_be_visible()

    page.get_by_role("link", name="Answer now").click()
    first = page.get_by_role("main").get_by_role("listitem").first
    title = first.get_by_role("heading").inner_text()
    left = page.locator("[aria-current=page] span").last
    before = int(left.inner_text())
    first.get_by_role("button", name="Do not claim").click()
    expect(left).to_have_text(str(before - 1))
    button(page, "Undo").click()
    expect(left).to_have_text(str(before))
    expect(page.get_by_role("heading", name=title).first).to_be_visible()
    fits(page)

    page.get_by_role("navigation", name="Main").get_by_role("link", name="Messages").click()
    page.get_by_role("link", name=re.compile("Payout PO41-1")).click()
    box = page.get_by_role("textbox")
    fits(page)
    box.fill(box.input_value() + "Thank you.")
    button(page, "Approve message").click()
    expect(page.get_by_text("Nothing has been sent")).to_be_visible()
    button(page, "Copy message").click()
    expect(button(page, "Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()").strip().endswith("Thank you.")
    fits(page)
    button(page, "I have sent it").click()
    expect(page.get_by_role("heading", name="What did the platform say?")).to_be_visible()

    # refuse one item and let the investigator look at it
    agent.script = Script(call("look_up_order", order_id="FA410107"), finish(quote="cancelled by the restaurant", reason="It was delivered."))
    item = page.get_by_role("listitem").filter(has_text="FA410107")
    item.get_by_text("Refused").click()
    fits(page)
    item.get_by_role("button", name="Is this refusal right? Check with AI").click()
    expect(page.get_by_text("A sample refusal is filled in")).to_be_visible()
    button(page, "Check with AI").click()
    expect(page.get_by_role("heading", name="Challenge this refusal")).to_be_visible()
    fits(page)
    button(page, "I have sent this challenge").click()

    # then everything is agreed and paid
    expect(page.get_by_text("Challenge recorded")).to_be_visible()
    expect(page.get_by_role("heading", name="What did the platform say?")).to_be_visible()
    for choice in page.get_by_text("Will pay in full").all():
        choice.click()
    button(page, "Save the reply").click()
    expect(page.get_by_role("heading", name="Money received")).to_be_visible()
    fits(page)
    button(page, "Record payment").click()
    expect(page.get_by_text("This claim is finished")).to_be_visible()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Overview").click()
    expect(page.get_by_role("heading", name="Overview")).to_be_visible()
    expect(page.get_by_role("region", name="Your money").get_by_role("listitem").last).to_contain_text(re.compile("In your bank.*₹1,798.50"))
    fits(page)


def test_upload_own_excel_files_with_other_column_names(page, site):
    folder = Path(tempfile.mkdtemp())
    renamed = {n: b for n, b in DEV.items() if n != "contract_terms.json"}
    renamed["payout_report.csv"] = renamed["payout_report.csv"].replace(b",commission,", b",comm_amt,", 1).replace(b",tds,", b",tax,", 1)
    renamed = {n.replace(".csv", ".xlsx"): from_csv(b) for n, b in renamed.items()}
    for name, content in renamed.items():
        (folder / name).write_bytes(content)
    page.goto(site)
    button(page, "Upload my own files").click()
    expect(page.get_by_role("heading", name="Upload one month")).to_be_visible()
    fits(page)
    page.locator("input[type=file][multiple]").set_input_files([folder / n for n in renamed])
    page.get_by_label("Commission, %").fill("22")
    page.get_by_label("Payment collection fee, %").fill("2")
    page.get_by_label("Cafe name").fill("Test & Co")
    expect(page.get_by_label("Not sure, do not check discounts")).to_be_checked()
    page.get_by_label("I agreed to these").check()
    page.get_by_label("Your share, %").fill("10")
    page.get_by_label("First day").fill("2026-11-01")
    page.get_by_label("Last day").fill("2026-11-21")
    button(page, "Add another discount").click()
    expect(page.get_by_role("group", name="Discount 2")).to_be_visible()
    fits(page)
    button(page, "Remove discount 2").click()
    page.get_by_label("Check as of").fill("2026-12-03")
    page.get_by_label("I may use these files").check()
    button(page, "Check my files").click()
    expect(page.get_by_role("heading", name="Match the columns in your payout report")).to_be_visible()
    page.get_by_label("commission", exact=True).select_option("comm_amt")
    page.get_by_label("tds", exact=True).select_option("tax")
    fits(page)
    button(page, "Check my files").click()
    expect(page.get_by_text("34 new cases found")).to_be_visible()      # the same as with the sample's own contract file
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Upload").click()
    expect(page.get_by_label("Commission, %")).to_have_value("22")      # remembered
    expect(page.get_by_label("Last day")).to_have_value("2026-11-21")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Cases").click()
    page.get_by_role("link", name=re.compile("Discounts we did not approve")).click()
    expect(page.get_by_text("36 orders from 22 Nov 2026 to 28 Nov 2026 got discounts of ₹1,881.00")).to_be_visible()
    fits(page)


def test_an_empty_copy_opened_from_the_sample_starts_empty(page, site):
    page.goto(site)
    button(page, "Try it with sample data").click()
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Upload").click()
    button(page, "Start an empty copy").click()
    expect(page.get_by_label("Commission, %")).to_have_value("")
    expect(page.get_by_label("Cafe name")).to_have_value("")


def test_a_change_behind_the_page_is_not_approved_silently(page, site):
    page.goto(site)
    button(page, "Try it with sample data").click()
    expect(page.get_by_role("heading", name="Overview")).to_be_visible()
    page.goto(site + "/messages/draft?payout=PO41-1")
    page.get_by_role("textbox").fill("My own words, Rs 1,798.50")
    page.evaluate("""async () => {
        const m = await (await fetch('/app/messages/draft?payout=PO41-1')).json();
        await fetch('/app/cases/' + m.cases[0].id, {method: 'POST', body: new URLSearchParams({choice: 'DROP'})}) }""")
    button(page, "Approve message").click()
    expect(page.get_by_text("nothing was approved")).to_be_visible()
    expect(page.get_by_role("textbox")).to_have_value("My own words, Rs 1,798.50")      # kept
    expect(page.get_by_role("heading", name="New draft")).to_be_visible()
    fits(page)


def test_login_and_notes_with_code_in_them(page, url, client, ai):
    app = create_app(url, ai.connect, "Test AI", lambda: demo.TODAY)
    server, address = serve(app)
    o = Owner(client.app, url)
    o.upload(DEV | {"owner_records.csv": DEV["owner_records.csv"].replace(b"Sealed bag handed over", b"<img src=x onerror=alert(1)> bag")})
    case = next(c for c in o.cases() if "onerror" in c["note"])
    page.goto(address + f"/cases/{case['id']}")
    expect(page.get_by_label("Password")).to_be_visible()       # sent to the login first
    page.get_by_label("Email").fill(o.email)
    page.get_by_label("Password").fill("wrong password")
    button(page, "Log in").click()
    expect(page.get_by_role("alert")).to_contain_text("Wrong email or password")
    page.get_by_label("Password").fill(PASSWORD)
    button(page, "Log in").click()      # and then to the page first asked for
    expect(page.get_by_text("<img src=x onerror=alert(1)> bag").first).to_be_visible()      # text, not a picture
    assert page.locator("main img").count() == 0
    button(page, "Log out").click()
    expect(page.get_by_label("Password")).to_be_visible()
    page.go_back()
    expect(page.get_by_label("Password")).to_be_visible()
    server.should_exit = True
