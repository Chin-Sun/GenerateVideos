"""Negative and idempotency cases for the chat HTTP routes and CLI: auth, preview, replay.
Responsible for: negative and idempotency cases of the chat routes and CLI: bad credentials,
draft preview without spend, event replay, pure-JSON stdout.
Not responsible for: the happy path (test_core_chat_api.py) or planner internals.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the CLI stdout must stay one JSON document so scripts can parse
it, and a disabled LLM must never reach the planner; a replayed event_id returns the first
result instead of repeating work.
"""
import json

import pytest
from core_planner_fakes import FakePlanner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from drama_bot.config import Settings
from drama_bot.core import CoreService, build_router
from drama_bot.core import __main__ as cli
from drama_bot.core.models import Budget, Job

GOOD = {"Authorization": "Bearer local-test"}


def http(service, who):
    app = FastAPI()
    app.include_router(build_router(service, Settings(local_api_token="local-test"), who))
    return TestClient(app)


def table_count(service, model):
    with service.sessions() as db:
        return db.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"},
                                     {"Authorization": "local-test"}])
def test_every_chat_route_rejects_bad_credentials(chat_env, headers):
    s, _, who, _ = chat_env
    c = http(s, who)
    assert c.post("/chat", json={"text": "x"}, headers=headers).status_code == 401
    assert c.get("/draft", headers=headers).status_code == 401
    assert c.post("/drafts/confirm", json={}, headers=headers).status_code == 401
    assert table_count(s, Job) == 0


def test_draft_preview_never_creates_jobs_or_spends_budget(chat_env):
    s, _, who, _ = chat_env
    c = http(s, who)
    c.post("/chat", json={"text": "故事"}, headers=GOOD)
    for _ in range(3):
        assert c.get("/draft", headers=GOOD).json()["state"] == "pending_confirmation"
    assert table_count(s, Job) == 0 and table_count(s, Budget) == 0


def test_http_confirm_event_id_replay_returns_same_result(chat_env):
    s, _, who, _ = chat_env
    c = http(s, who)
    c.post("/chat", json={"text": "故事"}, headers=GOOD)
    body = {"event_id": "confirm-1"}
    first = c.post("/drafts/confirm", json=body, headers=GOOD).json()
    second = c.post("/drafts/confirm", json=body, headers=GOOD).json()
    assert first == second and table_count(s, Job) == 4


@pytest.fixture
def cli_service(tmp_path, monkeypatch):
    db = f"sqlite:///{tmp_path / 'c.sqlite'}"
    for key, value in {"DRAMA_DATABASE_URL": db, "DRAMA_ASSET_ROOT": str(tmp_path / "a"),
                       "DRAMA_ALLOWED_USER_IDS": '["u"]', "DRAMA_ALLOWED_TENANT_IDS": '["t"]',
                       "DRAMA_LLM_ENABLED": "true"}.items():
        monkeypatch.setenv(key, value)
    return CoreService(db, ["u"], ["t"], tmp_path / "a")


def test_cli_stdout_is_pure_json_and_confirm_replays(cli_service, capsys):
    base = ["--tenant", "t", "--user", "u", "--chat", "c"]
    assert cli.main(["chat", *base, "--text", "故事"], planner=FakePlanner()) == 0
    json.loads(capsys.readouterr().out)  # raises if logs leaked into stdout
    assert cli.main(["confirm", *base, "--event-id", "e1"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert cli.main(["confirm", *base, "--event-id", "e1"]) == 0
    assert json.loads(capsys.readouterr().out) == first
    assert table_count(cli_service, Job) == 4


def test_cli_disabled_llm_never_calls_planner(cli_service, capsys, monkeypatch):
    monkeypatch.setenv("DRAMA_LLM_ENABLED", "false")
    planner = FakePlanner()
    base = ["--tenant", "t", "--user", "u", "--chat", "c"]
    assert cli.main(["chat", *base, "--text", "故事"], planner=planner) == 0
    assert json.loads(capsys.readouterr().out)["action"] == "rejected"
    assert planner.calls == [] and table_count(cli_service, Job) == 0
