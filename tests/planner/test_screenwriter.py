"""Screenwriter: anchors injected by code, guardrails enforced, bounded feedback retries.
Responsible for: the Screenwriter: anchors injected by code, guardrails enforced, feedback
retries bounded.
Not responsible for: revision compilation (test_revision.py) or persistence.
Key exports: none; pytest collects the test functions.
Design and failure semantics: retries are capped at two and then raise an explicit error; the
gateway mock counts requests, so a runaway loop would fail the test.
"""

import httpx
import pytest
from planner_fakes import Gateway, make_client

from drama_bot.contracts import PlannerProtocol, UnsupportedCapability
from drama_bot.planner.errors import GuardrailError, LLMRequestError, LLMResponseError
from drama_bot.planner.screenwriter import Screenwriter
from drama_bot.planner.service import LLMPlanner

LIN = {"speaker_id": "lin", "name": "林夏", "appearance": "短发圆脸，左眉有痣",
       "wardrobe": "红色连帽卫衣", "voice_style": "清亮的少女声"}
ZHOU = {"speaker_id": "zhou", "name": "周野", "appearance": "高个寸头，戴黑框眼镜",
        "wardrobe": "深灰西装", "voice_style": "低沉沉稳的男声"}


def shot(secs, lines, on_screen=("lin", "zhou"), scene="天台上两人对视"):
    return {"scene_prompt": scene, "duration_seconds": secs, "on_screen": list(on_screen),
            "dialogue": [{"speaker_id": s, "text": t} for s, t in lines]}


def story(shots=None, characters=None):
    return {"title": "天台", "summary": "和解",
            "characters": characters if characters is not None else [LIN, ZHOU],
            "shots": shots or [shot(10, [("lin", "你终于来了")]) for _ in range(6)]}


def writer(replies, **kw):
    gw = Gateway(replies)
    return Screenwriter(make_client(gw), **kw), gw


def test_plan_story_injects_anchors_into_every_shot():
    sw, gw = writer([story()])
    plan = sw.plan_story("写一个天台和解的故事")
    assert [s.shot_id for s in plan.shots] == [f"s0{i}" for i in range(1, 7)]
    assert sum(s.duration_seconds for s in plan.shots) == 60
    for s in plan.shots:
        for card in plan.characters:
            assert card.appearance in s.prompt and card.wardrobe in s.prompt
            assert card.voice_style in s.prompt
    assert len(gw.requests) == 1
    assert "60" in gw.body()["messages"][0]["content"]


def test_model_cannot_replace_anchor_text():
    drifting = shot(10, [("lin", "你好")], scene="林夏换了蓝色长裙，金色长发")
    sw, _ = writer([story([drifting] * 6)])
    plan = sw.plan_story("x")
    assert "短发圆脸，左眉有痣" in plan.shots[0].prompt and "红色连帽卫衣" in plan.shots[0].prompt


def test_feedback_retry_then_success_sends_errors_to_model():
    bad = story([shot(10, [("lin", "好" * 60)])] + [shot(10, [("lin", "好")])] * 5)
    sw, gw = writer([bad, story()])
    plan = sw.plan_story("x")
    assert plan.title == "天台" and len(gw.requests) == 2
    feedback = gw.body(1)["messages"][-1]
    assert feedback["role"] == "user" and "60 chars" in feedback["content"]


def test_retries_capped_at_two_then_explicit_error():
    bad = story([shot(10, [("旁白", "很久以前")])] * 6)
    sw, gw = writer([bad])
    with pytest.raises(GuardrailError, match="narration"):
        sw.plan_story("x")
    assert len(gw.requests) == 3  # 1 call + 2 retries, never more


def test_invalid_json_is_retried_too():
    sw, gw = writer(["not json", story()])
    assert sw.plan_story("x").title == "天台" and len(gw.requests) == 2


def test_total_duration_outside_tolerance_rejected():
    sw, _ = writer([story([shot(10, [("lin", "好")])] * 3)], max_retries=0)
    with pytest.raises(GuardrailError, match="total duration 30s"):
        sw.plan_story("x")


def test_shot_duration_out_of_range_rejected():
    sw, _ = writer([story([shot(20, [("lin", "好")])] * 3)], max_retries=0)
    with pytest.raises(GuardrailError, match="outside 4-15s"):
        sw.plan_story("x")


def test_on_screen_unknown_character_rejected():
    sw, _ = writer([story([shot(10, [], on_screen=("ghost",))] * 6)], max_retries=0)
    with pytest.raises(GuardrailError, match="ghost"):
        sw.plan_story("x")


def test_request_error_is_not_retried():
    sw, gw = writer([httpx.Response(500, text="boom")])
    with pytest.raises(LLMRequestError):
        sw.plan_story("x")
    assert len(gw.requests) == 1


def test_disabled_llm_zero_network():
    gw = Gateway([story()])
    sw = Screenwriter(make_client(gw, enabled=False))
    with pytest.raises(UnsupportedCapability):
        sw.plan_story("x")
    assert gw.requests == []


def test_bad_input_rejected_before_any_request():
    sw, gw = writer([story()])
    with pytest.raises(ValueError):
        sw.plan_story("   ")
    with pytest.raises(ValueError):
        sw.plan_story("x", target_seconds=1)
    assert gw.requests == []


def test_revise_draft_keeps_approved_cards_fixed():
    sw, gw = writer([story(), story(characters=[{**LIN, "wardrobe": "蓝色长裙"}, ZHOU])])
    first = sw.plan_story("x")
    second = sw.revise_draft(first, "把林夏的衣服改成蓝色")
    assert second.characters[0].wardrobe == "红色连帽卫衣"
    assert "蓝色长裙" not in second.shots[0].prompt
    assert "修改意见" in gw.body(1)["messages"][1]["content"]


def test_llm_planner_satisfies_protocol():
    gw = Gateway([story()])
    planner: PlannerProtocol = LLMPlanner(make_client(gw))
    assert planner.plan_story("x").title == "天台"
    assert LLMResponseError.__mro__  # exported error type is importable
