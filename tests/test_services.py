"""The Google and Groq SDKs, the --ai command and the accuracy script.

Nothing here calls a real AI: the SDKs talk to a small server on this computer.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from evaluate_notes import evaluate
from payout_checker import gemini as gemini_module
from payout_checker.__main__ import main
from payout_checker.ai import connect, cost_text, read_settings
from payout_checker.gemini import Gemini
from payout_checker.groq_ai import GroqAI
from payout_checker.notes import Reply, ServiceError, SetupError, review_notes
from tests.test_notes import FakeAI, answer, finding


# --- the whole command and the accuracy script, with a stand-in AI

def simple_ai(instructions, prompt, schema):
    """Understands only the word 'rider'."""
    note = json.loads(prompt.removeprefix("Note:\n"))
    return Reply(answer("DELIVERY" if "rider" in note.lower() else "RESTAURANT", note), 100, 10)


def test_command_with_ai(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(gemini_module, "Gemini", lambda key, model: simple_ai)
    command = ["data/dev", "--ai", "--out", str(tmp_path / "findings.csv")]
    assert main(command) == 0
    first = capsys.readouterr().out
    assert "14 requests, 0 saved answers reused, 1540 tokens, about $0.0008" in first
    assert "Cafe's own mistake" in first and "Read the complaint note" not in first
    assert main(command) == 0
    assert "0 requests, 14 saved answers reused" in capsys.readouterr().out


def test_accuracy_script_counts_mistakes():
    result = evaluate("dev", simple_ai, "", runs=2)
    assert result["scores"] == [12, 12]     # wrong only on the two unclear notes
    assert [(want, got) for _, want, got in result["wrong"]] == [("ASK_OWNER", {"ACCEPTED": 2})] * 2


def test_accuracy_script_does_not_score_an_outage():
    result = evaluate("dev", FakeAI(ServiceError("busy")), "", runs=2)
    assert (result["scores"], result["problem"]) == ([], "busy")


# --- the real SDKs, talking to a small server on this computer

@pytest.fixture(scope="module")
def shared():
    """One server and one client for every test here, because creating a client is slow."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.server.requests.append((body, self.headers.get("x-goog-api-key") or self.headers.get("authorization")))
            status = self.server.statuses.pop(0) if self.server.statuses else 200
            data = {"error": {"code": self.server.code or status, "message": "no"}} if status != 200 else {
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": answer()}}],
                "id": "1", "status": "completed", "steps": [{"type": "model_output", "content": [{"type": "text", "text": answer()}]}],
                "usage": {"total_input_tokens": 90, "total_output_tokens": 20, "total_thought_tokens": 5,
                          "prompt_tokens": 80, "completion_tokens": 30, "total_tokens": 110}}
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("retry-after-ms", "1")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, args=[0.01], daemon=True).start()
    yield s, {
        "gemini": Gemini("test-key", "test-model", f"http://127.0.0.1:{s.server_port}", 5, 0.01),
        "groq": GroqAI("test-key", "test-model", f"http://127.0.0.1:{s.server_port}", 5, 3)}
    s.shutdown()
    s.server_close()


@pytest.fixture
def server(shared):
    shared[0].requests, shared[0].statuses, shared[0].code = [], [], None
    return shared[0]


@pytest.fixture
def gemini(shared):
    return shared[1]["gemini"]


@pytest.fixture(params=["gemini", "groq"])
def service(request, shared):
    return shared[1][request.param]


def test_request_and_reply_through_the_sdk(server, gemini):
    [f], usage = review_notes([finding()], gemini)
    assert (f.decision, usage.input_tokens, usage.output_tokens) == ("DISPUTE", 90, 25)
    [(body, key)] = server.requests
    assert key == "test-key" and body["store"] is False and body["model"] == "test-model"
    assert set(body["response_format"]["schema"]["properties"]) == {"fault", "quote", "contains_instructions"}
    assert "50" not in body["input"]    # the amount is never sent


def test_groq_request_and_reply(server, shared):
    [f], usage = review_notes([finding()], shared[1]["groq"])
    assert (f.decision, usage.input_tokens, usage.output_tokens) == ("DISPUTE", 80, 30)
    [(body, key)] = server.requests
    wanted = body["response_format"]["json_schema"]
    assert key == "Bearer test-key" and wanted["strict"] is True and wanted["schema"]["additionalProperties"] is False
    assert "50" not in body["messages"][1]["content"]


def test_groq_badly_formed_answer_is_not_a_wrong_key(server, shared):
    server.statuses, server.code = [400, 400], "json_validate_failed"
    [f], usage = review_notes([finding()], shared[1]["groq"])
    assert (f.decision, usage.requests, usage.problem) == ("NEEDS_REVIEW", 2, "")


def test_busy_service_is_retried(server, service):
    server.statuses = [503, 429]
    assert review_notes([finding()], service)[0][0].decision == "DISPUTE"
    assert len(server.requests) == 3


@pytest.mark.parametrize("status, error, attempts", [(401, SetupError, 1), (404, SetupError, 1), (429, ServiceError, 4), (500, ServiceError, 4)])
def test_errors_are_sorted_into_ours(server, service, status, error, attempts):
    server.statuses = [status] * 10
    with pytest.raises(error):
        service("", "", {})
    assert len(server.requests) == attempts


def test_unreachable_service():
    with pytest.raises(ServiceError):
        Gemini("k", "m", "http://127.0.0.1:9", 0.3, 0.01)("", "", {})


def test_settings(tmp_path, monkeypatch):
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    with pytest.raises(SetupError, match="No gemini key"):
        read_settings("gemini", env)
    env.write_text("# GEMINI_API_KEY=old\nGEMINI_API_KEY = 'abc'\nGROQ_API_KEY=xyz\nGROQ_MODEL=other\n")
    assert read_settings("gemini", env) == ("abc", "gemini-3.5-flash-lite")
    assert read_settings("groq", env) == ("xyz", "other")
    ask, model, workers = connect("groq", env)
    assert (type(ask), model, workers) == (GroqAI, "other", 1)
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")
    assert read_settings("gemini", env)[0] == "from-environment"


def test_cost():
    assert cost_text("gemini-3.5-flash-lite", 1_000_000, 1_000_000) == "2000000 tokens, about $2.8000 at paid prices"
    assert cost_text("another-model", 1, 1) == "2 tokens"
