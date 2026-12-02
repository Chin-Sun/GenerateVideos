"""The three-shot trial runner must complete end-to-end with a fake provider.

This proves the runner's orchestration (create -> generate -> download -> render ->
draft delivery -> evidence export) works, without any network or paid request.
It does NOT prove Chinese dialogue or lip sync quality.
Responsible for: running the three-shot trial runner end to end with a fake provider and real
FFmpeg.
Not responsible for: Chinese dialogue or lip-sync quality, and any paid request.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the evidence log must never mark quality as passed, and the fake
transport raises if a final (not preview) send is attempted.
"""
import json
import subprocess

from drama_bot.config import Settings
from drama_bot.contracts import AssetResult, PollResult, QualityEvidence
from drama_bot.core.worker import Worker
from drama_bot.media.video import FFmpegRenderer, file_hash
from drama_bot.trial import run


class FakeProvider:
    """Local 8s clip per shot; records that submit was requested, never contacts network."""

    def __init__(self, workdir):
        self.workdir = workdir
        self.submits = 0
        self.clips = {}

    def submit(self, request):
        from drama_bot.contracts import Submission
        self.submits += 1
        path = self.workdir / f"clip-{request.shot.shot_id}.mp4"
        if not path.exists():
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                 "testsrc2=size=144x256:rate=24", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000", "-t",
                 str(request.shot.duration_seconds), "-c:v", "libx264", "-preset",
                 "ultrafast", "-c:a", "aac", str(path)], check=True)
        self.clips[f"task-{request.shot.shot_id}"] = path
        return Submission(provider_task_id=f"task-{request.shot.shot_id}")

    def poll(self, provider_task_id):
        return PollResult(state="succeeded", download_url=f"fake://{provider_task_id}")

    def download(self, url, destination):
        source = self.clips[url.removeprefix("fake://")]
        destination.write_bytes(source.read_bytes())
        return AssetResult(path=destination, sha256=file_hash(destination),
                           duration_seconds=8, has_audio=True, provenance="provider",
                           quality=QualityEvidence())


class FakeTransport:
    def upload(self, asset):
        raise AssertionError("draft trial must not be treated as an approved final delivery")

    def send(self, identity, file_key, delivery_id):
        raise AssertionError("draft trial must use send_preview, not final send")

    def send_preview(self, identity, file_key, delivery_id):
        return "preview-" + delivery_id


def test_trial_run_completes_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    provider = FakeProvider(tmp_path)

    def factory(settings, service):
        return Worker(service, provider, FFmpegRenderer(), FakeTransport(), settings)

    settings = Settings(database_url=f"sqlite:///{tmp_path / 'trial.db'}",
                        asset_root=tmp_path / "assets",
                        allowed_user_ids=("u",), allowed_tenant_ids=("t",),
                        local_tenant_id="t", local_user_id="u", local_chat_id="c",
                        paid_calls_enabled=True, paid_authorization_id="offline-trial",
                        max_paid_submissions=3,
                        ppapi_api_key="not-a-real-key")

    log = run(settings, tmp_path / "evidence", factory=factory)

    assert provider.submits == 3
    assert log["quality"] == "unverified"
    assert set(log["states"].values()) <= {"succeeded"}, log["states"]
    assert all(entry["state"] == "succeeded" for entry in log["shots"])
    exported = sorted(p.name for p in (tmp_path / "evidence").glob("*.mp4"))
    assert len(exported) == 4  # three source clips plus the composed render
    written = json.loads((tmp_path / "evidence" / "trial-log.json").read_text())
    assert written["manifest_sha256"] == log["manifest_sha256"]
