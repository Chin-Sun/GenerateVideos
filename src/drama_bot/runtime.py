"""Explicit composition root; importing this module performs no external calls.
Responsible for: the explicit composition root: building the core service, the worker, the
optional deepseek-v3 planner and the Feishu event sink, plus the worker, ingress and init-db
entry modes.
Not responsible for: business rules (core), prompts and guardrails (planner), HTTP details
(media) or any decision about spending; it only connects them.
Key exports: service_for, planner_for, llm_ready, build_worker, event_sink, bridge_credentials,
local_identity, main, IntegratedService.
Design and failure semantics: importing this module performs no external call. The planner
exists only when llm_enabled is True and is injected into core, never into the worker, so the
LLM cannot reach VideoProvider. Natural-language Feishu text goes through core.handle_message
and yields a draft; only an explicit confirm text creates jobs. A failed text receipt is logged
and dropped because the draft is already stored. Reference assets are rejected until publication
is configured. Legacy structured /create still works through handle_message.
"""
import argparse
import hashlib
import os
import time
from pathlib import Path

from sqlalchemy import select

from drama_bot.config import Settings
from drama_bot.contracts import Identity
from drama_bot.core.models import Job
from drama_bot.core.service import CoreService
from drama_bot.core.worker import Worker
from drama_bot.media.download import SafeDownloader
from drama_bot.media.feishu import FeishuError, FeishuEventAdapter, FeishuTransport
from drama_bot.media.provider import H3Provider
from drama_bot.media.video import FFmpegRenderer, probe
from drama_bot.observability import log
from drama_bot.planner.service import build_planner
from drama_bot.receipts import render_receipt


class IntegratedService(CoreService):
    """Reject references before any job is created until publication is implemented."""

    def create_project(self, identity, request, event_id=None):
        """Reject reference_asset_ids, then delegate to core."""
        if any(s.reference_asset_ids for s in request.shots):
            raise ValueError("capability_blocked: reference publication is not configured")
        return super().create_project(identity, request, event_id)

    def patch_version(self, identity, project_id, request):
        """Reject reference_asset_ids in a patch, then delegate to core."""
        if request.patch.get("reference_asset_ids"):
            raise ValueError("capability_blocked: reference publication is not configured")
        return super().patch_version(identity, project_id, request)


def llm_ready(settings) -> bool:
    """True only when the LLM is enabled and both gateway URL and key are present."""
    key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    return bool(settings.llm_enabled and settings.llm_base_url and key)


def planner_for(settings, *, transport=None):
    """Return the deepseek-v3 planner, or None unless llm_ready (fail-closed).

    With no planner core answers chat with "planner_not_configured" and no request is ever
    built, so a missing key cannot leak to a guessed endpoint. `transport` lets tests inject
    httpx.MockTransport; production passes None. The planner is never given a VideoProvider,
    so it can only propose.
    """
    if not llm_ready(settings):
        return None
    return build_planner(settings, transport=transport)


def service_for(settings, planner=None):
    """Build the integrated core service; `planner` stays None unless explicitly injected."""
    return IntegratedService(settings.database_url, settings.allowed_user_ids,
                             settings.allowed_tenant_ids, settings.asset_root, planner=planner)


def local_identity(settings):
    """Return the configured local API identity, or None when any part is missing."""
    if not all((settings.local_tenant_id, settings.local_user_id, settings.local_chat_id)):
        return None
    return Identity(tenant_id=settings.local_tenant_id, user_id=settings.local_user_id,
                    chat_id=settings.local_chat_id, message_id="local-api")


def bridge_credentials(settings):
    # Canonical DRAMA_ configuration overrides legacy adapter aliases, including absent secrets.
    """Copy canonical DRAMA_ secrets into the adapter environment names; absent values become empty."""
    values = {
        "PP_API_KEY": settings.ppapi_api_key,
        "FEISHU_APP_SECRET": settings.feishu_app_secret,
        "FEISHU_VERIFICATION_TOKEN": settings.feishu_verification_token,
        "FEISHU_ENCRYPT_KEY": settings.feishu_encrypt_key,
    }
    for name, value in values.items():
        os.environ[name] = value.get_secret_value() if value else ""
    os.environ["FEISHU_APP_ID"] = settings.feishu_app_id or ""


class UnconfiguredTransport:
    """Delivery transport used when Feishu credentials are absent; every call fails closed."""
    def upload(self, asset):
        """Always raises RuntimeError."""
        raise RuntimeError("Feishu credentials are not configured")

    def send(self, identity, file_key, delivery_id):
        """Always raises RuntimeError."""
        raise RuntimeError("Feishu credentials are not configured")


def build_worker(settings, service=None):
    """Compose provider, downloader, renderer and transport into a Worker from Settings."""
    service = service or service_for(settings)
    bridge_credentials(settings)

    def reservation_exists(job_id):
        # Core reserves exactly once in the same transaction as submission intent.
        # This callback validates that intent, it MUST NOT charge the budget again.
        """Validate that core already reserved budget for this submission; never charges again."""
        with service.sessions() as db:
            job = db.scalar(select(Job).where(Job.id == job_id))
            return bool(job and job.state == "submitting" and job.submission_intent
                        and job.lease_token and job.lease_expires_at > service.clock())

    from urllib.parse import urlsplit

    api_host = urlsplit(settings.ppapi_base_url).hostname

    def ppapi_auth_header():
        """Return the Bearer header for the gateway host, or None without a key."""
        key = os.environ.get("PP_API_KEY", "")
        return f"Bearer {key}" if key else None

    provider = H3Provider(
        base_url=settings.ppapi_base_url,
        downloader=SafeDownloader(
            root=service.asset_root,
            allowed_hosts=set(settings.download_allowed_hosts),
            probe=probe,
            auth_host=api_host,
            auth_header_provider=ppapi_auth_header,
            allow_tun_fake_ip=settings.download_allow_tun_fake_ip,
        ),
        paid_enabled=settings.paid_calls_enabled,
        authorization_id=settings.paid_authorization_id or "",
        reserve_budget=reservation_exists,
    )
    transport = UnconfiguredTransport()
    if settings.feishu_app_id and settings.feishu_app_secret:
        transport = FeishuTransport(allowed_tenants=set(settings.allowed_tenant_ids),
                                    allowed_users=set(settings.allowed_user_ids),
                                    allow_unverified_preview=settings.allow_unverified_preview)
    return Worker(service, provider, FFmpegRenderer(), transport, settings)


def _secret_values(settings) -> tuple[str, ...]:
    """Configured secret strings that must never appear in a receipt or a log line."""
    fields = (settings.llm_api_key, settings.ppapi_api_key, settings.feishu_app_secret,
              settings.feishu_verification_token, settings.feishu_encrypt_key,
              settings.local_api_token)
    return tuple(v.get_secret_value() for v in fields if v and v.get_secret_value())


def _rejected(reason: str) -> dict:
    """Result shape of core.handle_message for a refusal raised before core could answer."""
    return {"action": "rejected", "message": "请求未通过", "draft": None, "reasons": [reason]}


def event_sink(service, settings, transport=None):
    """Return the Feishu persist callback: route text through handle_message, then reply.

    Natural language only produces a draft; `/create {JSON}` stays the explicit structured
    path; jobs exist only after a confirm text. The returned dict is the core result plus
    `receipt` (the text for the user) and `receipt_sent` (False when Feishu is not configured
    or the send failed). A failed or skipped receipt is logged and never raises, because the
    draft is already persisted and a replayed event returns the first result unchanged.
    Configured secrets are scrubbed from the receipt before it is sent or returned.
    """
    secrets = _secret_values(settings)

    def persist(identity, event_id, text):
        try:
            result = service.handle_message(identity, text, event_id)
        except (ValueError, PermissionError, RuntimeError) as exc:
            log("warn", "runtime", "chat.refused", error=type(exc).__name__)
            result = _rejected(type(exc).__name__)
        receipt = render_receipt(result, secrets=secrets)
        log("info", "runtime", "chat.handled", action=result.get("action"))
        sent = False
        if transport is None:
            log("info", "runtime", "receipt.skipped", reason="feishu_not_configured")
        else:
            key = hashlib.sha256(f"{identity.tenant_id}:{event_id}".encode()).hexdigest()[:40]
            try:
                transport.send_text(identity, receipt, key)
                sent = True
            except (FeishuError, OSError) as exc:
                log("warn", "runtime", "receipt.dropped", error=type(exc).__name__)
        return {**result, "receipt": receipt, "receipt_sent": sent}
    return persist


def main():
    """Run `worker`, `ingress` or `init-db` once or forever; the only long-running entrypoint."""
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["worker", "ingress", "init-db"])
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    # Only ingress needs the LLM; the worker never proposes, so it is built without a planner.
    service = service_for(settings, planner=planner_for(settings) if args.mode == "ingress" else None)
    if args.mode == "init-db":
        return
    bridge_credentials(settings)
    if args.mode == "ingress":
        transport = None
        if settings.feishu_app_id and settings.feishu_app_secret:
            transport = FeishuTransport(allowed_tenants=set(settings.allowed_tenant_ids),
                                        allowed_users=set(settings.allowed_user_ids))
        FeishuEventAdapter(allowed_tenants=set(settings.allowed_tenant_ids),
                           allowed_users=set(settings.allowed_user_ids),
                           persist=event_sink(service, settings, transport)).start()
        return
    worker = build_worker(settings, service)
    health = Path(settings.asset_root).parent / "worker-heartbeat"
    while True:
        worked = worker.run_once()
        health.write_text(str(time.time()))
        if args.once:
            return
        if not worked:
            time.sleep(1)


if __name__ == "__main__":
    main()
