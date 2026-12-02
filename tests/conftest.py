"""Keep tests hermetic: never read the developer's real .env or credentials.

Responsible for: an autouse fixture that disables .env loading and removes every credential
and DRAMA_ setting from the environment before each test.
Not responsible for: setting fake values (each test does that with monkeypatch.setenv).
Key exports: isolate_local_dotenv, CREDENTIAL_PREFIXES.
Design and failure semantics: Settings knows DRAMA_ and PPMODEL_ names, but production code
also reads PP_API_KEY and FEISHU_* straight from os.environ (runtime, media.provider,
media.feishu), so all of them are cleared; a polluted shell can no longer leak a real key into
a test (audit r2 F-01, regression in tests/test_env_isolation.py). Several safety tests assert
default-deny behaviour; a local .env with paid calls enabled would silently invert them.
"""
import os

import pytest

from drama_bot.config import Settings

CREDENTIAL_PREFIXES = ("DRAMA_", "PPMODEL_", "FEISHU_")


@pytest.fixture(autouse=True)
def isolate_local_dotenv(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    # A developer shell may export real gateway credentials; tests must never inherit them.
    for name in list(os.environ):
        if name.startswith(CREDENTIAL_PREFIXES) or name == "PP_API_KEY":
            monkeypatch.delenv(name, raising=False)
    yield
