"""Keep tests hermetic: never read the developer's real .env or credentials.

Several safety tests assert default-deny behaviour. If they picked up a local
.env with paid calls enabled, those assertions would silently invert.
"""
import pytest

from drama_bot.config import Settings


@pytest.fixture(autouse=True)
def isolate_local_dotenv(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    yield
