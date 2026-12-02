"""deepseek-v3 chat client for the PPAPI gateway.

Responsible for: POST {llm_base_url}/v1/chat/completions with Bearer auth, structured
output (json_schema or json_object), markdown-fence tolerant parsing, strict pydantic
re-validation and secret scrubbing of every error message.
Not responsible for: prompts, retries with feedback, guardrails or any video generation.
Key exports: LLMClient.
Design and failure semantics: fail-closed. With `enabled=False`, or a missing base URL or
key, `complete_json` raises UnsupportedCapability before any socket is opened, because
guessing a default endpoint could send a key to the wrong host. Network, timeout and HTTP
errors raise LLMRequestError and are never retried here (the call may be billed). Unusable
content raises LLMResponseError. Redirects are not followed so the Bearer header cannot
leak to another host. Logs carry sizes and timings only, never prompts or keys.
"""

from __future__ import annotations

import json
import re
import time
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from drama_bot.config import Settings
from drama_bot.contracts import UnsupportedCapability
from drama_bot.observability import log
from drama_bot.planner.errors import LLMRequestError, LLMResponseError

ResponseMode = Literal["json_schema", "json_object"]
ModelT = TypeVar("ModelT", bound=BaseModel)

CHAT_PATH = "/v1/chat/completions"
DEFAULT_TIMEOUT_S = 90.0  # Chosen: a 60 s script is ~2k output tokens; not measured.
DEFAULT_MAX_TOKENS = 4096
DEFAULT_TEMPERATURE = 0.7
_RAW_SNIPPET_CHARS = 1500  # Enough to echo a failed reply back as retry feedback.
_ERROR_SNIPPET_CHARS = 200
_FENCE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)
_BEARER_RE = re.compile(r"(Bearer\s+)\S+", re.IGNORECASE)
_SK_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


class LLMClient:
    """Stateless chat client; each call opens and closes its own httpx connection."""

    def __init__(
        self,
        *,
        enabled: bool,
        base_url: str,
        api_key: SecretStr | None,
        model: str = "deepseek-v3",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        response_mode: ResponseMode = "json_schema",
        fallback_to_json_object: bool = True,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = DEFAULT_TEMPERATURE,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._enabled = enabled
        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout_s = timeout_s
        self._mode: ResponseMode = response_mode
        self._fallback = fallback_to_json_object
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._transport = transport  # Tests inject httpx.MockTransport; production leaves None.

    @classmethod
    def from_settings(
        cls, settings: Settings, *, transport: httpx.BaseTransport | None = None, **kwargs
    ) -> LLMClient:
        """Build from Settings; reuses the PPAPI gateway values resolved by config."""
        return cls(
            enabled=settings.llm_enabled,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            transport=transport,
            **kwargs,
        )

    def complete_json(
        self, messages: list[dict[str, str]], model_cls: type[ModelT], *, schema_name: str
    ) -> ModelT:
        """Send one chat request and return the reply validated against `model_cls`.

        Raises UnsupportedCapability (disabled / unconfigured, zero network), LLMRequestError
        (transport or HTTP failure), LLMResponseError (unusable content).
        """
        key = self._require_ready()
        mode = self._mode
        started = time.monotonic()
        try:
            body = self._post(key, self._payload(messages, model_cls, schema_name, mode))
        except _SchemaModeRejected:
            log("warn", "planner", "llm.mode_fallback", from_mode=mode, to_mode="json_object")
            mode = "json_object"
            body = self._post(key, self._payload(messages, model_cls, schema_name, mode))
        elapsed_ms = int((time.monotonic() - started) * 1000)
        text = self._extract_content(body, key)
        log("info", "planner", "llm.response", mode=mode, elapsed_ms=elapsed_ms,
            reply_chars=len(text))
        return self._validate(text, model_cls, key)

    def _require_ready(self) -> str:
        """Fail closed before any I/O: guessing endpoint or key could leak credentials."""
        if not self._enabled:
            raise UnsupportedCapability("LLM screenwriter is disabled (llm_enabled=False)")
        key = self._api_key.get_secret_value().strip() if self._api_key else ""
        if not self._base_url or not key:
            raise UnsupportedCapability("LLM gateway URL or API key is not configured")
        return key

    def _payload(self, messages, model_cls, schema_name: str, mode: ResponseMode) -> dict:
        """Build the request body; json_object mode embeds the schema in a system hint."""
        msgs = list(messages)
        schema = model_cls.model_json_schema()
        if mode == "json_schema":
            fmt: dict = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            }
        else:
            fmt = {"type": "json_object"}
            hint = "Reply with one JSON object that matches this JSON Schema: "
            msgs.insert(0, {"role": "system", "content": hint + json.dumps(schema)})
        return {
            "model": self._model,
            "messages": msgs,
            "response_format": fmt,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "stream": False,
        }

    def _post(self, key: str, payload: dict) -> dict:
        """POST once. Maps every failure to a scrubbed LLMRequestError / LLMResponseError."""
        url = self._base_url + CHAT_PATH
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        try:
            with httpx.Client(
                transport=self._transport, timeout=self._timeout_s, follow_redirects=False
            ) as http:
                resp = http.post(url, json=payload, headers=headers)
        except httpx.TimeoutException:
            raise LLMRequestError(f"LLM request timed out after {self._timeout_s:g}s") from None
        except httpx.HTTPError as exc:
            raise LLMRequestError(f"LLM transport error: {type(exc).__name__}") from None
        if resp.status_code in (400, 422) and self._mode == "json_schema" and self._fallback \
                and payload["response_format"]["type"] == "json_schema":
            raise _SchemaModeRejected
        if resp.status_code >= 400:
            snippet = _scrub(resp.text, key)[:_ERROR_SNIPPET_CHARS]
            raise LLMRequestError(f"LLM gateway returned HTTP {resp.status_code}: {snippet}")
        try:
            body = resp.json()
        except ValueError:
            raise LLMResponseError("LLM gateway reply is not JSON") from None
        if not isinstance(body, dict):
            raise LLMResponseError("LLM gateway reply is not a JSON object")
        return body

    def _extract_content(self, body: dict, key: str) -> str:
        """Pull choices[0].message.content; a truncated reply is an error, not a guess."""
        try:
            choice = body["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMResponseError("LLM reply has no choices[0].message.content") from None
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseError("LLM reply content is empty")
        if choice.get("finish_reason") == "length":
            raise LLMResponseError(
                "LLM reply was truncated (finish_reason=length)",
                raw_text=_scrub(content, key)[:_RAW_SNIPPET_CHARS],
            )
        return content

    def _validate(self, text: str, model_cls: type[ModelT], key: str) -> ModelT:
        """Strip fences, then re-validate strictly so a loose gateway cannot widen types."""
        cleaned = strip_fences(text)
        raw = _scrub(cleaned, key)[:_RAW_SNIPPET_CHARS]
        try:
            return model_cls.model_validate_json(cleaned, strict=True)
        except ValidationError as exc:
            errors = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:8]
            )
            raise LLMResponseError(f"LLM reply failed schema validation: {errors}",
                                   raw_text=raw) from None
        except ValueError:
            raise LLMResponseError("LLM reply is not valid JSON", raw_text=raw) from None


class _SchemaModeRejected(Exception):
    """Internal signal: the gateway refused json_schema, retry once as json_object."""


def strip_fences(text: str) -> str:
    """Remove a markdown code fence or leading/trailing prose around one JSON object."""
    match = _FENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    stripped = text.strip()
    if not stripped.startswith("{") and "{" in stripped and "}" in stripped:
        return stripped[stripped.index("{"): stripped.rindex("}") + 1]
    return stripped


def _scrub(text: str, key: str) -> str:
    """Remove the exact key and credential-shaped tokens from text destined for errors."""
    if key:
        text = text.replace(key, "***")
    text = _BEARER_RE.sub(r"\1***", text)
    return _SK_RE.sub("***", text)
