"""Where is my video? The read-only outputs report must tell the truth about every stage.

Responsible for: proving `CoreService.project_outputs` reports per-shot and final-render state,
the real file path, whether the file exists and still matches its hash, why a shot is stuck,
and that it never reveals another owner's project or spends anything.
Not responsible for: producing the videos (worker tests) or the CLI argument parsing.
Key exports: none; pytest collects the test functions.
Design and failure semantics: a project nobody generated yet must say so plainly ("no video
yet" with the blocking reason) instead of an empty list, because that was the real question
that prompted this command. A path is only reported as `ready` when the file exists AND its
sha256 matches the registered asset; a missing or edited file is reported, never hidden.
"""
import pytest
from core_support import drain, request, worker
from sqlalchemy import select

from drama_bot.contracts import Identity
from drama_bot.core import Forbidden
from drama_bot.core.models import Asset, Job


def blocked_budget_worker(service):
    """A worker whose paid gate is closed, so every shot ends blocked (the user's real case)."""
    return worker(service, enabled=False)


def test_nothing_generated_says_so_and_names_the_blocker(env):
    service, who, now = env
    created = service.create_project(who, request())
    drain(blocked_budget_worker(service), now, 6)
    out = service.project_outputs(who, created["project_id"])
    assert out["final"]["status"] == "queued"
    assert "cannot finish" in out["final"]["reason"], out["final"]
    assert out["videos_on_disk"] == 0
    assert {s["status"] for s in out["shots"]} == {"blocked"}
    assert all("PaidCallsDisabled" in s["reason"] for s in out["shots"]), out["shots"]
    assert "没有任何视频" in out["summary"]


def test_ready_final_and_shots_report_real_paths_and_hashes(env):
    service, who, now = env
    created = service.create_project(who, request())
    drain(worker(service), now)
    out = service.project_outputs(who, created["project_id"])
    assert out["final"]["status"] == "ready", out["final"]
    assert out["final"]["path"].endswith(".mp4") and out["final"]["exists"] is True
    assert out["final"]["hash_ok"] is True
    assert [s["status"] for s in out["shots"]] == ["ready", "ready"]
    assert out["videos_on_disk"] == 3  # 2 shots + 1 composed render
    assert out["quality"] == "unverified" and "未验证" in out["summary"]


def test_a_deleted_file_is_reported_missing_not_ready(env):
    service, who, now = env
    created = service.create_project(who, request())
    drain(worker(service), now)
    with service.sessions() as db:
        final = db.scalar(select(Job).where(Job.kind == "render"))
        path = db.get(Asset, final.result_json["asset_id"]).path
    __import__("pathlib").Path(path).unlink()
    out = service.project_outputs(who, created["project_id"])
    assert out["final"]["status"] == "missing_file" and out["final"]["exists"] is False
    assert out["videos_on_disk"] == 2


def test_an_edited_file_fails_the_hash_check(env):
    service, who, now = env
    created = service.create_project(who, request())
    drain(worker(service), now)
    with service.sessions() as db:
        final = db.scalar(select(Job).where(Job.kind == "render"))
        path = db.get(Asset, final.result_json["asset_id"]).path
    with open(path, "ab") as handle:
        handle.write(b"tampered")
    out = service.project_outputs(who, created["project_id"])
    assert out["final"]["exists"] is True and out["final"]["hash_ok"] is False
    assert out["final"]["status"] == "hash_mismatch"


def test_another_owner_cannot_read_the_outputs(env):
    service, who, now = env
    created = service.create_project(who, request())
    intruder = Identity(tenant_id="t", user_id="other", chat_id="c2", message_id="m")
    with pytest.raises(Forbidden):
        service.project_outputs(intruder, created["project_id"])


def test_reading_outputs_creates_no_job_and_spends_nothing(env):
    service, who, now = env
    created = service.create_project(who, request())
    with service.sessions() as db:
        before = len(list(db.scalars(select(Job))))
    service.project_outputs(who, created["project_id"])
    service.project_outputs(who, created["project_id"])
    with service.sessions() as db:
        assert len(list(db.scalars(select(Job)))) == before


def test_specific_older_version_can_be_inspected(env):
    service, who, now = env
    created = service.create_project(who, request())
    drain(worker(service), now)
    out = service.project_outputs(who, created["project_id"], created["version_id"])
    assert out["version_id"] == created["version_id"]
    with pytest.raises(Forbidden):
        service.project_outputs(who, created["project_id"], "not-a-version-of-this-project")


def test_a_real_version_of_another_project_is_not_readable_through_this_one(env):
    """A version id that EXISTS but belongs to a different project must be refused: an id
    that merely does not exist would pass even with no ownership check (found by mutation)."""
    service, who, now = env
    mine = service.create_project(who, request(), event_id="a")
    other = service.create_project(who, request(), event_id="b")
    assert mine["version_id"] != other["version_id"]
    with pytest.raises(Forbidden):
        service.project_outputs(who, mine["project_id"], other["version_id"])
