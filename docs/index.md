# 文档索引

本页是文档唯一入口。目录分类：`adr/`、`design/`、`runbooks/`、`reference/`、`research/`、`reviews/`。

## 决策（adr/）

| 文档 | 内容 |
| --- | --- |
| [ADR 0001 单向分层架构](<adr/0001-layered-architecture.md>) | 依赖方向与分层，状态 `accepted` |
| [ADR 0002 LLM 两阶段编剧](<adr/0002-llm-two-phase-screenwriter.md>) | 提案与确认分离、原子 Patch，状态 `accepted` |

`accepted` 只表示决策已接受，不表示已实现。实现进度以 [已知缺口](<reference/known-gaps.md>) 为准。

## 设计契约（design/）

| 文档 | 内容 |
| --- | --- |
| [架构契约](<design/architecture.md>) | 数据结构、租约、版本、权限、质量门，以及本轮文件独占边界 |

## 运行手册（runbooks/）

| 文档 | 内容 |
| --- | --- |
| [运行说明](<runbooks/operations.md>) | 启动、配置、飞书权限、备份恢复与真实三镜验收 |
| [LLM 编剧使用说明](<runbooks/llm-screenwriter.md>) | 开启 deepseek-v3、终端与飞书的两阶段对话式创作 |

## 参考（reference/）

| 文档 | 内容 |
| --- | --- |
| [架构不变量台账](<reference/architecture-invariants.md>) | 每条不变量的判定方式与例外 |
| [已知缺口](<reference/known-gaps.md>) | 未验证、未实现和未实跑项 |

## 调研（research/）

[research/](<research/reports/飞书 中文剧情视频 开源项目调研.md>) 存放开源项目调研的报告与原始笔记。**这是调研资料，不是已接受的决策，也不是契约。** 其中的方案与现状冲突时，以实现和 `accepted` 的 ADR 为准。

| 文档 | 内容 |
| --- | --- |
| [调研报告](<research/reports/飞书 中文剧情视频 开源项目调研.md>) | 综合结论 |
| [基础设施笔记](<research/notes/飞书 中文剧情视频 开源项目调研/infrastructure.md>) | 原始笔记之一，其余笔记在同目录 |

## 审查（reviews/）

时点审计快照，只追加，不改写旧结论。

| 报告 | 内容 |
| --- | --- |
| [r1 dev-workflow 与编剧合规审计](<reviews/r1-dev-workflow-and-screenwriter.md>) | 布局、门禁诚实性、文件头、依赖方向 |
| [r2 业务与安全不变量审计](<reviews/r2-business-security-invariants.md>) | 零扣费、LLM fail-closed、崩溃恢复、下载安全 |

## 规约

[AGENTS.md](<../AGENTS.md>) 定义根目录白名单、粒度、日志、门禁、提交与禁止事项。
