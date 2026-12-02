"""Lease fencing, unknown submissions and paid-call gates in the worker.
Responsible for: lease fencing, unknown submissions and the paid-call gates in the worker.
Not responsible for: heartbeat error classification (test_core_heartbeat.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: a worker whose lease expired must lose every write, and an
ambiguous submit becomes unknown_submission instead of being retried, because a retry could bill
twice.
"""
import pytest
from core_support import drain, request, worker

from drama_bot.core import Conflict, LeaseLost
from drama_bot.core.models import Budget


def test_lease_recovery_fencing_unknown(env):
    s, who, now = env
    s.create_project(who, request())
    j = s.claim("one", 10)
    s.save_job(j.id, j.lease_token, state="submitting", submission_intent={"test": True})
    now[0] += 11
    s.claim("two", 10)
    assert s.get_job(who, j.id)["state"] == "unknown_submission"
    with pytest.raises(LeaseLost):
        s.save_job(j.id, j.lease_token, state="succeeded")
    with pytest.raises(Conflict):
        s.retry_job(who, j.id)
    s.reconcile_submission(who, j.id, "confirmed-provider-id")
    assert s.get_job(who, j.id)["provider_task_id"] == "confirmed-provider-id"


def test_expired_lease_new_token(env):
    s, who, now = env
    s.create_project(who, request())
    j = s.claim("one", 10)
    now[0] += 11
    newer = s.claim("two", 10)
    assert newer.id == j.id and newer.lease_token != j.lease_token
    with pytest.raises(LeaseLost):
        s.heartbeat(j.id, j.lease_token)


def test_disabled_never_submits(env):
    s, who, now = env
    p = s.create_project(who, request())
    w = worker(s, False)
    drain(w, now, 4)
    assert w.provider.submits == 0
    assert s.get_job(who, p["job_ids"][0])["state"] == "blocked"


def test_ambiguous_submit_never_retried(env):
    s, who, now = env
    p = s.create_project(who, request())
    w = worker(s)
    w.provider.fail_submit = True
    drain(w, now)
    assert w.provider.submits == 2
    assert s.get_job(who, p["job_ids"][0])["state"] == "unknown_submission"
    with s.sessions() as db:
        assert db.get(Budget, "test-only").used == 2


def test_download_retry_preserves_provider_id(env):
    s, who, now = env
    p = s.create_project(who, request())
    w = worker(s)
    w.provider.fail_download = True
    drain(w, now, 4)
    assert w.provider.submits == 2
    for jid in p["job_ids"][:-1]:
        assert s.get_job(who, jid)["state"] == "failed"
        s.retry_job(who, jid)
    w.provider.fail_download = False
    drain(w, now)
    assert w.provider.submits == 2
    assert len(w.provider.polls) == 2
    assert len(w.transport.sent) == 1


def test_restarted_provider_id_polls_without_submit(env):
    s, who, now = env
    s.create_project(who, request())
    j = s.claim("crashed", 10)
    s.save_job(j.id, j.lease_token, state="generating", provider_task_id="saved-id")
    now[0] += 11
    w = worker(s)
    w.run_once()
    assert w.provider.submits == 0
    assert w.provider.polls == ["saved-id"]
    assert s.get_job(who, j.id)["state"] == "succeeded"
