"""Step 6, part 2: the owner's screens. Nothing here sends anything to a platform."""
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi import Path as UrlPath
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import accounts, demo, review, store, tracking
from .drafts import TITLES, rupees
from .loader import DataError
from .notes import Ask, ServiceError, SetupError

HERE = Path(__file__).parent
COOKIE = "session"
TITLES = TITLES | {"COMPLAINT_REFUND": "Customer refund"}
DECISIONS = {"DISPUTE": "To claim", "ASK_OWNER": "Needs your answer", "NEEDS_REVIEW": "Needs your answer",
             "NEED_INFO": "Platform to explain", "PENDING": "Not due yet", "ACCEPTED": "Your cafe's mistake",
             "DROPPED": "You chose not to claim"}
TABS = {"answer": ("Needs your answer", {"ASK_OWNER", "NEEDS_REVIEW"}), "claim": ("To claim", {"DISPUTE"}),
        "explain": ("Platform to explain", {"NEED_INFO"}), "waiting": ("Not due yet", {"PENDING"}),
        "none": ("Not claiming", {"ACCEPTED", "DROPPED"}), "approved": ("Approved", None), "cleared": ("Cleared", None)}
NOTICES = {"saved": "Your wording is saved. It is not approved yet.", "reset": "The message was rebuilt from the cases.",
           "approved": "Approved. Nothing has been sent: copy the message below and send it yourself.",
           "rejected": "Rejected. Its cases are marked as not claiming.", "answered": "Your answer is saved.",
           "sent": "Marked as sent.", "not-sent": "Marked as not sent.", "ticket": "Ticket number saved.",
           "reply": "The platform's reply is saved.", "received": "Payment recorded.", "removed": "Payment removed.",
           "followed-up": "Follow-up recorded.", "challenged": "Challenge recorded. This item is waiting for a reply again.",
           "accepted": "Refusal accepted.", "deleted": "Check deleted.",
           "withdrawn": "Approval withdrawn. You can edit the message again."}

templates = Jinja2Templates(HERE / "templates")
templates.env.filters["rs"] = rupees
templates.env.filters["day"] = lambda d: f"{d.day} {d:%b %Y}" if d else ""
templates.env.globals.update(TITLES=TITLES, DECISIONS=DECISIONS, CHOICES=review.CHOICES, TABS=TABS,
                             STATES=tracking.STATES, FOLLOW_UP_DAYS=tracking.FOLLOW_UP_DAYS)


def go(path: str, **query) -> RedirectResponse:
    return RedirectResponse(path + (f"?{urlencode(query)}" if query else ""), 303)


def same_site(request: Request) -> None:
    """Refuse a form that another website submitted using the owner's login."""
    if request.method == "POST" and urlsplit(request.headers.get("origin", "")).netloc != request.headers.get("host"):
        raise HTTPException(403, "This form was not sent from this website. Go back, reload the page and try again.")


def create_pages(url: str, today: Callable[[], date], connect_ai: Callable[[], tuple[Ask, str, int]], ai_name: str,
                 connect_agent: Callable,
                 read_file: Callable[[str, UploadFile], bytes], parse_map: Callable[[list[str]], dict[str, str]],
                 is_demo: bool = False) -> APIRouter:
    router = APIRouter(include_in_schema=False, dependencies=[Depends(same_site)])

    def signed_in(request: Request) -> dict:
        token = request.cookies.get(COOKIE)
        with store.connect(url) as db:
            user = accounts.user_for_session(db, token) if token else None
        if not user:
            raise HTTPException(303, headers={"Location": "/login"})
        return user

    User = Annotated[dict, Depends(signed_in)]
    Text = Annotated[str, Form()]
    Id = Annotated[int, UrlPath(ge=1, lt=2**63)]

    def page(request: Request, name: str, user: dict | None = None, status: int = 200, **values):
        notice = NOTICES.get(request.query_params.get("done", ""))
        return templates.TemplateResponse(request, name, {"user": user, "today": today(), "notice": notice, "is_demo": is_demo} | values, status)

    # --- login ---

    @router.get("/login")
    def login_page(request: Request):
        return page(request, "demo.html" if is_demo else "login.html")

    def logged_in(request: Request, token: str) -> RedirectResponse:
        response = go("/")
        response.set_cookie(COOKIE, token, max_age=accounts.SESSION_HOURS * 3600, httponly=True, samesite="lax",
                            secure=is_demo or request.url.scheme == "https")       # the demo is always behind HTTPS
        return response

    if is_demo:
        @router.post("/demo")
        def start_demo(request: Request):
            try:
                with store.connect(url) as db:
                    return logged_in(request, demo.start(db))
            except demo.Full as e:
                return page(request, "demo.html", status=503, error=str(e))

    def not_in_demo() -> None:
        if is_demo:
            raise HTTPException(403, "This is turned off in the demo.")

    @router.post("/login", dependencies=[Depends(not_in_demo)])
    def login(request: Request, email: Text = "", password: Text = ""):
        with store.connect(url) as db:
            token = accounts.log_in(db, email, password)
        if not token:
            return page(request, "login.html", status=401, email=email,
                        error=f"Wrong email or password. After {accounts.MAX_FAILURES} wrong tries, "
                              f"login pauses for {accounts.LOCK_MINUTES} minutes.")
        return logged_in(request, token)

    @router.post("/logout")
    def logout(request: Request):
        with store.connect(url) as db:
            accounts.log_out(db, request.cookies.get(COOKIE, ""))
        response = go("/login")
        response.delete_cookie(COOKIE)
        return response

    # --- overview and upload ---

    def overview(request: Request, user: dict, status: int = 200, **values):
        with store.connect(url) as db:
            cases = [c for c in store.list_cases(db, user["cafe_id"]) if not c["approval_id"]]
            claims = tracking.list_claims(db, user["cafe_id"])
            return page(request, "home.html", user, status, unread=len(review.notes_to_read(db, user["cafe_id"])),
                        claim=[c for c in cases if c["decision"] == "DISPUTE"],
                        answer=[c for c in cases if c["decision"] in TABS["answer"][1]],
                        messages=review.messages(db, user["cafe_id"], today()),
                        claims=claims, totals=tracking.totals(claims),
                        to_send=[c for c in claims if c.state == "send"],
                        to_chase=[c for c in claims if c.state in ("reply", "money") and c.due <= today()],
                        uploads=store.list_uploads(db, user["cafe_id"]), ai_name=ai_name, **values)

    @router.get("/")
    def home(request: Request, user: User):
        return overview(request, user)

    @router.post("/read-notes")
    def read_notes(request: Request, user: User):
        try:
            ask, _, workers = connect_ai()
            ask = demo.limited(url, user["cafe_id"], ask) if is_demo else ask
            count, problem = review.read_notes(url, user["cafe_id"], ask, workers)
        except (SetupError, ServiceError) as e:
            count, problem = 0, str(e)
        except ImportError:
            count, problem = 0, "The AI packages are not installed. Run: python -m pip install -r requirements.txt"
        return overview(request, user, ai_result=f"AI read {count} note(s).", error=problem)

    @router.get("/upload")
    def upload_page(request: Request, user: User):
        return page(request, "upload.html", user)

    @router.post("/upload", dependencies=[Depends(not_in_demo)])
    def upload(request: Request, user: User, pos_orders: Annotated[UploadFile, File()],
               payout_report: Annotated[UploadFile, File()], bank_statement: Annotated[UploadFile, File()],
               owner_records: Annotated[UploadFile, File()], contract_terms: Annotated[UploadFile, File()],
               column_map: Text = "", as_of: Annotated[date | None, Form()] = None):
        sent = (pos_orders, payout_report, bank_statement, owner_records, contract_terms)
        try:
            files = {name: read_file(name, f) for name, f in zip(store.FILE_NAMES, sent, strict=True)}
            with store.connect(url) as db:
                result = store.save_upload(db, user["cafe_id"], files, parse_map(column_map.split()), as_of or today())
        except DataError as e:
            error = str(e).replace("add: --map ", "type this under Renamed columns: ")
            return page(request, "upload.html", user, 422, error=error, column_map=column_map)
        except HTTPException as e:      # a file that is too large
            return page(request, "upload.html", user, e.status_code, error=e.detail, column_map=column_map)
        return overview(request, user, upload=result)

    # --- cases ---

    @router.get("/cases")
    def cases(request: Request, user: User, show: str = "answer"):
        show = show if show in TABS else "answer"
        with store.connect(url) as db:
            current, cleared = store.list_cases(db, user["cafe_id"]), store.list_cases(db, user["cafe_id"], cleared=True)
        groups = {name: [c for c in current if not c["approval_id"] and c["decision"] in wanted]
                  for name, (_, wanted) in TABS.items() if wanted}
        groups |= {"approved": [c for c in current if c["approval_id"]], "cleared": cleared}
        return page(request, "cases.html", user, show=show, groups=groups)

    def case_page(request: Request, user: dict, case_id: int, status: int = 200, **values):
        with store.connect(url) as db:
            case = store.get_case(db, user["cafe_id"], case_id)
            if not case:
                raise HTTPException(404, "There is no such case.")
            return page(request, "case.html", user, status, case=case, choices=review.allowed_choices(case),
                        history=review.history(db, user["cafe_id"], case_id), **values)

    @router.get("/cases/{case_id}")
    def case(request: Request, user: User, case_id: Id):
        return case_page(request, user, case_id)

    @router.post("/cases/{case_id}")
    def answer(request: Request, user: User, case_id: Id, choice: Text = ""):
        try:
            with store.connect(url) as db:
                review.choose(db, user, case_id, choice)
        except review.Refused as e:
            return case_page(request, user, case_id, 409, error=str(e))
        return go(f"/cases/{case_id}", done="answered")

    # --- messages ---

    @router.get("/messages")
    def message_list(request: Request, user: User):
        with store.connect(url) as db:
            return page(request, "messages.html", user, messages=review.messages(db, user["cafe_id"], today()),
                        claims=tracking.list_claims(db, user["cafe_id"]))

    def message_page(request: Request, user: dict, payout: str, status: int = 200, text: str | None = None, **values):
        """`text` is what the owner typed, shown again when it could not be saved."""
        with store.connect(url) as db:
            message = review.get_message(db, user["cafe_id"], today(), payout)
        if not message:
            return page(request, "gone.html", user, 404 if status == 200 else status, **values)
        return page(request, "message.html", user, status, message=message, warnings=review.text_warnings(message),
                    text=message.text if text is None else text, **values)

    @router.get("/messages/draft")
    def message(request: Request, user: User, payout: str = ""):
        return message_page(request, user, payout)

    @router.post("/messages/draft")
    def change_message(request: Request, user: User, action: Text, basis: Text, payout: str = "", text: Text = ""):
        done = {"save": "saved", "reset": "reset", "approve": "approved", "reject": "rejected"}.get(action)
        if not done or "\0" in payout + basis:
            raise HTTPException(400, "Unknown action.")
        try:
            clean = review.clean_text(text) if action in ("save", "approve") else ""
            with store.connect(url) as db:
                if action == "save":
                    review.save_edit(db, user["cafe_id"], payout, clean, basis)
                elif action == "reset":
                    review.discard_edit(db, user["cafe_id"], payout)
                elif action == "approve":
                    approval_id = review.approve(db, user, today(), payout, clean, basis)
                    return go(f"/messages/{approval_id}", done=done)
                else:
                    review.reject(db, user, today(), payout, basis)
                    return go("/messages", done=done)
        except review.Refused as e:
            return message_page(request, user, payout, 409, text if text.strip() else None, error=str(e))
        return go("/messages/draft", payout=payout, done=done)

    def approval(user: dict, approval_id: int) -> dict:
        with store.connect(url) as db:
            found = review.get_approval(db, user["cafe_id"], approval_id)
        if not found:
            raise HTTPException(404, "There is no such approved message.")
        return found

    def reply_checks(db, approval_id: int) -> dict:
        try:
            from . import reply_checks as rc
        except ImportError:     # LangGraph is not installed; the rest of the page still works
            return {}
        return rc.for_claim(db, approval_id)

    def claim_page(request: Request, user: dict, approval_id: int, status: int = 200, **values):
        with store.connect(url) as db:
            claim = tracking.get_claim(db, user["cafe_id"], approval_id)
            if not claim:
                raise HTTPException(404, "There is no such approved message.")
            return page(request, "approved.html", user, status, claim=claim, approval=claim.approval,
                        history=tracking.history(db, approval_id), checks=reply_checks(db, approval_id), **values)

    @router.get("/messages/{approval_id}")
    def approved(request: Request, user: User, approval_id: Id):
        return claim_page(request, user, approval_id)

    def record(request: Request, user: dict, approval_id: int, done: str, change: Callable):
        """Run one tracking change, then show the message again with the result."""
        try:
            with store.connect(url) as db:
                change(db, user, approval_id)
        except review.Refused as e:
            return claim_page(request, user, approval_id, 409, error=str(e))
        return go(f"/messages/{approval_id}", done=done)

    @router.post("/messages/{approval_id}/sent")
    def sent(request: Request, user: User, approval_id: Id, sent_on: Annotated[date, Form()], ticket: Text = ""):
        return record(request, user, approval_id, "sent",
                      lambda *who: tracking.mark_sent(*who, sent_on, ticket, today()))

    @router.post("/messages/{approval_id}/not-sent")
    def not_sent(request: Request, user: User, approval_id: Id):
        return record(request, user, approval_id, "not-sent", tracking.undo_sent)

    @router.post("/messages/{approval_id}/ticket")
    def ticket(request: Request, user: User, approval_id: Id, ticket: Text = ""):
        return record(request, user, approval_id, "ticket", lambda *who: tracking.set_ticket(*who, ticket))

    @router.post("/messages/{approval_id}/followed-up")
    def followed_up(request: Request, user: User, approval_id: Id):
        return record(request, user, approval_id, "followed-up", lambda *who: tracking.followed_up(*who, today()))

    @router.post("/messages/{approval_id}/reply")
    def reply(request: Request, user: User, approval_id: Id, case: Annotated[list[int], Form()],
              agreed: Annotated[list[str], Form()], note: Annotated[list[str], Form()]):
        if not len(case) == len(agreed) == len(note):
            raise HTTPException(400, "The form was incomplete. Go back and try again.")
        replies = dict(zip(case, zip(agreed, note)))
        return record(request, user, approval_id, "reply", lambda *who: tracking.save_replies(*who, replies, today()))

    @router.post("/messages/{approval_id}/received")
    def received(request: Request, user: User, approval_id: Id, amount: Text, received_on: Annotated[date, Form()],
                 reference: Text = ""):
        return record(request, user, approval_id, "received",
                      lambda *who: tracking.add_receipt(*who, amount, received_on, reference, today()))

    @router.post("/messages/{approval_id}/received/{receipt_id}/remove")
    def remove_receipt(request: Request, user: User, approval_id: Id, receipt_id: Id):
        return record(request, user, approval_id, "removed", lambda *who: tracking.remove_receipt(*who, receipt_id))

    @router.get("/messages/{approval_id}/text")
    def download(user: User, approval_id: Id):
        return Response(approval(user, approval_id)["text"], media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="message-{approval_id}.txt"'})

    @router.post("/messages/{approval_id}/withdraw")
    def withdraw(request: Request, user: User, approval_id: Id):
        try:
            with store.connect(url) as db:
                payout = review.withdraw(db, user, approval_id)
        except review.Refused as e:
            raise HTTPException(409, str(e)) from None
        return go("/messages/draft", payout=payout, done="withdrawn")

    # --- checking a refusal with the LangGraph investigator ---

    def investigator():
        try:
            from . import reply_checks as rc
        except ImportError:
            raise HTTPException(503, "This needs extra packages. Run: python -m pip install -r requirements.txt") from None
        return rc

    def new_check_page(request: Request, user: dict, approval_id: int, case_id: int, status: int = 200, **values):
        with store.connect(url) as db:
            claim = tracking.get_claim(db, user["cafe_id"], approval_id)
        item = next((i for i in claim.items if i["case_id"] == case_id), None) if claim else None
        if not item:
            raise HTTPException(404, "There is no such item.")
        return page(request, "check_new.html", user, status, item=item, ai_name=ai_name,
                    sample=demo.REPLIES.get(item["case_type"], "") if is_demo else "", **values)

    @router.get("/messages/{approval_id}/check/{case_id}")
    def new_check(request: Request, user: User, approval_id: Id, case_id: Id):
        return new_check_page(request, user, approval_id, case_id)

    @router.post("/messages/{approval_id}/check/{case_id}")
    def start_check(request: Request, user: User, approval_id: Id, case_id: Id, reply: Text = ""):
        rc = investigator()
        try:
            with store.connect(url) as db:
                check_id = rc.start(db, user, approval_id, case_id, reply)
        except review.Refused as e:
            return new_check_page(request, user, approval_id, case_id, 409, error=str(e), reply=reply)
        return run_check(request, user, rc, check_id)

    def check_page(request: Request, user: dict, check_id: int, status: int = 200, **values):
        with store.connect(url) as db:
            check = investigator().get(db, user["cafe_id"], check_id)
        if not check:
            raise HTTPException(404, "There is no such check.")
        return page(request, "check.html", user, status, check=check, ai_name=ai_name, **values)

    def run_check(request: Request, user: dict, rc, check_id: int):
        try:
            ask, _ = connect_agent()
            rc.run(url, user["cafe_id"], check_id, demo.limited(url, user["cafe_id"], ask) if is_demo else ask)
        except (SetupError, review.Refused) as e:
            return check_page(request, user, check_id, 409, error=str(e))
        return go(f"/checks/{check_id}")

    @router.get("/checks/{check_id}")
    def show_check(request: Request, user: User, check_id: Id):
        return check_page(request, user, check_id)

    @router.post("/checks/{check_id}/continue")
    def continue_check(request: Request, user: User, check_id: Id):
        return run_check(request, user, investigator(), check_id)

    @router.post("/checks/{check_id}/answer")
    def answer_check(request: Request, user: User, check_id: Id, text: Text = ""):
        rc = investigator()
        try:
            with store.connect(url) as db:
                rc.answer(db, user, check_id, text)
        except review.Refused as e:
            return check_page(request, user, check_id, 409, error=str(e))
        return run_check(request, user, rc, check_id)

    @router.post("/checks/{check_id}/decide")
    def decide_check(request: Request, user: User, check_id: Id, decision: Text = "", text: Text = ""):
        try:
            with store.connect(url) as db:
                approval_id = investigator().decide(db, user, check_id, decision, text, today())
        except review.Refused as e:
            return check_page(request, user, check_id, 409, error=str(e), text=text)
        return go(f"/messages/{approval_id}", done="accepted" if decision == "ACCEPT" else "challenged")

    @router.post("/checks/{check_id}/discard")
    def discard_check(request: Request, user: User, check_id: Id):
        try:
            with store.connect(url) as db:
                approval_id = investigator().discard(db, user, check_id)
        except review.Refused as e:
            return check_page(request, user, check_id, 409, error=str(e))
        return go(f"/messages/{approval_id}", done="deleted")

    return router
