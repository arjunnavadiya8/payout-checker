"""Everything the owner's website (frontend/) asks for. Nothing here sends anything to a platform.

GET returns what one screen shows. POST changes something and returns {"go": where to go next, "notice": text},
or an error status with {"error": text}. Money is sent as text, such as "35.40", so no paise are lost.
"""
import io
import json
import zipfile
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi import Path as UrlPath
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from . import accounts, demo, review, store, tracking
from .drafts import TITLES
from .loader import DataError
from .notes import Ask, ServiceError, SetupError

COOKIE = "session"
TITLES = TITLES | {"COMPLAINT_REFUND": "Customer refund"}
DECISIONS = {"DISPUTE": "To claim", "ASK_OWNER": "Needs your answer", "NEEDS_REVIEW": "Needs your answer",
             "NEED_INFO": "Platform to explain", "PENDING": "Not due yet", "ACCEPTED": "Your cafe's mistake",
             "DROPPED": "You chose not to claim"}
GROUPS = {"answer": ("Needs your answer", {"ASK_OWNER", "NEEDS_REVIEW"}), "claim": ("To claim", {"DISPUTE"}),
          "explain": ("Platform to explain", {"NEED_INFO"}), "waiting": ("Not due yet", {"PENDING"}),
          "none": ("Not claiming", {"ACCEPTED", "DROPPED"}), "approved": ("Approved", None), "cleared": ("Cleared", None)}
NO_RECORDS = b"record_type,reference,approved_amount,note\n"      # used when the owner has no notes or ad approvals


def send(content, status: int = 200) -> JSONResponse:
    return JSONResponse(jsonable_encoder(content, custom_encoder={Decimal: str}), status)


def go(path: str, notice: str = "") -> JSONResponse:
    return send({"go": path, "notice": notice})


def pick(row: dict, *names: str) -> dict:
    return {name: row[name] for name in names}


def case_view(c: dict) -> dict:
    return pick(c, "id", "case_type", "decision", "explanation", "payout_id", "order_id", "line_id", "week", "deadline",
                "note", "ai_decision", "quote", "english", "suspicious", "choice", "approval_id", "cleared_at") | {
        "amount": c["amount"], "approved_amount": c["approved_amount"], "title": TITLES.get(c["case_type"], c["case_type"]),
        "status": DECISIONS[c["decision"]], "choices": review.allowed_choices(c)}


def claim_view(c: tracking.Claim) -> dict:
    return {"id": c.approval["id"], "payout_id": c.approval["payout_id"], "state": c.state, "due": c.due,
            "claimed": c.approval["total"], "agreed": c.agreed, "recovered": c.recovered, "owed": c.owed,
            "unanswered": c.unanswered, "items": len(c.items)}


def message_row(m: review.Message) -> dict:
    return {"payout_id": m.payout_id, "items": len(m.cases), "total": m.total, "edited": bool(m.edit), "stale": m.stale}


def same_site(request: Request) -> None:
    """Refuse a request that another website submitted using the owner's login."""
    if request.method == "POST" and urlsplit(request.headers.get("origin", "")).netloc != request.headers.get("host"):
        raise HTTPException(403, "This was not sent from this website. Reload the page and try again.")


def create_screens(url: str, today: Callable[[], date], connect_ai: Callable[[], tuple[Ask, str, int]], ai_name: str,
                   connect_agent: Callable, read_file: Callable[[str, UploadFile, dict[str, str]], bytes],
                   parse_map: Callable[[list[str]], dict[str, str]], is_demo: bool = False) -> APIRouter:
    router = APIRouter(prefix="/app", include_in_schema=False, dependencies=[Depends(same_site)])

    def visitor(request: Request) -> dict | None:
        token = request.cookies.get(COOKIE)
        if not token:
            return None
        with store.connect(url) as db:
            user = accounts.user_for_session(db, token)
        return user and user | {"today": user["demo_today"] or today()}     # a sample copy stays in the sample's month

    def signed_in(user: Annotated[dict | None, Depends(visitor)]) -> dict:
        if not user:
            raise HTTPException(401, "Please log in.")
        return user

    User = Annotated[dict, Depends(signed_in)]
    Text = Annotated[str, Form()]
    Id = Annotated[int, UrlPath(ge=1, lt=2**63)]

    def change(action: Callable):
        """Run one change in a transaction. If the rules refuse it, nothing is saved and the owner is told why."""
        try:
            with store.connect(url) as db:
                return action(db)
        except review.Refused as e:
            raise HTTPException(409, str(e)) from None

    # --- login ---

    @router.get("/me")
    def me(user: Annotated[dict | None, Depends(visitor)]):
        return send({"is_demo": is_demo, "ai_name": ai_name,
                     "user": user and pick(user, "email", "cafe_name", "today") | {"sample": bool(user["demo_today"])}})

    def logged_in(request: Request, token: str, path: str = "/") -> JSONResponse:
        response = go(path)
        response.set_cookie(COOKIE, token, max_age=accounts.SESSION_HOURS * 3600, httponly=True, samesite="lax",
                            secure=is_demo or request.url.scheme == "https")       # the demo is always behind HTTPS
        return response

    if is_demo:
        @router.post("/demo")
        def start_demo(request: Request, old: Annotated[dict | None, Depends(visitor)], own_files: Annotated[bool, Form()] = False):
            try:
                with store.connect(url) as db:
                    if old:
                        demo.end(db, old["cafe_id"])
                    return logged_in(request, demo.start(db, own_files), "/upload" if own_files else "/")
            except demo.Full as e:
                raise HTTPException(503, str(e)) from None

    @router.post("/login")
    def login(request: Request, email: Text = "", password: Text = ""):
        if is_demo:
            raise HTTPException(403, "This is turned off in the demo.")
        with store.connect(url) as db:
            token = accounts.log_in(db, email, password)
        if not token:
            raise HTTPException(400, f"Wrong email or password. After {accounts.MAX_FAILURES} wrong tries, "
                                     f"login pauses for {accounts.LOCK_MINUTES} minutes.")
        return logged_in(request, token)

    @router.post("/logout")
    def logout(request: Request, user: Annotated[dict | None, Depends(visitor)]):
        with store.connect(url) as db:
            if is_demo and user:
                demo.end(db, user["cafe_id"])
            accounts.log_out(db, request.cookies.get(COOKIE, ""))
        response = go("/login")
        response.delete_cookie(COOKIE)
        return response

    # --- overview ---

    @router.get("/overview")
    def overview(user: User):
        with store.connect(url) as db:
            cases = [c for c in store.list_cases(db, user["cafe_id"]) if not c["approval_id"]]
            claims = tracking.list_claims(db, user["cafe_id"])
            return send({
                "found": sum((c["amount"] for c in cases if c["decision"] == "DISPUTE"), Decimal("0.00")),
                "totals": tracking.totals(claims),
                "unread": len(review.notes_to_read(db, user["cafe_id"])),
                "answer": sum(c["decision"] in GROUPS["answer"][1] for c in cases),
                "messages": [message_row(m) for m in review.messages(db, user["cafe_id"], user["today"])],
                "to_send": [claim_view(c) for c in claims if c.state == "send"],
                "to_chase": [claim_view(c) for c in claims if c.state in ("reply", "money") and c.due <= user["today"]],
                "waiting": [claim_view(c) for c in claims if c.state in ("reply", "money") and c.due > user["today"]],
                "uploads": [pick(u, "id", "created_at", "as_of", "orders", "payout_lines")
                            for u in store.list_uploads(db, user["cafe_id"])]})

    @router.post("/read-notes")
    def read_notes(user: User):
        try:
            ask, _, workers = connect_ai()
            ask = demo.limited(url, user["cafe_id"], ask) if is_demo else ask
            count, problem = review.read_notes(url, user["cafe_id"], ask, workers)
        except (SetupError, ServiceError) as e:
            count, problem = 0, str(e)
        except ImportError:
            count, problem = 0, "The AI packages are not installed. Run: python -m pip install -r requirements.txt"
        return send({"notice": f"AI read {count} note{'' if count == 1 else 's'}." if count or not problem else "", "problem": problem})

    # --- upload ---

    @router.get("/upload")
    def upload_page(user: User):
        """The contract used last time, so the owner does not type it again."""
        with store.connect(url) as db:
            last = db.execute("""SELECT f.content FROM uploads u JOIN upload_files f ON f.upload_id = u.id
                                 WHERE u.cafe_id = %s AND f.name = 'contract_terms.json' ORDER BY u.id DESC LIMIT 1""",
                              [user["cafe_id"]]).fetchone()
        return send({"terms": json.loads(last["content"]) if last else None,
                     "max_bytes": demo.MAX_UPLOAD if is_demo else None, "uploads_allowed": demo.MAX_UPLOADS if is_demo else None})

    @router.post("/upload")
    def upload(user: User, pos_orders: Annotated[UploadFile, File()], payout_report: Annotated[UploadFile, File()],
               bank_statement: Annotated[UploadFile, File()], contract_terms: Annotated[UploadFile, File()],
               owner_records: Annotated[UploadFile | None, File()] = None,
               column_map: Annotated[list[str], Form()] = [], as_of: Annotated[date | None, Form()] = None):
        if user["demo_today"]:
            raise HTTPException(409, "This copy holds the sample month. Start an empty copy to check your own files.")
        sent = {"pos_orders.csv": pos_orders, "payout_report.csv": payout_report, "bank_statement.csv": bank_statement,
                "owner_records.csv": owner_records, "contract_terms.json": contract_terms}
        try:
            renamed = parse_map(column_map)
            files = {name: read_file(name, f, renamed) if f else NO_RECORDS for name, f in sent.items()}
            with store.connect(url) as db:
                if is_demo:
                    demo.check_upload(db, user["cafe_id"], files)
                result = store.save_upload(db, user["cafe_id"], files, renamed, as_of or user["today"])
        except DataError as e:
            return send({"error": str(e).split(" If it holds the same data, add: --map ")[0],
                         "missing": getattr(e, "missing", []), "unknown": getattr(e, "unknown", []),
                         "file": getattr(e, "file", "")}, 422)
        if result["already_saved"]:
            return go("/", "These files were already checked for this date, so nothing changed.")
        cleared = f" {result['cleared']} earlier cases no longer appear." if result["cleared"] else ""
        return go("/", f"Files checked. {result['new']} new cases found.{cleared}")

    @router.get("/sample-files.zip")
    def sample_files():
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in demo.sample().items():
                z.writestr(name, content)
        return Response(out.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="sample-files.zip"'})

    # --- cases ---

    @router.get("/cases")
    def cases(user: User):
        with store.connect(url) as db:
            current, cleared = store.list_cases(db, user["cafe_id"]), store.list_cases(db, user["cafe_id"], cleared=True)
        groups = {name: [c for c in current if not c["approval_id"] and c["decision"] in wanted]
                  for name, (_, wanted) in GROUPS.items() if wanted}
        groups |= {"approved": [c for c in current if c["approval_id"]], "cleared": cleared}
        return send([{"name": n, "label": label, "cases": [case_view(c) for c in groups[n]]} for n, (label, _) in GROUPS.items()])

    @router.get("/cases/{case_id}")
    def case(user: User, case_id: Id):
        with store.connect(url) as db:
            found = store.get_case(db, user["cafe_id"], case_id)
            if not found:
                raise HTTPException(404, "There is no such case.")
            return send(case_view(found) | {"history": review.history(db, user["cafe_id"], case_id)})

    @router.post("/cases/{case_id}")
    def answer(user: User, case_id: Id, choice: Text = ""):
        with store.connect(url) as db:
            if not store.get_case(db, user["cafe_id"], case_id):
                raise HTTPException(404, "There is no such case.")
        change(lambda db: review.choose(db, user, case_id, choice))
        return go(f"/cases/{case_id}", "Your answer is saved." if choice else "Your answer is removed.")

    # --- messages ---

    @router.get("/messages")
    def message_list(user: User):
        with store.connect(url) as db:
            return send({"to_check": [message_row(m) for m in review.messages(db, user["cafe_id"], user["today"])],
                         "claims": [claim_view(c) for c in tracking.list_claims(db, user["cafe_id"])]})

    @router.get("/messages/draft")
    def message(user: User, payout: str = ""):
        with store.connect(url) as db:
            m = review.get_message(db, user["cafe_id"], user["today"], payout)
        if not m:
            raise HTTPException(404, "No message is waiting for this payout. It may already be approved or rejected.")
        return send(message_row(m) | {"basis": m.basis, "text": m.text, "draft": m.draft.message, "checks": m.draft.checks,
                                      "warnings": review.text_warnings(m), "cases": [case_view(c) for c in m.cases]})

    @router.post("/messages/draft")
    def change_message(user: User, action: Text, basis: Text, payout: str = "", text: Text = ""):
        cafe, back = user["cafe_id"], "/messages/draft"
        if "\0" in payout + basis:
            raise HTTPException(400, "Unknown action.")
        if action == "save":
            change(lambda db: review.save_edit(db, cafe, payout, review.clean_text(text), basis))
            return go(back, "Your wording is saved. It is not approved yet.")
        if action == "reset":
            change(lambda db: review.discard_edit(db, cafe, payout))
            return go(back, "The message was rebuilt from the cases.")
        if action == "approve":
            number = change(lambda db: review.approve(db, user, user["today"], payout, review.clean_text(text), basis))
            return go(f"/messages/{number}", "Approved. Nothing has been sent: copy the message and send it yourself.")
        if action == "reject":
            change(lambda db: review.reject(db, user, user["today"], payout, basis))
            return go("/messages", "Rejected. Its cases are marked as not claiming.")
        raise HTTPException(400, "Unknown action.")

    def reply_checks(db, approval_id: int) -> dict:
        try:
            from . import reply_checks as rc
        except ImportError:     # LangGraph is not installed; the rest of the page still works
            return {}
        return rc.for_claim(db, approval_id)

    @router.get("/messages/{approval_id}")
    def approved(user: User, approval_id: Id):
        with store.connect(url) as db:
            claim = tracking.get_claim(db, user["cafe_id"], approval_id)
            if not claim:
                raise HTTPException(404, "There is no such approved message.")
            checks = reply_checks(db, approval_id)
            items = [pick(i, "case_id", "order_id", "line_id", "amount", "agreed", "reply_note")
                     | {"title": TITLES.get(i["case_type"], i["case_type"]),
                        "checks": [pick(k, "id", "status", "decision") for k in checks.get(i["case_id"], [])]} for i in claim.items]
            return send(claim_view(claim) | pick(claim.approval, "text", "email", "approved_at", "sent_on", "ticket") | {
                "items": items, "receipts": [pick(r, "id", "amount", "received_on", "reference") for r in claim.receipts],
                "can_undo_sent": bool(claim.approval["sent_on"]) and not claim.receipts and not checks
                                 and claim.unanswered == len(claim.items),
                "history": tracking.history(db, approval_id)})

    def record(user: dict, approval_id: int, notice: str, action: Callable) -> JSONResponse:
        change(lambda db: action(db, user, approval_id))
        return go(f"/messages/{approval_id}", notice)

    @router.post("/messages/{approval_id}/sent")
    def sent(user: User, approval_id: Id, sent_on: Annotated[date, Form()], ticket: Text = ""):
        return record(user, approval_id, "Marked as sent.",
                      lambda *who: tracking.mark_sent(*who, sent_on, ticket, user["today"]))

    @router.post("/messages/{approval_id}/not-sent")
    def not_sent(user: User, approval_id: Id):
        return record(user, approval_id, "Marked as not sent.", tracking.undo_sent)

    @router.post("/messages/{approval_id}/ticket")
    def ticket(user: User, approval_id: Id, ticket: Text = ""):
        return record(user, approval_id, "Ticket number saved.", lambda *who: tracking.set_ticket(*who, ticket))

    @router.post("/messages/{approval_id}/followed-up")
    def followed_up(user: User, approval_id: Id):
        return record(user, approval_id, "Follow-up recorded.", lambda *who: tracking.followed_up(*who, user["today"]))

    @router.post("/messages/{approval_id}/reply")
    def reply(user: User, approval_id: Id, case: Annotated[list[int], Form()],
              agreed: Annotated[list[str], Form()], note: Annotated[list[str], Form()]):
        if not len(case) == len(agreed) == len(note):
            raise HTTPException(400, "The form was incomplete. Reload the page and try again.")
        replies = dict(zip(case, zip(agreed, note)))
        return record(user, approval_id, "The platform's reply is saved.",
                      lambda *who: tracking.save_replies(*who, replies, user["today"]))

    @router.post("/messages/{approval_id}/received")
    def received(user: User, approval_id: Id, amount: Text, received_on: Annotated[date, Form()], reference: Text = ""):
        return record(user, approval_id, "Payment recorded.",
                      lambda *who: tracking.add_receipt(*who, amount, received_on, reference, user["today"]))

    @router.post("/messages/{approval_id}/received/{receipt_id}/remove")
    def remove_receipt(user: User, approval_id: Id, receipt_id: Id):
        return record(user, approval_id, "Payment removed.", lambda *who: tracking.remove_receipt(*who, receipt_id))

    @router.get("/messages/{approval_id}/text")
    def download(user: User, approval_id: Id):
        with store.connect(url) as db:
            found = review.get_approval(db, user["cafe_id"], approval_id)
        if not found:
            raise HTTPException(404, "There is no such approved message.")
        return Response(found["text"], media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="message-{approval_id}.txt"'})

    @router.post("/messages/{approval_id}/withdraw")
    def withdraw(user: User, approval_id: Id):
        payout = change(lambda db: review.withdraw(db, user, approval_id))
        return send({"go": "/messages/draft", "payout": payout, "notice": "Approval withdrawn. You can edit the message again."})

    # --- checking a refusal with the LangGraph investigator ---

    def investigator():
        try:
            from . import reply_checks as rc
        except ImportError:
            raise HTTPException(503, "This needs extra packages. Run: python -m pip install -r requirements.txt") from None
        return rc

    def find_item(user: dict, approval_id: int, case_id: int) -> dict:
        with store.connect(url) as db:
            claim = tracking.get_claim(db, user["cafe_id"], approval_id)
        item = next((i for i in claim.items if i["case_id"] == case_id), None) if claim else None
        if not item:
            raise HTTPException(404, "There is no such item.")
        return item

    @router.get("/messages/{approval_id}/check/{case_id}")
    def new_check(user: User, approval_id: Id, case_id: Id):
        item = find_item(user, approval_id, case_id)
        sample = demo.REPLIES.get(item["case_type"], "") if user["demo_today"] else ""
        return send(pick(item, "case_id", "order_id", "line_id", "amount") | {
            "title": TITLES.get(item["case_type"], item["case_type"]), "reply": item["reply_note"] or sample,
            "is_sample": bool(sample and not item["reply_note"])})

    def run_check(user: dict, rc, check_id: int) -> JSONResponse:
        try:
            ask, _ = connect_agent()
            rc.run(url, user["cafe_id"], check_id, demo.limited(url, user["cafe_id"], ask) if is_demo else ask)
        except (SetupError, review.Refused) as e:       # the check itself is saved, so the owner can continue it
            return send({"go": f"/checks/{check_id}", "error": str(e)}, 409)
        return go(f"/checks/{check_id}")

    @router.post("/messages/{approval_id}/check/{case_id}")
    def start_check(user: User, approval_id: Id, case_id: Id, reply: Text = ""):
        rc = investigator()
        find_item(user, approval_id, case_id)
        return run_check(user, rc, change(lambda db: rc.start(db, user, approval_id, case_id, reply)))

    def find_check(user: dict, check_id: int) -> dict:
        with store.connect(url) as db:
            check = investigator().get(db, user["cafe_id"], check_id)
        if not check:
            raise HTTPException(404, "There is no such check.")
        return check

    @router.get("/checks/{check_id}")
    def show_check(user: User, check_id: Id):
        check = find_check(user, check_id)
        return send(pick(check, "id", "approval_id", "case_id", "status", "decision", "question", "problem", "reply", "result",
                         "evidence", "steps", "message", "amount", "ai_decision"))

    @router.post("/checks/{check_id}/continue")
    def continue_check(user: User, check_id: Id):
        find_check(user, check_id)
        return run_check(user, investigator(), check_id)

    @router.post("/checks/{check_id}/answer")
    def answer_check(user: User, check_id: Id, text: Text = ""):
        find_check(user, check_id)
        change(lambda db: investigator().answer(db, user, check_id, text))
        return run_check(user, investigator(), check_id)

    @router.post("/checks/{check_id}/decide")
    def decide_check(user: User, check_id: Id, decision: Text = "", text: Text = ""):
        find_check(user, check_id)
        number = change(lambda db: investigator().decide(db, user, check_id, decision, text, user["today"]))
        return go(f"/messages/{number}", "Refusal accepted." if decision == "ACCEPT"
                  else "Challenge recorded. This item is waiting for a reply again.")

    @router.post("/checks/{check_id}/discard")
    def discard_check(user: User, check_id: Id):
        find_check(user, check_id)
        return go(f"/messages/{change(lambda db: investigator().discard(db, user, check_id))}", "Check deleted.")

    @router.api_route("/{anything:path}", methods=["GET", "POST"])
    def unknown(anything: str):
        raise HTTPException(404, "There is no such page.")

    return router
