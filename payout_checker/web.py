"""Step 6: the web service. Programs use /api with a cafe's access key; the owner's website uses /app, in screens.py."""
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path as FilePath
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Path, Query, Request, Response, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as AnyHTTPException

from . import demo, screens, store
from .excel import MAX_ROWS
from .loader import COLUMNS, DataError, as_csv
from .models import Decision
from .notes import SetupError

WEBSITE = FilePath(__file__).parent.parent / "frontend" / "dist"      # made by: npm run build
MAX_FILE_BYTES = 5_000_000
MAX_UPLOAD_BYTES = 26_000_000     # five files and the form around them


class Case(BaseModel):
    id: int
    case_type: str
    decision: Decision
    amount: Decimal             # sent as text, such as "35.40", so no paise are lost
    explanation: str
    payout_id: str
    week: date | None
    order_id: str
    line_id: str
    deadline: date | None
    note: str
    first_upload_id: int
    last_upload_id: int
    cleared_at: datetime | None


class BodyLimit:
    """Stop reading a request that is too large, whatever length it claimed to be."""

    def __init__(self, app, limit: int, upload_limit: int):
        self.app, self.limit, self.upload_limit = app, limit, upload_limit

    async def __call__(self, scope, receive, send):
        size, limit = 0, self.upload_limit if scope.get("path", "").endswith(("/upload", "/uploads")) else self.limit

        async def counted():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise HTTPException(413, "That is too large.")
            return message
        await self.app(scope, counted, send)


def parse_map(items: list[str]) -> dict[str, str]:
    pairs = [item.partition("=") for item in items if item]
    if any(not theirs or not ours or "\0" in theirs + ours for theirs, _, ours in pairs):
        raise DataError("column_map must look like THEIR_COLUMN=OUR_COLUMN.")
    return {theirs: ours for theirs, _, ours in pairs}


def read_file(name: str, upload: UploadFile, column_map: dict[str, str], max_rows: int = MAX_ROWS) -> bytes:
    """An Excel file is kept as CSV, so it is opened only once."""
    content = upload.file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(413, f"{name} is larger than {MAX_FILE_BYTES // 1_000_000} MB.")
    return as_csv(name, content, COLUMNS[name] + list(column_map), max_rows) if name in COLUMNS else content


def no_ai():
    raise SetupError("No AI service is set up.")


def create_app(database_url: str, connect_ai: Callable = no_ai, ai_name: str = "the AI service",
               today: Callable[[], date] = date.today, connect_agent: Callable = no_ai, is_demo: bool = False,
               website: FilePath = WEBSITE) -> FastAPI:
    @asynccontextmanager
    async def start(_):
        store.migrate(database_url)
        with store.pooled(database_url):
            if is_demo:
                with store.connect(database_url) as db:
                    demo.delete_expired(db)
            yield

    app = FastAPI(title="Cafe payout checker", lifespan=start)
    read = partial(read_file, max_rows=demo.MAX_ROWS) if is_demo else read_file       # stops early on a shared free server
    app.include_router(screens.create_screens(database_url, today, connect_ai, ai_name, connect_agent, read, parse_map, is_demo))
    app.add_middleware(BodyLimit, limit=demo.MAX_BODY,
                       upload_limit=demo.MAX_UPLOAD + demo.MAX_BODY if is_demo else MAX_UPLOAD_BYTES)

    @app.get("/health", include_in_schema=False)
    def health():      # must not touch the database: hosts call this often, and it would never sleep
        return {"ok": True}

    @app.middleware("http")
    async def protect(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/docs"):    # that page loads scripts from another site
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if is_demo:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        # Files in /assets have a new name whenever they change. Nothing else is kept, so Back shows nothing after logging out.
        kept = request.url.path.startswith("/assets/") and response.status_code == 200
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if kept else "no-store"
        return response

    @app.exception_handler(AnyHTTPException)
    async def explain(request: Request, error: AnyHTTPException):
        if request.url.path.startswith("/app/"):
            return JSONResponse({"error": error.detail}, error.status_code)
        return await http_exception_handler(request, error)

    @app.exception_handler(RequestValidationError)
    async def explain_form(request: Request, error: RequestValidationError):
        if request.url.path.startswith("/app/"):
            return JSONResponse({"error": "Something is missing or not valid. Check what you entered and try again."}, 422)
        return await request_validation_exception_handler(request, error)

    def cafe_id(key: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]) -> int:
        with store.connect(database_url) as db:
            found = store.cafe_for_key(db, key.credentials) if key else None
        if found is None:
            raise HTTPException(401, "Missing or wrong access key.", {"WWW-Authenticate": "Bearer"})
        return found

    Cafe = Annotated[int, Depends(cafe_id)]

    @app.post("/api/uploads", status_code=201)
    def upload(cafe: Cafe, response: Response,
               pos_orders: Annotated[UploadFile, File()], payout_report: Annotated[UploadFile, File()],
               bank_statement: Annotated[UploadFile, File()], owner_records: Annotated[UploadFile, File()],
               contract_terms: Annotated[UploadFile, File()],
               column_map: Annotated[list[str], Form(description="THEIR_COLUMN=OUR_COLUMN, for the payout report")] = [],
               as_of: Annotated[date | None, Form(description="Check as of this date")] = None):
        """Check one set of files and save it. The same files sent twice are saved once."""
        sent = (pos_orders, payout_report, bank_statement, owner_records, contract_terms)
        try:
            renamed = parse_map(column_map)
            files = {name: read(name, f, renamed) for name, f in zip(store.FILE_NAMES, sent, strict=True)}
            with store.connect(database_url) as db:
                result = store.save_upload(db, cafe, files, renamed, as_of)
        except DataError as e:
            raise HTTPException(422, str(e).replace("--map ", "column_map=")) from None
        if result["already_saved"]:
            response.status_code = 200
        return result

    @app.get("/api/uploads")
    def uploads(cafe: Cafe):
        with store.connect(database_url) as db:
            return store.list_uploads(db, cafe)

    @app.get("/api/cases", response_model=list[Case])
    def cases(cafe: Cafe, decision: Decision | None = None,
              cleared: Annotated[bool, Query(description="Show cases that a later upload no longer has")] = False):
        with store.connect(database_url) as db:
            return store.list_cases(db, cafe, decision, cleared)

    @app.get("/api/cases/{case_id}", response_model=Case)
    def case(cafe: Cafe, case_id: Annotated[int, Path(ge=1, lt=2**63)]):
        with store.connect(database_url) as db:
            found = store.get_case(db, cafe, case_id)
        if found is None:   # the same answer whether it is missing or another cafe's
            raise HTTPException(404, "No such case.")
        return found

    # --- the website: one page, which then shows every screen ---

    if (website / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=website / "assets"))

    @app.get("/icon.svg", include_in_schema=False)
    def icon():
        return FileResponse(website / "icon.svg")

    @app.get("/{page:path}", include_in_schema=False)
    def index(page: str):
        if page.startswith(("api/", "assets/")):
            raise HTTPException(404, "There is no such address.")
        if not (website / "index.html").exists():
            return PlainTextResponse("The website is not built yet. In the frontend folder run: npm ci, then npm run build", 503)
        return FileResponse(website / "index.html")

    return app
