# 已知缺口

本文如实记录尚未验证、未实现或未实跑的事项。没有证据的条目不得写成“已通过”。复核命令列出了关闭该缺口所需的证据来源。

| 编号 | 缺口 | 现状 | 复核方式 |
| --- | --- | --- | --- |
| G1 | 中文台词与口型未经人工验收 | 供应商输出不是逐字台词与口型的证据。`QualityEvidence` 全部默认 `unverified`，没有任何真实片段通过人工复核 | 经单独授权生成真实短镜，人工逐字比对、查看嘴形，保存评审者与证据 URI |
| G2 | 飞书真实收发未测 | 只有 SDK 适配层的离线单元测试与假传输，未连接真实飞书应用，未验证真实事件签名、文件上传与消息发送 | 在授权的测试租户用真实应用凭据收发一条消息，记录消息 ID |
| G3 | PostgreSQL 未实跑 | 全部测试使用 SQLite。`FOR UPDATE SKIP LOCKED` 路径、迁移与 `postgresql+psycopg` 连接未在真实库上运行 | 起一个 PostgreSQL 实例，跑 `tests/core` 与集成测试 |
| G4 | 容器未实跑 | `Dockerfile`、`compose.yaml` 已存在，但没有执行过 `docker build` 与 `docker compose up` | 在有 Docker 的环境构建并访问 `/healthz` 与 `/readyz` |
| G5 | 真实 `deepseek-v3` 输出质量未验证 | LLM 路径只用 fake planner 与 `MockTransport` 测试，网关返回的真实格式、延迟与稳定性未知。`llm_enabled` 默认关闭 | 经授权发起少量真实聊天调用，记录格式偏差并更新解析与护栏 |
| G6 | 768P 合成画质只验证了尺寸 | 合成分辨率已对齐 768P，但没有对真实供应商素材做主观画质或码率评估，也未与 H3 原始 768P 输出逐像素比较 | 用真实素材渲染后人工对比 |
| G7 | 守卫不完整（**已关闭** 2026-12-01） | 依赖方向、根白名单、行数与文件头四个检查器已落地，`scripts/verify` 按 ruff、检查器、pytest 顺序执行，坏夹具自检覆盖越界导入、超长文件、缺头、多余根条目与空扫描。依赖方向不再靠人工 grep | `scripts/verify`；`.venv/bin/python -m pytest tests/test_architecture_guard.py tests/test_gate_selftest.py -q` |
| G8 | CLI 日志迁移（**已关闭** 2026-12-01） | 诊断与提示已改走 `observability`；剩余 `print` 只输出 JSON 结果到 stdout | `.venv/bin/python -m pytest tests/test_architecture_guard.py::test_print_is_only_used_for_json_results -q` |
| G9 | 付费路径从未真实运行 | 受 `paid_calls_enabled`、授权 ID 与次数上限三重门禁保护，本阶段禁止打开 | 仅在用户明确授权预算后，用 `trial` 做一次受控提交 |
| G10 | 测试文件头四要素未补齐（**已关闭** 2026-12-01） | 33 个测试文件已补完整文件头，`scripts/gates/header_exceptions.txt` 已清零，现为空 | `.venv/bin/python scripts/gates/check_headers.py` |
