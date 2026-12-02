"""HTTP and CLI surface of chat / draft / confirm: fixed identity, allow-list, no early jobs.
Responsible for: the HTTP and CLI surface of chat, draft and confirm: fixed identity, allow-list
and no job before confirmation.
Not responsible for: planner behaviour and guardrails (tests/planner) or the conversation state
machine itself (test_core_conversation.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: requests never carry an identity, so a body that tries to name one
must be rejected; an identity outside the allow-list or a foreign draft must be Forbidden and
leak nothing.
"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from drama_bot.config import Settings
from drama_bot.core import CoreService, build_router
from drama_bot.core import __main__ as cli
from drama_bot.core.models import Job

HEADERS = {"Authorization": "Bearer local-test"}


def client_for(service, who):
    app = FastAPI()
    app.include_router(build_router(service, Settings(local_api_token="local-test"), who))
    return TestClient(app)


def jobs(service):
    with service.sessions() as db:
        return db.scalar(select(func.count()).select_from(Job))


def test_chat_draft_confirm_over_http(chat_env):
    s, _, who, _ = chat_env
    c = client_for(s, who)
    proposed = c.post("/chat", json={"text": "写个故事"}, headers=HEADERS)
    assert proposed.status_code == 200 and proposed.json()["action"] == "propose_draft"
    draft = c.get("/draft", headers=HEADERS).json()
    assert draft["state"] == "pending_confirmation" and jobs(s) == 0
    ok = c.post("/drafts/confirm", json={"draft_id": draft["draft_id"]}, headers=HEADERS)
    assert ok.status_code == 200 and ok.json()["action"] == "confirmed" and jobs(s) == 4
    again = c.post("/drafts/confirm", json={"draft_id": draft["draft_id"]}, headers=HEADERS)
    assert again.json()["replayed"] is True and jobs(s) == 4


def test_http_chat_rejects_missing_token_body_identity_and_no_fixed_identity(chat_env):
    s, _, who, _ = chat_env
    c = client_for(s, who)
    assert c.post("/chat", json={"text": "x"}).status_code == 401
    assert c.post("/chat", json={"text": "x", "identity": who.model_dump()},
                  headers=HEADERS).status_code == 422
    assert c.post("/chat", json={"text": ""}, headers=HEADERS).status_code == 422
    assert c.get("/draft", headers=HEADERS).status_code == 422  # no pending draft: ValueError
    app = FastAPI()
    app.include_router(build_router(s, Settings(local_api_token="local-test")))
    assert TestClient(app).post("/chat", json={"text": "x"}, headers=HEADERS).status_code == 403
    assert jobs(s) == 0


def test_http_non_allow_listed_identity_and_foreign_draft_are_forbidden(chat_env):
    s, _, who, _ = chat_env
    draft = client_for(s, who).post("/chat", json={"text": "故事"}, headers=HEADERS).json()
    intruder = client_for(s, who.model_copy(update={"user_id": "nobody"}))
    assert intruder.post("/chat", json={"text": "故事"}, headers=HEADERS).status_code == 403
    other = client_for(s, who.model_copy(update={"user_id": "other"}))
    resp = other.post("/drafts/confirm", json={"draft_id": draft["draft"]["draft_id"]},
                      headers=HEADERS)
    assert resp.status_code == 403 and jobs(s) == 0


def test_http_confirm_without_draft_is_a_rejection_not_a_job(chat_env):
    s, _, who, _ = chat_env
    resp = client_for(s, who).post("/drafts/confirm", json={}, headers=HEADERS)
    assert resp.json()["action"] == "rejected" and jobs(s) == 0


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    db = f"sqlite:///{tmp_path / 'cli.sqlite'}"
    for key, value in {"DRAMA_DATABASE_URL": db, "DRAMA_ASSET_ROOT": str(tmp_path / "a"),
                       "DRAMA_ALLOWED_USER_IDS": '["u"]', "DRAMA_ALLOWED_TENANT_IDS": '["t"]',
                       "DRAMA_LLM_ENABLED": "true"}.items():
        monkeypatch.setenv(key, value)
    return CoreService(db, ["u"], ["t"], tmp_path / "a")


def run_cli(capsys, command, *rest, planner=None):
    """Run the CLI in-process with the fixed test identity; return (exit code, stdout)."""
    code = cli.main([command, "--tenant", "t", "--user", "u", "--chat", "c", *rest],
                    planner=planner)
    return code, capsys.readouterr().out


def test_cli_chat_draft_confirm_flow(cli_env, capsys):
    from core_planner_fakes import FakePlanner

    planner = FakePlanner()
    code, out = run_cli(capsys, "chat", "--text", "写个故事", planner=planner)
    assert code == 0 and json.loads(out)["action"] == "propose_draft" and jobs(cli_env) == 0
    code, out = run_cli(capsys, "draft")
    assert code == 0 and json.loads(out)["state"] == "pending_confirmation"
    code, out = run_cli(capsys, "confirm")
    assert code == 0 and json.loads(out)["action"] == "confirmed" and jobs(cli_env) == 4


def test_cli_without_planner_is_fail_closed_and_blocks_unlisted_user(cli_env, capsys):
    code, out = run_cli(capsys, "chat", "--text", "故事")
    assert code == 0 and json.loads(out)["reasons"] == ["planner_not_configured"]
    code = cli.main(["chat", "--tenant", "t", "--user", "evil", "--chat", "c", "--text", "x"])
    assert code == 1 and json.loads(capsys.readouterr().out)["error"] == "Forbidden"
    with pytest.raises(SystemExit):
        cli.main(["chat", "--tenant", "t", "--user", "u", "--chat", "c"])
    assert jobs(cli_env) == 0
