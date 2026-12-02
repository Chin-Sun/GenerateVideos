"""Draft persistence helpers and proposal validation (pure functions over a db session).

Responsible for: reading and writing ConversationSession / PlanDraft / ProjectCast rows,
turning a stored draft into a CreationRequest or PatchRequest, and rejecting proposals that
core cannot safely apply.
Not responsible for: calling the planner, deciding which turn type a message is, or
creating projects and jobs (conversation.py drives those inside one transaction).
Key exports: session_row, owned_draft, add_draft, draft_view, story_request,
revision_request, check_story, check_revision, load_cast, save_cast, load_head_shots.
Design and failure semantics: proposals are validated at proposal time, not only at
confirmation, so the user is never asked to confirm something core would then refuse.
A proposal that references assets or selects one is rejected: an LLM cannot know real asset
ids, and reference publication is not configured. owned_draft raises Forbidden for a draft
of another (tenant, chat, user) so ids cannot be probed across sessions.
"""
from sqlalchemy import select

from drama_bot.contracts import (
    CharacterCard,
    Identity,
    RevisionPlan,
    ShotSpec,
    StoryPlan,
)

from .errors import Forbidden, uid
from .models import (
    DRAFT_PENDING,
    DRAFT_SUPERSEDED,
    ConversationSession,
    PlanDraft,
    ProjectCast,
    Shot,
)
from .requests import ALLOWED_PATCH_KEYS, CreationRequest, PatchRequest

KIND_STORY, KIND_REVISION = "story", "revision"


def session_row(db, identity: Identity, now_s: float) -> ConversationSession:
    """Return the chat's session row, creating it on first use (inside the caller's tx)."""
    key = (identity.tenant_id, identity.chat_id, identity.user_id)
    row = db.get(ConversationSession, key)
    if row is None:
        row = ConversationSession(tenant_id=key[0], chat_id=key[1], user_id=key[2],
                                  updated_at=now_s)
        db.add(row)
    return row


def owned_draft(db, identity: Identity, draft_id: str) -> PlanDraft:
    """Load a draft; Forbidden if missing or owned by another tenant/chat/user."""
    draft = db.get(PlanDraft, draft_id)
    owner = (identity.tenant_id, identity.chat_id, identity.user_id)
    if draft is None or (draft.tenant_id, draft.chat_id, draft.user_id) != owner:
        raise Forbidden("草案不可访问")
    return draft


def add_draft(db, identity: Identity, session: ConversationSession, *, kind: str,
              request_text: str, plan_json: dict, now_s: float,
              project_id: str | None = None, base_version_id: str | None = None) -> PlanDraft:
    """Persist a new pending draft and supersede the previous pending one of this chat."""
    if session.pending_draft_id:
        old = db.get(PlanDraft, session.pending_draft_id)
        if old is not None and old.state == DRAFT_PENDING:
            old.state, old.updated_at = DRAFT_SUPERSEDED, now_s
    draft = PlanDraft(id=uid(), tenant_id=identity.tenant_id, chat_id=identity.chat_id,
                      user_id=identity.user_id, kind=kind, project_id=project_id,
                      base_version_id=base_version_id, request_text=request_text,
                      plan_json=plan_json, state=DRAFT_PENDING, created_at=now_s,
                      updated_at=now_s)
    db.add(draft)
    session.pending_draft_id, session.updated_at = draft.id, now_s
    return draft


def draft_view(draft: PlanDraft) -> dict:
    """Return the JSON-safe preview of a draft; contains no credentials by construction."""
    return {"draft_id": draft.id, "kind": draft.kind, "state": draft.state,
            "project_id": draft.project_id, "base_version_id": draft.base_version_id,
            "plan": draft.plan_json, "result": draft.result_json}


def story_request(draft: PlanDraft) -> CreationRequest:
    """Build the creation request of a story draft; previews stay labelled as drafts."""
    plan = StoryPlan.model_validate(draft.plan_json)
    return CreationRequest(name=plan.title, request_text=draft.request_text,
                           shots=plan.shots, aspect_ratio=plan.aspect_ratio,
                           target_seconds=plan.target_seconds, preview=True)


def revision_request(draft: PlanDraft) -> PatchRequest:
    """Build the atomic patch of a revision draft; unchanged-but-affected shots regenerate."""
    plan = RevisionPlan.model_validate(draft.plan_json)
    patched = {op.shot_id for op in plan.patches}
    return PatchRequest(expected_head_version_id=draft.base_version_id, patches=plan.patches,
                        regenerate_shot_ids=tuple(s for s in plan.affected_shot_ids
                                                  if s not in patched),
                        source_draft_id=draft.id)


def check_story(plan: StoryPlan, request_text: str) -> list[str]:
    """Return reasons a story proposal cannot be applied; empty means acceptable."""
    reasons = []
    if any(s.reference_asset_ids or s.selected_asset_id for s in plan.shots):
        reasons.append("proposal references assets; the planner cannot know asset ids")
    try:
        CreationRequest(name=plan.title, request_text=request_text, shots=plan.shots,
                        aspect_ratio=plan.aspect_ratio, target_seconds=plan.target_seconds)
    except ValueError as exc:
        reasons.append(f"proposal is not a valid project: {type(exc).__name__}")
    return reasons


def check_revision(plan: RevisionPlan, head_version_id: str,
                   shots: tuple[ShotSpec, ...]) -> list[str]:
    """Return reasons a revision proposal cannot be applied to the current head."""
    known = {s.shot_id for s in shots}
    reasons = []
    if plan.base_version_id != head_version_id:
        reasons.append("revision base version differs from the current head")
    if (set(plan.affected_shot_ids) | set(plan.reused_shot_ids)) - known:
        reasons.append("revision names a shot that does not exist")
    for op in plan.patches:
        if set(op.patch) - ALLOWED_PATCH_KEYS or "reference_asset_ids" in op.patch:
            reasons.append(f"{op.shot_id}: patch keys outside the structured allow-list")
    return reasons


def load_head_shots(db, version_id: str) -> tuple[ShotSpec, ...]:
    """Return the shot snapshots of one version in playback order."""
    rows = db.scalars(select(Shot).where(Shot.version_id == version_id)
                      .order_by(Shot.position))
    return tuple(ShotSpec.model_validate(r.spec_json) for r in rows)


def load_cast(db, project_id: str) -> tuple[CharacterCard, ...]:
    """Return the project's character anchors, or () for a project created without any."""
    row = db.get(ProjectCast, project_id)
    return tuple(CharacterCard.model_validate(c) for c in (row.characters_json if row else []))


def save_cast(db, project_id: str, plan: StoryPlan) -> None:
    """Persist the anchors of a confirmed story so later revisions reuse them verbatim."""
    db.add(ProjectCast(project_id=project_id,
                       characters_json=[c.model_dump(mode="json") for c in plan.characters]))
