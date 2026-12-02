"""Event replay, reopen and tenant/user authorization of core reads.
Responsible for: event replay, reopening a project and tenant/user authorization of reads.
Not responsible for: delivery or worker behaviour.
Key exports: none; pytest collects the test functions.
Design and failure semantics: a replayed event returns the first result unchanged, and reads of
another owner's project fail without revealing that it exists.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from core_support import request
from sqlalchemy import select

from drama_bot.core import CoreService, Forbidden
from drama_bot.core.models import Job


def test_event_replay_and_reopen(env):
    s, who, now = env
    one = s.create_project(who, request(), event_id="event1")
    other = CoreService(str(s.engine.url), ["u"], ["t"], s.asset_root, clock=lambda: now[0])
    assert other.create_project(who, request(), event_id="event1") == one
    with s.sessions() as db:
        assert len(list(db.scalars(select(Job)))) == 3


def test_concurrent_event_replay(env):
    s, who, _ = env
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: s.create_project(who, request(), event_id="same"), range(2)))
    assert results[0] == results[1]


def test_project_and_event_authorization(env):
    s, who, _ = env
    p = s.create_project(who, request(), "e")
    attacker = who.model_copy(update={"user_id": "other"})
    for fn, args in [(s.get_project, (p["project_id"],)), (s.get_job, (p["job_ids"][0],)),
                     (s.create_project, (request(), "e"))]:
        with pytest.raises(Forbidden):
            fn(attacker, *args)
    with pytest.raises(Forbidden):
        s.get_project(who.model_copy(update={"tenant_id": "bad"}), p["project_id"])
