"""LLMClient: request contract, parsing tolerance, fail-closed and secret scrubbing.
Responsible for: the LLMClient contract: request shape, tolerance of fenced or prose-wrapped
JSON, fail-closed behaviour when disabled or unconfigured, and secret scrubbing.
Not responsible for: prompt content or guardrails (test_screenwriter.py, test_guards.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: a disabled or unconfigured client must raise before any request
exists, and no error text may contain the key; the gateway mock counts requests to prove it.
"""

import httpx
import pytest
from planner_fakes import SECRET, Gateway, chat_response, make_client
from pydantic import BaseModel, ConfigDict, SecretStr

from drama_bot.config import Settings
from drama_bot.contracts import UnsupportedCapability
from drama_bot.planner.client import LLMClient, strip_fences
from drama_bot.planner.errors import LLMRequestError, LLMResponseError

MSGS = [{"role": "user", "content": "hi"}]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int
    word: str


def ask(client):
    return client.complete_json(MSGS, Answer, schema_name="answer")


def test_request_contract():
    gw = Gateway([{"n": 1, "word": "好"}])
    assert ask(make_client(gw)) == Answer(n=1, word="好")
    req = gw.requests[0]
    assert str(req.url) == "https://gw.example.test/v1/chat/completions"
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    body = gw.body()
    assert body["model"] == "deepseek-v3" and body["stream"] is False
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["name"] == "answer"
    assert body["messages"] == MSGS


def test_json_object_mode_embeds_schema_hint():
    gw = Gateway([{"n": 1, "word": "x"}])
    ask(make_client(gw, response_mode="json_object"))
    body = gw.body()
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0]["role"] == "system" and "word" in body["messages"][0]["content"]


def test_schema_rejection_falls_back_once_to_json_object():
    gw = Gateway([httpx.Response(400, text="unsupported response_format"), {"n": 2, "word": "y"}])
    assert ask(make_client(gw)).n == 2
    assert [r.headers["authorization"] for r in gw.requests] == [f"Bearer {SECRET}"] * 2
    assert gw.body(1)["response_format"]["type"] == "json_object"


@pytest.mark.parametrize("wrap", ["```json\n{}\n```", "```\n{}\n```", "好的：\n{}\n以上", "  {}  "])
def test_markdown_fence_and_prose_tolerated(wrap):
    gw = Gateway([wrap.format("") if False else wrap.replace("{}", '{"n": 3, "word": "z"}')])
    assert ask(make_client(gw)).n == 3


def test_strip_fences_leaves_plain_json_alone():
    assert strip_fences('{"a": 1}') == '{"a": 1}'


def test_strict_second_validation_rejects_loose_types():
    gw = Gateway([{"n": "7", "word": "z"}])  # string where int is required
    with pytest.raises(LLMResponseError, match="schema validation"):
        ask(make_client(gw))


def test_extra_field_rejected():
    gw = Gateway([{"n": 1, "word": "z", "bonus": True}])
    with pytest.raises(LLMResponseError):
        ask(make_client(gw))


@pytest.mark.parametrize("reply", ["not json at all", "", "[1, 2]"])
def test_unusable_content_raises_response_error(reply):
    with pytest.raises(LLMResponseError):
        ask(make_client(Gateway([reply])))


def test_malformed_envelope_and_truncation():
    with pytest.raises(LLMResponseError, match="choices"):
        ask(make_client(Gateway([httpx.Response(200, json={"oops": 1})])))
    with pytest.raises(LLMResponseError, match="truncated"):
        ask(make_client(Gateway([chat_response('{"n": 1', finish_reason="length")])))


def test_disabled_makes_zero_requests():
    gw = Gateway([{"n": 1, "word": "z"}])
    with pytest.raises(UnsupportedCapability, match="disabled"):
        ask(make_client(gw, enabled=False))
    assert gw.requests == []


@pytest.mark.parametrize("url,key", [("", SECRET), ("https://gw.example.test", None)])
def test_unconfigured_fails_closed_without_request(url, key):
    gw = Gateway([{"n": 1, "word": "z"}])
    client = LLMClient(enabled=True, base_url=url, api_key=SecretStr(key) if key else None,
                       transport=httpx.MockTransport(gw))
    with pytest.raises(UnsupportedCapability):
        ask(client)
    assert gw.requests == []


def test_http_error_is_scrubbed_and_not_retried():
    leaky = httpx.Response(401, text=f"bad key {SECRET} Authorization: Bearer {SECRET}")
    gw = Gateway([leaky])
    with pytest.raises(LLMRequestError) as info:
        ask(make_client(gw))
    assert "401" in str(info.value) and SECRET not in str(info.value)
    assert len(gw.requests) == 1


def test_timeout_and_transport_errors_are_scrubbed():
    for exc, text in [(httpx.ReadTimeout(f"t {SECRET}"), "timed out"),
                      (httpx.ConnectError(f"boom {SECRET}"), "ConnectError")]:
        with pytest.raises(LLMRequestError, match=text) as info:
            ask(make_client(Gateway([exc])))
        assert SECRET not in str(info.value)


def test_secret_in_model_reply_not_echoed_in_error():
    gw = Gateway([f"echo {SECRET} and sk-abcdefghijkl"])
    with pytest.raises(LLMResponseError) as info:
        ask(make_client(gw))
    assert SECRET not in info.value.raw_text and "sk-abcdefghijkl" not in info.value.raw_text


def test_from_settings_reuses_ppapi_values():
    settings = Settings(llm_enabled=True, ppapi_base_url="https://p.example.test/v1/videos",
                        ppapi_api_key=SecretStr(f"  {SECRET} "))
    gw = Gateway([{"n": 1, "word": "z"}])
    ask(LLMClient.from_settings(settings, transport=httpx.MockTransport(gw)))
    assert str(gw.requests[0].url) == "https://p.example.test/v1/chat/completions"
    assert gw.requests[0].headers["authorization"] == f"Bearer {SECRET}"


def test_from_settings_default_is_disabled():
    gw = Gateway([{"n": 1, "word": "z"}])
    with pytest.raises(UnsupportedCapability):
        ask(LLMClient.from_settings(Settings(), transport=httpx.MockTransport(gw)))
    assert gw.requests == []


def test_exact_key_scrubbed_even_without_known_token_shape():
    plain = "gatewaykey0123456789"  # matches neither Bearer nor sk- patterns
    gw = Gateway([httpx.Response(502, text=f"upstream rejected {plain}")])
    client = LLMClient(enabled=True, base_url="https://gw.example.test",
                       api_key=SecretStr(plain), transport=httpx.MockTransport(gw))
    with pytest.raises(LLMRequestError) as info:
        ask(client)
    assert plain not in str(info.value) and "502" in str(info.value)
