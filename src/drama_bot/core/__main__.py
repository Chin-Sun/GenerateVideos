"""Local operator CLI: python -m drama_bot.core --help (never pays for video generation).

Responsible for: argument parsing, building the service from Settings, the structured
commands (create, show, patch, job, retry, reconcile) and the conversation commands
(chat, draft, confirm) and the read-only `outputs` command that says where the videos are.
Not responsible for: creating an LLM client. core must not import planner, so `main` takes an
optional injected PlannerProtocol; the stock `python -m` entry has none and `chat` then
returns a rejected "planner_not_configured" outcome (fail-closed) instead of guessing.
Key exports: main.
Design and failure semantics: stdout carries one JSON result only; logs go to stderr via
observability. Identity comes from --tenant/--user/--chat but must still pass the allow-list
inside the service, so an unlisted identity exits non-zero with Forbidden. `chat` only
proposes a draft; only `confirm` can create jobs, and even then workers still need the
paid-call gates.
"""
import argparse
import json
import sys
from pathlib import Path

from drama_bot.config import Settings
from drama_bot.contracts import Identity

from .service import CoreService, CreationRequest, PatchRequest

COMMANDS = ["create", "show", "patch", "job", "retry", "reconcile", "chat", "draft", "confirm",
            "outputs"]


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser; split out so tests can exercise parsing errors."""
    parser = argparse.ArgumentParser(
        description="结构化剧情工程管理与草案对话；不直接调用付费视频模型")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--chat", required=True)
    parser.add_argument("--message", default="local-cli")
    parser.add_argument("--id", help="project/job id, or draft id for draft/confirm")
    parser.add_argument("--version", help="version id for outputs (default: the head version)")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--provider-task-id")
    parser.add_argument("--text", help="natural-language message for chat")
    parser.add_argument("--event-id", help="idempotency key for chat/confirm")
    return parser


def run(args, service: CoreService, parser: argparse.ArgumentParser):
    """Dispatch one parsed command; parser.error exits 2 on missing arguments."""
    who = Identity(tenant_id=args.tenant, user_id=args.user, chat_id=args.chat,
                   message_id=args.message)
    if args.command in {"create", "patch"} and not args.json:
        parser.error("需 --json 结构化请求")
    if args.command in {"show", "job", "retry", "reconcile", "patch", "outputs"} and not args.id:
        parser.error("需 --id")
    if args.command == "chat" and not args.text:
        parser.error("需 --text")
    if args.command == "create":
        return service.create_project(who, CreationRequest.model_validate_json(
            args.json.read_text()), event_id=args.event_id)
    if args.command == "patch":
        return service.patch_version(who, args.id, PatchRequest.model_validate_json(
            args.json.read_text()))
    if args.command == "chat":
        return service.handle_message(who, args.text, args.event_id)
    if args.command == "draft":
        return service.get_draft(who, args.id)
    if args.command == "confirm":
        return service.confirm_draft(who, args.id, args.event_id)
    if args.command == "outputs":
        return service.project_outputs(who, args.id, args.version)
    if args.command == "show":
        return service.get_project(who, args.id)
    if args.command == "job":
        return service.get_job(who, args.id)
    if args.command == "retry":
        return service.retry_job(who, args.id)
    return service.reconcile_submission(who, args.id, args.provider_task_id)


def main(argv=None, planner=None) -> int:
    """Run one command and print JSON; returns 0, or 1 for Forbidden/Conflict/ValueError."""
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings()
    service = CoreService(settings.database_url, settings.allowed_user_ids,
                          settings.allowed_tenant_ids, settings.asset_root,
                          planner=planner if settings.llm_enabled else None)
    try:
        result = run(args, service, parser)
    except (PermissionError, RuntimeError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)},
                         ensure_ascii=False), file=sys.stdout)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
