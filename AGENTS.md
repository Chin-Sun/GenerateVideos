# AGENTS.md — 飞书中文对白剧情机器人开发规约

> 对本仓库所有人类与 agent 生效。**约束优先于个人偏好**；与代码冲突时改代码对齐本文件；改本文件须走 ADR（见 `docs/adr/`）。

## 1. 根目录白名单（硬性）

| 允许条目 | 性质 |
| --- | --- |
| `README.md`、`AGENTS.md` | 门面与规约 |
| `docs/` | 文档（入口 `docs/index.md`） |
| `src/` | Python 源码（包 `drama_bot`） |
| `scripts/` | 门禁与辅助脚本 |
| `tests/` | 测试，目录与 `src/drama_bot` 子包一一对应 |
| `pyproject.toml`、`uv.lock` | 依赖与工具配置 |
| `Dockerfile`、`compose.yaml`、`.dockerignore` | 容器化（尚未实跑，见 `docs/reference/known-gaps.md`） |
| `.env.example`、`.gitignore` | 工程点文件；真实 `.env` 永不入库 |
| `artifacts/`、`build/`、`var/` | 生成物（运行产物、日志、数据库、资产），gitignore，不入库 |

禁止在根新增白名单外目录、临时文件、日志、截图。`.venv/`、`.uv-cache/`、`.pytest_cache/`、`.ruff_cache/` 等本地工具缓存只可存在于工作树，必须被 gitignore。

## 2. 文件与目录粒度

- 单文件目标不超过 400 行，硬上限 1000 行（测试不豁免）。
- 单函数超过 60 行考虑拆分；嵌套超过 3 层必须重构。
- 按能力分子包，禁止在一个目录平铺十几个文件。
- 新目录必须能回答属于哪一层（见第 8 节）。

## 3. 注释

- 每个源文件头部 docstring 含四要素：**负责什么**、**不负责什么**、**关键导出**、**设计原因与失败语义**。
- 函数至少一行意图，禁止复述签名。
- 公共 API 写清失败语义：抛什么、何时返回空、是否可重试。
- fail-closed 分支写清为何不能猜默认值；魔法数字写来源。
- 源码注释与日志格式串用英文；docs、AGENTS、ADR 用中文。

## 4. 命名与风格

- 模块、函数、变量用 `snake_case`；类用 `PascalCase`；常量用 `UPPER_SNAKE`。
- 数值必须带单位后缀：`timeout_s`、`duration_ms`、`size_bytes`、`width_px`。禁止裸 `timeout`。
- 格式化与静态检查统一用 `ruff`，行宽 100。契约模型一律 pydantic 且 `frozen=True, extra="forbid"`。
- 密钥使用 `SecretStr`，不进日志、响应、提示词、工程包。

## 5. 日志

- 业务代码只经 `drama_bot.observability`，禁止 `print` 与随意 `logging` 作主通道。
- 统一单行格式：`timestamp level tag event k=v ...`；值内换行转义，密钥脱敏。
- 日志写 stderr。CLI（`trial`、`demo`、`discover_host`）的 stdout 只输出 JSON 结果，不得混入日志。
- 热路径（轮询循环、逐块下载）先门控或汇总，不逐次无条件打日志。

## 6. 构建与门禁

- 一键入口：`scripts/verify`，阶段顺序：ruff 检查 → 行数守卫 → pytest 离线全量。任一阶段非零即失败，并打印阶段名。
- 基线：`.venv/bin/python -m pytest -q` 全绿，`.venv/bin/ruff check src tests` 零告警。
- 开发与测试期间**禁止真实付费调用**：测试使用 fake provider、`httpx.MockTransport` 或本地假服务，`tests/conftest.py` 隔离本地真实 `.env`。
- 跳过项（缺 FFmpeg、缺真实凭据）必须在汇报中点名，不得记为通过。

## 7. 提交

- Conventional Commits（`feat:`、`fix:`、`docs:`、`test:`、`refactor:`、`chore:`）；一文一事。
- 显式路径 `git add <path>...`；禁止 `git add -A`、`git add .`、裸 `git commit`。
- 提交说明写清为什么，并附验证命令与结果。不替用户提交其暂存文件、报告和研究资料。

## 8. 架构边界

依赖方向（只向下，同层零互相导入）：

```text
entrypoints: app, runtime, demo, trial, discover_host
        ↓
core, planner, media          （三者同层，彼此不导入）
        ↓
contracts, config, observability
```

- `core`、`planner`、`media` 之间仅通过 `contracts` 中的 `Protocol` 与数据契约交互，由 entrypoints 注入实现。
- **LLM 只提案，不执行**：`PlannerProtocol` 的实现只返回 `StoryPlan` / `RevisionPlan`，绝不持有或调用 `VideoProvider`。视频生成预算只能在用户确认草案后由 core 预留。
- 角色视觉与声线锚点由代码确定性注入，不依赖 LLM 复述。
- 能力显式装配进 entrypoints，未装配即不生效。
- 当前已知违例见 `docs/reference/architecture-invariants.md`（例外台账）。

## 9. 测试

- 每个模块有测试；外部依赖用 fake 注入失败分支。
- 契约字段锁定：改 `contracts.py` 字段须同步更新契约测试。
- 测试数量只增不减，`scripts/verify` 的 pytest 阶段必须全绿；通过数以当次实际输出为准，不在本文写死。

## 10. 禁止事项（一票否决）

- 根目录污染；单文件超 1000 行不拆；无文件头四要素。
- LLM 直接调用 `VideoProvider`；LLM 提案阶段扣减视频生成预算。
- 同层模块互相导入；绕过 `observability` 打印密钥或多行日志。
- 在测试或开发期发起真实付费调用；把真实 `.env` 读入测试。
- 用 `git add -A`；提交前不跑门禁；把未验收的中文对白或口型写成已通过。

## 11. 变更流程

1. 架构、协议变更先写或更新 ADR。
2. 确认落点层、模块和测试。
3. 实现、测试、注释一次到位；多成员并行时只改自己独占的路径（见 `docs/design/architecture.md`）。
4. 运行 `scripts/verify`，按粒度提交，汇报真实验证输出。
