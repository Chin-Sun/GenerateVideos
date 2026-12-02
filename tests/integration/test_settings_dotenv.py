"""Settings must actually read the local .env used by the trial procedure.
Responsible for: proving Settings reads the local .env used by the trial procedure and that
environment variables win.
Not responsible for: credential handling beyond loading.
Key exports: none; pytest collects the test functions.
Design and failure semantics: this module opts back into .env loading on purpose (the global
fixture disables it), and reading a file must never switch paid calls on.
"""
import pytest

from drama_bot.config import Settings


@pytest.fixture(autouse=True)
def allow_dotenv(monkeypatch):
    # This module exists to prove .env loading works, so opt back in.
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")


def test_dotenv_is_loaded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "DRAMA_PPAPI_BASE_URL=https://dotenv.example\n"
        "DRAMA_PAID_AUTHORIZATION_ID=from-dotenv\n"
        "DRAMA_MAX_PAID_SUBMISSIONS=2\n"
        "DRAMA_ALLOWED_USER_IDS=[\"u1\"]\n"
    )
    monkeypatch.delenv("DRAMA_PPAPI_BASE_URL", raising=False)
    settings = Settings()
    assert settings.ppapi_base_url == "https://dotenv.example"
    assert settings.paid_authorization_id == "from-dotenv"
    assert settings.max_paid_submissions == 2
    assert settings.allowed_user_ids == ("u1",)
    # Reading a file must not switch paid calls on by itself.
    assert settings.paid_calls_enabled is False


def test_environment_overrides_dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("DRAMA_PPAPI_BASE_URL=https://dotenv.example\n")
    monkeypatch.setenv("DRAMA_PPAPI_BASE_URL", "https://env.example")
    assert Settings().ppapi_base_url == "https://env.example"
