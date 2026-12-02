"""Lock the screenwriter proposal contracts (field names, immutability, invariants).
Responsible for: locking the screenwriter proposal contracts: field names, immutability and set
invariants.
Not responsible for: planner or core behaviour.
Key exports: none; pytest collects the test functions.
Design and failure semantics: models are frozen and forbid extra fields, so a drifting field
fails here first; PlannerProtocol must not mention VideoProvider.
"""

import pytest
from pydantic import ValidationError

from drama_bot.contracts import (
    CharacterCard,
    ChatTurnOutcome,
    PlannerProtocol,
    RevisionPlan,
    ShotPatchOp,
    ShotSpec,
    StoryPlan,
)

CARD = dict(speaker_id="a", name="甲", appearance="短发", wardrobe="黑风衣", voice_style="低沉")


def plan(**kw):
    base = dict(title="t", shots=(ShotSpec(shot_id="s1", prompt="p"),))
    return StoryPlan(**{**base, **kw})


def test_field_names_are_locked():
    assert list(CharacterCard.model_fields) == [
        "speaker_id", "name", "appearance", "wardrobe", "voice_style"]
    assert list(StoryPlan.model_fields) == [
        "title", "aspect_ratio", "target_seconds", "characters", "shots", "summary"]
    assert list(ShotPatchOp.model_fields) == ["shot_id", "patch"]
    assert list(RevisionPlan.model_fields) == [
        "base_version_id", "patches", "affected_shot_ids", "reused_shot_ids", "summary"]


def test_models_are_frozen_and_forbid_extras():
    card = CharacterCard(**CARD)
    with pytest.raises(ValidationError):
        card.name = "x"
    with pytest.raises(ValidationError):
        CharacterCard(**CARD, extra_field=1)


def test_story_plan_rejects_duplicates_and_empty_shots():
    shot = ShotSpec(shot_id="s1", prompt="p")
    with pytest.raises(ValidationError):
        plan(shots=(shot, shot))
    with pytest.raises(ValidationError):
        plan(shots=())
    card = CharacterCard(**CARD)
    with pytest.raises(ValidationError):
        plan(characters=(card, card))


def test_revision_plan_set_invariants():
    ops = (ShotPatchOp(shot_id="s2", patch={"prompt": "x"}),)
    ok = RevisionPlan(
        base_version_id="v1", patches=ops, affected_shot_ids=("s2",), reused_shot_ids=("s1",))
    assert ok.reused_shot_ids == ("s1",)
    with pytest.raises(ValidationError):
        RevisionPlan(base_version_id="v1", patches=ops, affected_shot_ids=("s3",))
    with pytest.raises(ValidationError):
        RevisionPlan(
            base_version_id="v1", patches=ops, affected_shot_ids=("s2",), reused_shot_ids=("s2",))
    with pytest.raises(ValidationError):
        RevisionPlan(base_version_id="v1", patches=ops * 2, affected_shot_ids=("s2",))
    with pytest.raises(ValidationError):
        ShotPatchOp(shot_id="s2", patch={})


def test_chat_turn_outcome_payload_matches_action():
    assert ChatTurnOutcome(action="propose_draft", plan=plan()).plan is not None
    with pytest.raises(ValidationError):
        ChatTurnOutcome(action="propose_draft")
    with pytest.raises(ValidationError):
        ChatTurnOutcome(action="reply", plan=plan())
    with pytest.raises(ValidationError):
        ChatTurnOutcome(action="rejected")
    assert ChatTurnOutcome(action="rejected", reasons=("too long",)).reasons


def test_planner_protocol_has_no_video_provider_access():
    methods = {n for n in vars(PlannerProtocol) if not n.startswith("_")}
    assert {"plan_story", "revise_draft", "plan_revision"} <= methods
    for name in ("plan_story", "revise_draft", "plan_revision"):
        assert "VideoProvider" not in str(getattr(PlannerProtocol, name).__annotations__)
