"""Trial safety: preflight must fail closed and never submit without explicit confirmation.
Responsible for: trial safety: preflight fails closed and nothing is submitted without the
explicit confirmation flag.
Not responsible for: the run itself (test_trial_run.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: each missing gate is asserted as a named blocker, and the refusal
text goes to stderr while no evidence folder is created.
"""
import json

from drama_bot.config import Settings
from drama_bot.trial import main, preflight


def test_preflight_blocks_with_defaults(monkeypatch):
    for name in ("DRAMA_PPAPI_API_KEY", "DRAMA_PPAPI_BASE_URL", "DRAMA_PAID_CALLS_ENABLED",
                 "DRAMA_PAID_AUTHORIZATION_ID", "DRAMA_MAX_PAID_SUBMISSIONS",
                 "DRAMA_ALLOWED_USER_IDS", "DRAMA_ALLOWED_TENANT_IDS", "DRAMA_LOCAL_TENANT_ID",
                 "DRAMA_LOCAL_USER_ID", "DRAMA_LOCAL_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    checks = preflight(Settings())
    assert checks["ready"] is False
    assert "ppapi_api_key" in checks["blockers"]
    assert "paid_calls_enabled" in checks["blockers"]


def test_trial_refuses_without_confirmation(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DRAMA_PPAPI_API_KEY", raising=False)
    code = main(["--evidence", str(tmp_path / "e")])
    assert code == 2
    assert "未提交" in capsys.readouterr().err
    assert not (tmp_path / "e").exists()


def test_trial_confirmation_still_blocks_on_missing_config(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DRAMA_PPAPI_API_KEY", raising=False)
    code = main(["--confirm-real-spend", "--evidence", str(tmp_path / "e")])
    assert code == 2
    err = capsys.readouterr().err
    assert "拒绝提交" in err
    assert not (tmp_path / "e").exists()


def test_preflight_ready_requires_all_gates(monkeypatch):
    env = {
        "DRAMA_PPAPI_BASE_URL": "https://example.invalid",
        "DRAMA_PPAPI_API_KEY": "not-a-real-key",
        "DRAMA_PAID_CALLS_ENABLED": "true",
        "DRAMA_PAID_AUTHORIZATION_ID": "auth-1",
        "DRAMA_MAX_PAID_SUBMISSIONS": "3",
        "DRAMA_ALLOWED_USER_IDS": '["u1"]',
        "DRAMA_ALLOWED_TENANT_IDS": '["t1"]',
        "DRAMA_LOCAL_TENANT_ID": "t1",
        "DRAMA_LOCAL_USER_ID": "u1",
        "DRAMA_LOCAL_CHAT_ID": "c1",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    checks = preflight(Settings())
    assert checks["ready"] is True, checks
    assert json.loads(json.dumps(checks["download_allowed_hosts"])) == ["example.invalid"]
