"""Bounded retry-with-feedback loop shared by the screenwriter and the revision compiler.

Responsible for: calling the client, building a contract object from the reply, and when
the reply or a guardrail fails, re-asking the model with the concrete errors, at most
`max_retries` more times.
Not responsible for: prompts, guardrail rules or deciding what a valid plan is (`build`
callbacks do that).
Key exports: run_with_feedback, MAX_RETRIES.
Design and failure semantics: only model mistakes (LLMResponseError, GuardrailError) are
retried. LLMRequestError and UnsupportedCapability propagate at once: a transport failure
may already be billed and a disabled LLM must stay disabled. After the last attempt the
last error is raised unchanged, so the caller sees the real violations, never a vague
"failed". Each retry costs one more paid chat call, hence the small fixed cap.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel

from drama_bot.observability import log
from drama_bot.planner.client import LLMClient
from drama_bot.planner.errors import GuardrailError, LLMResponseError

MAX_RETRIES = 2  # Required by the task contract: at most 2 feedback retries (3 calls total).
_ECHO_CHARS = 1500

DraftT = TypeVar("DraftT", bound=BaseModel)
ResultT = TypeVar("ResultT")


def run_with_feedback(
    client: LLMClient,
    messages: list[dict[str, str]],
    model_cls: type[DraftT],
    schema_name: str,
    build: Callable[[DraftT], ResultT],
    *,
    max_retries: int = MAX_RETRIES,
) -> ResultT:
    """Return `build(draft)`; on model errors retry with feedback, then raise the last one."""
    msgs = list(messages)
    for attempt in range(max_retries + 1):
        echo = ""
        try:
            draft = client.complete_json(msgs, model_cls, schema_name=schema_name)
            echo = draft.model_dump_json()[:_ECHO_CHARS]
            return build(draft)
        except (LLMResponseError, GuardrailError) as exc:
            if isinstance(exc, LLMResponseError):
                echo = exc.raw_text
            log("warn", "planner", "llm.attempt_rejected", attempt=attempt + 1,
                max_attempts=max_retries + 1, reason=str(exc)[:300])
            if attempt >= max_retries:
                raise
            msgs = msgs + _feedback(echo, exc)
    raise AssertionError("unreachable: loop always returns or raises")  # pragma: no cover


def _feedback(echo: str, exc: Exception) -> list[dict[str, str]]:
    """Show the model its previous reply and exactly what was wrong with it."""
    if isinstance(exc, GuardrailError):
        problems = "\n".join(f"- {v}" for v in exc.violations)
    else:
        problems = f"- {exc}"
    fix = "你上一次的输出未通过校验，问题如下：\n" + problems + "\n请修正全部问题后，只输出完整的 JSON。"
    out: list[dict[str, str]] = []
    if echo:
        out.append({"role": "assistant", "content": echo})
    out.append({"role": "user", "content": fix})
    return out
