"""Two-phase conversation: no Job and no budget before an explicit confirmation.
Responsible for: the two-phase conversation: a proposal creates no Job and no budget, only an
explicit confirm creates jobs, and replays, restarts and races stay idempotent.
Not responsible for: HTTP routing (test_core_chat_api.py) or LLM output quality.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the proposal phase must never spend, so every test asserts job
count and SUM(Budget.used) before and after; concurrent confirms must yield one project or one
version, decided by the database, not by timing.
"""
import pytest
from core_support import drain, worker
from sqlalchemy import func, select

from drama_bot.core import Conflict, CoreService, Forbidden
from drama_bot.core.models import Budget, Job, PlanDraft, Project


def count(service, model):
    with service.sessions() as db:
        return db.scalar(select(func.count()).select_from(model))


def spent(service):
    """Total reserved paid submissions across all authorizations."""
    with service.sessions() as db:
        return db.scalar(select(func.coalesce(func.sum(Budget.used), 0)))


def test_chat_proposes_without_jobs_or_budget(chat_env):
    s, planner, who, now = chat_env
    out = s.handle_message(who, "写一个雨夜重逢的故事")
    assert out["action"] == "propose_draft" and out["draft"]["state"] == "pending_confirmation"
    w = worker(s)
    drain(w, now, 6)  # a running worker must find nothing to do
    assert (count(s, Job), count(s, Project), spent(s)) == (0, 0, 0)
    assert w.provider.submits == 0


def test_confirm_creates_jobs_but_spends_nothing_until_worker(chat_env):
    s, _, who, now = chat_env
    s.handle_message(who, "写一个雨夜重逢的故事")
    out = s.handle_message(who, "确认生成")
    assert out["action"] == "confirmed" and count(s, Job) == 4  # 3 shots + render
    assert spent(s) == 0, "confirmation itself must not reserve video budget"
    w = worker(s)
    drain(w, now)
    assert w.provider.submits == 3 and spent(s) == 3


def test_confirm_is_idempotent_by_event_and_by_draft(chat_env):
    s, _, who, _ = chat_env
    draft = s.handle_message(who, "故事")["draft"]["draft_id"]
    first = s.handle_message(who, "/confirm", event_id="e-confirm")
    again = s.handle_message(who, "/confirm", event_id="e-confirm")
    assert again == first
    replay = s.confirm_draft(who, draft)
    assert replay["project"] == first["project"] and replay["replayed"] is True
    assert count(s, Project) == 1 and count(s, Job) == 4


def test_replayed_chat_event_does_not_call_planner_twice(chat_env):
    s, planner, who, _ = chat_env
    one = s.handle_message(who, "故事", event_id="e1")
    two = s.handle_message(who, "故事", event_id="e1")
    assert one == two and planner.calls == ["plan_story"] and count(s, PlanDraft) == 1


def test_sessions_are_isolated_across_users_and_chats(chat_env):
    s, _, who, _ = chat_env
    draft = s.handle_message(who, "故事")["draft"]["draft_id"]
    other_user = who.model_copy(update={"user_id": "other"})
    other_chat = who.model_copy(update={"chat_id": "chat2"})
    with pytest.raises(Forbidden):
        s.confirm_draft(other_user, draft)
    with pytest.raises(Forbidden):
        s.get_draft(other_chat, draft)
    assert s.handle_message(other_user, "/confirm")["action"] == "rejected"
    assert s.handle_message(other_chat, "确认生成")["action"] == "rejected"
    assert count(s, Job) == 0, "a foreign confirm must never create jobs"
    with pytest.raises(Forbidden):
        s.handle_message(who.model_copy(update={"user_id": "intruder"}), "故事")


def test_pending_draft_survives_restart(chat_env):
    s, planner, who, now = chat_env
    draft = s.handle_message(who, "故事")["draft"]["draft_id"]
    reopened = CoreService(str(s.engine.url), ["u"], ["t"], s.asset_root,
                           clock=lambda: now[0], planner=planner)
    assert reopened.get_draft(who)["draft_id"] == draft
    assert reopened.handle_message(who, "确认生成")["action"] == "confirmed"
    assert count(reopened, Project) == 1


def test_planner_failure_keeps_previous_draft(chat_env):
    s, planner, who, _ = chat_env
    draft = s.handle_message(who, "故事")["draft"]["draft_id"]
    planner.fail = True
    out = s.handle_message(who, "把结局改成开放式")
    assert out["action"] == "rejected"
    assert any(r.startswith("TimeoutError") for r in out["reasons"]), out["reasons"]
    assert s.get_draft(who)["draft_id"] == draft
    assert s.get_draft(who)["state"] == "pending_confirmation"


def test_no_planner_is_fail_closed(tmp_path):
    s = CoreService(f"sqlite:///{tmp_path / 'db.sqlite'}", ["u"], ["t"], tmp_path / "a")
    who = __import__("drama_bot.contracts", fromlist=["Identity"]).Identity(
        tenant_id="t", user_id="u", chat_id="c", message_id="m")
    out = s.handle_message(who, "故事")
    assert out["action"] == "rejected" and out["reasons"] == ["planner_not_configured"]
    assert count(s, PlanDraft) == 0


def test_editing_pending_draft_supersedes_old_one(chat_env):
    s, planner, who, _ = chat_env
    first = s.handle_message(who, "故事")["draft"]["draft_id"]
    second = s.handle_message(who, "标题再改改")["draft"]
    assert planner.calls == ["plan_story", "revise_draft"]
    assert second["plan"]["title"].endswith("改")
    with s.sessions() as db:
        assert db.get(PlanDraft, first).state == "superseded"
    with pytest.raises(Conflict):
        s.confirm_draft(who, first)
    assert count(s, Job) == 0


def test_cancel_blocks_confirmation(chat_env):
    s, _, who, _ = chat_env
    s.handle_message(who, "故事")
    assert s.handle_message(who, "取消草案")["action"] == "reply"
    assert s.handle_message(who, "确认生成")["action"] == "rejected"
    assert count(s, Job) == 0


def test_asset_references_in_proposal_are_rejected(chat_env):
    s, planner, who, _ = chat_env
    planner.story_extra = {"reference_asset_ids": ("made-up-asset",)}
    out = s.handle_message(who, "故事")
    assert out["action"] == "rejected" and count(s, PlanDraft) == 0


def test_legacy_structured_create_still_works(chat_env):
    s, _, who, _ = chat_env
    body = ('{"name":"x","shots":[{"shot_id":"s0","prompt":"p","dialogue":'
            '[{"speaker_id":"甲","text":"你好"}]}]}')
    out = s.handle_message(who, "/create " + body)
    assert out["action"] == "created" and count(s, Job) == 2


def test_concurrent_story_confirm_creates_one_project(chat_env):
    from concurrent.futures import ThreadPoolExecutor

    s, _, who, _ = chat_env
    draft = s.handle_message(who, "故事")["draft"]["draft_id"]
    with ThreadPoolExecutor(4) as pool:
        outs = list(pool.map(lambda _: s.confirm_draft(who, draft), range(4)))
    assert len({o["project"]["project_id"] for o in outs}) == 1
    assert count(s, Project) == 1 and count(s, Job) == 4


def test_concurrent_revision_confirm_creates_one_version(chat_env):
    from concurrent.futures import ThreadPoolExecutor

    from drama_bot.core.models import Version

    s, _, who, _ = chat_env
    s.handle_message(who, "故事")
    s.handle_message(who, "确认生成")
    draft = s.handle_message(who, "改第二镜")["draft"]["draft_id"]
    with ThreadPoolExecutor(4) as pool:
        outs = list(pool.map(lambda _: s.confirm_draft(who, draft), range(4)))
    assert len({o["project"]["version_id"] for o in outs}) == 1
    assert count(s, Version) == 2 and count(s, Job) == 8


def test_confirm_loser_after_winner_commit_returns_winner_result(chat_env):
    """Force the race: the winner commits between the loser's pre-check and its head read.

    The loser must get the winner's version (idempotent), never "stale". Run without the
    fix, the loser reads the moved head, skips the patch and raises Conflict.
    """
    from drama_bot.core.draft_store import revision_request
    from drama_bot.core.models import Version

    s, _, who, _ = chat_env
    s.handle_message(who, "故事")
    project = s.handle_message(who, "确认生成")["project"]
    draft_id = s.handle_message(who, "改第二镜")["draft"]["draft_id"]
    real, calls = s._version_of_draft, []

    def winner_commits_after_first_precheck(identity, d):
        calls.append(1)
        found = real(identity, d)
        if len(calls) == 1:
            assert found is None
            s.patch_version(who, project["project_id"], revision_request(d))  # the winner
        return found

    s._version_of_draft = winner_commits_after_first_precheck
    out = s.confirm_draft(who, draft_id)
    assert out["action"] == "confirmed" and out["project"]["version_id"]
    with s.sessions() as db:
        assert db.get(PlanDraft, draft_id).state == "confirmed", "loser must not mark it stale"
        assert db.scalar(select(func.count()).select_from(Version)) == 2
    assert count(s, Job) == 8


def test_revision_draft_stale_when_other_version_took_head(chat_env):
    """A genuinely moved head (another version, not this draft's) is still a stale conflict."""
    from drama_bot.core.models import Version

    s, _, who, _ = chat_env
    s.handle_message(who, "故事")
    project = s.handle_message(who, "确认生成")["project"]
    draft_id = s.handle_message(who, "改第二镜")["draft"]["draft_id"]
    from drama_bot.contracts import ShotPatchOp
    from drama_bot.core import PatchRequest
    s.patch_version(who, project["project_id"], PatchRequest(
        expected_head_version_id=project["version_id"],
        patches=(ShotPatchOp(shot_id="s0", patch={"prompt": "别人抢先"}),)))
    with pytest.raises(Conflict):
        s.confirm_draft(who, draft_id)
    with s.sessions() as db:
        assert db.get(PlanDraft, draft_id).state == "stale"
        assert db.scalar(select(func.count()).select_from(Version)) == 2


def test_rejected_event_is_not_cached_so_a_retry_with_the_same_id_can_succeed(chat_env):
    """A fixed config must not stay blocked by an old rejection stored under the same event_id
    (found live: DRAMA_LLM_ENABLED was fixed but `--event-id e1` kept replaying the refusal)."""
    s, planner, who, _ = chat_env
    planner.fail = True
    first = s.handle_message(who, "故事", event_id="retry-me")
    assert first["action"] == "rejected"
    planner.fail = False  # the operator fixed the cause and re-sent the SAME event_id
    second = s.handle_message(who, "故事", event_id="retry-me")
    assert second["action"] == "propose_draft", "a rejection must not be replayed from cache"
    assert planner.calls.count("plan_story") == 2


def test_successful_event_is_still_replayed_without_calling_the_planner_again(chat_env):
    """The fix above must not weaken idempotency of the accepted turns."""
    s, planner, who, _ = chat_env
    one = s.handle_message(who, "故事", event_id="ok-1")
    two = s.handle_message(who, "故事", event_id="ok-1")
    assert one == two and planner.calls.count("plan_story") == 1


def test_gateway_error_detail_reaches_the_rejection_reasons(chat_env):
    """Live finding: the CLI showed only 'LLMRequestError' while the gateway said
    'model_not_found'; the scrubbed detail must reach the user, not just the class name."""
    s, planner, who, _ = chat_env
    planner.fail = True
    out = s.handle_message(who, "故事")
    assert out["action"] == "rejected"
    assert any("fake llm timeout" in reason for reason in out["reasons"]), out["reasons"]


def test_rejection_reasons_never_carry_a_credential(chat_env):
    """The detail shown to the user is scrubbed: a gateway echoing a key must not leak it."""
    s, planner, who, _ = chat_env

    def leaky(name):
        planner.calls.append(name)
        raise RuntimeError("HTTP 401 for Bearer abc123SECRETtoken and sk-live-ABCDEFGH123456")

    planner._guard = leaky
    out = s.handle_message(who, "故事")
    text = " ".join(out["reasons"])
    assert out["action"] == "rejected" and "RuntimeError" in text
    assert "abc123SECRETtoken" not in text and "sk-live-ABCDEFGH123456" not in text
