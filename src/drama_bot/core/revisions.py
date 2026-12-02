"""Atomic multi-shot revision: one CAS-guarded transaction yields one new version.

Responsible for: validating a PatchRequest against the head version, copying shot snapshots
into a child version, reusing the original assets of untouched shots and queueing jobs only
for shots that changed.
Not responsible for: authorization of the caller's session, retries after a Conflict, or
interpreting natural language (a planner proposes patches; core only applies them).
Key exports: apply_patch.
Design and failure semantics: everything runs inside the caller's transaction, so a failure
on any shot (unknown id, forbidden key, bad reference, lost dialogue) rolls back the whole
revision and leaves the parent version and project head untouched (all-or-nothing). The head
pointer moves with a conditional UPDATE, so two concurrent revisions of the same head cannot
both win: the loser raises Conflict (HTTP 409) and must re-read. Parent versions, shots and
assets are never mutated, which keeps every earlier version reproducible and exportable.
"""
from sqlalchemy import select, update

from drama_bot.contracts import ShotSpec
from drama_bot.observability import log

from .errors import Conflict, uid
from .models import Job, Project, Shot, Version
from .requests import ALLOWED_PATCH_KEYS, PatchRequest


def _check_keys(request: PatchRequest) -> None:
    """Reject empty or non-allow-listed patches before touching the database."""
    for op in request.patches:
        if not op.patch or set(op.patch) - ALLOWED_PATCH_KEYS:
            raise ValueError("只允许结构化镜头 patch；自然语言理解未配置，请确认字段")


def _previous_result(db, version_id: str, shot_id: str) -> dict | None:
    """Return the succeeded generate result of a shot in a version, or None if not ready."""
    job = db.scalar(select(Job).where(Job.version_id == version_id, Job.shot_id == shot_id,
                                      Job.kind == "generate", Job.state == "succeeded"))
    return job.result_json if job else None


def apply_patch(service, db, identity, project_id: str, request: PatchRequest) -> dict:
    """Create the child version of `expected_head_version_id` inside `db`'s transaction.

    Raises Forbidden (not the owner), Conflict (head moved), ValueError (unknown shot,
    forbidden key, dialogue removed, invalid spec). Returns project/version/job ids.
    """
    _check_keys(request)
    project = service._project(db, identity, project_id)
    parent_id = request.expected_head_version_id
    if project.head_version_id != parent_id:
        log("warn", "core", "patch_conflict", project_id=project_id, expected=parent_id)
        raise Conflict("版本已更新，请重新读取")
    parent = db.get(Version, parent_id)
    shots = list(db.scalars(select(Shot).where(Shot.version_id == parent_id)
                            .order_by(Shot.position)))
    known = {s.shot_id for s in shots}
    patches = {op.shot_id: op.patch for op in request.patches}
    forced = set(request.regenerate_shot_ids)
    if (set(patches) | forced) - known:
        raise ValueError("镜头不存在")
    new_id = uid()
    moved = db.execute(update(Project).where(Project.id == project_id,
                                             Project.head_version_id == parent_id)
                       .values(head_version_id=new_id)).rowcount
    if moved != 1:
        raise Conflict("并发修订冲突")
    db.add(Version(id=new_id, project_id=project_id, parent_id=parent_id,
                   number=parent.number + 1, request_text=parent.request_text,
                   patch_json=request.model_dump(mode="json"),
                   settings_json=parent.settings_json, created_at=service.clock()))
    specs, reused = [], {}
    for shot in shots:
        changes = patches.get(shot.shot_id, {})
        spec = ShotSpec.model_validate({**shot.spec_json, **changes})
        service._check_references(db, project_id, spec)
        specs.append(spec)
        db.add(Shot(version_id=new_id, shot_id=spec.shot_id, position=shot.position,
                    spec_json=spec.model_dump(mode="json")))
        if shot.shot_id not in patches and shot.shot_id not in forced:
            # Reuse copies the asset id and sha256 of the parent job; no new generation.
            if (previous := _previous_result(db, parent_id, shot.shot_id)) is not None:
                reused[shot.shot_id] = previous
    if not any(s.dialogue for s in specs):
        raise ValueError("必须保留中文对白")
    ids = service._jobs(db, project_id, new_id, identity, specs, reused)
    log("info", "core", "version_created", project_id=project_id, version_id=new_id,
        patched=len(patches), reused=len(reused))
    return {"project_id": project_id, "version_id": new_id, "job_ids": ids}
