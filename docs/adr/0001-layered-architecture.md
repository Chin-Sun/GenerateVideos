# ADR 0001：采用单向分层架构

- 状态：`accepted`（决策已接受；`planner` 层与守卫脚本尚未实现，进度见 `docs/reference/known-gaps.md`）
- 日期：2026-11-30
- 决策者：architect-2，经 captain 确认

## Context

现有代码已分为 `core`（持久化、版本、租约 worker）、`media`（PPAPI、下载、FFmpeg、飞书传输）以及根级 `contracts.py`、`config.py`。入口模块 `app`、`runtime`、`demo`、`trial`、`discover_host` 负责装配。本轮新增 LLM 编剧能力，需要第三类业务层 `planner`，并且多个成员要并行开发。若不先冻结依赖方向，planner 容易直接依赖 media 的 PPAPI 客户端，使“LLM 只提案”的约束失效。

## Decision

依赖只向下，同层零互相导入：

```text
entrypoints: app, runtime, demo, trial, discover_host
        ↓
core, planner, media
        ↓
contracts, config, observability
```

- `core`、`planner`、`media` 之间只经 `contracts.py` 的 `Protocol` 与不可变模型交互，实现由 entrypoints 注入。
- `contracts`、`config`、`observability` 不导入上层任何模块。
- 失败语义：违反方向的导入属于缺陷，不属于可协商例外。已存在的违例登记在 `docs/reference/architecture-invariants.md`，带到期日。

## Consequences

- 正面：planner 无法拿到 `VideoProvider`，LLM 只能产出提案对象。三层可由不同成员并行开发和独立测试。
- 代价：跨层调用需要经 `contracts` 增加 Protocol，装配代码集中在 entrypoints。
- 已知违例：`media/feishu.py` 导入 `media/video.py` 属同层内部依赖，不违规。`discover_host.py` 与 `trial.py` 作为 entrypoints 同时导入 `runtime`，也不违规。目前尚无 core 导入 media 的代码。
- 门禁：本轮用测试断言依赖方向，守卫脚本 `scripts/verify` 的架构阶段尚未建立。

## Alternatives

- 让 planner 位于 core 内部：否决，会使 core 同时拥有持久化与 LLM 调用，无法单独验证“提案不扣预算”。
- 允许 planner 直接导入 media 的 HTTP 客户端以复用 PPAPI 网关：否决，复用网关只在配置层（`llm_base_url`、`llm_api_key`），不在代码依赖层。

## 相关文档

- 实现计划：`docs/design/architecture.md` 本轮文件独占边界
- 设计契约：`src/drama_bot/contracts.py`
- 模块手册：`docs/index.md`
