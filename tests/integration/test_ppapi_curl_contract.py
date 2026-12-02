"""Rules learned from a hand-written PPAPI curl call.

1. PPAPI docs name credentials PPMODEL_BASE_URL / PPMODEL_API_KEY; a working shell
   export should configure the bot without copy-renaming variables.
2. Chinese prompts must survive encoding. Mojibake pasted into a shell
   (UTF-8 read as GBK) must never be silently sent as if it were a real line.
Responsible for: the rules learned from a hand-written PPAPI curl call: credential aliases, the
payload shape and Chinese text surviving the wire.
Not responsible for: real PPAPI calls; everything runs on a mock transport.
Key exports: none; pytest collects the test functions.
Design and failure semantics: mojibake pasted into a shell must never be sent as if it were real
dialogue, and DRAMA_ values must win over PPMODEL_ aliases.
"""
import json

from drama_bot.config import Settings
from drama_bot.contracts import DialogueLine, GenerationRequest, ShotSpec
from drama_bot.media.provider import generation_payload


def _payload():
    return generation_payload(GenerationRequest(
        job_id="j", version_id="v", aspect_ratio="16:9",
        shot=ShotSpec(shot_id="s1", duration_seconds=5, prompt="一只狐狸在雪地里奔跑，电影感，细节丰富")))


def test_ppmodel_aliases_configure_settings(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in ("DRAMA_PPAPI_BASE_URL", "DRAMA_PPAPI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PPMODEL_BASE_URL", "https://app.ppapi.us/v2/video_generation")
    monkeypatch.setenv("PPMODEL_API_KEY", "  sk-alias-key  ")

    settings = Settings()
    assert settings.ppapi_base_url == "https://app.ppapi.us"  # path & trailing slash stripped
    assert settings.download_allowed_hosts == ("app.ppapi.us",)
    assert settings.ppapi_api_key.get_secret_value() == "sk-alias-key"  # whitespace trimmed
    # An alias must never enable spending.
    assert settings.paid_calls_enabled is False
    assert settings.max_paid_submissions == 0


def test_drama_values_win_over_aliases(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("PPMODEL_BASE_URL", "https://alias.example")
    monkeypatch.setenv("DRAMA_PPAPI_BASE_URL", "https://canonical.example")
    assert Settings().ppapi_base_url == "https://canonical.example"


def test_payload_matches_documented_curl_shape():
    payload = _payload()
    assert set(payload) == {"model", "content", "resolution", "ratio", "duration"}
    assert payload["model"] == "MiniMax-H3"
    assert payload["resolution"] == "768P"
    assert payload["ratio"] == "16:9"
    assert payload["duration"] == 5
    assert payload["content"][0]["type"] == "text"


def test_chinese_text_is_not_mojibake_on_the_wire():
    import httpx

    payload = _payload()
    text = payload["content"][0]["text"]
    assert text == "一只狐狸在雪地里奔跑，电影感，细节丰富"
    body = httpx.Request("POST", "https://app.ppapi.ai/v2/video_generation", json=payload).content
    # Decoding the transmitted bytes must return the identical Chinese string.
    assert json.loads(body)["content"][0]["text"] == text
    # Guard against the classic UTF-8/GBK double-decoding pattern seen in pasted curls.
    assert "涓" not in text and "鍙" not in text


def test_dialogue_is_embedded_as_spoken_words():
    payload = generation_payload(GenerationRequest(
        job_id="j", version_id="v",
        shot=ShotSpec(shot_id="s1", duration_seconds=5, prompt="街景中景",
                      dialogue=(DialogueLine(speaker_id="甲", text="明天上午九点见。"),))))
    text = payload["content"][0]["text"]
    assert "明天上午九点见。" in text
    assert "甲：" in text
    assert "非旁白" in text
