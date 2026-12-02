"""Two-phase conversation: propose a draft, then create jobs only on explicit confirmation.

Responsible for: `handle_message`, draft preview, explicit confirm and cancel, event
idempotency and per-(tenant, chat, user) session isolation, all on top of persisted rows.
Not responsible for: producing proposals (an injected PlannerProtocol does), guardrails on
Chinese dialogue length or duration (planner), generating video or spending budget (worker).
Key exports: ConversationMixin (mixed into CoreService), CONFIRM_COMMANDS, CANCEL_COMMANDS.
Design and failure semantics: until a confirm command arrives no Job row is created and no
Budget row is touched; the only writes are session and draft rows. The planner is called
outside any database transaction because it is a slow network call. A planner failure leaves
the previous pending draft untouched and returns a rejected outcome; it is never retried
here because a retry could bill twice. Confirmation derives its create-event id from the
draft id, so a crash or replay after job creation returns the same project instead of a
second one. Rejections are never stored under the event id, so fixing the cause and
resending the same id works. Revision confirmation is a CAS on the base version: a moved head marks the draft
stale and returns a rejection, never a silent re-base.
"""
import json

from sqlalchemy import select, update

from drama_bot.contracts import StoryPlan
from drama_bot.observability import log, scrub_text

from .draft_store import (
    KIND_REVISION,
    KIND_STORY,
    add_draft,
    check_revision,
    check_story,
    draft_view,
    load_cast,
    load_head_shots,
    owned_draft,
    revision_request,
    save_cast,
    session_row,
    story_request,
)
from .errors import Conflict, Forbidden
from .models import (
    DRAFT_CANCELLED,
    DRAFT_CONFIRMED,
    DRAFT_PENDING,
    DRAFT_STALE,
    ConversationEvent,
    ConversationSession,
    Job,
    PlanDraft,
    Version,
)
from .requests import CreationRequest

CONFIRM_COMMANDS = frozenset({"/confirm", "确认生成", "确认修改"})
CANCEL_COMMANDS = frozenset({"/cancel", "取消草案"})
CREATE_PREFIX = "/create "  # legacy structured creation; the user supplied exact shots


def outcome(action: str, message: str = "", draft: dict | None = None,
            reasons: tuple[str, ...] = (), **extra) -> dict:
    """Build the JSON-safe response of one turn (vocabulary follows ChatTurnOutcome)."""
    return {"action": action, "message": message, "draft": draft,
            "reasons": list(reasons), **extra}


class ConversationMixin:
    """Conversation half of CoreService. Requires self.planner (may be None, fail-closed)."""

    def _session_key(self, identity) -> tuple[str, str, str]:
        """Primary key of the chat session; the fixed isolation boundary."""
        return identity.tenant_id, identity.chat_id, identity.user_id

    def _cached_event(self, identity, event_id: str) -> dict | None:
        """Return the stored response of a replayed event; Forbidden if another chat owns it."""
        with self.sessions() as db:
            row = db.get(ConversationEvent, (identity.tenant_id, event_id))
            if row is None:
                return None
            if (row.chat_id, row.user_id) != (identity.chat_id, identity.user_id):
                raise Forbidden("事件身份不匹配")
            return row.response_json

    def _store_event(self, db, identity, event_id: str | None, response: dict) -> dict:
        """Record the response in the caller's transaction so replays never re-ask the LLM."""
        if event_id:
            db.add(ConversationEvent(tenant_id=identity.tenant_id, event_id=event_id,
                                     chat_id=identity.chat_id, user_id=identity.user_id,
                                     response_json=response))
        return response

    def handle_message(self, identity, text: str, event_id: str | None = None) -> dict:
        """Route one chat message. Raises Forbidden for non-allow-listed identities.

        Natural language only proposes; creation needs a confirm command. A replayed event_id
        returns the first response. Planner or proposal failures return action="rejected".
        """
        self.authorize(identity)
        if event_id and (cached := self._cached_event(identity, event_id)):
            return cached
        text = text.strip()
        try:
            if text in CONFIRM_COMMANDS:
                result = self.confirm_draft(identity, event_id=event_id)
            elif text in CANCEL_COMMANDS:
                result = self._cancel(identity, event_id)
            elif text.startswith(CREATE_PREFIX):
                result = self._legacy_create(identity, text[len(CREATE_PREFIX):], event_id)
            else:
                result = self._propose(identity, text, event_id)
        except Conflict as exc:
            result = outcome("rejected", str(exc), reasons=(str(exc),))
        # A rejection is deliberately NOT stored under the event id: it may be transient or
        # caused by configuration, and replaying it would keep refusing a retry that now works.
        return result

    def _legacy_create(self, identity, payload: str, event_id: str | None) -> dict:
        """Explicit structured /create: the user typed exact shots, so no proposal step."""
        request = CreationRequest.model_validate(json.loads(payload))
        created = self.create_project(identity, request, event_id=event_id)
        with self.sessions.begin() as db:
            row = session_row(db, identity, self.clock())
            row.active_project_id, row.updated_at = created["project_id"], self.clock()
            return self._store_event(db, identity, event_id,
                                     outcome("created", "项目已创建", project=created))

    def _snapshot(self, identity) -> dict:
        """Read what the planner needs: pending draft, active project head, shots, cast."""
        with self.sessions() as db:
            row = db.get(ConversationSession, self._session_key(identity))
            pending = db.get(PlanDraft, row.pending_draft_id) if row and row.pending_draft_id else None
            if pending is not None and pending.state != DRAFT_PENDING:
                pending = None
            snap = {"pending_id": row.pending_draft_id if row else None, "pending": None,
                    "project_id": None}
            if pending is not None:
                snap["pending"] = (pending.kind, pending.plan_json, pending.request_text,
                                   pending.project_id)
            project_id = (pending.project_id if pending is not None and pending.kind == KIND_REVISION
                          else (row.active_project_id if row and pending is None else None))
            if project_id:
                project = self._project(db, identity, project_id)
                snap.update(project_id=project_id, head=project.head_version_id,
                            shots=load_head_shots(db, project.head_version_id),
                            cast=load_cast(db, project_id))
            return snap

    @staticmethod
    def _reason_of(exc: Exception) -> str:
        """Class name plus a scrubbed, bounded message so the user sees why (e.g. the gateway
        said model_not_found), never a bare class name and never a credential."""
        detail = scrub_text(str(exc), max_chars=300).strip()
        return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__

    def _propose(self, identity, text: str, event_id: str | None) -> dict:
        """Ask the planner for a draft and persist it as pending. Never creates a Job."""
        if self.planner is None:
            return outcome("rejected", "LLM 编剧未启用", reasons=("planner_not_configured",))
        snap = self._snapshot(identity)
        pending = snap["pending"]
        try:
            if pending and pending[0] == KIND_STORY:
                kind, base_text = KIND_STORY, pending[2]
                plan = self.planner.revise_draft(StoryPlan.model_validate(pending[1]), text)
                reasons = check_story(plan, base_text)
            elif snap["project_id"]:
                kind, base_text = KIND_REVISION, text
                plan = self.planner.plan_revision(snap["head"], snap["shots"], snap["cast"], text)
                reasons = check_revision(plan, snap["head"], snap["shots"])
            else:
                kind, base_text = KIND_STORY, text
                plan = self.planner.plan_story(text)
                reasons = check_story(plan, base_text)
        except Exception as exc:  # noqa: BLE001 - any planner failure must reject, not crash
            reasons = tuple(getattr(exc, "violations", ()) or (self._reason_of(exc),))
            log("warn", "core", "draft_rejected", error=type(exc).__name__)
            return outcome("rejected", "草案未通过，已保留上一版草案", reasons=reasons)
        if reasons:
            return outcome("rejected", "草案未通过，已保留上一版草案", reasons=tuple(reasons))
        return self._save_proposal(identity, kind, base_text, plan, snap, event_id)

    def _save_proposal(self, identity, kind, base_text, plan, snap, event_id) -> dict:
        """Persist the draft with a CAS on the pending pointer (Conflict if a race won)."""
        now_s = self.clock()
        with self.sessions.begin() as db:
            row = session_row(db, identity, now_s)
            if row.pending_draft_id != snap["pending_id"]:
                raise Conflict("会话草案已被并发更新，请重新发送")
            draft = add_draft(
                db, identity, row, kind=kind, request_text=base_text, now_s=now_s,
                plan_json=plan.model_dump(mode="json"),
                project_id=snap["project_id"] if kind == KIND_REVISION else None,
                base_version_id=snap["head"] if kind == KIND_REVISION else None)
            log("info", "core", "draft_proposed", draft_id=draft.id, kind=kind)
            action = "propose_draft" if kind == KIND_STORY else "propose_revision"
            return self._store_event(db, identity, event_id, outcome(
                action, "已生成草案，回复“确认生成/确认修改”后才会开始生成视频",
                draft=draft_view(draft)))

    def get_draft(self, identity, draft_id: str | None = None) -> dict:
        """Preview a draft (default: the pending one). Forbidden across sessions; ValueError if none."""
        self.authorize(identity)
        with self.sessions() as db:
            if draft_id is None:
                row = db.get(ConversationSession, self._session_key(identity))
                draft_id = row.pending_draft_id if row else None
            if not draft_id:
                raise ValueError("当前没有待确认草案")
            return draft_view(owned_draft(db, identity, draft_id))

    def _cancel(self, identity, event_id: str | None) -> dict:
        """Drop the pending draft; it can no longer be confirmed."""
        with self.sessions.begin() as db:
            row = session_row(db, identity, self.clock())
            draft = db.get(PlanDraft, row.pending_draft_id) if row.pending_draft_id else None
            if draft is None or draft.state != DRAFT_PENDING:
                return outcome("rejected", "没有待确认草案", reasons=("no_pending_draft",))
            draft.state, draft.updated_at = DRAFT_CANCELLED, self.clock()
            row.pending_draft_id, row.updated_at = None, self.clock()
            return self._store_event(db, identity, event_id, outcome("reply", "草案已取消"))

    def confirm_draft(self, identity, draft_id: str | None = None,
                      event_id: str | None = None) -> dict:
        """Turn the pending draft into a project or a new version; the only job-creating path.

        Raises Forbidden (foreign draft), Conflict (head moved: draft marked stale) and
        ValueError (nothing to confirm). Confirming twice returns the first result unchanged.
        """
        self.authorize(identity)
        if event_id and (cached := self._cached_event(identity, event_id)):
            return cached
        with self.sessions() as db:
            row = db.get(ConversationSession, self._session_key(identity))
            draft_id = draft_id or (row.pending_draft_id if row else None)
            if draft_id is None:
                last = db.scalar(select(PlanDraft).where(
                    PlanDraft.tenant_id == identity.tenant_id, PlanDraft.chat_id == identity.chat_id,
                    PlanDraft.user_id == identity.user_id, PlanDraft.state == DRAFT_CONFIRMED
                ).order_by(PlanDraft.updated_at.desc()))
                if last is None:
                    return outcome("rejected", "没有待确认草案", reasons=("no_pending_draft",))
                return outcome("confirmed", "草案已确认", draft=draft_view(last),
                               project=last.result_json, replayed=True)
            draft = owned_draft(db, identity, draft_id)
            kind, state = draft.kind, draft.state
        if state == DRAFT_CONFIRMED:
            return outcome("confirmed", "草案已确认", draft=draft_view(draft),
                           project=draft.result_json, replayed=True)
        if state != DRAFT_PENDING:
            raise Conflict(f"草案状态为 {state}，不能确认")
        created = (self._confirm_story(identity, draft) if kind == KIND_STORY
                   else self._confirm_revision(identity, draft))
        return self._finish_confirm(identity, draft_id, created, event_id)

    def _confirm_story(self, identity, draft) -> dict:
        """Create the project; the derived event id makes a replay return the same project."""
        return self.create_project(identity, story_request(draft), event_id=f"draft:{draft.id}")

    def _version_of_draft(self, identity, draft) -> dict | None:
        """Return the version a revision draft already produced, or None."""
        with self.sessions() as db:
            project = self._project(db, identity, draft.project_id)
            for version in db.scalars(select(Version).where(Version.project_id == project.id)):
                if (version.patch_json or {}).get("source_draft_id") == draft.id:
                    jobs = list(db.scalars(select(Job.id).where(Job.version_id == version.id)))
                    return {"project_id": project.id, "version_id": version.id,
                            "job_ids": jobs, "replayed": True}
        return None

    def _confirm_revision(self, identity, draft) -> dict:
        """Apply the atomic patch exactly once per draft; a loser returns the winner's result.

        Decision rule (deliberate, not a retry): the patch is always attempted while the head
        is still the draft's base; the head CAS inside `apply_patch` is the only arbiter. When
        both actors race, the winner commits `Version` + moved head in one transaction, so a
        loser's CAS failure proves that commit is visible: it then re-reads the draft's version
        and returns that same result (idempotent). Only a conflict whose fresh snapshot holds
        no version carrying this draft id means another draft took the head: that draft is
        marked stale and the caller gets Conflict. Reading "head moved" first is racy -- it
        can observe the winner's head without its version -- which is why it is not consulted
        before attempting the patch.
        """
        if (done := self._version_of_draft(identity, draft)) is not None:
            return done
        try:
            return self.patch_version(identity, draft.project_id, revision_request(draft))
        except Conflict:
            if (done := self._version_of_draft(identity, draft)) is not None:
                return done
        with self.sessions.begin() as db:
            db.get(PlanDraft, draft.id).state = DRAFT_STALE
        raise Conflict("项目版本已更新，草案已失效，请重新描述修改")

    def _finish_confirm(self, identity, draft_id: str, created: dict, event_id) -> dict:
        """Mark the draft confirmed (state CAS) and move the session pointers atomically.

        Only the caller that flips pending -> confirmed writes the cast and pointers; a
        concurrent loser re-reads the winner's result, so nothing is written twice.
        """
        with self.sessions.begin() as db:
            won = db.execute(update(PlanDraft).where(
                PlanDraft.id == draft_id, PlanDraft.state == DRAFT_PENDING
            ).values(state=DRAFT_CONFIRMED, updated_at=self.clock(),
                     result_json=created)).rowcount == 1
            draft = db.get(PlanDraft, draft_id)
            if won:
                if draft.kind == KIND_STORY:
                    save_cast(db, created["project_id"], StoryPlan.model_validate(draft.plan_json))
                row = session_row(db, identity, self.clock())
                row.active_project_id, row.updated_at = created["project_id"], self.clock()
                if row.pending_draft_id == draft_id:
                    row.pending_draft_id = None
                log("info", "core", "draft_confirmed", draft_id=draft_id,
                    project_id=created["project_id"])
            response = outcome("confirmed", "已确认，开始生成", draft=draft_view(draft),
                               project=draft.result_json or created, replayed=not won)
            if event_id and db.get(ConversationEvent, (identity.tenant_id, event_id)) is None:
                self._store_event(db, identity, event_id, response)
            return response
