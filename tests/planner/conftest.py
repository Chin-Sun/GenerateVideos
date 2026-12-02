"""Planner test fixtures: sample characters and a composed four-shot snapshot.
Responsible for: the cards and snapshot fixtures: two character cards and a composed four-shot
snapshot as core would store it.
Not responsible for: gateway fakes (planner_fakes.py) or assertions.
Key exports: cards, snapshot.
Design and failure semantics: shots are built through anchors.compose_prompt, so the fixtures
carry the same anchor text production prompts do.
"""

import pytest

from drama_bot.contracts import CharacterCard, DialogueLine, ShotSpec


@pytest.fixture
def cards():
    return (
        CharacterCard(speaker_id="lin", name="林夏", appearance="短发圆脸，左眉有痣",
                      wardrobe="红色连帽卫衣", voice_style="清亮的少女声"),
        CharacterCard(speaker_id="zhou", name="周野", appearance="高个寸头，戴黑框眼镜",
                      wardrobe="深灰西装", voice_style="低沉沉稳的男声"),
    )


@pytest.fixture
def snapshot(cards):
    """Four composed shots as core would store them."""
    from drama_bot.planner.anchors import compose_prompt

    by_id = {c.speaker_id: c for c in cards}

    def shot(i, scene, speakers, lines, secs=10):
        return ShotSpec(
            shot_id=f"s{i:02d}", duration_seconds=secs,
            prompt=compose_prompt(scene, speakers, by_id),
            dialogue=tuple(DialogueLine(speaker_id=s, text=t) for s, t in lines),
            selected_asset_id=f"asset-{i}",
        )

    return (
        shot(1, "清晨的天台，两人对视", ["lin", "zhou"], [("lin", "你终于来了")]),
        shot(2, "走廊里急促的脚步", ["lin"], [("lin", "我不能再等了")]),
        shot(3, "会议室里争吵", ["zhou"], [("zhou", "这个方案不行")]),
        shot(4, "夕阳下和解", ["lin", "zhou"], [("zhou", "对不起")]),
    )
