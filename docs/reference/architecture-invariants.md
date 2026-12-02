# 架构不变量台账

> 每条必须可被脚本或测试判定。改规则须同步改守卫脚本、守卫测试与本文，三者不一致会被 `tests/test_architecture_guard.py::test_scripts_and_tests_agree_on_rule_constants` 发现。
> 双保险：`scripts/gates/check_*.py` 用 `ast` 扫描，`tests/test_architecture_guard.py` 用正则读源码，两套实现互不引用。坏夹具自检在 `tests/test_gate_selftest.py`。
> 一键入口：`scripts/verify`，阶段顺序 ruff → 四个检查器 → pytest；退出码 0 成功、1 失败、2 参数或部分跳过、3 环境不适用。

| ID | 不变量 | 判定方式（脚本 ／ 测试） | 例外 | 负责人 | 最近复核 |
| --- | --- | --- | --- | --- | --- |
| I1 | 依赖单向：entrypoints → core／planner／media → contracts／config／observability；core、planner、media 互不导入；基础层不向上导入 | 脚本：`scripts/gates/check_imports.py`。测试：`tests/test_architecture_guard.py` 的 `test_mid_layers_import_only_foundation_and_themselves`、`test_foundation_modules_import_nothing_above_them`、`test_core_planner_media_never_import_each_other`。自检：`tests/test_gate_selftest.py` 的越界导入与三种导入写法用例 | 无 | architect | 2026-12-01 |
| I2 | LLM 不触达视频供应商：planner 不导入、不引用 `VideoProvider` 与 `H3Provider` | 脚本：`check_imports.py` 的 `FORBIDDEN_IN_PLANNER`。测试：`test_planner_never_names_a_video_provider`；契约签名由 `tests/test_contracts.py::test_planner_protocol_has_no_video_provider_access` 锁定 | 无 | architect／planner-dev | 2026-12-01 |
| I3 | 提案阶段不扣视频生成预算：确认前不创建 Job，且 `SUM(Budget.used)==0`（不预留付费次数）。注意：worker 空转可能插入 `used=0` 的 Budget 行，所以判定看 `used` 总和，不看是否有行（r2 F-02） | 测试：`tests/core/test_core_conversation.py` 的 `test_chat_proposes_without_jobs_or_budget`、`test_confirm_creates_jobs_but_spends_nothing_until_worker` | 无 | core-dev | 2026-12-01 |
| I4 | 能力显式装配：`llm_enabled` 默认 `False`，未注入 planner 时 chat 拒绝且不发起任何请求 | 测试：`tests/test_config_llm.py`、`tests/core/test_core_conversation.py::test_no_planner_is_fail_closed`、`tests/planner/test_client.py`（禁用时零网络） | 无 | architect | 2026-12-01 |
| I5 | 测试与本地真实 `.env` 和 shell 凭据隔离（`DRAMA_*`、`PPMODEL_*`、`FEISHU_*`、`PP_API_KEY`），开发期零真实付费调用 | `tests/conftest.py` 的 `isolate_local_dotenv`；`tests/test_env_isolation.py` 用污染 shell 的子进程做正例对照与反例；全部测试只用 fake 与 `httpx.MockTransport` | 无 | architect | 2026-12-01 |
| I6 | 日志单行、密钥脱敏、写 stderr；CLI 的 stdout 只输出 JSON 结果 | 测试：`tests/test_observability.py`、`tests/test_architecture_guard.py::test_print_is_only_used_for_json_results` | 无 | architect | 2026-12-01 |
| I7 | 契约字段锁定：契约模型 `frozen=True, extra="forbid"` | 测试：`tests/test_contracts.py`、`tests/test_skeleton.py` | 无 | architect | 2026-12-01 |
| I8 | 文件不超 1000 行（硬上限），目标不超 400 行；函数超 60 行考虑拆、嵌套超 3 层重构由评审把关 | 脚本：`check_lines.py`（超硬上限失败，超目标告警）。测试：`test_file_size_limits`（超目标时 skip 并列出文件，不算通过证据）。自检：超长文件用例 | 无 | architect | 2026-12-01 |
| I9 | 合成输出分辨率对齐 H3 768P：9:16 为 768x1344，16:9 为 1344x768，1:1 为 768x768 | 测试：`tests/media/test_video.py` 的真实 FFmpeg 探测断言 | 无 | architect | 2026-12-01 |
| I10 | 根目录只含白名单条目，本地缓存必须被 gitignore | 脚本：`check_root.py`。测试：`test_root_contains_only_whitelisted_entries`。自检：多余条目、缺失必需条目、未忽略缓存用例 | 无 | architect | 2026-12-01 |
| I11 | 每个源文件有文件头四要素（负责、不负责、关键导出、设计与失败语义） | 脚本：`check_headers.py`。测试：`test_every_source_file_has_the_four_header_elements`、`test_test_files_without_headers_are_registered_and_unexpired`。自检：缺头、缺要素、注释冒充头用例 | 见下表“文件头例外” | architect | 2026-12-01 |
| I12 | 守卫不空转：扫描目标为空即失败；根目录不存在返回 3 | 自检：`test_empty_scan_fails_instead_of_passing`、`test_nonexistent_root_is_environment_not_applicable`、`test_verify_exit_codes` | 无 | architect | 2026-12-01 |

## 文件头例外

登记文件：`scripts/gates/header_exceptions.txt`，每行 `路径 | 负责人 | 到期日`，只允许 `tests/` 路径（由脚本与测试双重强制）。**当前为空**：全部 Python 文件已有完整文件头。

- 到期日为 2026-12-15。到期、条目对应文件已合规（陈旧条目）、文件不存在、格式错误，都会让 `check_headers.py` 与 `test_test_files_without_headers_are_registered_and_unexpired` 变红，不会静默放行。
- 替代计划：各负责人在到期前为所登记的测试文件补齐四要素头，并删除对应行。`tests/core/**` 由 core-dev 负责，`tests/planner/**` 由 planner-dev 负责，其余由 architect 负责。
- 例外存活情况以 `grep -c '|' scripts/gates/header_exceptions.txt` 度量。

## 例外登记细则

新增例外必须含：替代计划、负责人、到期日。到期未复核则升为 open finding。禁止无到期日的整文件豁免。

## 变更记录

| 日期 | 变更 | ADR | PR／Commit |
| --- | --- | --- | --- |
| 2026-11-30 | 建立台账，登记 I1～I9 | 0001、0002 | 未提交 |
| 2026-12-01 | 审计闭环：`check_headers.py` 自身拒绝非 tests/ 例外（r1 F-03）；I5 补 shell 凭据隔离（r2 F-01）；I3 判定改为 `SUM(used)==0`（r2 F-02） | 0001 | 未提交 |
| 2026-12-01 | 四个检查器与自检落地，新增 I10～I12，I1／I2／I6／I8 改为自动判定，登记测试文件头例外 | 0001 | 未提交 |
