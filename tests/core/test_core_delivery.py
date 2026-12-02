"""Delivery outbox, quality gate, review promotion and export.
Responsible for: the delivery outbox: fixed recipient, draft label, the quality gate, review
promotion, retry and export hashes.
Not responsible for: real Feishu transport behaviour (tests/media/test_feishu.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: an unknown send outcome must never be resent, and an unreviewed
final must never reach a user; failures are exercised by fakes that raise at chosen steps.
"""
from pathlib import Path

import pytest
from core_support import drain, request, worker
from sqlalchemy import select

from drama_bot.contracts import QualityEvidence
from drama_bot.core import Conflict
from drama_bot.core.models import Asset, Delivery


def test_fixed_recipient_and_draft_label(env):
    s, who, now = env
    s.create_project(who, request())
    s.create_project(who.model_copy(update={"chat_id": "chat2", "message_id": "m2"}), request())
    w = worker(s)
    drain(w, now, 20)
    assert {x[0].chat_id for x in w.transport.sent} == {"chat1", "chat2"}
    assert all("草稿" in x[2] for x in w.transport.sent)


def test_final_quality_gate_and_no_synthetic_review(env):
    s, who, now = env
    s.create_project(who, request(False))
    w = worker(s)
    drain(w, now)
    assert w.transport.uploads == 0
    with s.sessions() as db:
        d = db.scalar(select(Delivery))
        assert d.state == "quality_blocked"
    evidence = QualityEvidence(dialogue="passed", lip_sync="passed", speaker_identity="passed", reviewer="tester", evidence_uri="file:///review")
    with pytest.raises(ValueError):
        s.record_review(d.asset_id, evidence)
    with pytest.raises(Conflict):
        w.release_reviewed_delivery(d.id)


def test_unknown_delivery_does_not_resend(env):
    s, who, now = env
    s.create_project(who, request())
    w = worker(s)
    w.transport.fail_send = True
    drain(w, now)
    with s.sessions() as db:
        d = db.scalar(select(Delivery))
        assert d.state == "unknown_delivery" and d.file_key == "file-key"
    assert w.transport.uploads == 1
    with pytest.raises(Conflict):
        w.retry_delivery(who, d.id)


def test_review_promotes_exact_preview_asset(env):
    s, who, now = env
    s.create_project(who, request())
    w = worker(s)
    drain(w, now)
    with s.sessions.begin() as db:
        d = db.scalar(select(Delivery))
        # Simulate a real-provider fixture without making any external calls.
        a = db.get(Asset, d.asset_id)
        a.provenance = "provider"
    evidence = QualityEvidence(dialogue="passed", lip_sync="passed", speaker_identity="passed",
                               reviewer="operator", evidence_uri="file:///review")
    s.record_review(d.asset_id, evidence)
    final_id = w.release_reviewed_delivery(d.id)
    assert w.release_reviewed_delivery(d.id) == final_id
    with s.sessions() as db:
        final = db.get(Delivery, final_id)
        assert final.asset_id == d.asset_id and final.purpose == "final"
        assert final.identity_json == d.identity_json


def test_upload_failure_retries_only_delivery(env):
    s, who, now = env
    s.create_project(who, request())
    w = worker(s)
    upload = w.transport.upload
    w.transport.upload = lambda asset: (_ for _ in ()).throw(OSError())
    drain(w, now)
    with s.sessions() as db:
        d = db.scalar(select(Delivery))
        assert d.state == "failed"
    w.transport.upload = upload
    w.retry_delivery(who, d.id)
    drain(w, now)
    assert w.provider.submits == 2
    assert len(w.renderer.calls) == 1 and len(w.transport.sent) == 1


def test_export_hashes_and_missing_asset(env):
    s, who, now = env
    p = s.create_project(who, request())
    w = worker(s)
    drain(w, now)
    manifest = s.export_project(who, p["project_id"])
    assert len(manifest["assets"]) == 3
    Path(manifest["assets"][0]["path"]).write_bytes(b"corrupted")
    with pytest.raises(Conflict):
        s.export_project(who, p["project_id"])
