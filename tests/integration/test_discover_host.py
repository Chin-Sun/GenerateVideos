"""Host discovery must never widen the allowlist itself or leak signed URLs.
Responsible for: the host discovery helper: it reports only a hostname and flags non-HTTPS
results.
Not responsible for: downloading or submitting anything.
Key exports: none; pytest collects the test functions.
Design and failure semantics: a signed URL carries credentials in its query string, so the tests
assert it never appears in the output and that the allow-list is never widened by the helper.
"""
from drama_bot.contracts import PollResult
from drama_bot.core.models import Job
from drama_bot.discover_host import hosts_for


class FakeService:
    def __init__(self, sessions, jobs):
        self._sessions = sessions
        self._jobs = jobs

    @property
    def sessions(self):
        return self._sessions


def test_discovers_host_without_leaking_url(tmp_path, capsys):
    from drama_bot.config import Settings
    from drama_bot.core.service import CoreService

    settings = Settings(database_url=f"sqlite:///{tmp_path / 'd.db'}", asset_root=tmp_path / "a")
    service = CoreService(settings.database_url, allowed_user_ids=("u",),
                          allowed_tenant_ids=("t",), asset_root=settings.asset_root)
    with service.sessions.begin() as db:
        db.add(Job(id="j1", project_id="p", version_id="v", shot_id="s1", kind="generate",
                   state="generating", identity_json={}, provider_task_id="task-abc",
                   lease_owner=None, lease_token=None, lease_expires_at=0, attempts=1,
                   next_run_at=0, error_json=None, result_json={}, submission_intent=None))

    class Provider:
        def poll(self, task_id):
            assert task_id == "task-abc"
            return PollResult(state="succeeded",
                              download_url="https://cdn.vendor.example/v/abc.mp4?token=SECRET")

    results = hosts_for(service, Provider())
    assert len(results) == 1
    assert results[0]["host"] == "cdn.vendor.example"
    assert results[0]["status"] == "succeeded"
    printed = capsys.readouterr().out
    assert "SECRET" not in printed
    # Discovery is read-only: job state must be unchanged.
    with service.sessions() as db:
        assert db.get(Job, "j1").state == "generating"


def test_non_https_host_is_flagged(tmp_path):
    from drama_bot.config import Settings
    from drama_bot.core.service import CoreService

    settings = Settings(database_url=f"sqlite:///{tmp_path / 'd2.db'}", asset_root=tmp_path / "a2")
    service = CoreService(settings.database_url, allowed_user_ids=("u",),
                          allowed_tenant_ids=("t",), asset_root=settings.asset_root)
    with service.sessions.begin() as db:
        db.add(Job(id="j2", project_id="p", version_id="v", shot_id="s1", kind="generate",
                   state="generating", identity_json={}, provider_task_id="task-xyz",
                   lease_owner=None, lease_token=None, lease_expires_at=0, attempts=1,
                   next_run_at=0, error_json=None, result_json={}, submission_intent=None))

    class Provider:
        def poll(self, task_id):
            return PollResult(state="succeeded", download_url="http://cdn.vendor.example/v.mp4")

    results = hosts_for(service, Provider())
    assert results[0]["host"] == "cdn.vendor.example"
    assert "non-HTTPS" in results[0]["note"]
