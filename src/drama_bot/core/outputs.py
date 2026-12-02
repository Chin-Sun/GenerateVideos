"""Read-only report of where a project's videos are and why some are missing.

Responsible for: `OutputsMixin.project_outputs`, which answers "where is my video?" for one
project version (and whether a worker is alive to produce it): every shot's state, the final render's state, the real file paths, whether
each file exists and still matches its registered sha256, and the reason a shot is stuck.
Not responsible for: producing, retrying, delivering or reviewing any video, and not for
choosing a download location (it only reports what the worker already wrote).
Key exports: OutputsMixin (mixed into CoreService).
Design and failure semantics: strictly read-only; it creates no Job, touches no Budget and
never writes a file. An empty project must say so plainly with the blocking reason, because a
bare empty list is how "no video was ever generated" looked like "I cannot find it". A path is
only `ready` when the file exists AND its hash matches; a deleted or edited file is reported
as `missing_file` / `hash_mismatch`, never silently hidden. Forbidden is raised for another
owner's project, and for a version that does not belong to the project, with no existence leak.
Quality is always `unverified` here: this report never judges Chinese speech or lip sync.
Worker liveness is read from the heartbeat file the worker loop writes next to the asset root;
reading never writes it, and an unreadable file degrades to `unknown` instead of raising.
"""
import hashlib
import math
from pathlib import Path

from sqlalchemy import select

from drama_bot.observability import scrub_text

from .errors import Forbidden
from .models import Asset, Job, Project, Shot, Version

# Hashing a long render would be wasteful for a status query, so files above this size are
# reported as `exists` with hash_ok=None rather than read fully. 512 MiB is far above any
# 60 s 768P clip this project produces (measured: tens of MiB).
_HASH_LIMIT_BYTES = 512 * 1024 * 1024


# The worker loop rewrites the heartbeat after every step (about once a second when idle), but a
# step that downloads or renders a clip can legitimately take longer. 30 s is chosen to catch a
# dead worker within half a minute without flagging one that is busy on a single step; it is a
# judgement, not a measurement, and the alive/stale words below say so rather than claim proof.
_ALIVE_MAX_AGE_S = 30
HEARTBEAT_NAME = "worker-heartbeat"  # written by runtime.main(): asset_root.parent / this name
_RESTART_HINT = ".venv/bin/python -m drama_bot.runtime worker"


def _worker_status(heartbeat: Path, now_s: float) -> dict:
    """Read the worker heartbeat file and classify it. Never raises, never writes."""
    if not heartbeat.is_file():
        return {"status": "never_started", "age_seconds": None,
                "message": f"worker 尚未启动（没有心跳文件）。请运行：{_RESTART_HINT}"}
    try:
        written_s = float(heartbeat.read_text().strip())
    except (OSError, ValueError):
        written_s = math.nan
    if not math.isfinite(written_s) or written_s < 0:
        return {"status": "unknown", "age_seconds": None,
                "message": "无法读取 worker 心跳文件，不能判断它是否在运行。"}
    age_s = now_s - written_s
    if age_s < -5:  # a few seconds of skew between writer and reader is normal
        return {"status": "clock_skew", "age_seconds": None,
                "message": "worker 心跳时间在未来，系统时钟不一致，无法判断是否在运行。"}
    age_s = max(0, int(age_s))
    if age_s <= _ALIVE_MAX_AGE_S:
        return {"status": "alive", "age_seconds": age_s,
                "message": f"worker 心跳是 {age_s} 秒前，看起来在运行。"}
    return {"status": "stale", "age_seconds": age_s,
            "message": f"worker 心跳已是 {age_s} 秒前，可能已停止。请运行：{_RESTART_HINT}"}


def _file_state(asset: Asset | None) -> dict:
    """Describe one registered asset on disk: path, existence, size and hash match."""
    if asset is None:
        return {"path": None, "exists": False, "hash_ok": None, "size_bytes": None}
    path = Path(asset.path)
    if not path.is_file():
        return {"path": str(path), "exists": False, "hash_ok": None, "size_bytes": None}
    size = path.stat().st_size
    if size > _HASH_LIMIT_BYTES:
        return {"path": str(path), "exists": True, "hash_ok": None, "size_bytes": size}
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"path": str(path), "exists": True, "hash_ok": digest == asset.sha256,
            "size_bytes": size}


def _status(job: Job, files: dict) -> str:
    """Map a job plus its file state to one plain word the operator can act on."""
    if job.state != "succeeded":
        return job.state
    if not files["exists"]:
        return "missing_file"
    if files["hash_ok"] is False:
        return "hash_mismatch"
    return "ready"


def _reason(job: Job) -> str | None:
    """Scrubbed, bounded explanation for a job that is not finished."""
    if job.state == "succeeded":
        return None
    error = job.error_json or {}
    kind = error.get("type")
    if kind:
        return scrub_text(f"{kind} (resume_state={error.get('resume_state')})", max_chars=200)
    return {"queued": "waiting for a worker to pick it up",
            "generating": "submitted, waiting for the provider"}.get(job.state, job.state)


def _summary(shots: list[dict], final: dict, on_disk: int, worker: dict) -> str:
    """One Chinese sentence saying the truth; unverified quality is always stated."""
    pending = any(s["status"] in {"queued", "generating"} for s in shots)
    if pending and worker["status"] in {"never_started", "stale"}:
        return f"有任务在等待，但 worker 未运行。{worker['message']}"
    if on_disk == 0:
        blockers = sorted({s["reason"] for s in shots if s["reason"]})
        why = f"原因：{'; '.join(blockers)}" if blockers else "任务尚未开始"
        return f"目前没有任何视频文件。{why}。"
    if final["status"] == "ready":
        return f"成片已生成：{final['path']}。中文台词与口型质量未验证。"
    return f"已有 {on_disk} 个视频文件，成片状态：{final['status']}。中文台词与口型质量未验证。"


def _explain_waiting_render(final: dict, shots: list[dict]) -> dict:
    """A render waits for every shot; say so when shots are stuck, not just "queued".

    Live finding: a project whose shots were all blocked showed its render as `queued` and
    the worker polled it 140 times, which reads as "almost done" when it can never finish.
    """
    if final["status"] not in {"queued", "not_ready"}:
        return final
    stuck = [s for s in shots if s["status"] in {"blocked", "failed", "unknown_submission"}]
    if not stuck:
        return final
    ids = ", ".join(s["shot_id"] for s in stuck)
    return {**final, "reason": f"waiting for shots that cannot finish on their own: {ids}"}


class OutputsMixin:
    """Read-only outputs report. Requires self.sessions and self._project (CoreService)."""

    def project_outputs(self, identity, project_id: str, version_id: str | None = None) -> dict:
        """Report per-shot and final-render files for the head (or a given) version.

        Raises Forbidden for a project the identity does not own or a foreign version id.
        Never writes anything and never spends budget.
        """
        with self.sessions() as db:
            project: Project = self._project(db, identity, project_id)
            vid = version_id or project.head_version_id
            version = db.get(Version, vid)
            if version is None or version.project_id != project.id:
                raise Forbidden("版本不可访问")
            order = {s.shot_id: s.position for s in db.scalars(
                select(Shot).where(Shot.version_id == vid))}
            jobs = list(db.scalars(select(Job).where(Job.version_id == vid)))
            shots = []
            final = {"status": "not_ready", "path": None, "exists": False, "hash_ok": None,
                     "size_bytes": None, "reason": "no render job"}
            on_disk = 0
            for job in sorted(jobs, key=lambda j: order.get(j.shot_id, 10**6)):
                asset_id = (job.result_json or {}).get("asset_id")
                files = _file_state(db.get(Asset, asset_id) if asset_id else None)
                on_disk += 1 if files["exists"] else 0
                entry = {"status": _status(job, files), "job_id": job.id,
                         "reason": _reason(job), **files}
                if job.kind == "render":
                    final = entry
                else:
                    shots.append({"shot_id": job.shot_id, **entry})
            final = _explain_waiting_render(final, shots)
            worker = _worker_status(self.asset_root.parent / HEARTBEAT_NAME, self.clock())
            return {"project_id": project.id, "name": project.name, "version_id": vid,
                    "version_number": version.number, "is_head": vid == project.head_version_id,
                    "asset_root": str(self.asset_root), "quality": "unverified",
                    "final": final, "shots": shots, "videos_on_disk": on_disk,
                    "worker": worker, "summary": _summary(shots, final, on_disk, worker)}
