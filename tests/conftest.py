"""Shared by the web tests: a real, temporary PostgreSQL server and a stand-in AI."""
import socket
from datetime import date

import pytest
from fastapi.testclient import TestClient

import manage
from payout_checker import accounts
from payout_checker.web import create_app


accounts.COST = dict(n=16, r=8, p=1)     # the real cost is slow on purpose; test_real_password_cost checks it
accounts.NOBODY = accounts.hash_password("nobody")


class StandInAI:
    """Tests set `answer` to decide what the AI says, and read `prompts` to see what it was sent."""

    def connect(self):
        return self.ask, "stand-in", 2

    def ask(self, instructions, prompt, schema):
        self.prompts.append(prompt)
        return self.answer(prompt)


@pytest.fixture(scope="session")
def ai():
    return StandInAI()


@pytest.fixture(scope="session")
def url(tmp_path_factory):
    if not manage.tool("initdb"):
        pytest.skip("PostgreSQL is not installed")
    home = tmp_path_factory.mktemp("db")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    yield manage.start_db(home, port, "-c fsync=off")    # faster; only safe for throwaway data
    manage.stop_db(home)


@pytest.fixture(scope="session")
def agent():
    """Tests set `script`, which stands in for the investigator's AI."""
    class Agent:
        script = None
    return Agent()


@pytest.fixture(scope="session")
def client(url, ai, agent):
    with TestClient(create_app(url, ai.connect, "Test AI", lambda: date(2026, 12, 3),
                               lambda: (agent.script, "stand-in")), follow_redirects=False) as c:
        yield c
