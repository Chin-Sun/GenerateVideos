"""Planner error taxonomy.

Responsible for: the exception types the planner layer raises, so callers (core,
entrypoints) can tell "do not retry" from "feed the error back to the model".
Not responsible for: raising them (clients and guards do) or mapping them to user text.
Key exports: PlannerError, LLMRequestError, LLMResponseError, GuardrailError,
RevisionRejected.
Design and failure semantics: every message is built from scrubbed data only; none may
contain an API key or a full prompt. Transport failures (LLMRequestError) are never
retried automatically because the request may already have been billed. Response and
guardrail failures are model mistakes and may be retried with feedback, a bounded number
of times, by the screenwriter loop.
"""

from __future__ import annotations


class PlannerError(RuntimeError):
    """Base class for all planner failures; carries no secrets by construction."""


class LLMRequestError(PlannerError):
    """Network, timeout or HTTP-status failure. Not retried: the call may have been billed."""


class LLMResponseError(PlannerError):
    """The gateway answered but the content is unusable (bad JSON, schema mismatch).

    `raw_text` is a truncated, scrubbed copy of the model reply used for retry feedback.
    """

    def __init__(self, message: str, *, raw_text: str = "") -> None:
        super().__init__(message)
        self.raw_text = raw_text


class GuardrailError(PlannerError):
    """A proposal broke a deterministic rule. Holds every violation, not just the first."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = tuple(violations)
        super().__init__("; ".join(violations) or "guardrail violation")


class RevisionRejected(PlannerError):
    """The instruction cannot be turned into a safe, minimal revision (unclear, no-op, or an
    unrequested whole-film redo). Not retried: asking the model again would not add info."""
