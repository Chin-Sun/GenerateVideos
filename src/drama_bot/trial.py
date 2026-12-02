"""真实三镜中文对白演练：显式授权后才调用 PPAPI，默认拒绝执行。

用法（凭证只从本地 .env 或 shell 环境读取，不要写进命令历史）：

    .venv/bin/python -m drama_bot.trial --preflight
    .venv/bin/python -m drama_bot.trial --confirm-real-spend

脚本不做任何"成功"判断：它只负责提交、等待、落盘资产并输出证据清单。
台词是否逐字正确、嘴形是否对应、人物是否一致，必须人工复核后由操作员
调用 record_review 写入；本脚本永远不会把质量标成 passed。
Responsible for: the real three-shot trial runner: preflight checks, an explicit spend
confirmation and an evidence folder.
Not responsible for: judging dialogue, lip sync or identity quality; a human reviews the
evidence and records it separately.
Key exports: preflight, run, main, TRIAL_SHOTS.
Design and failure semantics: default is refusal: without --confirm-real-spend nothing is
submitted and exit 2 is returned. All gates (switch, authorization id, budget, credential,
allow-lists) must hold. stdout carries JSON only; refusal reasons go to stderr through
observability. The runner never writes quality=passed.
"""
import argparse
import hashlib
import json
import time
from pathlib import Path

from sqlalchemy import select

from drama_bot.config import Settings
from drama_bot.contracts import DialogueLine, Identity, ShotSpec
from drama_bot.core.models import Asset, Delivery, Job
from drama_bot.core.service import CreationRequest
from drama_bot.observability import log
from drama_bot.runtime import build_worker, service_for

TRIAL_SHOTS = (
    ShotSpec(shot_id="s1", duration_seconds=8, prompt=(
        "中国现代都市街道的黄昏，一位三十岁左右男性（甲，短发，深蓝夹克）"
        "停在中景画面中央，正面朝向镜头，自然开口说一句中文，语气平静。"
        "只出现一个人物，不说话时闭唇。"),
        dialogue=(DialogueLine(speaker_id="甲", text="明天上午九点见。"),)),
    ShotSpec(shot_id="s2", duration_seconds=8, prompt=(
        "同一街道路口，一位二十多岁女性（乙，齐肩黑发，米色风衣）"
        "面向镜头中景，点头后开口回答一句中文。只出现一个人物，自然对话。"),
        dialogue=(DialogueLine(speaker_id="乙", text="好的，林先生，我会准时到。"),)),
    ShotSpec(shot_id="s3", duration_seconds=8, prompt=(
        "回到同一街景，男性甲再次正面中近景，开口补充一句中文，语气认真。"
        "只出现一个人物，保持与第一镜相同的服装和发型。"),
        dialogue=(DialogueLine(speaker_id="甲", text="请带上三份文件，谢谢。"),)),
)


def preflight(settings: Settings) -> dict:
    checks = {
        "ppapi_base_url": bool(settings.ppapi_base_url),
        "ppapi_api_key": bool(settings.ppapi_api_key and settings.ppapi_api_key.get_secret_value()),
        "paid_calls_enabled": settings.paid_calls_enabled is True,
        "paid_authorization_id": bool(settings.paid_authorization_id),
        "max_paid_submissions_positive": settings.max_paid_submissions > 0,
        "allowed_user_ids": bool(settings.allowed_user_ids),
        "allowed_tenant_ids": bool(settings.allowed_tenant_ids),
        "local_identity_complete": all((settings.local_tenant_id, settings.local_user_id,
                                        settings.local_chat_id)),
        "download_allowed_hosts": list(settings.download_allowed_hosts),
    }
    blockers = [name for name in ("ppapi_base_url", "ppapi_api_key", "paid_calls_enabled",
                                  "paid_authorization_id", "max_paid_submissions_positive",
                                  "allowed_user_ids", "allowed_tenant_ids",
                                  "local_identity_complete") if not checks[name]]
    checks["blockers"] = blockers
    checks["max_paid_submissions"] = settings.max_paid_submissions
    checks["ready"] = not blockers
    return checks


def _identity(settings: Settings) -> Identity:
    return Identity(tenant_id=settings.local_tenant_id, user_id=settings.local_user_id,
                    chat_id=settings.local_chat_id, message_id="trial-three-shot")


def run(settings: Settings, evidence: Path, timeout_seconds: int = 1800,
        factory=build_worker) -> dict:
    service = service_for(settings)
    worker = factory(settings, service)
    identity = _identity(settings)
    request = CreationRequest(
        name="真实三镜中文对白验证",
        request_text="甲说、乙说、甲再说；含数字、人名与停顿；用于人工验收中文台词与口型",
        shots=TRIAL_SHOTS,
        aspect_ratio=settings.default_aspect_ratio,
        target_seconds=24,
        tolerance_seconds=3,
        preview=True,  # 真实但未评审的素材只能走草稿预览，不会冒充成片
    )
    created = service.create_project(identity, request)
    evidence.mkdir(parents=True, exist_ok=True)
    evidence_log = {"created": created, "identity": identity.model_dump(), "shots": [],
           "quality": "unverified", "note": "本脚本不判定质量，需人工复核"}
    deadline = time.monotonic() + timeout_seconds
    stalled = 0
    while time.monotonic() < deadline:
        progressed = worker.run_once()
        with service.sessions() as db:
            jobs = list(db.scalars(select(Job).where(Job.version_id == created["version_id"])))
            states = {job.shot_id or job.kind: job.state for job in jobs}
            pending = any(job.state not in {"succeeded", "failed", "unknown_submission", "blocked",
                                            "retry_wait", "unknown_delivery"} for job in jobs)
            terminal = all(job.state in {"succeeded", "failed", "unknown_submission", "blocked"}
                           for job in jobs)
            gen_jobs = [job for job in jobs if job.kind == "generate"]
        if terminal and not pending:
            break
        # If all generation jobs have terminated and any failed, render can never finish.
        if gen_jobs and all(j.state in {"succeeded", "failed", "unknown_submission", "blocked"}
                            for j in gen_jobs) and any(j.state != "succeeded" for j in gen_jobs):
            break
        # A job that needs a human decision cannot progress by looping; stop instead of idling.
        if any(job.state in {"blocked", "unknown_submission"} for job in jobs):
            break
        stalled = 0 if progressed else stalled + 1
        if stalled >= 30:
            break
        time.sleep(2)
    with service.sessions() as db:
        jobs = list(db.scalars(select(Job).where(Job.version_id == created["version_id"])))
        for job in jobs:
            entry = {"kind": job.kind, "shot_id": job.shot_id, "state": job.state,
                     "provider_task_id": job.provider_task_id,
                     "error": job.error_json, "result": job.result_json}
            if job.result_json and job.result_json.get("asset_id"):
                asset = db.get(Asset, job.result_json["asset_id"])
                if asset:
                    path = Path(asset.path)
                    entry["asset"] = {"path": str(path), "sha256": asset.sha256,
                                      "duration": asset.duration_seconds,
                                      "has_audio": bool(asset.has_audio),
                                      "provenance": asset.provenance,
                                      "quality": asset.quality_json}
                    if path.exists():
                        entry["asset"]["exported_name"] = path.name
                        (evidence / path.name).write_bytes(path.read_bytes())
            evidence_log["shots"].append(entry)
        evidence_log["deliveries"] = [{"id": d.id, "purpose": d.purpose, "state": d.state,
                              "target": d.target_key}
                             for d in db.scalars(select(Delivery).where(
                                 Delivery.version_id == created["version_id"]))]
    evidence_log["states"] = states
    evidence_log["manifest_sha256"] = hashlib.sha256(
        json.dumps(evidence_log["shots"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    (evidence / "trial-log.json").write_text(
        json.dumps(evidence_log, ensure_ascii=False, indent=1))
    return evidence_log


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="真实三镜演练；默认只做预检，不产生费用")
    parser.add_argument("--preflight", action="store_true", help="只检查配置，不创建任务")
    parser.add_argument("--confirm-real-spend", action="store_true",
                        help="确认会产生真实 PPAPI 费用后才会提交生成")
    parser.add_argument("--evidence", default="var/trial-three-shot")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args(argv)

    settings = Settings()
    checks = preflight(settings)
    print(json.dumps(checks, ensure_ascii=False, indent=1))
    if args.preflight or not args.confirm_real_spend:
        if not args.preflight:
            log("warn", "trial", "submit.refused", reason="未提交：需显式 --confirm-real-spend")
        return 0 if checks["ready"] or args.preflight else 2
    if not checks["ready"]:
        log("error", "trial", "submit.refused", reason="配置不完整，拒绝提交付费请求",
            blockers=",".join(checks["blockers"]))
        return 2
    evidence_log = run(settings, Path(args.evidence), args.timeout)
    print(json.dumps({"states": evidence_log["states"], "evidence": str(Path(args.evidence).resolve())},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
