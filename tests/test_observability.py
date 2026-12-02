"""Observability contract: single line, redaction, stderr only, never raises.
Responsible for: the logging contract: one line per event, secret redaction, stderr only, level
gating.
Not responsible for: metrics, tracing or file sinks.
Key exports: none; pytest collects the test functions.
Design and failure semantics: logging must never raise, even when stderr is closed or a value
cannot be printed.
"""

import re

import pytest
from pydantic import SecretStr

from drama_bot import observability
from drama_bot.observability import REDACTED, format_line, log, redact, should_log

LINE_RE = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z (debug|info|warn|error) \S+ \S+( \S+=.*)?$")


def test_line_shape_is_single_line_key_value():
    line = format_line("info", "planner", "plan.created", shots=6, title="夜 雨")
    assert LINE_RE.match(line)
    assert "shots=6" in line and 'title="夜 雨"' in line and "\n" not in line


def test_secret_keys_and_secretstr_are_redacted():
    line = format_line(
        "info",
        "llm",
        "request.sent",
        api_key="sk-abcdefgh12345678",
        authorization="Bearer abc.def",
        wrapped=SecretStr("hunter2"),
    )
    assert "abcdefgh" not in line and "hunter2" not in line and "abc.def" not in line
    assert line.count(f"={REDACTED}") == 3


def test_secret_shaped_values_redacted_under_innocent_names():
    assert "sk-" not in redact("note", "used sk-abcdefgh12345678 here")
    assert "Bearer abc" not in redact("header_value", "Bearer abc123")


def test_newlines_are_escaped_and_long_values_truncated():
    value = redact("error", "a\nb\rc")
    assert "\n" not in value and "\r" not in value and "\\n" in value
    assert redact("error", "x" * 5000).endswith("...(truncated)")


def test_log_writes_stderr_only(capsys):
    log("info", "app", "startup", port=8000)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "app startup port=8000" in captured.err


def test_level_gate(monkeypatch, capsys):
    monkeypatch.setenv("DRAMA_LOG_LEVEL", "error")
    assert not should_log("info") and should_log("error")
    log("info", "app", "suppressed")
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("DRAMA_LOG_LEVEL", "nonsense")
    assert should_log("info") and not should_log("debug")


def test_broken_stderr_and_unprintable_values_never_raise(monkeypatch):
    class Boom:
        def __str__(self):
            raise RuntimeError("no")

    assert redact("value", Boom()) == "<unprintable>"

    class Closed:
        def write(self, _):
            raise ValueError("closed file")

    monkeypatch.setattr(observability.sys, "stderr", Closed())
    log("error", "app", "still.fine")


@pytest.mark.parametrize("level", ["debug", "info", "warn", "error"])
def test_every_level_formats(level):
    assert f" {level} " in format_line(level, "t", "e")


def test_scrub_text_masks_credentials_in_free_text_and_keeps_the_rest():
    from drama_bot.observability import scrub_text

    text = "gateway said: Bearer abc.def-123 and key sk-live-ABCDEFGH123456 model_not_found"
    out = scrub_text(text)
    assert "abc.def-123" not in out and "sk-live-ABCDEFGH123456" not in out
    assert "model_not_found" in out, "the useful part of the error must survive scrubbing"


def test_scrub_text_truncates_after_masking():
    from drama_bot.observability import scrub_text

    out = scrub_text("sk-live-ABCDEFGH123456 " + "x" * 400, max_chars=50)
    assert "sk-live-ABCDEFGH123456" not in out and out.endswith("...(truncated)")
