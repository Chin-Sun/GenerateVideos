# ADR 0002：LLM 编剧采用两阶段草案确认

- 状态：`accepted`（决策已接受；planner 与 core 的实现尚在并行开发，不代表已实现）
- 日期：2026-11-30
- 决策者：architect-2，经 captain 确认

## Context

用户希望用自然语言编剧并对话式改片。视频生成按次付费且不可撤销，LLM 输出又不稳定：台词字数可能超出镜头时长，角色外观或声线可能在多镜头间漂移，一句改动可能被误扩散为全片重做。现有 core 已有不可变版本、镜头快照与 `paid_calls_enabled`、授权 ID、次数上限三重付费门禁。LLM 通过当前 PPAPI Key 与网关调用 `deepseek-v3`。

## Decision

1. **两阶段**：阶段一 LLM 只返回 `StoryPlan`（草案）或 `RevisionPlan`（修订提案），保存为会话草案，不创建生成任务，不预留视频预算。阶段二用户明确确认后，由 core 用既有预算门禁创建任务。
2. **LLM 不触达 `VideoProvider`**：`PlannerProtocol`（`plan_story`、`revise_draft`、`plan_revision`）只接收文本与已有快照，只返回契约对象。planner 层不导入 media。
3. **确定性注入**：`CharacterCard` 的 `appearance`、`wardrobe`、`voice_style` 由代码在组装 `ShotSpec.prompt` 时逐镜注入，不依赖 LLM 复述。
4. **护栏**：中文台词字数与镜头时长由确定性校验判定。超限的提案被拒绝并返回具体原因，不静默截断。
5. **原子 Patch**：`RevisionPlan` 含多个 `ShotPatchOp`，要么全部应用并生成一个新版本，要么全部不应用。`reused_shot_ids` 中的镜头复用原资产，只有 `affected_shot_ids` 重新生成。
6. **会话草案持久化**：草案状态存入数据库，进程重启后可恢复，并带 `base_version_id` 做 compare-and-swap。
7. **配置**：`llm_enabled` 默认 `False`；`llm_base_url`、`llm_api_key` 默认复用规范化后的 PPAPI 配置，显式值优先；`llm_model` 默认 `deepseek-v3`。开发测试期间禁止真实付费调用，测试只用 fake planner 与 `MockTransport`。
8. **失败语义**：LLM 禁用、超时、返回非法 JSON 或违反护栏时，会话保持上一个有效草案，向用户返回原因，不回退到示例视频，也不自动重试扣费。

## Consequences

- 正面：用户在花钱前能审阅完整草案；LLM 出错的最坏结果是提案被拒绝；局部修改成本与受影响镜头数成正比。
- 代价：多一个确认交互；core 需要新增草案表与迁移；每次修订需要读取已有快照构造上下文。
- 门禁影响：新增契约字段锁定测试、planner 离线测试（fake LLM）、core 草案持久化与原子 Patch 测试。
- 未覆盖：真实 `deepseek-v3` 输出质量未验证，见 `docs/reference/known-gaps.md`。

## Alternatives

- 单阶段：LLM 输出直接提交生成。否决，LLM 一次幻觉即产生付费且不可撤销的生成。
- 让 LLM 通过工具调用直接触发视频生成：否决，违反“LLM 只提案”。
- 逐镜头独立 Patch：否决，同一次改动涉及多个镜头时可能出现部分应用的不一致版本。

## 相关文档

- 实现计划：`docs/design/architecture.md` 本轮文件独占边界
- 设计契约：`src/drama_bot/contracts.py`（`CharacterCard`、`StoryPlan`、`ShotPatchOp`、`RevisionPlan`、`ChatTurnOutcome`、`PlannerProtocol`）
- 模块手册：待 planner 与 core 完成后补充
