"""Discover the download host a provider task actually returns, without downloading.

The allowlist cannot be guessed: the vendor CDN host is not documented. This helper
only queries task status for already-submitted tasks and prints the hostname, so the
operator can add a reviewed host instead of opening the allowlist wide.

It never submits a new task, never downloads bytes, and never prints the signed URL
(which carries credentials in its query string).
Responsible for: querying the status of already-submitted tasks to learn which download host the
vendor returns.
Not responsible for: submitting tasks, downloading bytes, or editing the allow-list; the
operator reviews and adds hosts.
Key exports: hosts_for, main.
Design and failure semantics: the CDN host cannot be guessed, so only the hostname is reported
and the signed URL (which carries credentials) is never printed. stdout carries one JSON list;
hints and errors go to stderr through observability. Exit 2 means missing configuration, 1 means
no task was found.
"""
import argparse
import json
from urllib.parse import urlsplit

from sqlalchemy import select

from drama_bot.config import Settings
from drama_bot.core.models import Job
from drama_bot.media.provider import ProviderError, RetryableProviderError
from drama_bot.observability import log
from drama_bot.runtime import bridge_credentials, build_worker, service_for


def hosts_for(service, provider, version_id=None, provider_task_id=None) -> list[dict]:
    with service.sessions() as db:
        query = select(Job).where(Job.provider_task_id.is_not(None))
        if version_id:
            query = query.where(Job.version_id == version_id)
        if provider_task_id:
            query = query.where(Job.provider_task_id == provider_task_id)
        jobs = list(db.scalars(query))
    found = []
    for job in jobs:
        entry = {"job_id": job.id, "shot_id": job.shot_id, "job_state": job.state,
                 "provider_task_id": job.provider_task_id, "host": None, "status": None,
                 "note": None}
        try:
            poll = provider.poll(job.provider_task_id)
            entry["status"] = poll.state
            if poll.download_url:
                parts = urlsplit(poll.download_url)
                entry["host"] = parts.hostname
                entry["scheme"] = parts.scheme
                if parts.scheme != "https":
                    entry["note"] = "provider returned non-HTTPS URL; downloader will refuse it"
        except (ProviderError, RetryableProviderError, OSError, ValueError) as exc:
            entry["note"] = f"poll failed: {type(exc).__name__}"
        found.append(entry)
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="只查询已提交任务的结果主机名，不下载、不提交、不打印签名 URL")
    parser.add_argument("--version-id")
    parser.add_argument("--provider-task-id")
    args = parser.parse_args(argv)
    settings = Settings()
    if not settings.ppapi_base_url:
        log("error", "discover_host", "config.missing", name="DRAMA_PPAPI_BASE_URL")
        return 2
    service = service_for(settings)
    bridge_credentials(settings)
    worker = build_worker(settings, service)
    results = hosts_for(service, worker.provider, args.version_id, args.provider_task_id)
    print(json.dumps(results, ensure_ascii=False, indent=1))
    hosts = sorted({r["host"] for r in results if r["host"]})
    if hosts:
        for host in hosts:
            log("info", "discover_host", "host.suggested", host=host,
                hint="确认属于供应商 CDN 后加入 DRAMA_DOWNLOAD_ALLOWED_HOSTS")
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
