"""Saving uploads and cases, tested through the web service on a real, temporary PostgreSQL server."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from pathlib import Path

import psycopg
import pytest

import manage
from payout_checker import store
from payout_checker.checks import run_checks
from payout_checker.excel import OLD_EXCEL
from payout_checker.loader import COLUMNS, load
from payout_checker.web import MAX_FILE_BYTES
from tests.test_excel import from_csv

DATA = Path(__file__).parent.parent / "data"
DEV = {name: (DATA / "dev" / name).read_bytes() for name in store.FILE_NAMES}
HOLDOUT = {name: (DATA / "holdout" / name).read_bytes() for name in store.FILE_NAMES}


class Cafe:
    def __init__(self, client, url):
        self.client = client
        with store.connect(url) as db:
            self.key = store.add_cafe(db, "Test Cafe")
        self.headers = {"Authorization": f"Bearer {self.key}"}

    def send(self, files=DEV, **form):
        parts = {name.split(".")[0]: (name, content) for name, content in files.items()}
        return self.client.post("/api/uploads", files=parts, data=form, headers=self.headers)

    def get(self, path, **params):
        return self.client.get(path, params=params, headers=self.headers)

    def cases(self, **params):
        return self.get("/api/cases", **params).json()


@pytest.fixture
def new_cafe(client, url):
    return lambda: Cafe(client, url)


@pytest.fixture
def cafe(new_cafe):
    return new_cafe()


def changed(name, old, new, files=DEV):
    assert old.encode() in files[name]
    return files | {name: files[name].replace(old.encode(), new.encode(), 1)}


def without(name, text, files=DEV):
    """The same files with every row holding `text` removed."""
    rows = files[name].splitlines(keepends=True)
    kept = [r for r in rows if text.encode() not in r]
    assert len(kept) < len(rows)
    return files | {name: b"".join(kept)}


def test_saved_cases_equal_the_checker_findings(cafe, url):
    r = cafe.send()
    assert r.status_code == 201
    assert {k: r.json()[k] for k in ("already_saved", "cases_found", "new", "cleared")} == {
        "already_saved": False, "cases_found": 34, "new": 34, "cleared": 0}
    with store.connect(url) as db:
        saved = store.list_cases(db, store.cafe_for_key(db, cafe.key))
        kept = {f["name"]: bytes(f["content"]) for f in db.execute(
            "SELECT name, content FROM upload_files WHERE upload_id = %s", [r.json()["upload_id"]])}
    fields = ("case_type", "decision", "amount", "explanation", "payout_id", "week", "order_id", "line_id", "deadline", "note")
    assert {tuple(c[f] for f in fields) for c in saved} == {
        tuple(getattr(x, f) for f in fields) for x in run_checks(load(DATA / "dev"))}
    assert kept == DEV
    [upload] = cafe.get("/api/uploads").json()
    assert (upload["as_of"], upload["orders"], upload["payout_lines"]) == ("2026-12-03", 500, len(load(DATA / "dev").lines))


def test_amounts_are_exact_text_and_deadlines_come_first(cafe):
    cafe.send()
    cases = cafe.cases()
    assert all(isinstance(c["amount"], str) for c in cases)
    deadlines = [c["deadline"] or "9999" for c in cases]
    assert deadlines == sorted(deadlines)
    disputes = cafe.cases(decision="DISPUTE")
    assert sum(D(c["amount"]) for c in disputes) == D("3771.79")
    assert cafe.get("/api/cases", decision="NONSENSE").status_code == 422


def test_same_files_twice_are_saved_once(cafe):
    first = cafe.send().json()
    again = cafe.send()
    assert again.status_code == 200
    assert again.json() == {"upload_id": first["upload_id"], "already_saved": True, "cases_found": 34, "new": 0, "cleared": 0}
    assert len(cafe.get("/api/uploads").json()) == 1 and len(cafe.cases()) == 34


def test_same_files_sent_at_the_same_moment_are_saved_once(cafe):
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: cafe.send(), range(4)))
    assert codes == [200, 200, 200, 201]
    assert len(cafe.get("/api/uploads").json()) == 1 and len(cafe.cases()) == 34


def test_corrected_files_update_clear_and_reopen_cases(cafe):
    cafe.send()
    target = next(c for c in cafe.cases() if c["case_type"] == "UNEXPLAINED_DEDUCTION")
    fixed = cafe.send(without("payout_report.csv", target["line_id"] + ",")).json()
    assert fixed["cleared"] >= 1
    assert target["id"] in [c["id"] for c in cafe.cases(cleared=True)]
    assert target["id"] not in [c["id"] for c in cafe.cases()]

    row = next(r for r in DEV["payout_report.csv"].decode().splitlines() if r.startswith(target["line_id"] + ","))
    cafe.send(changed("payout_report.csv", row, row.replace(target["amount"], "9.00")))     # back, with a new amount
    [back] = [c for c in cafe.cases() if c["id"] == target["id"]]
    assert back["amount"] == "9.00" and back["cleared_at"] is None
    assert back["first_upload_id"] == target["first_upload_id"] < back["last_upload_id"]


def test_another_month_leaves_earlier_cases_open(cafe):
    cafe.send()
    # Both sample months cover the same dates, so their unpaid week is the same case.
    before = {c["id"] for c in cafe.cases() if c["payout_id"]}
    result = cafe.send(HOLDOUT).json()
    assert before <= {c["id"] for c in cafe.cases()}
    assert result["new"] == 33      # the shared unpaid week is one case, not two


def test_week_not_due_becomes_missing_report(cafe):
    cafe.send()
    [waiting] = cafe.cases(decision="PENDING")
    assert waiting["week"] == "2026-11-29"
    assert cafe.send(as_of="2026-12-10").status_code == 201
    assert cafe.cases(decision="PENDING") == []
    assert [c["id"] for c in cafe.cases(cleared=True)] == [waiting["id"]]
    [missing] = [c for c in cafe.cases() if c["case_type"] == "PAYOUT_REPORT_MISSING"]
    assert missing["week"] == "2026-11-29"


def test_a_cafe_sees_only_its_own_data(new_cafe):
    owner, other = new_cafe(), new_cafe()
    owner.send()
    case = owner.cases()[0]
    assert owner.get(f"/api/cases/{case['id']}").json() == case
    assert other.get(f"/api/cases/{case['id']}").status_code == 404
    assert other.cases() == [] and other.cases(cleared=True) == [] and other.get("/api/uploads").json() == []
    assert other.send().json()["new"] == 34     # the same files are new for this cafe
    assert owner.get(f"/api/cases/{case['id']}").json() == case


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic abc"}])
@pytest.mark.parametrize("method, path", [("GET", "/api/uploads"), ("GET", "/api/cases"), ("GET", "/api/cases/1"), ("POST", "/api/uploads")])
def test_key_is_required(client, headers, method, path):
    assert client.request(method, path, headers=headers).status_code == 401


def test_key_is_not_stored(cafe, url):
    with store.connect(url) as db:
        assert cafe.key not in str(db.execute("SELECT * FROM cafes").fetchall())


def test_renamed_column(cafe):
    files = DEV | {"payout_report.csv": (DATA / "broken" / "payout_report_renamed_column.csv").read_bytes()}
    r = cafe.send(files)
    assert r.status_code == 422 and "column_map=comm_amt=commission" in r.json()["detail"]
    assert cafe.send(files, column_map="comm_amt=commission").json()["cases_found"] == 34
    assert cafe.send(column_map="nonsense").status_code == 422
    assert cafe.send(column_map="", as_of="").status_code == 201      # the /docs page sends blanks


@pytest.mark.parametrize("name, content, message", [
    ("payout_report.csv", b"", "empty"),
    ("payout_report.csv", b"\xff\xfe\x00", "UTF-8"),
    ("owner_records.csv", b"record_type,reference,approved_amount,note\nCOMPLAINT_NOTE,C1,,a\0b\n", "unreadable"),
    ("owner_records.csv", b"record_type,reference,approved_amount,note\nCOMPLAINT_NOTE,C1,," + b"a" * 200_000 + b"\n", "not a readable"),
    ("contract_terms.json", b"[]", "not valid"),
    ("contract_terms.json", DEV["contract_terms.json"].replace(b'"0.22"', b'"1e40"'), "too large"),
])
def test_bad_file_is_explained_and_nothing_is_saved(cafe, name, content, message):
    r = cafe.send(DEV | {name: content})
    assert r.status_code == 422 and message in r.json()["detail"]
    assert cafe.get("/api/uploads").json() == [] and cafe.cases() == []


def test_missing_and_oversized_files(cafe):
    assert cafe.send({k: v for k, v in DEV.items() if k != "bank_statement.csv"}).status_code == 422
    assert cafe.send(DEV | {"pos_orders.csv": b"x" * (MAX_FILE_BYTES + 1)}).status_code == 413
    assert cafe.get("/api/uploads").json() == []


def test_excel_files_give_the_same_cases(new_cafe):
    in_excel = {n: from_csv(b) if n in COLUMNS else b for n, b in DEV.items()}
    one, two = new_cafe(), new_cafe()
    assert one.send().status_code == two.send(in_excel).status_code == 201
    plain = lambda c: [{k: v for k, v in case.items() if "id" not in k or k.startswith(("order", "line", "payout"))} for case in c.cases()]
    assert plain(one) == plain(two) and len(plain(one)) == 34
    assert two.send(in_excel).json()["already_saved"]
    old = two.send(DEV | {"bank_statement.csv": OLD_EXCEL + b"..."})
    assert old.status_code == 422 and "old Excel file" in old.json()["detail"]


def test_failure_part_way_saves_nothing(cafe, url, monkeypatch):
    real = store.run_checks
    monkeypatch.setattr(store, "run_checks", lambda data: [
        *real(data)[:-1], store.Finding("BAD", "DISPUTE", D(-1), "")])   # the database refuses a negative amount
    with pytest.raises(psycopg.errors.CheckViolation):
        cafe.send()
    assert cafe.get("/api/uploads").json() == [] and cafe.cases() == []


def test_database_refuses_a_case_pointing_at_another_cafes_upload(new_cafe, url):
    owner, other = new_cafe(), new_cafe()
    owner.send()
    theirs = other.send().json()["upload_id"]
    with pytest.raises(psycopg.errors.ForeignKeyViolation), store.connect(url) as db:
        db.execute("UPDATE cases SET last_upload_id = %s WHERE id = %s", [theirs, owner.cases()[0]["id"]])


def test_migrate_twice_is_safe(client, cafe, url):
    cafe.send()
    store.migrate(url)
    assert len(cafe.cases()) == 34


def test_address_from_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "LOCAL", tmp_path / ".localdb")
    with pytest.raises(SystemExit, match="start-db"):
        manage.database_url()
    (tmp_path / ".env").write_text("DATABASE_URL=postgresql://mine")
    assert manage.database_url() == "postgresql://mine"
