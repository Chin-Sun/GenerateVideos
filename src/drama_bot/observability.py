"""Single-line structured logging with secret redaction.

Responsible for: formatting `timestamp level tag event k=v ...` lines, redacting
secrets, escaping newlines and writing to stderr.
Not responsible for: metrics, tracing, log rotation or any persistence; those belong
to the deployment environment.
Key exports: `log`, `format_line`, `redact`, `scrub_text`, `should_log`.
Design and failure semantics: stdout of the CLIs (`trial`, `demo`, `discover_host`)
carries JSON results only, so logs are always written to stderr. Logging never raises:
a broken stream or an unformattable value degrades to a placeholder instead of failing
the business call. Redaction is deliberately conservative (key-name and value-pattern
based) because a leaked key cannot be recalled.
"""

import os
import re
import sys
from datetime import UTC, datetime
from typing import Any

LEVELS: dict[str, int] = {"debug": 10, "info": 20, "warn": 30, "error": 40}
REDACTED = "***"
# Field names whose values are never printed, whatever they contain.
_SECRET_KEY_RE = re.compile(r"(key|secret|token|password|authorization|credential)", re.I)
# Value shapes that look like credentials even under an innocent field name.
_SECRET_VALUE_RE = re.compile(r"(Bearer\s+\S+|sk-[A-Za-z0-9_\-]{8,})", re.I)
_MAX_VALUE_CHARS = 500  # Keeps one event on one terminal line; chosen, not measured.


def _threshold() -> int:
    """Return the minimum level from DRAMA_LOG_LEVEL, defaulting to info."""
    return LEVELS.get(os.environ.get("DRAMA_LOG_LEVEL", "info").strip().lower(), LEVELS["info"])


def should_log(level: str) -> bool:
    """Gate before formatting so hot paths can skip all work when disabled."""
    return LEVELS.get(level, LEVELS["info"]) >= _threshold()


def scrub_text(text: str, max_chars: int | None = None) -> str:
    """Mask credential-shaped tokens in free text meant for people (not for one log line).

    Same rules as `redact`, so a gateway error shown to a user and a log line can never
    disagree about what counts as a secret. Newlines stay; `max_chars` truncates after masking.
    """
    text = _SECRET_VALUE_RE.sub(REDACTED, str(text))
    if max_chars is not None and len(text) > max_chars:
        text = text[:max_chars] + "...(truncated)"
    return text


def redact(key: str, value: Any) -> str:
    """Render one field value as a single safe line fragment."""
    if _SECRET_KEY_RE.search(key):
        return REDACTED
    if hasattr(value, "get_secret_value"):
        return REDACTED
    try:
        text = str(value)
    except Exception:  # noqa: BLE001 - logging must never fail the caller
        return "<unprintable>"
    text = scrub_text(text)
    text = text.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
    if len(text) > _MAX_VALUE_CHARS:
        text = text[:_MAX_VALUE_CHARS] + "...(truncated)"
    if not text or " " in text or "=" in text:
        text = '"' + text.replace('"', '\\"') + '"'
    return text


def format_line(level: str, tag: str, event: str, **fields: Any) -> str:
    """Build one log line; pure function so tests need no stream capture."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    parts = [stamp, level, tag, event]
    parts += [f"{key}={redact(key, value)}" for key, value in fields.items()]
    return " ".join(parts)


def log(level: str, tag: str, event: str, **fields: Any) -> None:
    """Write one event to stderr; never raises and never touches stdout."""
    if not should_log(level):
        return
    try:
        sys.stderr.write(format_line(level, tag, event, **fields) + "\n")
    except Exception:  # noqa: BLE001 - a closed stderr must not break business flow
        return
