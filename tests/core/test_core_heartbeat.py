"""Heartbeat failure semantics: a transient error must not discard finished work.

Responsible for: proving that a transient exception in the lease heartbeat thread (a locked
database, a dropped connection) does not make the worker throw away a render or a delivery
that completed, and that a genuine lease loss still stops the stale worker.
Not responsible for: lease takeover by another worker (test_core_leases.py) or ffmpeg itself.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the old heartbeat treated any exception as "lease lost" and, after
the work finished, raised LeaseLost, which run_once swallows. A finished render was then
orphaned (an unregistered 60 s file) and rendered again after lease expiry, so the offline demo
counted 3 renders instead of 2 (audit task t13). Every wait below is on a threading.Event set
by the heartbeat stub, not on a sleep, so the tests are deterministic. The fenced commit still
decides the outcome: only an UPDATE that matches no row means the lease is really gone.
"""
import threading

from core_support import drain, request, worker
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from drama_bot.core.errors import LeaseLost
from drama_bot.core.models import Delivery, Job

WAIT_S = 3  # upper bound for an Event wait; only reached when the code under test is broken
FAST_LEASE_S = 0.3  # heartbeat interval is lease/3 floored at 0.1 s


def transient():
    return OperationalError("UPDATE jobs", {}, Exception("database is locked"))


def setup_render_wait(env, failure):
    """Return (service, worker, state): the render blocks until a second heartbeat call."""
    service, who, now = env
    service.create_project(who, request())
    w = worker(service)
    w.lease_seconds = FAST_LEASE_S
    state = {"rendering": False, "calls": 0, "second_beat": threading.Event()}
    real_heartbeat = service.heartbeat

    def heartbeat(job_id, token, seconds=120):
        if not state["rendering"]:
            return real_heartbeat(job_id, token, seconds)
        state["calls"] += 1
        if state["calls"] == 1:
            raise failure
        state["second_beat"].set()
        return real_heartbeat(job_id, token, seconds)

    real_render = w.renderer.render

    def render(req):
        state["rendering"] = True
        state["second_beat"].wait(WAIT_S)
        return real_render(req)

    service.heartbeat = heartbeat
    w.renderer.render = render
    return service, w, state, now


def test_transient_heartbeat_error_does_not_discard_a_finished_render(env):
    service, w, state, now = setup_render_wait(env, transient())
    drain(w, now, count=14)
    with service.sessions() as db:
        render_job = db.scalar(select(Job).where(Job.kind == "render"))
        assert render_job.state == "succeeded"
        assert render_job.attempts == 1, "the render was repeated after a transient error"
    assert len(w.renderer.calls) == 1, "a second render means the first result was discarded"
    assert state["second_beat"].is_set(), "heartbeat stopped after one transient error"


def test_real_lease_loss_still_stops_the_stale_worker(env):
    """Another worker takes the lease mid-render: the stale worker must not commit."""
    service, who, now = env
    service.create_project(who, request())
    w = worker(service)
    w.lease_seconds = FAST_LEASE_S
    loss_seen = threading.Event()
    real_heartbeat = service.heartbeat
    state = {"rendering": False}

    def heartbeat(job_id, token, seconds=120):
        try:
            return real_heartbeat(job_id, token, seconds)
        except LeaseLost:
            loss_seen.set()  # the REAL fenced UPDATE matched no row
            raise

    real_render = w.renderer.render

    def render(req):
        with service.sessions.begin() as db:  # a takeover: the row now carries another token
            job = db.scalar(select(Job).where(Job.kind == "render", Job.state == "rendering"))
            job.lease_token = "taken-over-by-another-worker"
        state["rendering"] = True
        loss_seen.wait(WAIT_S)
        return real_render(req)

    service.heartbeat = heartbeat
    w.renderer.render = render
    drain(w, now, count=8)
    assert state["rendering"] and loss_seen.is_set(), "no takeover or loss: nothing was proven"
    with service.sessions() as db:
        render_job = db.scalar(select(Job).where(Job.kind == "render"))
        assert render_job.state != "succeeded", "a worker that lost its lease must not commit"
        assert render_job.lease_token == "taken-over-by-another-worker"


def test_transient_error_while_sending_keeps_delivery_succeeded(env):
    service, who, now = env
    service.create_project(who, request())
    w = worker(service)
    drain(w, now, count=10)
    with service.sessions() as db:
        delivery = db.scalar(select(Delivery))
        assert delivery.state == "succeeded"  # baseline: the normal path works
    # Second project on a fresh service state: now break the delivery heartbeat once.
    service.create_project(who, request(), event_id="second")
    w.lease_seconds = FAST_LEASE_S
    state = {"calls": 0, "second_beat": threading.Event(), "sending": False}
    real_update = w._delivery_update

    def update(did, token, **values):
        if state["sending"] and set(values) == {"lease_expires_at"}:
            state["calls"] += 1
            if state["calls"] == 1:
                raise transient()
            state["second_beat"].set()
        return real_update(did, token, **values)

    real_send = w.transport.send_preview

    def send_preview(identity, key, delivery_id):
        state["sending"] = True
        state["second_beat"].wait(WAIT_S)
        return real_send(identity, key, delivery_id)

    w._delivery_update = update
    w.transport.send_preview = send_preview
    drain(w, now, count=14)
    with service.sessions() as db:
        states = sorted(d.state for d in db.scalars(select(Delivery)))
    assert states == ["succeeded", "succeeded"], states
    assert state["second_beat"].is_set(), "delivery heartbeat stopped after one transient error"
