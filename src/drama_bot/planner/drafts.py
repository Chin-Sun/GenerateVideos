"""LLM-side response models for the screenwriter and the revision compiler.

Responsible for: the narrow JSON shapes the model is asked to produce. They hold only what
the model may decide (story, scene text, dialogue, edits), never anchors, reused asset ids
or budget fields.
Not responsible for: the final contract objects (StoryPlan, RevisionPlan) or any guardrail.
Key exports: DraftLine, DraftShot, StoryDraft, ShotEdit, RevisionDraft.
Design and failure semantics: models are frozen with extra="forbid" and are validated in
strict mode by the client, so a drifting field raises LLMResponseError and is fed back to
the model as a retry hint. Keeping them apart from contracts means a prompt change never
touches the frozen contract tests.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from drama_bot.contracts import CharacterCard, FrozenModel


class DraftLine(FrozenModel):
    speaker_id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class DraftShot(FrozenModel):
    scene_prompt: str = Field(min_length=1, description="Scene, action, camera. No appearance.")
    duration_seconds: int = Field(ge=1, le=60)
    on_screen: tuple[str, ...] = Field(default=(), description="speaker_ids visible in shot")
    dialogue: tuple[DraftLine, ...] = ()


class StoryDraft(FrozenModel):
    title: str = Field(min_length=1)
    summary: str = ""
    characters: tuple[CharacterCard, ...] = ()
    shots: tuple[DraftShot, ...] = Field(min_length=1)


class ShotEdit(FrozenModel):
    shot_id: str = Field(min_length=1)
    scene_prompt: str | None = None
    duration_seconds: int | None = Field(default=None, ge=1, le=60)
    dialogue: tuple[DraftLine, ...] | None = None


class RevisionDraft(FrozenModel):
    intent: Literal["dialogue", "visual", "duration", "mixed", "rewrite_all", "unclear"]
    summary: str = ""
    edits: tuple[ShotEdit, ...] = ()
