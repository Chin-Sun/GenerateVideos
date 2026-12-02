"""Screenwriter: natural-language request to a guarded, anchor-injected StoryPlan.

Responsible for: asking deepseek-v3 for a ~60 s storyboard, turning the draft into a
StoryPlan with code-injected character anchors, enforcing guardrails, and retrying with
error feedback at most twice.
Not responsible for: revising existing shots (revision.py), persistence, confirmation, or
any video generation; it holds no VideoProvider and spends no video budget.
Key exports: Screenwriter, build_story_plan.
Design and failure semantics: the model proposes, code disposes. Appearance, wardrobe and
voice come from CharacterCard and are copied into every shot prompt by anchors.py. A draft
that breaks a rule raises GuardrailError (after retries are exhausted); nothing is clipped
or defaulted. LLM disabled raises UnsupportedCapability; transport errors raise
LLMRequestError without retry. `revise_draft` keeps already-approved cards fixed (same
speaker_id wins over the model's version) so a rewrite cannot drift a character's look.
"""

from __future__ import annotations

from collections.abc import Iterable

from drama_bot.contracts import CharacterCard, DialogueLine, ShotSpec, StoryPlan
from drama_bot.observability import log
from drama_bot.planner.anchors import anchored_speakers, compose_prompt
from drama_bot.planner.client import LLMClient
from drama_bot.planner.drafts import DraftShot, StoryDraft
from drama_bot.planner.errors import GuardrailError
from drama_bot.planner.guards import MAX_SHOT_S, MIN_SHOT_S, check_plan
from drama_bot.planner.loop import MAX_RETRIES, run_with_feedback
from drama_bot.planner.prompts import revise_draft_messages, story_messages

MIN_TARGET_S = 4  # Matches StoryPlan.target_seconds ge=4.
MAX_TARGET_S = 600  # Matches StoryPlan.target_seconds le=600.


class Screenwriter:
    """Stateless proposal generator; every call is independent."""

    def __init__(self, client: LLMClient, *, max_retries: int = MAX_RETRIES) -> None:
        self._client = client
        self._max_retries = max_retries

    def plan_story(
        self, request_text: str, *, aspect_ratio: str = "9:16", target_seconds: int = 60
    ) -> StoryPlan:
        """Return a guarded StoryPlan. Raises GuardrailError, LLMResponseError after retries,
        LLMRequestError (no retry), UnsupportedCapability (disabled), ValueError (bad input).
        """
        _require_target(target_seconds)
        if not request_text.strip():
            raise ValueError("request_text must not be empty")
        messages = story_messages(request_text.strip(), aspect_ratio, target_seconds)
        return self._run(messages, aspect_ratio, target_seconds, fixed_cards=())

    def revise_draft(self, draft: StoryPlan, instruction: str) -> StoryPlan:
        """Return a revised full draft; existing character cards stay unchanged."""
        if not instruction.strip():
            raise ValueError("instruction must not be empty")
        messages = revise_draft_messages(draft, instruction.strip())
        return self._run(messages, draft.aspect_ratio, draft.target_seconds, draft.characters)

    def _run(self, messages, aspect_ratio: str, target_seconds: int, fixed_cards) -> StoryPlan:
        def build(story: StoryDraft) -> StoryPlan:
            return build_story_plan(
                story, aspect_ratio=aspect_ratio, target_seconds=target_seconds,
                fixed_cards=fixed_cards,
            )

        plan = run_with_feedback(
            self._client, messages, StoryDraft, "story_draft", build,
            max_retries=self._max_retries,
        )
        log("info", "planner", "story.planned", shots=len(plan.shots),
            characters=len(plan.characters), target_seconds=target_seconds)
        return plan


def _require_target(target_seconds: int) -> None:
    if not MIN_TARGET_S <= target_seconds <= MAX_TARGET_S:
        raise ValueError(f"target_seconds must be {MIN_TARGET_S}-{MAX_TARGET_S}")


def build_story_plan(
    story: StoryDraft,
    *,
    aspect_ratio: str,
    target_seconds: int,
    fixed_cards: Iterable[CharacterCard] = (),
) -> StoryPlan:
    """Assemble and check a StoryPlan; raise GuardrailError listing every violation found."""
    cards, problems = _merge_cards(story.characters, tuple(fixed_cards))
    shots: list[ShotSpec] = []
    for index, raw in enumerate(story.shots, start=1):
        shot_id = f"s{index:02d}"
        problems += _structural_problems(shot_id, raw, cards)
        if MIN_SHOT_S <= raw.duration_seconds <= MAX_SHOT_S:
            shots.append(_to_shot(shot_id, raw, cards))
    if problems:
        raise GuardrailError(problems)
    plan = StoryPlan(
        title=story.title, aspect_ratio=aspect_ratio, target_seconds=target_seconds,
        characters=tuple(cards.values()), shots=tuple(shots), summary=story.summary,
    )
    violations = check_plan(plan)
    if violations:
        raise GuardrailError(violations)
    return plan


def _merge_cards(drafted, fixed) -> tuple[dict[str, CharacterCard], list[str]]:
    """Drafted cards first, then fixed cards override by speaker_id (approved look wins)."""
    cards: dict[str, CharacterCard] = {}
    problems: list[str] = []
    for card in drafted:
        if card.speaker_id in cards:
            problems.append(f"duplicate character speaker_id {card.speaker_id!r}")
        cards[card.speaker_id] = card
    for card in fixed:
        cards[card.speaker_id] = card
    return cards, problems


def _structural_problems(shot_id: str, raw: DraftShot, cards: dict) -> list[str]:
    problems = []
    if not MIN_SHOT_S <= raw.duration_seconds <= MAX_SHOT_S:
        problems.append(
            f"{shot_id}: duration {raw.duration_seconds}s outside {MIN_SHOT_S}-{MAX_SHOT_S}s"
        )
    for speaker_id in raw.on_screen:
        if speaker_id not in cards:
            problems.append(f"{shot_id}: on_screen {speaker_id!r} is not a defined character")
    return problems


def _to_shot(shot_id: str, raw: DraftShot, cards: dict[str, CharacterCard]) -> ShotSpec:
    """Compose the anchored prompt; unknown dialogue speakers are left for the guards."""
    speakers = anchored_speakers(raw.on_screen, (d.speaker_id for d in raw.dialogue))
    prompt = compose_prompt(raw.scene_prompt, [s for s in speakers if s in cards], cards)
    return ShotSpec(
        shot_id=shot_id,
        prompt=prompt,
        duration_seconds=raw.duration_seconds,
        dialogue=tuple(DialogueLine(speaker_id=d.speaker_id, text=d.text) for d in raw.dialogue),
    )
