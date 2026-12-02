"""Plain-text receipts for the two-phase chat flow (what the user reads in Feishu or a CLI).

Responsible for: turning one `handle_message` result dict into a short Chinese text that
shows the draft, says that nothing has been generated yet, and names the exact reply that
confirms it.
Not responsible for: sending the text (media transport does), producing the draft (planner),
or storing anything (core). It never reads credentials, so a receipt cannot leak one.
Key exports: render_receipt, scrub, CONFIRM_HINT, MAX_RECEIPT_CHARS.
Design and failure semantics: pure and total. An unknown or malformed result renders a
generic refusal instead of raising, because a broken receipt must never block persistence of
the event that produced it. A draft receipt always states that no video has been generated
and that confirming starts paid generation, so the user decides with the cost in view; it
quotes no price because none is known here. Long text is cut at MAX_RECEIPT_CHARS.
"""
from __future__ import annotations

import re

MAX_RECEIPT_CHARS = 1500  # Far below the Feishu text limit; keeps the draft readable in chat.
CONFIRM_HINT = "回复“确认生成”才会开始生成视频（会产生视频生成费用）；回复“取消草案”放弃；直接描述修改意见可改写草案。"
REVISION_HINT = "回复“确认修改”才会重新生成受影响的镜头（会产生视频生成费用）；回复“取消草案”放弃。"
_MAX_REASONS = 5
_REASON_CHARS = 120


def _shot_lines(plan: dict, names: dict[str, str]) -> list[str]:
    lines = []
    for shot in plan.get("shots", []):
        said = "；".join(f"{names.get(d['speaker_id'], d['speaker_id'])}：{d['text']}"
                         for d in shot.get("dialogue", []))
        lines.append(f"{shot['shot_id']}（{shot['duration_seconds']} 秒）{said}")
    return lines


def _story_receipt(result: dict) -> str:
    plan = (result.get("draft") or {}).get("plan") or {}
    names = {c["speaker_id"]: c["name"] for c in plan.get("characters", [])}
    total_s = sum(s["duration_seconds"] for s in plan.get("shots", []))
    head = [f"草案《{plan.get('title', '')}》，{len(plan.get('shots', []))} 个镜头，共 {total_s} 秒。"]
    if plan.get("summary"):
        head.append(plan["summary"])
    cast = [f"{c['name']}：{c['appearance']}，{c['wardrobe']}，声线{c['voice_style']}"
            for c in plan.get("characters", [])]
    cost = f"预计消耗 {len(plan.get('shots', []))} 次镜头视频生成。"
    return "\n".join(head + cast + _shot_lines(plan, names)
                     + ["尚未生成任何视频。", cost, CONFIRM_HINT])


def _revision_receipt(result: dict) -> str:
    plan = (result.get("draft") or {}).get("plan") or {}
    lines = ["修改草案：" + (plan.get("summary") or "按你的描述修改镜头")]
    lines.append("将重新生成：" + "、".join(plan.get("affected_shot_ids", [])))
    lines.append("沿用原视频：" + ("、".join(plan.get("reused_shot_ids", [])) or "无"))
    cost = f"预计消耗 {len(plan.get('affected_shot_ids', []))} 次镜头视频生成。"
    return "\n".join(lines + ["尚未生成任何视频。", cost, REVISION_HINT])


def _rejected_receipt(result: dict) -> str:
    reasons = [str(r)[:_REASON_CHARS] for r in (result.get("reasons") or [])][:_MAX_REASONS]
    lines = [result.get("message") or "请求未通过"]
    return "\n".join(lines + [f"- {r}" for r in reasons])


_CREDENTIAL_RE = re.compile(r"(Bearer\s+\S+|sk-[A-Za-z0-9_\-]{8,})", re.IGNORECASE)


def scrub(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Remove configured secret values and credential-shaped tokens from receipt text."""
    for secret in secrets:
        text = text.replace(secret, "***")
    return _CREDENTIAL_RE.sub("***", text)


def render_receipt(result: dict, secrets: tuple[str, ...] = ()) -> str:
    """Return the user-facing text for one chat result; never raises, never leaks secrets."""
    try:
        action = result.get("action")
        if action == "propose_draft":
            text = _story_receipt(result)
        elif action == "propose_revision":
            text = _revision_receipt(result)
        elif action in ("created", "confirmed"):
            text = (result.get("message") or "已确认") + "。成片先作为草稿预览送达，中文台词与口型质量未验证。"
        elif action == "rejected":
            text = _rejected_receipt(result)
        else:
            text = str(result.get("message") or "已收到")
    except (AttributeError, KeyError, TypeError, ValueError):
        text = "请求未通过：无法生成回执，请重试。"
    return scrub(text, secrets)[:MAX_RECEIPT_CHARS]
