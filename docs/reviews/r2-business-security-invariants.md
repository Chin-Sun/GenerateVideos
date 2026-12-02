# 审计 r2 — 业务与安全不变量（零扣费、LLM fail-closed、崩溃恢复、下载安全） (2026-12-01)

> 只读审计。未改任何生产或测试源码；唯一写入仓库的文件是本报告。探针脚本在系统临时目录 `/tmp/r2t12/`。结论仅对文内 HEAD 成立。

## 0. 基线与范围

- HEAD：`8e366e1`（`main`），工作树含未提交的 t1/t2/t9/t10/t11 成果，审计对象是该工作树状态
- 切片边界：`src/drama_bot/{config,runtime,app,write,receipts}.py`、`core/**`、`media/{download,provider}.py`、`planner/**`、`tests/conftest.py`
- 基线：`./scripts/verify` → `234 passed`、`verify: OK`、EXIT=0（t5 同日实跑）
- 本轮明确不查：见 §5

## 1. 检查清单

| 项 | 怎么验（命令或 file:line） | 结论 |
| --- | --- | --- |
| 1 确认前零扣费 | 独立探针 `probe_billing.py`；`conversation.py:175`、`service.py:63`、`worker.py:65` | clean（附 F-02） |
| 2 LLM 关闭零外呼 | 独立探针 `probe_llm_failclosed.py`，拦截 `httpx.Client.__init__/send`；`runtime.py:54,60,68`、`conversation.py:151` | clean |
| 3 测试与 .env 隔离 | `tests/conftest.py:14-18` + 污染 shell 探针 | finding F-01 |
| 4 多镜 Patch 复用 | 独立探针 `probe_patch_lease.py` + `test_core_multipatch.py`（8 passed） | clean |
| 5 崩溃恢复 AUDIT-001 | `test_core_crash.py`（5 passed）+ 租约探针；`service.py:170` | clean |
| 6 下载安全 | `test_download.py`（5 passed）+ 探针 `probe_dl_scrub.py`；`download.py:104,118,128` | clean |
| 7 密钥不泄露 | 网关回显密钥探针 `probe_leak.py`、`var/` 扫描、`receipts.py:67` | clean |

### 1.1 确认前零扣费

探针自建 `CoreService` + 真 `Worker`（paid 全开，fake provider），只复用 `tests/core` 的 fake，不抄测试断言。

```text
$ .venv/bin/python /tmp/r2t12/probe_billing.py
phase-1 results:
  action=propose_draft draft_state=pending_confirmation
  jobs=0 projects=0 drafts=1 budget_rows=0
  worker submits after drain (must be 0): 0
  jobs after drain: 0 budget after drain: 1
PROBE-BILLING-1 PASS
phase-2 confirm: action=confirmed jobs=4 budget_rows=1
PROBE-BILLING-2 PASS
after worker: submits=3 used=3
ALL BILLING PROBES PASS   EXIT=0
```

判定：`SUM(Budget.used)` 确认前为 0、确认后仍为 0，worker 真正提交后才增长到 3。提案阶段只写会话与草案行（`conversation.py:175` `_save_proposal`），Job 只在确认时由 `service.py:63` `_jobs` 创建，预留只在 `worker.py:65` `_reserve_budget`。注意第一轮 worker 空转后出现 1 行 Budget（`used=0`），见 F-02。

### 1.2 LLM 关闭时零外呼

```text
$ .venv/bin/python /tmp/r2t12/probe_llm_failclosed.py
llm_enabled=False (defaults, no env): llm_ready=False planner=None action=rejected reasons=['planner_not_configured']
llm_enabled=False but url+key present: llm_ready=False planner=None action=rejected ...
llm_enabled=True but no url/key: llm_ready=False planner=None ...
llm_enabled=True url only (no key): llm_ready=False planner=None ...
llm_enabled=True key only (no url): llm_ready=False planner=None ...
llm_enabled=True blank key: llm_ready=False planner=None ...
egress counters: {'clients': 0, 'requests': 0}
PROBE-LLM PASS ...
positive control planner: LLMPlanner llm_ready: True
```

六种缺失组合均不装配 planner，HTTP 客户端构造 0 次、请求 0 次。正向对照（注入 `MockTransport` 后装配出 `LLMPlanner`）证明拦截器有效。代码：`runtime.py:54-57` `llm_ready` 要求 enabled、url、非空 key 三者同时成立；`runtime.py:68` 不 ready 返回 None；`conversation.py:150-151` planner 为 None 返回 `planner_not_configured`；`config.py:48` `llm_enabled` 默认 False。

### 1.3 测试与真实 .env 隔离

本机存在真实 `.env`（800B，含 `DRAMA_PPAPI_API_KEY`、`DRAMA_PAID_CALLS_ENABLED` 等 19 个键，值未读出）。

```text
== A: 污染 shell + 真实 conftest（-p conftest） ==
clean: paid=False ppapi_key=None url='' llm_enabled=False      1 passed
== B: 对照，同样污染、不加载 conftest ==
without isolation: paid= True ppapi_key set= True url= https://ppmodel.example llm_key set= True
```

`tests/conftest.py:15` 把 `Settings.model_config["env_file"]` 置 None，`:17-19` 删除所有 `DRAMA_*`/`PPMODEL_*`。A 与 B 对比说明隔离确实起作用。缺口见 F-01。

### 1.4 多镜 Patch 复用、父版本不可变、旧写法

```text
$ .venv/bin/python /tmp/r2t12/probe_patch_lease.py
initial submits: 3
after patch submits: 4
  s0: reused=False old_sha=82ab36d868d0 new_sha=2744cd9cc692
  s1: reused=True  old_sha=b60c62948b9e new_sha=b60c62948b9e
  s2: reused=True  old_sha=a4d238e94f3f new_sha=a4d238e94f3f
PROBE-PATCH-1 PASS: only the patched shot regenerated; s1/s2 reused same asset+sha256
PROBE-PATCH-2 PASS: parent version byte-identical, child points at parent, head moved
PROBE-PATCH-3 PASS: stale expected head -> Conflict: 版本已更新，请重新读取
PROBE-PATCH-4 PASS: legacy shot_id+patch form applied
```

只改 s0，只多 1 次 submit；s1、s2 的 sha256 与 asset 与父版本相同。代码：`revisions.py:40` `apply_patch`（单事务、头指针条件 UPDATE），`requests.py` 的 `accept_legacy_single_shot` 折叠旧写法。`pytest tests/core/test_core_multipatch.py` → 8 passed。

### 1.5 崩溃恢复与旧租约

```text
$ .venv/bin/python -m pytest tests/core/test_core_crash.py -q -v
5 passed in 0.28s
$ probe_patch_lease.py（末段）
takeover job same: True new token differs: True
PROBE-LEASE PASS: stale token write rejected: worker lease expired or replaced
```

`test_core_crash.py:12` 参数化覆盖 download/render × 硬崩溃/异常，发布产物后、登记前崩溃，重试走新的不可变输出路径，`submits == 2` 即崩溃镜头不重复付费提交，`:60` 断言旧 token 写回抛 `LeaseLost`。独立探针另行验证：租约过期被 B 接管后，A 的旧 token 写回被 `service.py:170` `fenced`（条件含 `lease_token` 与 `lease_expires_at > now`）拒绝。

### 1.6 下载安全

```text
$ .venv/bin/python /tmp/r2t12/probe_dl_scrub.py
redirect 302 -> Download returned HTTP 302; 200 required
refused http://gw.example/v -> Download URL not permitted
refused https://evil.example/v -> Download URL not permitted
refused https://u:p@gw.example/v -> Download URL not permitted
refused https://gw.example:8443/v -> Download URL not permitted
TUN default -> Download DNS contains non-public address
```

- 主机白名单、仅 https、禁端口与用户信息：`download.py:92-100`
- TUN Fake-IP 默认关：`download.py:71` 默认 False，`config.py:45` 默认 False，`:104` 判定
- Authorization 只发精确网关主机：`download.py:118`（`host == self.auth_host`），`runtime.py:141` 装配；`test_download.py:83` 断言 CDN 主机无该头
- 不跟随重定向：`download.py:128` 非 200 即拒，且使用裸 `http.client`，无重定向逻辑

### 1.7 密钥不泄露

```text
$ .venv/bin/python /tmp/r2t12/probe_leak.py   （网关 401 响应体回显 Authorization 与密钥）
action: rejected reasons: ['LLMRequestError']
key in outcome: False | in receipt: False | in stderr log: False
$ python 扫描 var/（排除二进制）: secret-like strings in var/: 0
$ python probe_dl_scrub.py: scrub: 'err *** and *** end'   receipt leaks: False
$ pytest tests/test_observability.py ...: 12 passed
```

网关错误体即便回显密钥，也不进入结果、回执与 stderr。`receipts.py:67` `scrub` 与 `runtime.py:157` `_secret_values` 提供脱敏，`observability.py` 按键名与值形态脱敏（r1 已演示）。

## 2. Findings

| ID | 严重度 | 位置 | 问题 | 为何重要 | 建议 owner |
| --- | --- | --- | --- | --- | --- |
| F-01 | medium | `tests/conftest.py:17-19`；读取点 `src/drama_bot/runtime.py:132`、`media/provider.py:136`、`media/feishu.py:53,75,131-132` | 隔离只清 `DRAMA_*` 与 `PPMODEL_*`。生产代码还直接读 `PP_API_KEY`、`FEISHU_APP_ID/APP_SECRET/ENCRYPT_KEY/VERIFICATION_TOKEN`。实测污染 shell 里 `PP_API_KEY`、`FEISHU_APP_ID` 在 conftest 生效后仍可见：`PP_API_KEY visible: True FEISHU_APP_ID visible: True` | 开发者 shell 若导出真实网关密钥（PPAPI 官方文档的 curl 示例就用环境变量），未显式 `setenv` 的测试会读到它。当前测试都走 fake 与 MockTransport，所以今天没有外呼，但 AGENTS.md 第 10 节“把真实 `.env` 读入测试”的防线只覆盖了一半，且依赖每个测试自觉不发请求 | architect |
| F-02 | low | `src/drama_bot/core/worker.py:77-83`（由 `:87` `run_once` 在领任务前无条件调用）；`docs/reference/architecture-invariants.md` I3 | `run_once` 在没有任何 Job 时也会为 `paid_authorization_id` 插入 `Budget(used=0)` 行。探针 phase-1 后 `budget after drain: 1`，`SUM(used)` 仍为 0。invariants I3 与测试断言的是“不预留预算”（`used==0`），不是“无 Budget 行” | 不涉及扣费，但“Budget 行不存在”这种更强的说法不成立；审计和排障按行数判断会误判。不变量应写成 `SUM(used)==0` | core-dev |

## 3. 门禁诚实性探针

- 探针对象：I3（零扣费）、I4（LLM fail-closed）、I5（.env 隔离）三条不变量的测试是否真能变红
- 命令：
  - I4：`probe_llm_failclosed.py` 同时跑 6 个缺失组合与 1 个正向对照，对照证明拦截器能看到流量
  - I5：同一污染 shell，A 加载真实 conftest 得到 `paid=False`，B 不加载得到 `paid= True ppapi_key set= True`，证明测试对隔离敏感
  - I3：探针断言 `SUM(used)==0` 先于确认、`==3` 在 worker 之后，分别证明“不扣”与“会扣”两个方向都被观测到
- 期望：坏条件非 0 / 好条件 0
- 实际：全部符合。探针第一版曾因 `assert budget_rows==0` 失败，原因是 F-02 的行为，修正为 `SUM(used)` 后通过，未放宽断言方向
- 未重复：t5 已做的 `scripts/verify` 退出码与导入越界变异探针，见 r1 §3

## 4. 与既有 finding 的关系

- 新增：F-01、F-02
- 与 r1 F-03 相关：`tests/test_architecture_guard.py:150-152` 确实断言 `src/`、`scripts/` 不得出现在例外清单，所以脚本 `check_headers.py` 缺的那半限制在 `scripts/verify` 的 pytest 阶段被补上。r1 F-03 的“脚本单独跑可被绕过”仍成立，但整体门禁（verify）不会放行，严重度不改，建议补脚本侧校验以消除单点依赖
- 无关闭项，无复审需求

## 5. 未验证事项

- 真实 `deepseek-v3` 输出质量与真实网关响应格式（known-gaps G5）：本轮 LLM 路径只用 MockTransport
- 真实飞书收发与事件签名（G2）
- 中文台词与口型人工验收（G1）；768P 主观画质（G6）
- PostgreSQL 的 `FOR UPDATE SKIP LOCKED` 路径与多 worker 租约竞争（G3）：租约与 CAS 只在 SQLite 上验证
- 容器构建与 `/healthz`、`/readyz`（G4）
- 真实下载路径：`_PinnedHTTPS` 的 TLS 与 DNS 固定未连真实网络验证，只用注入的 `connection_factory` 与 resolver
- 空字符串环境变量 `DRAMA_LLM_ENABLED=` 会令 `Settings()` 抛 `ValidationError`（实测）。这是启动即失败而非放行，属 fail-closed，未列为 finding；未验证 `.env` 中留空会不会让生产启动失败
- 多进程并发下 `_seed_budget` 的 IntegrityError 分支（`worker.py:84-85`）未实跑
- 工作树未提交，本结论对提交后的差异不负责

## 6. Verdict

`audit-only`：七项不变量在离线条件下均有独立证据支撑，无 blocker 与 high；F-01（medium）建议在合并前处理，F-02（low）可批量清理。
