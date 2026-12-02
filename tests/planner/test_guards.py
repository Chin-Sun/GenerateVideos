"""Guardrails and anchor composition: pure functions, boundary and negative cases.
Responsible for: the deterministic guardrails and anchor composition: character counting, length
limits per duration, narration and unknown-speaker rejection.
Not responsible for: calling a model or retry behaviour.
Key exports: none; pytest collects the test functions.
Design and failure semantics: pure functions, so boundary cases (exactly at the limit, one over)
are asserted directly; over-long dialogue must be rejected, never trimmed.
"""

import pytest

from drama_bot.contracts import DialogueLine, ShotSpec
from drama_bot.planner.anchors import anchored_ids, compose_prompt, split_scene
from drama_bot.planner.guards import check_shots, effective_chars, max_chars_for


def shot(secs, lines, shot_id="s01"):
    return ShotSpec(shot_id=shot_id, prompt="p", duration_seconds=secs,
                    dialogue=tuple(DialogueLine(speaker_id=s, text=t) for s, t in lines))


def test_effective_chars_ignores_punctuation():
    assert effective_chars("你好，世界！ABC 12。") == 9


@pytest.mark.parametrize("secs,limit", [(4, 13), (10, 40), (15, 63)])
def test_max_chars_for_boundaries(secs, limit):
    assert max_chars_for(secs) == limit


def test_dialogue_at_limit_passes_and_one_over_fails(cards):
    at_limit = shot(10, [("lin", "好" * 40)])
    over = shot(10, [("lin", "好" * 41)])
    assert check_shots([at_limit], cards) == []
    problems = check_shots([over], cards)
    assert len(problems) == 1 and "41 chars" in problems[0] and "at most 40" in problems[0]


def test_multiple_lines_are_summed(cards):
    two = shot(4, [("lin", "好" * 7), ("zhou", "好" * 7)])
    assert any("14 chars" in p for p in check_shots([two], cards))


@pytest.mark.parametrize("speaker", ["旁白", "Narrator", "画外音"])
def test_narrator_speaker_rejected(cards, speaker):
    problems = check_shots([shot(8, [(speaker, "很久以前")])], cards)
    assert any("narration" in p for p in problems)


def test_narration_prefix_disguised_as_character_rejected(cards):
    problems = check_shots([shot(8, [("lin", "旁白：很久以前")])], cards)
    assert any("narration" in p for p in problems)


def test_unknown_speaker_and_non_chinese_rejected(cards):
    problems = check_shots([shot(8, [("ghost", "hello there")])], cards)
    assert any("not a defined character" in p for p in problems)
    assert any("must be Chinese" in p for p in problems)


def test_all_problems_reported_together(cards):
    problems = check_shots(
        [shot(8, [("旁白", "好" * 60)], "s01"), shot(8, [("ghost", "好")], "s02")], cards)
    assert len(problems) >= 3


def test_anchor_injection_verbatim_and_idempotent(cards):
    by_id = {c.speaker_id: c for c in cards}
    prompt = compose_prompt("天台对峙", ["lin", "zhou"], by_id)
    for card in cards:
        assert card.appearance in prompt and card.wardrobe in prompt
        assert card.voice_style in prompt
    assert split_scene(prompt) == "天台对峙"
    assert anchored_ids(prompt, by_id) == ["lin", "zhou"]
    again = compose_prompt(split_scene(prompt), ["lin", "zhou"], by_id)
    assert again == prompt and again.count("【角色锚点】") == 1


def test_unknown_anchor_speaker_raises_keyerror(cards):
    with pytest.raises(KeyError):
        compose_prompt("x", ["nobody"], {c.speaker_id: c for c in cards})
