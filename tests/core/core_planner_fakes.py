"""Offline PlannerProtocol fake for core tests.

Responsible for: deterministic story, draft-revision and shot-revision proposals plus call
counters. Not responsible for guardrails (planner tests cover those) or any network access.
Key exports: FakePlanner.
Design: failure is switchable so tests can prove a planner error keeps the previous draft.
The fake holds no VideoProvider, mirroring the production rule that LLMs only propose.
Responsible for: offering a deterministic PlannerProtocol fake plus a story() builder, with call
counters and a switchable failure.
Not responsible for: guardrails on dialogue length (the planner tests cover those) and any
network access.
Key exports: FakePlanner, story.
Design and failure semantics: failure is switchable so tests can prove a planner error keeps the
previous draft. The fake holds no VideoProvider, mirroring the production rule that an LLM only
proposes.
"""
from drama_bot.contracts import (
    CharacterCard,
    DialogueLine,
    RevisionPlan,
    ShotPatchOp,
    ShotSpec,
    StoryPlan,
)


def story(title="雨夜重逢", shots=3, **shot_extra):
    """Build a valid StoryPlan with `shots` dialogue shots named s0..sN."""
    cards = (CharacterCard(speaker_id="甲", name="小林", appearance="短发圆脸",
                           wardrobe="灰色风衣", voice_style="低沉平稳"),)
    return StoryPlan(title=title, target_seconds=30, characters=cards, shots=tuple(
        ShotSpec(shot_id=f"s{i}", prompt=f"小林在雨中第{i}个镜头",
                 dialogue=(DialogueLine(speaker_id="甲", text="你终于来了"),), **shot_extra)
        for i in range(shots)))


class FakePlanner:
    def __init__(self):
        self.calls: list[str] = []
        self.fail = False
        self.revision_ops: dict[str, dict] = {"s1": {"prompt": "换成特写"}}
        self.story_extra: dict = {}

    def _guard(self, name):
        self.calls.append(name)
        if self.fail:
            raise TimeoutError("fake llm timeout")

    def plan_story(self, request_text, *, aspect_ratio="9:16", target_seconds=60):
        self._guard("plan_story")
        return story(**self.story_extra)

    def revise_draft(self, draft, instruction):
        self._guard("revise_draft")
        return story(title=draft.title + "改", **self.story_extra)

    def plan_revision(self, base_version_id, shots, characters, instruction):
        self._guard("plan_revision")
        ops = tuple(ShotPatchOp(shot_id=k, patch=v) for k, v in self.revision_ops.items())
        ids = tuple(self.revision_ops)
        return RevisionPlan(base_version_id=base_version_id, patches=ops, affected_shot_ids=ids,
                            reused_shot_ids=tuple(s.shot_id for s in shots if s.shot_id not in ids))
