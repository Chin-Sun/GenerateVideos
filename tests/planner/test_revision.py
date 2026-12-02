"""RevisionCompiler: intent to minimal RevisionPlan with exact affected/reused sets.
Responsible for: the RevisionCompiler: turning an instruction into a minimal RevisionPlan with
exact affected and reused shot sets.
Not responsible for: core's application of the patch (tests/core).
Key exports: none; pytest collects the test functions.
Design and failure semantics: minimality is the property under test: no-op edits are rejected
instead of regenerated, an unclear intent is rejected without retry, and anchors are re-injected
from the cards.
"""

import pytest
from planner_fakes import Gateway, make_client

from drama_bot.contracts import UnsupportedCapability
from drama_bot.planner.anchors import split_scene
from drama_bot.planner.errors import GuardrailError, RevisionRejected
from drama_bot.planner.revision import RevisionCompiler


def compiler(replies, **kw):
    gw = Gateway(replies)
    return RevisionCompiler(make_client(gw, **kw)), gw


def revise(comp, snapshot, cards, text="改"):
    return comp.plan_revision("v1", snapshot, cards, text)


def draft(edits, intent="dialogue"):
    return {"intent": intent, "summary": "改台词", "edits": edits}


def test_dialogue_only_edit_changes_only_dialogue_and_reuses_the_rest(snapshot, cards):
    comp, gw = compiler([draft([
        {"shot_id": "s02", "dialogue": [{"speaker_id": "lin", "text": "我等不下去了"}]},
        {"shot_id": "s04", "dialogue": [{"speaker_id": "zhou", "text": "是我错了"}]},
    ])])
    plan = revise(comp, snapshot, cards)
    assert plan.base_version_id == "v1"
    assert plan.affected_shot_ids == ("s02", "s04")
    assert plan.reused_shot_ids == ("s01", "s03")
    assert [set(p.patch) for p in plan.patches] == [{"dialogue"}, {"dialogue"}]
    assert plan.patches[0].patch["dialogue"][0]["language"] == "zh-CN"
    assert "s01" in gw.body()["messages"][1]["content"]


def test_scene_edit_reinjects_anchors_from_cards(snapshot, cards):
    comp, _ = compiler([draft([{"shot_id": "s03", "scene_prompt": "雨夜的会议室"}], "visual")])
    patch = revise(comp, snapshot, cards).patches[0].patch
    assert set(patch) == {"prompt"}
    assert split_scene(patch["prompt"]) == "雨夜的会议室"
    assert "深灰西装" in patch["prompt"] and "低沉沉稳的男声" in patch["prompt"]


def test_new_speaker_gets_anchor_added(snapshot, cards):
    comp, _ = compiler([draft([
        {"shot_id": "s02", "dialogue": [{"speaker_id": "zhou", "text": "等等我"}]}])])
    patch = revise(comp, snapshot, cards).patches[0].patch
    assert "周野" in patch["prompt"] and "林夏" in patch["prompt"]


def test_duration_edit(snapshot, cards):
    comp, _ = compiler([draft([{"shot_id": "s01", "duration_seconds": 12}], "duration")])
    assert revise(comp, snapshot, cards).patches[0].patch == {"duration_seconds": 12}


def test_noop_edit_is_rejected_not_regenerated(snapshot, cards):
    same = {"shot_id": "s01", "duration_seconds": 10,
            "dialogue": [{"speaker_id": "lin", "text": "你终于来了"}]}
    comp, _ = compiler([draft([same])])
    with pytest.raises(RevisionRejected, match="nothing"):
        revise(comp, snapshot, cards)


def test_unclear_intent_rejected_without_retry(snapshot, cards):
    comp, gw = compiler([draft([], "unclear")])
    with pytest.raises(RevisionRejected):
        revise(comp, snapshot, cards)
    assert len(gw.requests) == 1


def test_silent_full_rewrite_blocked_until_declared(snapshot, cards):
    edits = [{"shot_id": s.shot_id, "scene_prompt": "新场景"} for s in snapshot]
    comp, gw = compiler([draft(edits, "visual"), draft(edits[:1], "visual")])
    plan = revise(comp, snapshot, cards)
    assert plan.affected_shot_ids == ("s01",) and len(gw.requests) == 2
    assert "rewrite_all" in gw.body(1)["messages"][-1]["content"]
    explicit, _ = compiler([draft(edits, "rewrite_all")])
    assert len(revise(explicit, snapshot, cards).affected_shot_ids) == 4
    assert revise(explicit, snapshot, cards).reused_shot_ids == ()


def test_unknown_shot_id_retried_then_error(snapshot, cards):
    comp, gw = compiler([draft([{"shot_id": "s99", "scene_prompt": "x"}])])
    with pytest.raises(GuardrailError, match="s99"):
        revise(comp, snapshot, cards)
    assert len(gw.requests) == 3


def test_overlong_new_dialogue_blocked_by_guardrail(snapshot, cards):
    long_line = [{"speaker_id": "lin", "text": "好" * 50}]
    comp, _ = compiler([draft([{"shot_id": "s01", "dialogue": long_line}])])
    with pytest.raises(GuardrailError, match="50 chars"):
        revise(comp, snapshot, cards)


def test_narrator_dialogue_blocked(snapshot, cards):
    comp, _ = compiler([draft([
        {"shot_id": "s01", "dialogue": [{"speaker_id": "旁白", "text": "很久以前"}]}])])
    with pytest.raises(GuardrailError, match="narration"):
        revise(comp, snapshot, cards)


def test_duration_change_can_make_existing_dialogue_too_long(snapshot, cards):
    comp, _ = compiler([draft([{"shot_id": "s01", "duration_seconds": 4,
                                "dialogue": [{"speaker_id": "lin", "text": "好" * 20}]}])])
    with pytest.raises(GuardrailError):
        revise(comp, snapshot, cards)


def test_disabled_and_bad_input_make_no_request(snapshot, cards):
    gw = Gateway([draft([])])
    comp = RevisionCompiler(make_client(gw, enabled=False))
    with pytest.raises(UnsupportedCapability):
        revise(comp, snapshot, cards)
    with pytest.raises(ValueError):
        comp.plan_revision("v1", snapshot, cards, "  ")
    assert gw.requests == []
