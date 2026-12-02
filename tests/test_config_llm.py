"""LLM settings: off by default, reuse the PPAPI gateway, explicit values win.
Responsible for: the LLM settings: off by default, reuse of the normalized PPAPI gateway values
and explicit values taking precedence.
Not responsible for: building clients or calling any gateway.
Key exports: none; pytest collects the test functions.
Design and failure semantics: llm_enabled defaults to False so a test or an unauthorized
deployment cannot silently start a chat call; secrets must not appear in repr.
"""

from drama_bot.config import Settings


def test_llm_disabled_by_default_with_model_default():
    settings = Settings()
    assert settings.llm_enabled is False
    assert settings.llm_model == "deepseek-v3"
    assert settings.llm_base_url == "" and settings.llm_api_key is None


def test_llm_reuses_normalized_ppapi_values():
    settings = Settings(
        ppapi_base_url=" https://gw.example/v2/video_generation/ ", ppapi_api_key=" key-1 "
    )
    assert settings.llm_base_url == "https://gw.example"
    assert settings.llm_api_key.get_secret_value() == "key-1"
    assert settings.llm_enabled is False


def test_explicit_llm_values_take_precedence():
    settings = Settings(
        ppapi_base_url="https://gw.example",
        ppapi_api_key="ppapi-key",
        llm_base_url="https://llm.example/",
        llm_api_key=" llm-key ",
        llm_model="other-model",
    )
    assert settings.llm_base_url == "https://llm.example"
    assert settings.llm_api_key.get_secret_value() == "llm-key"
    assert settings.llm_model == "other-model"


def test_llm_env_and_platform_alias(monkeypatch):
    monkeypatch.setenv("PPMODEL_BASE_URL", "https://alias.example/x")
    monkeypatch.setenv("PPMODEL_API_KEY", "alias-key")
    monkeypatch.setenv("DRAMA_LLM_ENABLED", "true")
    settings = Settings()
    assert settings.llm_enabled is True
    assert settings.llm_base_url == "https://alias.example"
    assert settings.llm_api_key.get_secret_value() == "alias-key"
    assert settings.paid_calls_enabled is False


def test_secret_not_in_repr():
    assert "ppapi-key" not in repr(Settings(ppapi_api_key="ppapi-key"))
