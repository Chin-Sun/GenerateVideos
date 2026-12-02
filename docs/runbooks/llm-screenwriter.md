# LLM 编剧本地使用说明

本文说明如何开启 `deepseek-v3` 编剧规划器，以及在终端和飞书里进行两阶段对话式创作。

**未经真实验证的部分**：真实 `deepseek-v3` 的输出质量（离线测试只用 `httpx.MockTransport` 模拟网关）、真实飞书收发（未连接真实应用）、中文台词与口型质量（无任何人工验收）。开发测试期间禁止真实付费调用，`DRAMA_LLM_ENABLED` 与 `DRAMA_PAID_CALLS_ENABLED` 默认都是关闭。

## 开启 LLM

`deepseek-v3` 复用 PPAPI 网关。在 `.env` 里设置（本地文件，不要提交）：

```ini
DRAMA_LLM_ENABLED=true
DRAMA_LLM_MODEL=deepseek-v3
# 留空则复用 DRAMA_PPAPI_BASE_URL / DRAMA_PPAPI_API_KEY；显式值优先
DRAMA_LLM_BASE_URL=
DRAMA_LLM_API_KEY=
```

装配规则：`llm_enabled` 为 `true` 且网关地址与密钥齐备时，入口才会把 planner 注入 `CoreService`；否则 `chat` 返回 `planner_not_configured`，不发起任何网络请求。LLM 只提案：草案确认前，视频 Job 数为 0、预算 used 为 0（`tests/integration/test_screenwriter_e2e.py` 有断言）。

## 终端试用

本地 CLI 会走同一个服务层。`--tenant/--user/--chat` 构造的身份仍需通过白名单，所以要把这三个值加入 `DRAMA_ALLOWED_TENANT_IDS` 和 `DRAMA_ALLOWED_USER_IDS`。

```bash
# 1. 一句话生成草案（此时没有任何视频生成任务）
.venv/bin/python -m drama_bot.write chat \
  --tenant t --user u --chat c --text "写一个雨夜重逢的六镜短剧" --event-id e1

# 2. 不满意就继续用自然语言修改草案
.venv/bin/python -m drama_bot.write chat \
  --tenant t --user u --chat c --text "第一句台词改得更有等待感" --event-id e2

# 3. 查看当前草案（返回 JSON）
.venv/bin/python -m drama_bot.write draft --tenant t --user u --chat c

# 4. 确认生成（只有这一步创建视频 Job；worker 仍需付费三重门禁）
.venv/bin/python -m drama_bot.write confirm \
  --tenant t --user u --chat c --event-id e3

# 5. 对已确认项目继续改片：只重生成受影响镜头
.venv/bin/python -m drama_bot.write chat \
  --tenant t --user u --chat c --text "第二镜台词换掉，第五镜改到便利店门口" --event-id e4
.venv/bin/python -m drama_bot.write confirm \
  --tenant t --user u --chat c --event-id e5
```

回执文本在 JSON 的 `receipt` 字段里，与飞书用户看到的一致。`--event-id` 是幂等键：同一事件重放返回首次结果，不会重复问 LLM。

HTTP 接口等价：`POST /chat`、`GET /draft`、`POST /drafts/confirm`，带 `Authorization: Bearer $DRAMA_LOCAL_API_TOKEN`。

## 在飞书里使用

1. 配好飞书应用凭据（`DRAMA_FEISHU_APP_ID/APP_SECRET` 等）并把用户与租户加入白名单。
2. 启动 ingress：`.venv/bin/python -m drama_bot.runtime ingress`（LLM 只装配在 ingress，worker 不提案）。
3. 另开一个进程跑 worker：`.venv/bin/python -m drama_bot.runtime worker`。
4. 在个人会话里直接发自然语言；机器人回文本回执（草案预览、预计消耗镜头数、确认提示）。回复“确认生成/确认修改”才开始生成，“取消草案”放弃。`/create {JSON}` 仍是显式结构化入口。

飞书凭据未配置或回执发送失败时优雅降级：草案照常持久化，日志记录 `receipt.skipped/receipt.dropped`，不影响会话状态。回执文本经密钥脱敏，不含任何凭据。

## 质量与安全边界

- 成片先作为草稿预览投递，标注“中文台词/口型质量未验证”。
- 合成输出对齐 H3 768P（9:16 为 768x1344）。
- 付费路径受 `DRAMA_PAID_CALLS_ENABLED`、授权 ID、次数上限三重门禁保护；未全部满足时 worker 阻塞任务而不是猜测。
