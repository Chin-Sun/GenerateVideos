"""Deterministic guardrails for Chinese dialogue length, timing and speaker rules.

Responsible for: judging a StoryPlan or a set of shots against fixed rules and returning
every violation as readable text (also used as retry feedback to the model).
Not responsible for: repairing or truncating content, calling the model, or lip-sync and
audio quality (those stay unverified; see QualityEvidence).
Key exports: effective_chars, max_chars_for, check_shots, check_plan, NARRATOR_IDS.
Design and failure semantics: pure functions, no I/O. Violations are collected, never
raised one by one, so the model sees all problems in a single retry. Over-long dialogue is
rejected, not cut: silently trimming a line would change the story the user approved.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from drama_bot.contracts import CharacterCard, ShotSpec, StoryPlan

# Conversational Mandarin runs about 4-5 characters per second; 4.5 is the usual midpoint
# quoted for TTS pacing. Source: published Mandarin speech-rate figures; not measured here.
MAX_CHARS_PER_S = 4.5
# Video models need about a second of silence for the mouth to open and close.
LEAD_IN_S = 1.0
MIN_SHOT_S = 4  # Matches ShotSpec.duration_seconds ge=4.
MAX_SHOT_S = 15  # Matches ShotSpec.duration_seconds le=15.
TOTAL_TOLERANCE_S = 5  # Matches RenderRequest.tolerance_seconds.
NARRATOR_IDS = frozenset(
    {"旁白", "解说", "画外音", "叙述者", "narrator", "voiceover", "voice_over", "narration"}
)
_NARRATION_PREFIX_RE = re.compile(
    r"^\s*[\[【(（]?\s*(旁白|解说|画外音|narrator)\s*[\]】)）]?\s*[:：]", re.IGNORECASE
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SPOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def effective_chars(text: str) -> int:
    """Count spoken characters: Chinese ideographs, letters and digits; not punctuation."""
    return len(_SPOKEN_RE.findall(text))


def max_chars_for(duration_s: int) -> int:
    """Largest dialogue size, in characters, that fits a shot after the lead-in silence."""
    return int(max(duration_s - LEAD_IN_S, 0) * MAX_CHARS_PER_S)


def check_shots(shots: Iterable[ShotSpec], cards: Iterable[CharacterCard]) -> list[str]:
    """Return every per-shot violation: duration, speakers, narration, Chinese, length."""
    known = {c.speaker_id for c in cards}
    problems: list[str] = []
    for shot in shots:
        problems += _check_duration(shot)
        problems += _check_dialogue(shot, known)
    return problems


def _check_duration(shot: ShotSpec) -> list[str]:
    if not MIN_SHOT_S <= shot.duration_seconds <= MAX_SHOT_S:
        return [f"{shot.shot_id}: duration {shot.duration_seconds}s outside "
                f"{MIN_SHOT_S}-{MAX_SHOT_S}s"]
    return []


def _check_dialogue(shot: ShotSpec, known: set[str]) -> list[str]:
    problems: list[str] = []
    total_chars = 0
    for line in shot.dialogue:
        total_chars += effective_chars(line.text)
        problems += _check_line(shot.shot_id, line.speaker_id, line.text, known)
    limit = max_chars_for(shot.duration_seconds)
    if total_chars > limit:
        problems.append(
            f"{shot.shot_id}: dialogue has {total_chars} chars but a {shot.duration_seconds}s "
            f"shot allows at most {limit} (shorten the lines or lengthen the shot)"
        )
    return problems


def _check_line(shot_id: str, speaker_id: str, text: str, known: set[str]) -> list[str]:
    if speaker_id.strip().lower() in NARRATOR_IDS or _NARRATION_PREFIX_RE.match(text):
        return [f"{shot_id}: narration is not allowed as dialogue (speaker {speaker_id})"]
    problems = []
    if speaker_id not in known:
        problems.append(f"{shot_id}: speaker_id {speaker_id!r} is not a defined character")
    if not _CJK_RE.search(text):
        problems.append(f"{shot_id}: dialogue must be Chinese (zh-CN): {text[:20]!r}")
    return problems


def check_plan(plan: StoryPlan) -> list[str]:
    """Check one story: every shot, plus total duration within target +/- tolerance."""
    problems = check_shots(plan.shots, plan.characters)
    total_s = sum(s.duration_seconds for s in plan.shots)
    if abs(total_s - plan.target_seconds) > TOTAL_TOLERANCE_S:
        problems.append(
            f"total duration {total_s}s is outside target {plan.target_seconds}s "
            f"+/- {TOTAL_TOLERANCE_S}s"
        )
    return problems
