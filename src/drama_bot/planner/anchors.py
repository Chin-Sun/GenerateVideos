"""Deterministic injection of character visual and voice anchors into shot prompts.

Responsible for: composing the final `ShotSpec.prompt` from CharacterCard fields plus the
model's scene text, and recovering the scene text from an already composed prompt.
Not responsible for: choosing which characters exist (the draft does) or validating them.
Key exports: compose_prompt, split_scene, anchored_speakers, anchored_ids.
Design and failure semantics: the card text is copied verbatim by code, never by the model,
because models drift on hair, clothes and voice between shots. The format is a fixed block
followed by SCENE_MARKER, so `split_scene` makes re-composition idempotent (revising a
composed prompt never stacks a second anchor block). An unknown speaker id raises KeyError:
fail loudly rather than emit a shot with a missing anchor.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from drama_bot.contracts import CharacterCard

SCENE_MARKER = "\n场景："
ANCHOR_HEADER = "【角色锚点】"


def anchored_speakers(on_screen: Iterable[str], dialogue_speakers: Iterable[str]) -> list[str]:
    """Ordered, de-duplicated speaker ids: visible characters first, then speakers."""
    seen: dict[str, None] = {}
    for speaker_id in [*on_screen, *dialogue_speakers]:
        seen.setdefault(speaker_id, None)
    return list(seen)


def compose_prompt(
    scene_prompt: str, speaker_ids: Iterable[str], cards: Mapping[str, CharacterCard]
) -> str:
    """Prefix the scene with each character's verbatim appearance, wardrobe and voice."""
    lines = []
    for speaker_id in speaker_ids:
        card = cards[speaker_id]  # KeyError on purpose: never invent an anchor.
        lines.append(
            f"{card.name}（{card.speaker_id}）：外貌{card.appearance}；"
            f"服装{card.wardrobe}；声线{card.voice_style}"
        )
    scene = scene_prompt.strip()
    if not lines:
        return scene
    return ANCHOR_HEADER + "\n" + "\n".join(lines) + SCENE_MARKER + scene


def split_scene(prompt: str) -> str:
    """Return the scene text of a composed prompt, or the prompt itself if not composed."""
    if prompt.startswith(ANCHOR_HEADER) and SCENE_MARKER in prompt:
        return prompt.split(SCENE_MARKER, 1)[1].strip()
    return prompt.strip()


def anchored_ids(prompt: str, cards: Mapping[str, CharacterCard]) -> list[str]:
    """Speaker ids whose anchor line is already present in a composed prompt."""
    if not prompt.startswith(ANCHOR_HEADER):
        return []
    block = prompt.split(SCENE_MARKER, 1)[0]
    return [sid for sid in cards if f"（{sid}）：" in block]
