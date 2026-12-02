"""LLMPlanner: the PlannerProtocol implementation entrypoints inject into core.

Responsible for: composing Screenwriter and RevisionCompiler behind PlannerProtocol, and
building them from Settings.
Not responsible for: prompts, guardrails, persistence, confirmation or video generation.
Key exports: LLMPlanner, build_planner.
Design and failure semantics: a thin facade. It receives no VideoProvider and cannot spend
video budget. With llm_enabled=False every method raises UnsupportedCapability before any
network request; entrypoints must treat that as "feature off", never as a reason to fall
back to sample video.
"""

from __future__ import annotations

import httpx

from drama_bot.config import Settings
from drama_bot.contracts import CharacterCard, RevisionPlan, ShotSpec, StoryPlan
from drama_bot.planner.client import LLMClient
from drama_bot.planner.revision import RevisionCompiler
from drama_bot.planner.screenwriter import Screenwriter


class LLMPlanner:
    """Implements contracts.PlannerProtocol."""

    def __init__(self, client: LLMClient) -> None:
        self._writer = Screenwriter(client)
        self._compiler = RevisionCompiler(client)

    def plan_story(
        self, request_text: str, *, aspect_ratio: str = "9:16", target_seconds: int = 60
    ) -> StoryPlan:
        return self._writer.plan_story(
            request_text, aspect_ratio=aspect_ratio, target_seconds=target_seconds
        )

    def revise_draft(self, draft: StoryPlan, instruction: str) -> StoryPlan:
        return self._writer.revise_draft(draft, instruction)

    def plan_revision(
        self,
        base_version_id: str,
        shots: tuple[ShotSpec, ...],
        characters: tuple[CharacterCard, ...],
        instruction: str,
    ) -> RevisionPlan:
        return self._compiler.plan_revision(base_version_id, shots, characters, instruction)


def build_planner(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> LLMPlanner:
    """Create a planner from Settings; `transport` is for tests (httpx.MockTransport)."""
    return LLMPlanner(LLMClient.from_settings(settings, transport=transport))
