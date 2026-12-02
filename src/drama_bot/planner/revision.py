"""RevisionCompiler: natural-language edit request to a minimal, atomic RevisionPlan.

Responsible for: asking the model which shots an instruction touches, compiling its edits
into ShotPatchOp (keys core accepts: prompt, dialogue, duration_seconds), re-injecting
character anchors, running guardrails on the edited shots, and reporting exactly which
shots are affected and which are reused.
Not responsible for: applying patches, creating versions or reusing assets (core does),
persistence, or video generation; it holds no VideoProvider.
Key exports: RevisionCompiler, compile_revision.
Design and failure semantics: minimal by construction. Edits that change nothing are
dropped; shots not edited are listed in reused_shot_ids, never silently regenerated. An
unknown shot_id, a guardrail breach, or an edit list that covers every shot without the
model declaring intent "rewrite_all" raises GuardrailError and is retried with feedback
(max 2). An unclear instruction or one that changes nothing raises RevisionRejected, which
is not retried. Transport failure and disabled LLM propagate as in the screenwriter.
"""

from __future__ import annotations

from drama_bot.contracts import (
    CharacterCard,
    DialogueLine,
    RevisionPlan,
    ShotPatchOp,
    ShotSpec,
)
from drama_bot.observability import log
from drama_bot.planner.anchors import anchored_ids, anchored_speakers, compose_prompt, split_scene
from drama_bot.planner.client import LLMClient
from drama_bot.planner.drafts import RevisionDraft, ShotEdit
from drama_bot.planner.errors import GuardrailError, RevisionRejected
from drama_bot.planner.guards import check_shots
from drama_bot.planner.loop import MAX_RETRIES, run_with_feedback
from drama_bot.planner.prompts import revision_messages


class RevisionCompiler:
    """Stateless; the snapshot passed in is the only source of shot truth."""

    def __init__(self, client: LLMClient, *, max_retries: int = MAX_RETRIES) -> None:
        self._client = client
        self._max_retries = max_retries

    def plan_revision(
        self,
        base_version_id: str,
        shots: tuple[ShotSpec, ...],
        characters: tuple[CharacterCard, ...],
        instruction: str,
    ) -> RevisionPlan:
        """Return a RevisionPlan against `base_version_id`. See module docstring for errors."""
        if not base_version_id.strip() or not shots or not instruction.strip():
            raise ValueError("base_version_id, shots and instruction are all required")
        messages = revision_messages(shots, characters, instruction.strip())

        def build(draft: RevisionDraft) -> RevisionPlan:
            return compile_revision(draft, base_version_id, shots, characters)

        plan = run_with_feedback(
            self._client, messages, RevisionDraft, "revision_draft", build,
            max_retries=self._max_retries,
        )
        log("info", "planner", "revision.planned", base_version_id=base_version_id,
            affected=len(plan.affected_shot_ids), reused=len(plan.reused_shot_ids))
        return plan


def compile_revision(
    draft: RevisionDraft,
    base_version_id: str,
    shots: tuple[ShotSpec, ...],
    characters: tuple[CharacterCard, ...],
) -> RevisionPlan:
    """Deterministically turn a model draft into a RevisionPlan or raise."""
    if draft.intent == "unclear":
        raise RevisionRejected("instruction is unclear; ask the user which shots to change")
    by_id = {s.shot_id: s for s in shots}
    cards = {c.speaker_id: c for c in characters}
    _check_edit_ids(draft, by_id)
    ops: list[ShotPatchOp] = []
    problems: list[str] = []
    for edit in draft.edits:
        patch, merged = _compile_edit(edit, by_id[edit.shot_id], cards)
        if not patch:
            continue
        problems += check_shots([merged], characters)
        ops.append(ShotPatchOp(shot_id=edit.shot_id, patch=patch))
    if problems:
        raise GuardrailError(problems)
    if not ops:
        raise RevisionRejected("instruction changes nothing in the current shots")
    if len(ops) == len(shots) and len(shots) > 1 and draft.intent != "rewrite_all":
        raise GuardrailError([
            "every shot was edited but intent is not rewrite_all; list only the shots the "
            "user's instruction requires, or set intent=rewrite_all if a full rewrite was asked"
        ])
    affected = tuple(s.shot_id for s in shots if s.shot_id in {o.shot_id for o in ops})
    reused = tuple(s.shot_id for s in shots if s.shot_id not in affected)
    return RevisionPlan(
        base_version_id=base_version_id, patches=tuple(ops), affected_shot_ids=affected,
        reused_shot_ids=reused, summary=draft.summary,
    )


def _check_edit_ids(draft: RevisionDraft, by_id: dict[str, ShotSpec]) -> None:
    ids = [e.shot_id for e in draft.edits]
    problems = [f"{i}: no such shot in the snapshot (known: {', '.join(by_id)})"
                for i in ids if i not in by_id]
    problems += [f"{i}: edited more than once; merge into one edit"
                 for i in sorted({i for i in ids if ids.count(i) > 1})]
    if problems:
        raise GuardrailError(problems)


def _compile_edit(
    edit: ShotEdit, shot: ShotSpec, cards: dict[str, CharacterCard]
) -> tuple[dict, ShotSpec]:
    """Return (patch with only real changes, the shot as it would look after the patch)."""
    patch: dict = {}
    dialogue = shot.dialogue
    if edit.dialogue is not None:
        dialogue = tuple(DialogueLine(speaker_id=d.speaker_id, text=d.text) for d in edit.dialogue)
        if dialogue != shot.dialogue:
            patch["dialogue"] = [d.model_dump(mode="json") for d in dialogue]
    if edit.duration_seconds is not None and edit.duration_seconds != shot.duration_seconds:
        patch["duration_seconds"] = edit.duration_seconds
    prompt = _new_prompt(edit, shot, dialogue, cards)
    if prompt != shot.prompt:
        patch["prompt"] = prompt
    if not patch:
        return {}, shot
    merged_data = {**shot.model_dump(), **patch}
    merged_data["dialogue"] = dialogue
    try:
        merged = ShotSpec.model_validate(merged_data)
    except ValueError as exc:
        raise GuardrailError([f"{shot.shot_id}: patch is invalid: {str(exc)[:200]}"]) from None
    return patch, merged


def _new_prompt(
    edit: ShotEdit, shot: ShotSpec, dialogue: tuple[DialogueLine, ...],
    cards: dict[str, CharacterCard],
) -> str:
    """Recompose with anchors when the scene text changed or a new speaker needs an anchor."""
    scene = edit.scene_prompt.strip() if edit.scene_prompt else split_scene(shot.prompt)
    present = anchored_ids(shot.prompt, cards)
    speakers = [s for s in anchored_speakers(present, (d.speaker_id for d in dialogue))
                if s in cards]
    if edit.scene_prompt is None and set(speakers) == set(present):
        return shot.prompt  # Nothing visible changed: keep the stored prompt byte-for-byte.
    return compose_prompt(scene, speakers, cards)
