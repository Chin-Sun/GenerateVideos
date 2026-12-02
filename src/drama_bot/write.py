"""Local screenwriter CLI: `python -m drama_bot.write chat --text ...` talks to deepseek-v3.

Responsible for: running the core conversation commands (chat, draft, confirm and the rest)
with the real planner injected when llm_enabled is True, and printing one JSON result that
also carries the same plain-text receipt a Feishu user would read.
Not responsible for: any prompt or guardrail (planner), persistence (core), or generating
video: `confirm` only creates jobs, and a worker still needs every paid-call gate to run.
Key exports: main.
Design and failure semantics: stdout carries exactly one JSON object, so scripts can parse
it; logs go to stderr through observability. With llm_enabled False the planner is None and
`chat` returns a rejected "planner_not_configured" result instead of calling any gateway.
Core errors (Forbidden, Conflict, ValueError) become {"error", "message"} with exit 1.
Argument errors exit 2 through argparse.
"""
from __future__ import annotations

import json
import sys

from drama_bot.config import Settings
from drama_bot.core.__main__ import build_parser, run
from drama_bot.receipts import render_receipt
from drama_bot.runtime import planner_for, service_for


def main(argv: list[str] | None = None, planner=None) -> int:
    """Run one command; `planner` lets tests inject a fake or a mock-transport planner."""
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings()
    if planner is None:
        planner = planner_for(settings)
    service = service_for(settings, planner=planner)
    try:
        result = run(args, service, parser)
    except (PermissionError, RuntimeError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        service.engine.dispose()
    if isinstance(result, dict) and "action" in result:
        result = {**result, "receipt": render_receipt(result)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
