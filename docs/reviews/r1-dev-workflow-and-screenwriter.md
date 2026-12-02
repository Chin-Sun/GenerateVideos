# Review Report: r1-dev-workflow-and-screenwriter

**Reviewer**: reviewer-2  
**Scope**: t5 [audit] dev-workflow 布局与门禁合规  
**Base**: commit `8e366e1` (main branch, working tree with staged and unstaged changes)  
**Date**: 2026-12-01

---

## 0. Executive Summary

Gate baseline: 234 passed, ruff clean, verify exit 0. Gate-honesty probe confirmed exit 1 at named stage. Root whitelist otherwise clean, but `.DS_Store` is tracked in git. Header exceptions register limited to 34 test files, all valid, no src/scripts abuse — but the gate code does not enforce this boundary: a src file registered as an exception is silently allowed through. Docs index complete; research/archive renames preserve content. File-size compliant (max 312 lines). Secret handling is correct (SecretStr, observability redaction). One medium finding on header gate vs register contract, one low finding on AGENTS.md test-count stale baseline.

**Blocking (blocker)**: `.DS_Store` tracked in git.  
**Medium**: header gate does not reject `src/` or `scripts/` paths in the exceptions register.  
**Low**: AGENTS.md section 9 test baseline still says "68 项" vs actual 234.

---

## 1. Checklist

### 1.1 Root Directory Whitelist

**Rule**: AGENTS.md section 1.

**Commands**:
```
ls -la | awk '{print $NF}'
git ls-files | awk -F/ 'NF==1' | sort
```

**Result**: All visible root entries are on the whitelist. Local-only entries (`.venv`, `.pytest_cache`, `.ruff_cache`, `.uv-cache`, `.agent-teams`) are present in `.gitignore`.

**Finding F-01 (blocker)**: `.DS_Store` appears in `git ls-files` — it is tracked.  
- File: `.DS_Store` (root)  
- Evidence: `git ls-files | awk -F/ 'NF==1'` output includes `.DS_Store`; `.gitignore` line 1 already lists `.DS_Store` but that was added after the file was staged.  
- Fix: `git rm --cached .DS_Store`

**Finding F-02 (low)**: `artifacts/` is whitelisted as a generated directory in both AGENTS.md and `check_root.py`'s `GENERATED_ENTRIES`, but `.gitignore` does not contain `artifacts/`.  
- File: `.gitignore` (root)  
- Evidence: `grep 'artifacts' .gitignore` → no match; `var/` and `build/` are present.  
- Fix: add `artifacts/` to `.gitignore`.

Gate `check_root.py` output: `root: ok (22 scanned, 0 violations)` — the gate passes because it only requires generated entries be in `.gitignore`, and no `artifacts/` directory exists yet. This is correct gate behaviour; the gap is in `.gitignore` pre-emptively.

### 1.2 Docs Classification and Index Consistency

**Commands**:
```
cat docs/index.md
git diff --cached -M --summary | grep -E 'research|operations|architecture'
git diff --cached -M -- "docs/research/notes/.../pipelines.md" | head -40
```

**Result**:
- `docs/index.md` indexes all six categories: `adr/`, `design/`, `runbooks/`, `reference/`, `research/`, `reviews/`.
- `git diff --cached -M --summary` reports 44 renames, **all at (100%)**; zero renames below 100% similarity, so no research note lost or gained content during archival.
- `docs/architecture.md` → `docs/design/architecture.md` (0 diff, pure rename).
- `docs/operations.md` → `docs/runbooks/operations.md` (0 diff, pure rename).
- `reports/…调研.md` → `docs/research/reports/…调研.md` (190 lines, content intact).
- `docs/reviews/.gitkeep` exists; the directory was empty before this report.

**Finding F-05 (low)**: `docs/index.md:45` still says `reviews/` "目前为空"; now that r1 (this report) exists the sentence is stale, and no gate reads `docs/`, so index/content drift is undetected.  
- File: `docs/index.md:45`  
- Evidence: `grep -n '目前为空' docs/index.md` → line 45; `ls docs/reviews/` now lists `r1-dev-workflow-and-screenwriter.md`.  
- Severity: low (documentation drift, no runtime effect).  
- Fix: list the audit reports in that paragraph when r2 lands; a docs-index gate is a separate decision (out of this read-only task's scope).

**Status**: clean apart from F-05.

### 1.3 File Line Counts

**Commands**:
```
find src scripts tests -name "*.py" | xargs wc -l | sort -rn | head -20
find src scripts tests -name "*.py" | xargs wc -l | awk '$1>400 && $2!="total"'
```

**Result**:
- Largest file: `src/drama_bot/core/conversation.py` at 312 lines.
- 0 files exceed the 400-line target (gate prints WARN, still passes).
- 0 files exceed the 1000-line hard limit.

**Status**: clean.

### 1.4 File Header Coverage and Exception Register

**Commands**:
```
cat scripts/gates/header_exceptions.txt           # 34 entries, all tests/*, expiry 2026-12-15
grep -n '^\s*src/\|^\s*scripts/' scripts/gates/header_exceptions.txt  # → "NONE"
.venv/bin/python -c "[independent scan vs REQ markers and exceptions list]"
# → 0 unregistered missing, 0 stale entries
./scripts/verify --skip-pytest                    # headers: ok (83 scanned, 0 violations)
```

**Register state**: 34 entries, all under `tests/`, valid owners, uniform expiry 2026-12-15. No src or scripts files registered.

**Gate probe — src exception silently passes**:
```bash
# In temp copy: register a src file without a header
printf 'X = 1\n' > "$T/src/drama_bot/_probe_noheader.py"
echo "src/drama_bot/_probe_noheader.py | probe | 2026-12-15" >> header_exceptions.txt
.venv/bin/python scripts/gates/check_headers.py --root "$T"
# → headers: ok (84 scanned, 0 violations)   EXIT=0
# Remove the exception line:
# → headers: src/drama_bot/_probe_noheader.py: header lacks …   EXIT=1
```

**Finding F-03 (medium)**: `check_headers.py` accepts any path in the exceptions register without restricting to `tests/`. The register comment says "Only test files are listed; every file under src/ and scripts/ has a full header," but that is a social contract, not a code-enforced rule. A src or scripts exception silently passes the gate.  
- File: `scripts/gates/check_headers.py` (no specific line; the gap is an absent `assert rel.startswith("tests/")` in `load_exceptions`)  
- Evidence: probe above — src path in register, EXIT=0; without exception line, EXIT=1.  
- Severity: medium (no current abuse; gate remains honest for today's register; risk is future misuse).  
- Fix: in `load_exceptions`, add a check: if the path does not start with `tests/`, emit a problem line.

**Expiry probe** (`GATE_TODAY=2026-12-16`): gate exits 1, prints all 34 expired-exception violations. Confirmed.

**Status**: exception register itself clean; gate enforcement has the gap above.

### 1.5 Dependency Direction Guards (Double-Insurance)

**Method**: temp copy via rsync + `.venv` symlink; inject ruff-clean `core → media` import; run verify; check pytest guard; confirm real-repo hash unchanged.

**Commands**:
```bash
T=$(mktemp -d /tmp/r2probe.XXXXXX)
rsync -a --exclude .venv --exclude var ... "$REPO"/ "$T"/
ln -s "$REPO/.venv" "$T/.venv"
# Record real-repo hash:
( cd "$REPO" && find src scripts tests -name '*.py' ... | sort | xargs shasum -a 256 ) | shasum -a 256
# → 16abcf046bca55acd75964f097b582fe87d9d3e01e50d84e7fe756a687f6391b

cat > "$T/src/drama_bot/core/_probe_boundary.py" <<'PY'
"""Probe: ruff-clean core->media boundary violation.
Responsible for: proving check_imports.py fails.  Not responsible for: anything else.
Key exports: probe_use.  Design and failure semantics: import is used so ruff passes.
"""
from __future__ import annotations
from drama_bot.media import video
def probe_use() -> object:
    """Return imported module to avoid F401."""
    return video
PY
cd "$T" && .venv/bin/ruff check src tests scripts   # → All checks passed! EXIT=0
./scripts/verify --skip-pytest                       # → gate-imports FAIL, EXIT=1
./scripts/verify                                     # → gate-imports FAIL, EXIT=1
# pytest guard:
.venv/bin/python -m pytest -q tests/test_architecture_guard.py
# → 2 failed (test_mid_layers_import_only_foundation_and_themselves,
#              test_core_planner_media_never_import_each_other), 9 passed
```

**Relative-import variant** (`from ..media import video`): same gate violation detected at same line.

**Real-repo hash after probe**: `16abcf046bca55acd75964f097b582fe87d9d3e01e50d84e7fe756a687f6391b` — unchanged.

**Status**: clean. Gate exits 1 at named stage; pytest double-guard consistent; real repo untouched.

### 1.6 Unified Logging and Secret Handling

**Commands**:
```bash
grep -rn '\bprint(' src/drama_bot --include=*.py | grep -v stdout
grep -rn '^import logging\|^from logging' src/drama_bot --include=*.py
grep -rn 'SecretStr' src/drama_bot/config.py | head
.venv/bin/python -c "
from drama_bot.observability import format_line
print(format_line('info','t','ev',api_key='abc',note='Bearer xyz123 line1\nline2',x='sk-abcdefgh12345'))
"
```

**Result**:
- `print()` appears only in CLI/entrypoint files (`trial.py`, `demo.py`, `write.py`, `core/__main__.py`, `discover_host.py`) outputting JSON to stdout as permitted (AGENTS.md section 5).
- `import logging` appears only in `media/feishu.py`; it installs a `SecretRedactionFilter` on SDK loggers, not in business logic.
- All secrets in `config.py` use `pydantic.SecretStr` (lines 35–50).
- Observability redaction output: `api_key=*** note="*** line1\nline2" x=***` — key-name and Bearer/sk- pattern matching both fire.

**Status**: clean.

### 1.7 Gate Honesty: Exit Codes

**Commands**:
```bash
./scripts/verify 2>&1 | tail -4; echo "EXIT=$?"          # 234 passed; verify: OK; EXIT=0
./scripts/verify --skip-pytest 2>&1 | tail -4; echo $?   # verify: PARTIAL …; EXIT=2
./scripts/verify --bogus 2>&1 | tail -2; echo $?         # unknown argument; EXIT=2
```

**Status**: clean. Exit-code semantics (0/1/2/3) correct.

### 1.8 AGENTS.md Baseline Accuracy

**Command**: `grep -n '68' AGENTS.md`

**Finding F-04 (low)**: `AGENTS.md:85` reads "当前基线 68 项测试必须保持全绿" but the actual baseline is 234 (per verify output and dependency result t11). This is a stale documentation number.  
- File: `AGENTS.md:85`  
- Evidence: `./scripts/verify` reports `234 passed`; t1/t2/t9/t10/t11 all updated the count.  
- Fix: update line 85 to "当前基线 234 项测试必须保持全绿".

---

## 2. Findings Summary

| ID | Severity | File:Line | Problem | Required Fix |
|----|----------|-----------|---------|--------------|
| F-01 | blocker | `.DS_Store` (root) | macOS artifact tracked in git | `git rm --cached .DS_Store` |
| F-02 | low | `.gitignore` (root) | `artifacts/` missing from gitignore | add `artifacts/` line |
| F-03 | medium | `scripts/gates/check_headers.py` (load_exceptions) | gate accepts src/scripts paths in exception register — no code enforcement of tests-only restriction | reject non-`tests/` paths in `load_exceptions` |
| F-04 | low | `AGENTS.md:85` | test baseline still says "68 项", actual 234 | update text to 234 |
| F-05 | low | `docs/index.md:45` | `reviews/` says "目前为空" after r1 landed; no gate guards index drift | list the audit reports in the index |

---

## 3. Gate Honesty Probe Evidence

| Probe | Mutation | Expected | Actual | Pass? |
|-------|----------|----------|--------|-------|
| cross-layer ruff-clean import | `src/drama_bot/core/_probe_boundary.py` with `from drama_bot.media import video` | verify EXIT=1, stage=gate-imports | EXIT=1, `imports: drama_bot/core/_probe_boundary.py:11: core must not import media` | ✓ |
| relative cross-layer import | same via `from ..media import video` | EXIT=1 | EXIT=1 | ✓ |
| pytest double-guard | same temp tree | 2 guard tests red | 2 failed, 9 passed | ✓ |
| expired header exception | GATE_TODAY=2026-12-16 | EXIT=1 | EXIT=1, 34 violations | ✓ |
| stale (compliant) exception | file has header but still listed | EXIT=1 | EXIT=1 | ✓ |
| root whitelist violation | `notes.md` added | EXIT=1 | EXIT=1 | ✓ |
| --skip-pytest | flag passed | EXIT=2 | EXIT=2 | ✓ |
| real-repo hash | pre/post probe | unchanged | `16abcf04…` = `16abcf04…` | ✓ |

---

## 4. Unverified Items

The following were not verified in this audit:

1. **Business and security invariants** (covered by t12):
   - Zero video tasks before explicit confirmation; zero billing in dev mode.
   - `llm_enabled=False` → zero chat requests.
   - Test isolation from local `.env` at import time.
   - Multi-shot patch asset reuse (hash equality for unchanged shots).
   - Crash recovery, download auth token rotation, TUN gate operation.

2. **Real LLM quality**: deepseek-v3 Chinese dialogue fidelity and lip-sync. t11 explicitly marks these unverified.

3. **Production deployment**: `compose.yaml` and `Dockerfile` exist and pass ruff/headers, but are marked "尚未实跑" in `docs/reference/known-gaps.md`.

4. **End-to-end paid calls**: forbidden during dev/test; no live acceptance test run (by design).

5. **Function-length and nesting depth**: AGENTS.md section 2 targets ≤60 lines per function and ≤3 nesting levels. The gate (`check_lines.py`) measures file lines only. This audit did not inspect individual function sizes.

---

## 5. Relationship to Existing Findings

No prior review reports in `docs/reviews/`. This is r1, the first report.

---

## 6. Recommendations

1. **F-01 (blocker)**: `git rm --cached .DS_Store` immediately; extend `.gitignore` with `**/.DS_Store` to prevent recurrence on macOS.
2. **F-03 (medium)**: in `load_exceptions`, after parsing each path, add `if not path.startswith("tests/"):  problems.append(f"…: exception for {path} rejected (only tests/ paths allowed)")`. Update the gate self-test in `tests/test_gate_selftest.py` with a fixture confirming this check.
3. **F-02 / F-04 (low)**: add `artifacts/` to `.gitignore`; update AGENTS.md:85 baseline from 68 to 234.

---

**Review Complete**: 2026-12-01

---

# 复审附录：t6 修复独立 re-review（2026-12-01）

> reviewer-2 独立复核，只读，所有变异探针在 `/tmp/r2reck.*` 临时副本进行，真实仓库哈希前后一致（`8aa2a0a42cb6…`）。修复代码归 t6（architect-2），本节只判定关闭状态。

## A. r1 F-01（blocker，.DS_Store 被追踪）— **closed**

1. `git ls-files .DS_Store` 返回空（exit 0，无输出）；index 状态 `D  .DS_Store`，`.gitignore:1` 为 `**/.DS_Store`。
2. `scripts/gates/check_root.py` 新增 `tracked_ignored_files`（`git ls-files -ci --exclude-standard`，`:35-40`）、`is_ignored` 通配归一（`:67`，`**/.DS_Store`/`/.DS_Store`/`.DS_Store` 三种写法均匹配）。
3. 负例实测（临时副本 `git init` + `git add -f .DS_Store`）：
   - `test_gate_selftest.py::test_tracked_but_ignored_file_is_red_and_untracking_fixes_it` 先红后绿；
   - `test_nested_tracked_but_ignored_file_is_red`（`docs/.DS_Store` 嵌套写法）红；
   - 变异 M2（删掉 tracked-but-ignored 循环）→ 2 failed；恢复 → 2 passed；
   - 变异 M3（去掉 `**/` 归一）→ `wildcard[**/.DS_Store]` 1 failed；恢复 → 3 passed；
   - `test_architecture_guard.py::test_tracked_but_ignored_files_are_rejected` 在副本追踪 `.DS_Store` 时红（`tracked but ignored: ['.DS_Store']`），解除追踪后绿；真实仓库当前 1 passed。

## B. r1 F-03（medium，豁免清单不限制 tests/）— **closed**

1. `scripts/gates/check_headers.py:45-47` 新增 `is_test_path`（拒绝 `..`、绝对路径、非 tests 前缀），`:71-73` 非 tests 路径直接报 `rejected (only tests/ paths may be excepted)`。
2. 临时副本注入五类路径（`src/drama_bot/_probe_nohdr.py`、`scripts/gates/_common.py`、`../outside.py`、`tests/../src/...`、`/etc/passwd`）均使 gate EXIT=1 并打印 rejected；同时注入合法但已合规的 `tests/test_gate_selftest.py` 仍触发 stale 检测（原有行为未回归）。完整 `./scripts/verify --skip-pytest` 在该副本 FAILED at stage: gate-headers。
3. 变异 M1（将 `if not is_test_path(path)` 改为恒假）→ 4 个参数化负例全红；恢复 → 4 passed。
4. 真实仓库探针前后哈希一致：`8aa2a0a42cb60c35540bec6c0318719d111878d22aaca99677e33c91414cb255`。

## C. 其余 r1 finding 状态

- F-02（low，`.gitignore` 缺 `artifacts/`）：**closed** — 现行 `.gitignore` 含 `artifacts/`，`check_root.py` 的 selftest 夹具也写入了它。
- F-04（low，AGENTS.md:85 基线 68 项）：**closed** — AGENTS.md 第 9 节已改为"通过数以当次实际输出为准，不在本文写死"。
- F-05（low，docs/index.md:45 "目前为空"）：**open** — r1/r2 两份报告已落盘，索引段落未更新（见 docs/index.md:45）。属文档漂移，建议 architect 顺手更新。

## D. 全量门禁

`./scripts/verify` 连跑 3 次均 EXIT=0：每次 250 passed（2 warnings），四门 `imports 40 / root 22 / lines 84 / headers 84` 全部 0 违规，`verify: OK`。

**结论：r1 F-01、F-03、F-02、F-04 关闭；F-05 保持 open（low）。**

