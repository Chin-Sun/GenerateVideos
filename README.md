# 构建飞书中文对白剧情机器人

为个人飞书会话保存可恢复的多镜头工程，以 PPAPI MiniMax-H3、FFmpeg 与官方飞书 SDK 实现生成、局部修订和投递。

**当前为开发中的本地 MVP，真实中文逐字台词与口型尚未验收。默认禁止付费调用，不部署云服务。**

## 范围与明确不做

范围：个人飞书会话内的中文对白短剧本地 MVP。用户用自然语言描述剧情，`deepseek-v3` 只提出草案，用户确认后才创建视频生成任务。改片时多镜头修改作为一个原子 Patch，未改镜头复用原资产。合成输出对齐 H3 768P（9:16 为 768x1344）。

明确不做：

- 不让 LLM 直接调用视频供应商，也不在草案阶段扣视频生成预算。
- 不部署云服务，不做多租户平台、账号体系、遥测和上传分发。
- 不实现 TTS 与口型模型，不把供应商输出当作中文台词或口型已验收的证据。
- 开发测试期间不发起真实付费调用；`llm_enabled` 与 `paid_calls_enabled` 默认关闭。
- 不复制调研候选项目的代码；`docs/research/` 只是调研资料。

## 了解能力

- 持久任务与固定收件人，避免进程重启丢任务和异步串聊。
- 不可变项目版本与镜头资产复用，避免修改一句话覆盖旧工程。
- 原始音轨与质量状态分离，避免将旁白、合成测试片或 API 成功冒充真人物中文对白。
- 官方 SDK 薄接入与本地 FFmpeg 合成，避免为个人使用部署多套平台。

## 启动开发

本节帮助开发者安装锁定环境并验证骨架。需要 Python 3.13～3.14、uv、FFmpeg 和 ffprobe；本机已验证 Python 3.14.6 与 FFmpeg 8.1.2。

```bash
UV_CACHE_DIR="$PWD/.uv-cache" uv sync --frozen
.venv/bin/python -m pytest tests/test_skeleton.py -q
.venv/bin/uvicorn drama_bot.app:app --host 127.0.0.1 --port 8000
```

预期测试通过；访问 `http://127.0.0.1:8000/healthz` 返回以下内容。健康检查不代表生成、投递或质量已通过。

```json
{"status":"ok","generation_quality":"unverified"}
```

本地数据库和资产默认写入 `var` 目录。生产存储选 PostgreSQL，配置 `DRAMA_DATABASE_URL` 为 `postgresql+psycopg://...`，不要将连接凭据提交。空租户与用户白名单拒绝访问，`DRAMA_PAID_CALLS_ENABLED` 默认关闭。画幅暂用 `9:16`，可通过 `DRAMA_DEFAULT_ASPECT_RATIO` 修改，不视作用户已确认。

## 阅读工程

| 位置 | 用途 |
|---|---|
| [文档索引](<docs/index.md>) | 全部文档入口，含 ADR、设计契约、运行手册与调研资料 |
| [架构契约](<docs/design/architecture.md>) | 数据结构、租约、版本、权限、质量门与成员路径所有权 |
| [开发规约](<AGENTS.md>) | 根目录白名单、粒度、日志、门禁与提交规则 |
| [共享接口](<src/drama_bot/contracts.py>) | core 与 media 的输入、输出和异常协议 |
| [安全配置](<src/drama_bot/config.py>) | 白名单、付费禁用和服务凭据配置 |
| [应用入口](<src/drama_bot/app.py>) | FastAPI 装配与健康检查 |
| [骨架测试](<tests/test_skeleton.py>) | 默认安全状态与质量证据约束 |
| [锁定依赖](<uv.lock>) | 全部直接及传递依赖精确版本 |

核心实现见 [core 服务](<src/drama_bot/core/service.py>)，媒体实现见 [H3 适配器](<src/drama_bot/media/provider.py>)，装配见 [runtime](<src/drama_bot/runtime.py>)。完整配置、飞书应用权限、能力缺口、备份恢复与真实三镜验收见 [操作说明](<docs/runbooks/operations.md>)，从零到出片的命令顺序见下文《本地运行手册》。容器配置见 [Compose](<compose.yaml>) 与 [Dockerfile](<Dockerfile>)，本次未启动容器或云部署。

离线完整演示使用真实 FFmpeg，但供应商与投递均为明确标注的测试夹具：

```bash
.venv/bin/python -m drama_bot.demo --output var/demo-first
```

预期生成两个约 60 秒测试片及报告，完成六镜创建、去重、恢复、s2 修订、其余五镜复用和假投递。输出目录必须不存在。彩色图案与正弦音不是真实中文对白，禁止上传冒充成片。

## 本地运行手册（从零到出片）

本节是完整的本地操作顺序。每条命令都在本仓库实际运行核对过；凡是**会花钱**的步骤会明确标注。

约定：下文用 `"${ID[@]}"` 表示你的身份参数，先在终端设一次即可。**必须写成数组**：macOS 默认的 zsh 不会把字符串变量拆成多个参数，写成 `ID="--tenant ..."` 会让命令静默失败，bash 与 zsh 下数组写法都有效。

```bash
ID=(--tenant local-tenant --user local-operator --chat local-chat)
```

### 0. 前置配置（`.env`，不要提交）

必需项：

```ini
DRAMA_PPAPI_BASE_URL=https://app.ppapi.us        # 填到域名即可；带 /v2/video_generation 也会被自动裁成域名
DRAMA_PPAPI_API_KEY=<你的密钥>
DRAMA_ALLOWED_USER_IDS=["local-operator"]
DRAMA_ALLOWED_TENANT_IDS=["local-tenant"]
DRAMA_LOCAL_TENANT_ID=local-tenant
DRAMA_LOCAL_USER_ID=local-operator
DRAMA_LOCAL_CHAT_ID=local-chat
```

LLM 编剧开关（默认关闭，只调用文本模型，**不生成视频、不扣视频费用**）：

```ini
DRAMA_LLM_ENABLED=true
DRAMA_LLM_MODEL=deepseek-v3
# 留空则复用上面的 PPAPI 地址与密钥；若显式填写，只填到域名，不要带 /v1
DRAMA_LLM_BASE_URL=
DRAMA_LLM_API_KEY=
```

付费视频生成开关（**三项缺一不可，否则任务会被阻塞而不是花钱**）：

```ini
DRAMA_PAID_CALLS_ENABLED=true
DRAMA_PAID_AUTHORIZATION_ID=drama-rain-reunion-1   # 每批生成换一个新的批次名
DRAMA_MAX_PAID_SUBMISSIONS=6                       # 提交次数上限，不是金额；一个镜头一次
```

本机若开了 TUN 代理（Clash、Surge 等），视频下载可能因 `198.18.0.x` 被拒，需显式加 `DRAMA_DOWNLOAD_ALLOW_TUN_FAKE_IP=true`。云端保持关闭。

修改 `.env` 后**必须重启 worker**，正在运行的进程不会重新读取配置。

先零费用确认环境没问题：

```bash
./scripts/verify          # ruff + 架构/行数/根目录/文件头守卫 + 全量测试；退出码 0 才算通过
```

### 1. 写剧本（只调用 LLM，不花视频费用）

```bash
# 生成草案
.venv/bin/python -m drama_bot.write chat "${ID[@]}" \
  --text "写一个雨夜重逢的六镜短剧，人物必须开口说中文" --event-id e1

# 用自然语言修改草案（可重复多次）
.venv/bin/python -m drama_bot.write chat "${ID[@]}" --text "第一句台词改得更有等待感" --event-id e2

# 查看当前待确认草案
.venv/bin/python -m drama_bot.write draft "${ID[@]}"
```

注意：

- **`--event-id` 是幂等键**：同一个 id 重发会直接返回第一次的结果，不会再次请求 LLM。想重新生成，换一个新 id。被拒绝的请求不会占用 id，修好配置后可以用同一个 id 重试。
- **一个会话同一时间只关联一个项目**：已确认过项目后，再发 `chat` 会被当作“对这个项目提出修改”。要写全新的故事，换一个 `--chat` 名称（例如 `--chat new-chat-1`）。
- 草案阶段视频任务数与预算消耗均为 0。回执里“预计消耗 N 次镜头视频生成”就是确认后会花的次数。
- 看到 `planner_not_configured` 表示 LLM 未开启或缺凭据；看到 `LLMRequestError: ...` 后面会带网关返回的原因（密钥已脱敏），例如 `model_not_found` 表示网关当时没有该模型的可用渠道。

### 2. 确认生成（创建视频任务，此时仍未花钱）

```bash
.venv/bin/python -m drama_bot.write confirm "${ID[@]}" --event-id e3
```

确认只会创建任务。**真正花钱发生在 worker 向 H3 提交时**，并且受上面三项付费开关与次数上限保护。

### 3. 启动 worker（会花钱）

```bash
.venv/bin/python -m drama_bot.runtime worker            # 常驻循环，Ctrl+C 停止
.venv/bin/python -m drama_bot.runtime worker --once     # 只处理一步就退出，便于排查
```

worker 做的事：提交各镜头到 MiniMax-H3 → 轮询 → 下载 → FFmpeg 合成 → 投递。可以随时停止，重启后会从数据库恢复，**不会重复提交已受理的任务**。

### 4. 查看视频在哪里、进度如何

```bash
.venv/bin/python -m drama_bot.core outputs "${ID[@]}" --id <项目id>
.venv/bin/python -m drama_bot.core outputs "${ID[@]}" --id <项目id> --version <版本id>   # 看历史版本
```

只读，不创建任务、不扣费。它会逐镜头给出状态、真实文件路径、文件是否存在、哈希是否仍然匹配，以及卡住的原因，还会报告 **worker 是否在运行**（`worker` 字段），最后有一句中文总结。

`worker.status` 的含义（心跳每次循环更新，约 1 秒一次）：

| 状态 | 含义 | 怎么办 |
|---|---|---|
| `alive` | 心跳在 30 秒内，看起来在运行 | 无需处理 |
| `stale` | 心跳已超过 30 秒，可能已停止 | 重新运行 `.venv/bin/python -m drama_bot.runtime worker` |
| `never_started` | 没有心跳文件，worker 从未启动 | 启动 worker |
| `unknown` / `clock_skew` | 心跳文件读不出来，或时间在未来 | 检查 `var/worker-heartbeat` 与系统时钟 |

有任务在排队而 worker 未运行时，总结会直接提示“有任务在等待，但 worker 未运行”。30 秒是判断值，不是测量值；单步下载或渲染较久时，短暂显示 `stale` 不代表一定已停止，可再看一次。没有任何视频时会明确说“目前没有任何视频文件”并给出原因。

视频文件统一在 `var/assets/` 下，文件名形如 `<任务id>-<尝试次数>-<令牌>.mp4`，**不是按镜头名命名的**，请以 `outputs` 命令给出的路径为准。成片只作为**草稿预览**，中文台词与口型质量**未验证**。

`status` 的含义：

| 状态 | 含义 | 怎么办 |
|---|---|---|
| `ready` | 文件存在且哈希匹配 | 可以播放 |
| `queued` / `generating` | 排队或供应商处理中 | 等待 |
| `blocked` | 付费开关、授权或次数不满足 | 修 `.env` 后重试（见下） |
| `failed` | 明确失败（如下载失败） | 修原因后重试 |
| `unknown_submission` | 供应商**可能**已受理 | **不要直接重试**，先到供应商控制台核对，再用 `reconcile` |
| `missing_file` / `hash_mismatch` | 文件被删或被改 | 不可信，需要重新生成 |

### 5. 被阻塞或失败的镜头怎么重新排队

```bash
# 查看项目状态与各镜头任务 id
.venv/bin/python -m drama_bot.core outputs "${ID[@]}" --id <项目id>

# 重新排队单个任务（成功时输出 null）
.venv/bin/python -m drama_bot.core retry "${ID[@]}" --id <任务id>

# 一次重试所有 blocked / failed 的镜头
for jid in $(.venv/bin/python -m drama_bot.core outputs "${ID[@]}" --id <项目id> 2>/dev/null \
    | .venv/bin/python -c "import json,sys; d=json.load(sys.stdin); print(' '.join(s['job_id'] for s in d['shots'] if s['status'] in ('blocked','failed')))"); do
  .venv/bin/python -m drama_bot.core retry "${ID[@]}" --id "$jid"
done
```

`retry` 只接受 `blocked` 和 `failed`；已有供应商任务号的镜头重试时**只会重新查询或下载，不会重复付费提交**。重试后需要有 worker 在运行才会被处理。

### 6. 改片（只重生成被改的镜头）

```bash
# 对已确认的项目提出修改，生成“改片草案”，此时仍不花钱
.venv/bin/python -m drama_bot.write chat "${ID[@]}" --text "第三镜台词再克制一点，第五镜改到便利店货架前" --event-id e4

# 确认修改：只会为受影响的镜头创建新任务，未改镜头复用原视频
.venv/bin/python -m drama_bot.write confirm "${ID[@]}" --event-id e5
```

改片回执会列出“将重新生成”和“沿用原视频”的镜头。确认前仍是零扣费。

### 7. 取消草案、对账与其他命令

```bash
.venv/bin/python -m drama_bot.write chat "${ID[@]}" --text "取消草案" --event-id c1      # 放弃待确认草案
.venv/bin/python -m drama_bot.core show "${ID[@]}" --id <项目id>                          # 项目与各版本结构
.venv/bin/python -m drama_bot.core job "${ID[@]}" --id <任务id>                           # 单个任务详情
.venv/bin/python -m drama_bot.core reconcile "${ID[@]}" --id <任务id> --provider-task-id <供应商确认的任务号>
```

`drama_bot.write` 与 `drama_bot.core` 提供同一组子命令，区别只有 `write` 会真正装配 LLM 规划器，`core` 不会；写剧本请用 `write`，其余随意。

### 8. 接入飞书（可选）

```bash
.venv/bin/python -m drama_bot.runtime ingress     # 飞书长连接入口（LLM 只装配在这里）
.venv/bin/python -m drama_bot.runtime worker      # 另开一个终端
```

飞书里直接发自然语言即可，回复“确认生成”或“确认修改”才开始生成，“取消草案”放弃。凭据与权限配置见 [操作说明](<docs/runbooks/operations.md>)；LLM 的完整用法见 [LLM 编剧使用说明](<docs/runbooks/llm-screenwriter.md>)。飞书真实收发**尚未验证**。

### 9. 常用排查

| 现象 | 原因与处理 |
|---|---|
| `planner_not_configured` | `DRAMA_LLM_ENABLED` 不是 `true`，或缺地址与密钥。改完 `.env` 再试，换新的 `--event-id` 不是必须的 |
| `LLMRequestError: ... model_not_found` | 网关当时没有该模型的可用渠道，可能是间歇性的；确认 `DRAMA_LLM_MODEL` 在 PPAPI 模型页可用后重试 |
| 镜头 `blocked` 且原因 `PaidCallsDisabled` | 三项付费开关缺一，或该批次 `DRAMA_MAX_PAID_SUBMISSIONS` 已用完；换新的批次名并调大次数，**重启 worker**，再 `retry` |
| 成片一直 `queued`，`reason` 写着 waiting for shots | 它在等被卡住的镜头，先处理镜头 |
| 镜头一直 `queued`，`worker.status` 是 `stale` 或 `never_started` | worker 没在运行（终端被关、被 Ctrl+C 或崩溃），重新启动即可，已提交的任务不会重复付费 |
| 下载报 `non-public address` | 本机 TUN 代理，设置 `DRAMA_DOWNLOAD_ALLOW_TUN_FAKE_IP=true` |
| 视频生成成功但找不到文件 | 用 `outputs` 命令看路径，文件在 `var/assets/` |

## 区分验收

运行 `scripts/verify` 执行 ruff、架构与行数守卫、pytest 全量离线测试（等价单项：`.venv/bin/python -m pytest -q`）。离线通过只证明代码和合成流程，不证明模型中文发音或口型。真实验收必须另行授权、设定预算，保存原始输出与人工逐镜评审证据；TTS 和口型仅保留扩展接口，没有伪造实现。

常见问题：为什么付费生成被拒绝？默认关闭且预算为零是设计要求，不能为了跑通演示而取消保护。为什么测试片不算成片？测试素材不包含真实演员对白证据。

术语：outbox 是持久投递记录；租约是限时任务执行权；`unknown_submission` 表示供应商可能已受理，需要对账而非盲目重试。
