"""Offline end-to-end: mocked deepseek-v3, fake H3 provider, real FFmpeg, two-phase confirm.

Responsible for: proving the whole chain with zero real network and zero paid calls: one
sentence to a 6-shot draft, natural-language draft revision, confirm to v1 (jobs and budget
zero until then), a 2-shot revision proposal, confirm to v2, and unchanged shots reusing
their v1 assets bit-for-bit; plus event_sink receipt behaviour (graceful without Feishu,
secret-free text).
Not responsible for: real deepseek-v3 output quality, real Feishu delivery, Chinese dialogue
or lip-sync quality (see docs/reference/known-gaps.md; none is verified here).
Key exports: none; pytest collects the test functions.
Design and failure semantics: the LLM gateway is httpx.MockTransport (a handler that never
opens a socket), the provider renders local synthetic-looking clips with real ffmpeg, and
every paid gate (paid_calls_enabled, authorization id, budget) is test-only. Assertions count
gateway requests, provider submits and the budget row, so "zero real calls" is checked, not
assumed. The receipt assertions prove secrets never reach user-facing text.
"""
import json
import shutil
import subprocess

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from drama_bot.config import Settings
from drama_bot.contracts import (
    AssetResult,
    Identity,
    PollResult,
    QualityEvidence,
    Submission,
)
from drama_bot.core.models import Asset, Budget, Job
from drama_bot.core.worker import Worker
from drama_bot.media.video import FFmpegRenderer, file_hash
from drama_bot.runtime import event_sink, planner_for, service_for

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")

LLM_SECRET = "sk-test-SECRET-0123456789"
LIN = {"speaker_id": "lin", "name": "林夏", "appearance": "短发圆脸，左眉有痣",
       "wardrobe": "红色连帽卫衣", "voice_style": "清亮的少女声"}
ZHOU = {"speaker_id": "zhou", "name": "周野", "appearance": "高个寸头，戴黑框眼镜",
        "wardrobe": "深灰西装", "voice_style": "低沉沉稳的男声"}


def shot(i, lines, scene="雨夜的天台上两人对视"):
    return {"scene_prompt": scene, "duration_seconds": 10, "on_screen": ["lin", "zhou"],
            "dialogue": [{"speaker_id": s, "text": t} for s, t in lines]}


def story_reply(title="雨夜重逢", changed=None):
    lines = [("lin", "你终于来了"), ("zhou", "我买了两把伞"), ("lin", "先说正事"),
             ("zhou", "文件在包里"), ("lin", "明天见"), ("zhou", "路上小心")]
    if changed:
        lines = list(lines)
        lines[changed[0]] = (changed[1], changed[2])
    return {"title": title, "summary": "雨夜和解",
            "characters": [LIN, ZHOU],
            "shots": [shot(i, [lines[i]]) for i in range(6)]}


def revision_reply():
    return {"intent": "mixed", "summary": "改第二镜台词与第五镜场景",
            "edits": [
                {"shot_id": "s02", "dialogue": [{"speaker_id": "lin", "text": "新的台词，短一点"}]},
                {"shot_id": "s05", "scene_prompt": "便利店门口的灯光下，两人撑伞告别"},
            ]}


class Gateway:
    """Mock deepseek-v3: serves scripted replies in order, records every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]})


class FakeProvider:
    """Local ffmpeg clip per shot; records submits; never opens a network socket."""

    def __init__(self, workdir):
        self.workdir = workdir
        self.submits = 0
        self.clips = {}

    def submit(self, request):
        self.submits += 1
        path = self.workdir / f"clip-{request.shot.shot_id}-{self.submits}.mp4"
        # Each submit renders different pixels, so a regenerated shot cannot collide with the
        # reused one; otherwise "changed" shots would be indistinguishable by hash.
        colour = f"0x{self.submits * 37 % 256:02x}{(self.submits * 91) % 256:02x}40"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
             f"color=c={colour}:size=160x288:rate=24", "-f", "lavfi", "-i",
             f"sine=frequency={330 + self.submits * 11}:sample_rate=48000", "-t",
             str(request.shot.duration_seconds), "-c:v", "libx264", "-preset", "ultrafast",
             "-c:a", "aac", str(path)], check=True, capture_output=True, timeout=60)
        self.clips[f"task-{self.submits}"] = path
        return Submission(provider_task_id=f"task-{self.submits}")

    def poll(self, provider_task_id):
        return PollResult(state="succeeded", download_url=f"fake://{provider_task_id}")

    def download(self, url, destination):
        source = self.clips[url.removeprefix("fake://")]
        destination.write_bytes(source.read_bytes())
        return AssetResult(path=destination, sha256=file_hash(destination),
                           duration_seconds=10, has_audio=True, provenance="provider",
                           quality=QualityEvidence())


class FakeTransport:
    """Records draft previews; refuses final sends (previews are the only legal output)."""

    def __init__(self):
        self.texts = []

    def upload(self, asset):
        return "file-key-" + asset.sha256[:8]

    def send_preview(self, identity, file_key, delivery_id):
        return "preview-" + delivery_id

    def send(self, *args):
        raise AssertionError("unreviewed final must never send")

    def send_text(self, identity, text, dedupe_key):
        self.texts.append(text)
        return "receipt-" + dedupe_key


def e2e_settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'e2e.db'}", asset_root=tmp_path / "assets",
        allowed_user_ids=("u",), allowed_tenant_ids=("t",),
        local_tenant_id="t", local_user_id="u", local_chat_id="c",
        paid_calls_enabled=True, paid_authorization_id="offline-e2e",
        max_paid_submissions=20, ppapi_api_key="not-a-real-key",
        llm_enabled=True, llm_base_url="https://gw.example.test",
        llm_api_key=SecretStr(LLM_SECRET), llm_model="deepseek-v3")


def drain(worker, now, service, version_id, limit=80):
    for _ in range(limit):
        worker.run_once()
        now[0] += 6
        with service.sessions() as db:
            states = [j.state for j in db.scalars(
                select(Job).where(Job.version_id == version_id))]
            if states and set(states) == {"succeeded"}:
                return
    raise AssertionError("jobs did not finish: " + repr(states))


def job_assets(service, version_id):
    with service.sessions() as db:
        out = {}
        for job in db.scalars(select(Job).where(Job.version_id == version_id,
                                                Job.kind == "generate")):
            out[job.shot_id] = db.get(Asset, job.result_json["asset_id"]).sha256
        return out


def test_full_two_phase_flow_offline(tmp_path):
    gateway = Gateway([story_reply(), story_reply("雨夜重逢·修订", changed=(0, "lin", "我等了很久")),
                       revision_reply()])
    provider = FakeProvider(tmp_path)
    settings = e2e_settings(tmp_path)
    now = [1000.0]
    service = service_for(settings, planner=planner_for(
        settings, transport=httpx.MockTransport(gateway)))
    service.clock = lambda: now[0]
    who = Identity(tenant_id="t", user_id="u", chat_id="c", message_id="m1")

    # Phase 1: one sentence proposes a 6-shot draft; nothing is generated yet.
    r1 = service.handle_message(who, "写一个雨夜重逢的六镜短剧", "e1")
    assert r1["action"] == "propose_draft", r1
    plan = r1["draft"]["plan"]
    assert len(plan["shots"]) == 6 and "林夏" in json.dumps(plan, ensure_ascii=False)
    with service.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Job)) == 0
        assert db.get(Budget, "offline-e2e") is None
    assert provider.submits == 0

    # Phase 1b: natural-language revision of the pending draft.
    r2 = service.handle_message(who, "把第一句台词改得更有等待感", "e2")
    assert r2["action"] == "propose_draft", r2

    # Phase 2: explicit confirm creates v1 and only now any job.
    r3 = service.handle_message(who, "确认生成", "e3")
    assert r3["action"] == "confirmed", r3
    v1 = r3["project"]["version_id"]
    worker = Worker(service, provider, FFmpegRenderer(), FakeTransport(), settings)
    drain(worker, now, service, v1)
    assert provider.submits == 6
    v1_hashes = job_assets(service, v1)
    assert len(v1_hashes) == 6

    # Phase 3: one sentence rewrites exactly two shots of the confirmed project.
    r4 = service.handle_message(who, "第二镜台词换掉，第五镜改到便利店门口", "e4")
    assert r4["action"] == "propose_revision", r4
    rplan = r4["draft"]["plan"]
    assert sorted(rplan["affected_shot_ids"]) == ["s02", "s05"]
    assert len(rplan["reused_shot_ids"]) == 4
    with service.sessions() as db:  # a revision proposal still creates no job and no new spend
        assert db.scalar(select(func.count()).select_from(Job)) == 7  # only v1's jobs
        assert db.get(Budget, "offline-e2e").used == 6
    r5 = service.handle_message(who, "确认修改", "e5")
    assert r5["action"] == "confirmed", r5
    v2 = r5["project"]["version_id"]
    assert v2 != v1
    drain(worker, now, service, v2)
    assert provider.submits == 8  # 6 for v1 plus exactly the 2 affected shots

    with service.sessions() as db:
        assert db.get(Budget, "offline-e2e").used == 8
    v2_hashes = job_assets(service, v2)
    for shot_id, digest in v1_hashes.items():
        if shot_id in ("s02", "s05"):
            assert v2_hashes[shot_id] != digest, shot_id
        else:
            assert v2_hashes[shot_id] == digest, shot_id
    # Every LLM call stayed inside the mock; every provider call was local ffmpeg.
    assert len(gateway.requests) == 3
    assert all(r.url.host == "gw.example.test" for r in gateway.requests)
    service.engine.dispose()


def test_event_sink_receipts_and_graceful_degradation(tmp_path):
    gateway = Gateway([story_reply()])
    settings = e2e_settings(tmp_path)
    service = service_for(settings, planner=planner_for(
        settings, transport=httpx.MockTransport(gateway)))
    who = Identity(tenant_id="t", user_id="u", chat_id="c", message_id="m1")

    no_feishu = event_sink(service, settings, transport=None)
    result = no_feishu(who, "e9", "写一个短剧")
    assert result["action"] == "propose_draft"
    assert result["receipt_sent"] is False
    assert "确认生成" in result["receipt"] and "尚未生成任何视频" in result["receipt"]
    assert LLM_SECRET not in result["receipt"] and "sk-" not in result["receipt"]

    transport = FakeTransport()
    with_feishu = event_sink(service, settings, transport=transport)
    result2 = with_feishu(who, "e10", "确认生成")
    assert result2["receipt_sent"] is True and transport.texts
    assert LLM_SECRET not in transport.texts[-1]
    service.engine.dispose()


def test_http_chat_is_disabled_by_default_without_network(tmp_path):
    """No explicit llm_enabled: /chat must refuse and no gateway request may exist."""
    from fastapi.testclient import TestClient

    from drama_bot.app import create_app

    gateway = Gateway([story_reply()])
    settings = e2e_settings(tmp_path).model_copy(update={"llm_enabled": False})
    settings = Settings(**{**settings.model_dump(), "local_api_token": "local-test",
                           "llm_api_key": SecretStr(LLM_SECRET)})
    with TestClient(create_app(settings)) as client:
        response = client.post("/chat", json={"text": "写一个短剧"},
                               headers={"Authorization": "Bearer local-test"})
        assert response.status_code == 200
        body = response.json()
        assert body["action"] == "rejected" and "planner_not_configured" in body["reasons"]
    assert gateway.requests == []


def test_http_chat_proposes_with_mock_gateway(tmp_path):
    from fastapi.testclient import TestClient

    from drama_bot.app import create_app

    gateway = Gateway([story_reply()])
    settings = e2e_settings(tmp_path).model_copy(update={"local_api_token": "local-test"})
    settings = Settings(**settings.model_dump())
    app = create_app(settings, planner=planner_for(
        settings, transport=httpx.MockTransport(gateway)))
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer local-test"}
        body = client.post("/chat", json={"text": "写一个雨夜短剧", "event_id": "h1"},
                           headers=headers).json()
        assert body["action"] == "propose_draft"
        draft = client.get("/draft", headers=headers).json()
        assert draft["kind"] == "story" and len(draft["plan"]["shots"]) == 6
        confirmed = client.post("/drafts/confirm", json={"event_id": "h2"},
                                headers=headers).json()
        assert confirmed["action"] == "confirmed"
    assert len(gateway.requests) == 1
