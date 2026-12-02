"""Fixtures for core tests: a fresh SQLite service, a fixed identity and a fake clock.
Responsible for: providing the env and chat_env fixtures: a fresh SQLite core service with a
fixed identity and a controllable clock, with or without a fake planner.
Not responsible for: fake providers, renderers or planners (core_support.py and
core_planner_fakes.py hold those) or any assertion.
Key exports: env, chat_env.
Design and failure semantics: each test gets its own database in tmp_path and a clock cell it
advances by hand, so lease expiry and retries are deterministic and no test depends on wall
time.
"""
import pytest

from drama_bot.contracts import Identity
from drama_bot.core import CoreService


@pytest.fixture
def env(tmp_path):
    now = [1000.0]
    service = CoreService(f"sqlite:///{tmp_path / 'db.sqlite'}", ["u", "other"], ["t"], tmp_path / "assets", clock=lambda: now[0])
    who = Identity(tenant_id="t", user_id="u", chat_id="chat1", message_id="m1")
    return service, who, now


@pytest.fixture
def chat_env(tmp_path):
    """Service wired with a fake planner; returns (service, planner, identity, clock_cell)."""
    from core_planner_fakes import FakePlanner

    now = [1000.0]
    planner = FakePlanner()
    service = CoreService(f"sqlite:///{tmp_path / 'db.sqlite'}", ["u", "other"], ["t"],
                          tmp_path / "assets", clock=lambda: now[0], planner=planner)
    who = Identity(tenant_id="t", user_id="u", chat_id="chat1", message_id="m1")
    return service, planner, who, now
