"""Is a worker alive? `outputs` must say so, because "queued forever" looks like a stuck system.

Responsible for: proving the worker-liveness block of the outputs report: age in seconds, an
alive / stale / never_started verdict, and graceful handling of a missing, corrupt or
future-dated heartbeat file.
Not responsible for: writing the heartbeat (runtime.py) or per-shot reporting
(test_core_outputs.py).
Key exports: none; pytest collects the test functions.
Design and failure semantics: found live when a worker silently exited while six shots sat in
`queued`; nothing told the operator. The reader takes its clock from the service, so these
tests move time by hand and never sleep. A file that cannot be read must never raise: the
report degrades to "unknown" and says why. A heartbeat timestamp in the future is reported as
`clock_skew`, not as a healthy worker.
"""
from core_support import request

HEARTBEAT = "worker-heartbeat"


def heartbeat_file(service):
    """The writer's real location: the parent directory of the asset root."""
    return service.asset_root.parent / HEARTBEAT


def report(env, project_id=None):
    service, who, now = env
    created = service.create_project(who, request())
    return service.project_outputs(who, created["project_id"])["worker"]


def test_no_heartbeat_file_means_the_worker_never_started(env):
    out = report(env)
    assert out["status"] == "never_started" and out["age_seconds"] is None
    assert "未启动" in out["message"]


def test_fresh_heartbeat_is_alive_with_its_age(env):
    service, _, now = env
    heartbeat_file(service).write_text(str(now[0] - 3))
    out = report(env)
    assert out["status"] == "alive" and out["age_seconds"] == 3
    assert "3" in out["message"]


def test_old_heartbeat_is_reported_stale_and_says_how_to_restart(env):
    service, _, now = env
    heartbeat_file(service).write_text(str(now[0] - 229))
    out = report(env)
    assert out["status"] == "stale" and out["age_seconds"] == 229
    assert "drama_bot.runtime worker" in out["message"], out


def test_the_alive_threshold_is_between_the_idle_beat_and_the_stale_limit(env):
    service, _, now = env
    path = heartbeat_file(service)
    path.write_text(str(now[0] - 29))
    assert report(env)["status"] == "alive"
    path.write_text(str(now[0] - 31))
    assert report(env)["status"] == "stale"


def test_corrupt_heartbeat_degrades_to_unknown_without_raising(env):
    service, _, _ = env
    heartbeat_file(service).write_text("not-a-number")
    out = report(env)
    assert out["status"] == "unknown" and out["age_seconds"] is None
    assert "无法读取" in out["message"]


def test_future_heartbeat_is_clock_skew_not_a_healthy_worker(env):
    service, _, now = env
    heartbeat_file(service).write_text(str(now[0] + 500))
    out = report(env)
    assert out["status"] == "clock_skew", out


def test_non_finite_and_negative_values_are_unknown(env):
    service, _, _ = env
    for bad in ("nan", "inf", "-5", ""):
        heartbeat_file(service).write_text(bad)
        assert report(env)["status"] == "unknown", bad


def test_reading_the_heartbeat_never_writes_it(env):
    service, _, now = env
    path = heartbeat_file(service)
    path.write_text(str(now[0] - 2))
    before = (path.read_text(), path.stat().st_mtime_ns)
    report(env)
    assert (path.read_text(), path.stat().st_mtime_ns) == before


def test_summary_warns_when_work_is_pending_and_the_worker_is_down(env):
    service, who, now = env
    created = service.create_project(who, request())
    out = service.project_outputs(who, created["project_id"])
    assert out["worker"]["status"] == "never_started"
    assert "worker" in out["summary"] and "未运行" in out["summary"], out["summary"]
