"""Crash/lease-takeover recovery: immutable attempt outputs, no double spend.
Responsible for: crash and lease-takeover recovery: a retried attempt never reuses a published
output and a stale worker cannot register an asset.
Not responsible for: heartbeat error handling (test_core_heartbeat.py) or normal flow.
Key exports: none; pytest collects the test functions.
Design and failure semantics: outputs are immutable per attempt, so a takeover leaves an
inspectable orphan instead of overwriting; double spend is checked through submit counts.
"""
import pytest
from core_support import drain, request, worker
from sqlalchemy import select

from drama_bot.core import LeaseLost
from drama_bot.core.models import Asset, Delivery, Job


@pytest.mark.parametrize("stage", ["download", "render"])
@pytest.mark.parametrize("hard_crash", [True, False])
def test_published_output_retry_uses_new_attempt(env, stage, hard_crash):
    """Publish then die before registration; immutable orphan must not block recovery."""
    s, who, now = env
    created = s.create_project(who, request())
    w = worker(s)
    if stage == "render":
        w.run_once()
        w.run_once()
    original = w.provider.download if stage == "download" else w.renderer.render
    published = []

    def publish_then_crash(*args):
        path = args[1] if stage == "download" else args[0].output_path
        assert not path.exists(), "adapter must never overwrite an existing output"
        original(*args)
        published.append((path, path.read_bytes()))
        if hard_crash:
            raise SystemExit("simulated process death after atomic file publication")
        raise OSError("simulated failure after atomic file publication")

    if stage == "download":
        w.provider.download = publish_then_crash
    else:
        w.renderer.render = publish_then_crash
    if hard_crash:
        with pytest.raises(SystemExit):
            w.run_once()
    else:
        w.run_once()
    with s.sessions() as db:
        failed = db.scalar(select(Job).where(Job.state == ("downloading" if stage == "download" else "rendering"))) if hard_crash else db.scalar(select(Job).where(Job.state == "failed"))
        jid, token = failed.id, failed.lease_token
        assert not list(db.scalars(select(Asset).where(Asset.path == str(published[0][0]))))
    if not hard_crash:
        s.retry_job(who, jid)
    now[0] += 121
    def immutable_retry(*args):
        path = args[1] if stage == "download" else args[0].output_path
        assert not path.exists(), "retry must use a new immutable output path"
        return original(*args)

    if stage == "download":
        w.provider.download = immutable_retry
    else:
        w.renderer.render = immutable_retry
    drain(w, now)
    recovered = s.get_job(who, jid)
    assert recovered["state"] == "succeeded"
    with pytest.raises(LeaseLost):
        s.save_job(jid, token, state="failed")
    with s.sessions() as db:
        asset = db.get(Asset, recovered["result"]["asset_id"])
        assert asset.path != str(published[0][0])
        assert jid in asset.path
        assert len(list(db.scalars(select(Delivery)))) == 1
    assert published[0][0].read_bytes() == published[0][1]
    assert w.provider.submits == 2  # no paid resubmission for the crashed shot
    # A restart AFTER the successful registration must reuse assets and never redo work.
    calls = (w.provider.downloads, len(w.renderer.calls))
    drain(w, now)
    assert calls == (w.provider.downloads, len(w.renderer.calls))
    manifest = s.export_project(who, created["project_id"])
    assert len(manifest["assets"]) == 3


def test_render_lease_takeover_rolls_back_stale_asset_registration(env):
    s, who, now = env
    s.create_project(who, request())
    w = worker(s)
    w.run_once()
    w.run_once()
    original = w.renderer.render
    orphan = []
    successor = []

    def publish_and_takeover(req):
        result = original(req)
        orphan.append(result.path)
        now[0] += 121
        successor.append(s.claim("successor", 120))
        return result  # stale worker now tries register_asset + fenced success

    w.renderer.render = publish_and_takeover
    w.run_once()
    with s.sessions() as db:
        assert not list(db.scalars(select(Asset).where(Asset.path == str(orphan[0]))))
        assert not list(db.scalars(select(Delivery)))
    w.renderer.render = original
    w._render(successor[0])
    assert s.get_job(who, successor[0].id)["state"] == "succeeded"
    assert orphan[0].exists()
    assert w.renderer.calls[-1].output_path != orphan[0]
    assert w.provider.submits == 2
