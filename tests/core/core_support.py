"""Shared offline fakes for core tests.

Responsible for: fake provider/renderer/transport and small builders used by every
tests/core module. Not responsible for fixtures (see conftest.py) or assertions.
Key exports: request, make_asset, FakeProvider, FakeRenderer, FakeTransport, worker, drain.
Design: fakes never touch the network; the paid authorization below is test-only and the
fake provider cannot spend anything real.
Responsible for: shared offline fakes for the worker tests: provider, renderer, transport, a
worker builder and a drain loop.
Not responsible for: fixtures (conftest.py) or assertions.
Key exports: request, make_asset, FakeProvider, FakeRenderer, FakeTransport, worker, drain.
Design and failure semantics: the fakes never touch the network, and the paid authorization
built here is test-only: the fake provider cannot spend anything real.
"""
import hashlib

from drama_bot.config import Settings
from drama_bot.contracts import (
    AssetResult,
    DialogueLine,
    PollResult,
    ShotSpec,
    Submission,
)
from drama_bot.core import CreationRequest, Worker


def request(preview=True):
    return CreationRequest(name="对白", preview=preview, target_seconds=20, shots=tuple(
        ShotSpec(shot_id=f"s{i}", prompt="角色面对镜头开口说中文", dialogue=(DialogueLine(speaker_id="甲", text="你好"),))
        for i in range(2)))


def make_asset(service, name="clip", provenance="synthetic"):
    path = service.asset_root / f"{name}.mp4"
    path.write_bytes(b"test-only-not-real-video-" + name.encode())
    return AssetResult(path=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), duration_seconds=10,
                       has_audio=True, provenance=provenance)


class FakeProvider:
    def __init__(self, service):
        self.service = service
        self.submits, self.polls, self.downloads = 0, [], 0
        self.fail_submit = False
        self.fail_download = False

    def submit(self, request):
        self.submits += 1
        if self.fail_submit:
            raise TimeoutError("ambiguous")
        return Submission(provider_task_id=f"provider-{request.job_id}")

    def poll(self, task_id):
        self.polls.append(task_id)
        return PollResult(state="succeeded", download_url="https://example.invalid/video")

    def download(self, url, destination):
        self.downloads += 1
        if self.fail_download:
            raise OSError("offline")
        return make_asset(self.service, destination.stem)


class FakeRenderer:
    def __init__(self, service):
        self.service = service
        self.calls = []

    def render(self, request):
        self.calls.append(request)
        return make_asset(self.service, request.output_path.stem)


class FakeTransport:
    def __init__(self):
        self.uploads, self.sent = 0, []
        self.fail_send = False

    def upload(self, asset):
        self.uploads += 1
        return "file-key"

    def send_preview(self, identity, key, delivery_id):
        if self.fail_send:
            raise TimeoutError()
        self.sent.append((identity, delivery_id, "草稿，质量未验证"))
        return "message-id"

    def send(self, *args):
        raise AssertionError("unreviewed final must never send")


def worker(service, enabled=True):
    provider, renderer, transport = FakeProvider(service), FakeRenderer(service), FakeTransport()
    # Explicit synthetic-only test authorization; fake provider cannot access network.
    settings = Settings(paid_calls_enabled=enabled, paid_authorization_id="test-only", max_paid_submissions=20,
                        ppapi_api_key="fake-not-a-secret")
    return Worker(service, provider, renderer, transport, settings)


def drain(w, now, count=12):
    for _ in range(count):
        w.run_once()
        now[0] += 6
