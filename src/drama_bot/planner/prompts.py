"""Prompt text for the screenwriter and the revision compiler.

Responsible for: building chat message lists from user text and existing snapshots.
Not responsible for: sending them, parsing replies or enforcing rules (guards.py does;
the prompt only states the rules so the model usually complies on the first try).
Key exports: story_messages, revise_draft_messages, revision_messages.
Design and failure semantics: pure functions. Limits are interpolated from guards.py so
the prompt and the checker can never disagree. The prompt tells the model NOT to describe
appearance, clothes or voice in scene text: code injects those from CharacterCard.
Shot ids shown to the model come from the snapshot, never invented by the model.
"""

from __future__ import annotations

from drama_bot.contracts import CharacterCard, ShotSpec, StoryPlan
from drama_bot.planner.anchors import split_scene
from drama_bot.planner.guards import LEAD_IN_S, MAX_CHARS_PER_S, MAX_SHOT_S, MIN_SHOT_S

_RULES = (
    f"- 每个镜头时长 {MIN_SHOT_S}-{MAX_SHOT_S} 秒的整数。\n"
    f"- 对白必须是简体中文；单镜头对白总字数不超过 (时长-{LEAD_IN_S:g})×{MAX_CHARS_PER_S:g} 字，"
    "标点不计。\n"
    "- 所有台词必须由 characters 中定义的角色说出；禁止旁白、解说、画外音充当对白。\n"
    "- scene_prompt 只写场景、动作、镜头；不要写角色外貌、服装、声线（由系统统一注入）。\n"
    "- on_screen 列出画面中出现的 speaker_id。\n"
    "- 只输出一个 JSON 对象，不要任何解释。"
)


def story_messages(request_text: str, aspect_ratio: str, target_seconds: int) -> list[dict]:
    """Messages asking for a full storyboard of about `target_seconds`."""
    system = (
        "你是中文短剧编剧。根据用户需求输出分镜脚本 JSON。\n"
        f"画幅 {aspect_ratio}，总时长约 {target_seconds} 秒（各镜头时长之和需接近该值）。\n"
        f"规则：\n{_RULES}\n"
        "characters 每个角色给出 speaker_id、name、appearance、wardrobe、voice_style。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": request_text}]


def revise_draft_messages(plan: StoryPlan, instruction: str) -> list[dict]:
    """Messages asking for the whole revised draft; existing character cards stay fixed."""
    system = (
        "你是中文短剧编剧。下面是当前草案，按用户的修改意见输出修改后的完整分镜 JSON。\n"
        f"总时长保持约 {plan.target_seconds} 秒。已有角色设定不可改动，可新增角色。\n"
        f"规则：\n{_RULES}"
    )
    current = (
        f"当前草案：\n{plan.model_dump_json(include={'title', 'summary', 'characters'})}\n"
        + "\n".join(_shot_line(s) for s in plan.shots)
    )
    user = f"{current}\n\n修改意见：{instruction}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def revision_messages(
    shots: tuple[ShotSpec, ...], characters: tuple[CharacterCard, ...], instruction: str
) -> list[dict]:
    """Messages asking for the minimal per-shot edits that satisfy the instruction."""
    system = (
        "你是中文短剧改片助手。根据修改意见，只列出必须改动的镜头，未提及的镜头不要出现在 edits。\n"
        "intent 取值：dialogue(只改台词)、visual(只改画面)、duration(只改时长)、mixed、"
        "rewrite_all(用户明确要求重写全片)、unclear(无法判断，edits 留空)。\n"
        "edits 中每项用 snapshot 里已有的 shot_id，只填要改的字段"
        "(scene_prompt / duration_seconds / dialogue)；dialogue 给出该镜头改后的全部台词。\n"
        f"规则：\n{_RULES}"
    )
    cast = "\n".join(f"- {c.speaker_id}: {c.name}" for c in characters)
    user = (
        f"角色：\n{cast}\n\n镜头快照：\n" + "\n".join(_shot_line(s) for s in shots)
        + f"\n\n修改意见：{instruction}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _shot_line(shot: ShotSpec) -> str:
    speech = " / ".join(f"{d.speaker_id}:{d.text}" for d in shot.dialogue) or "(无对白)"
    return (f"[{shot.shot_id}] {shot.duration_seconds}s 场景：{split_scene(shot.prompt)} "
            f"对白：{speech}")
