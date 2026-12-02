"""Atomic multi-shot patch: partial regeneration, rollback, CAS and legacy compatibility.
Responsible for: atomic multi-shot patches: only changed shots regenerate, a failure rolls
everything back, the parent version stays immutable and the head moves by compare-and-swap.
Not responsible for: planner proposals (tests/planner) or single-shot compatibility beyond the
legacy form.
Key exports: none; pytest collects the test functions.
Design and failure semantics: all-or-nothing is checked through job counts after a rejected
patch, and reuse is checked by identical asset hashes for untouched shots.
"""
import pytest
from core_support import drain, request, worker
from pydantic import ValidationError
from sqlalchemy import func, select

from drama_bot.contracts import ShotPatchOp
from drama_bot.core import Conflict, CreationRequest, PatchRequest
from drama_bot.core.models import Job, PlanDraft, Version


def three_shots():
    base = request()
    return CreationRequest(name="三镜", target_seconds=30,
                           shots=base.shots + (base.shots[0].model_copy(update={"shot_id": "s2"}),))


def multi(head, **ops):
    return PatchRequest(expected_head_version_id=head, patches=tuple(
        ShotPatchOp(shot_id=k, patch=v) for k, v in ops.items()))


def results(service, who, job_ids):
    return [service.get_job(who, j) for j in job_ids]


def test_multi_patch_regenerates_only_changed_shots(env):
    s, who, now = env
    p = s.create_project(who, three_shots())
    w = worker(s)
    drain(w, now)
    assert w.provider.submits == 3
    rev = s.patch_version(who, p["project_id"], multi(
        p["version_id"], s0={"prompt": "全新开场"}, s2={"duration_seconds": 8}))
    old, new = results(s, who, p["job_ids"]), results(s, who, rev["job_ids"])
    assert new[1]["state"] == "succeeded" and new[1]["result"] == old[1]["result"]
    assert new[0]["state"] == "queued" and new[2]["state"] == "queued"
    drain(w, now)
    assert w.provider.submits == 5, "exactly the two patched shots were regenerated"
    after = results(s, who, rev["job_ids"])
    assert after[1]["result"]["sha256"] == old[1]["result"]["sha256"]


def test_multi_patch_is_all_or_nothing(env):
    s, who, _ = env
    p = s.create_project(who, three_shots())
    bad_ops = [multi(p["version_id"], s0={"prompt": "ok"}, s1={"selected_asset_id": "x"}),
               multi(p["version_id"], s0={"prompt": "ok"}, nope={"prompt": "x"}),
               multi(p["version_id"], s0={"prompt": "ok"}, s1={"duration_seconds": 99})]
    for patch in bad_ops:
        with pytest.raises((ValueError, ValidationError)):
            s.patch_version(who, p["project_id"], patch)
    detail = s.get_project(who, p["project_id"])
    assert detail["head_version_id"] == p["version_id"] and len(detail["versions"]) == 1
    with s.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 4  # no jobs from failures


def test_parent_version_is_immutable_and_cas_enforced(env):
    s, who, _ = env
    p = s.create_project(who, three_shots())
    before = s.get_project(who, p["project_id"])["versions"][0]
    patch = multi(p["version_id"], s1={"prompt": "新"}, s2={"prompt": "新二"})
    s.patch_version(who, p["project_id"], patch)
    with pytest.raises(Conflict):
        s.patch_version(who, p["project_id"], patch)
    after = s.get_project(who, p["project_id"])
    assert after["versions"][0] == before and len(after["versions"]) == 2
    assert after["versions"][1]["parent_id"] == p["version_id"]


def test_legacy_single_shot_form_is_normalized():
    legacy = PatchRequest(expected_head_version_id="v", shot_id="s1", patch={"prompt": "x"})
    assert legacy.patches == (ShotPatchOp(shot_id="s1", patch={"prompt": "x"}),)
    assert (legacy.shot_id, legacy.patch) == ("s1", {"prompt": "x"})
    with pytest.raises(ValidationError):
        PatchRequest(expected_head_version_id="v", shot_id="s1", patch={"a": 1},
                     patches=[{"shot_id": "s1", "patch": {"a": 1}}])
    with pytest.raises(ValidationError):
        PatchRequest(expected_head_version_id="v", shot_id="s1")


def test_duplicate_shot_in_patches_is_rejected():
    op = ShotPatchOp(shot_id="s1", patch={"prompt": "x"})
    with pytest.raises(ValidationError):
        PatchRequest(expected_head_version_id="v", patches=(op, op))


def test_chat_revision_reuses_untouched_assets(chat_env):
    s, planner, who, now = chat_env
    s.handle_message(who, "故事")
    created = s.handle_message(who, "确认生成")["project"]
    w = worker(s)
    drain(w, now)
    old = results(s, who, created["job_ids"])
    planner.revision_ops = {"s1": {"prompt": "换成特写"}}
    proposal = s.handle_message(who, "把第二镜改成特写")
    assert proposal["action"] == "propose_revision"
    with s.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Version)) == 1, "no version yet"
    confirmed = s.handle_message(who, "确认修改")["project"]
    new = results(s, who, confirmed["job_ids"])
    assert [j["state"] for j in new[:3]] == ["succeeded", "queued", "succeeded"]
    assert new[0]["result"] == old[0]["result"] and new[2]["result"] == old[2]["result"]
    drain(w, now)
    assert w.provider.submits == 4


def test_revision_draft_goes_stale_when_head_moves(chat_env):
    s, _, who, _ = chat_env
    s.handle_message(who, "故事")
    created = s.handle_message(who, "确认生成")["project"]
    draft = s.handle_message(who, "改第二镜")["draft"]["draft_id"]
    s.patch_version(who, created["project_id"], multi(created["version_id"], s0={"prompt": "抢先"}))
    out = s.handle_message(who, "确认修改")
    assert out["action"] == "rejected"
    with s.sessions() as db:
        assert db.get(PlanDraft, draft).state == "stale"
        assert db.scalar(select(func.count()).select_from(Version)) == 2, "no extra version"


def test_revision_proposal_with_forbidden_keys_is_rejected(chat_env):
    s, planner, who, _ = chat_env
    s.handle_message(who, "故事")
    s.handle_message(who, "确认生成")
    planner.revision_ops = {"s1": {"reference_asset_ids": ["fabricated"]}}
    out = s.handle_message(who, "加参考图")
    assert out["action"] == "rejected"
    with s.sessions() as db:
        assert db.scalar(select(func.count()).select_from(PlanDraft)
                         .where(PlanDraft.kind == "revision")) == 0
