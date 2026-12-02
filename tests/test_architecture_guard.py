"""Architecture guard over the real repository, written independently of the gate scripts.

Responsible for: asserting layering, root whitelist, file size and header rules by reading
source text with regular expressions (the scripts use `ast`), plus a consistency test that
fails when a script and this file disagree about a rule constant.
Not responsible for: proving the gates themselves catch violations (test_gate_selftest.py
does) or for function length, which humans review.
Key exports: none; pytest collects the test functions.
Design and failure semantics: two implementations of one rule set is the point (double
guard, invariants I1, I2 and I8). Rules are restated here on purpose rather than imported
from the scripts. Changing a rule means editing the script, this file and
docs/reference/architecture-invariants.md in the same change; the consistency test turns red
if only one side moves. An empty scan fails instead of passing.
"""
import re
from datetime import date

import pytest
from gate_fixtures import GATES_DIR, REPO, load_gate

SRC = REPO / "src" / "drama_bot"
FOUNDATION = {"contracts", "config", "observability"}
MID_LAYERS = {"core", "planner", "media"}
ROOT_TRACKED = {"README.md", "AGENTS.md", "docs", "src", "scripts", "tests", "pyproject.toml",
                "uv.lock", "Dockerfile", "compose.yaml", ".dockerignore", ".env.example",
                ".gitignore"}
ROOT_GENERATED = {"artifacts", "build", "var"}
ROOT_LOCAL = {".git", ".venv", ".uv-cache", ".pytest_cache", ".ruff_cache", ".agent-teams",
              ".env", ".DS_Store"}
IMPORT_RE = re.compile(r"^[ \t]*(?:from[ \t]+(\.*)([\w.]*)[ \t]+import|import[ \t]+([\w.]+))",
                       re.M)
HARD_LIMIT_LINES, TARGET_LINES = 1000, 400
SKIP_PARTS = {"__pycache__", ".venv", "var", ".uv-cache"}
HEADER_LABELS = ("Responsible for:", "Not responsible for:", "Key exports", "Design")


def py_sources(*subdirs):
    files = [p for sub in subdirs for p in sorted((REPO / sub).rglob("*.py"))
             if not SKIP_PARTS & set(p.relative_to(REPO).parts)]
    assert files, f"scan of {subdirs} found nothing; a guard that scans nothing proves nothing"
    return files


def layer_imports(path):
    """Return (lineno, top-level drama_bot name) for every import in a source file."""
    rel = path.relative_to(SRC).parts
    found = []
    for match in IMPORT_RE.finditer(path.read_text(encoding="utf-8")):
        dots, module, plain = match.groups()
        line = path.read_text(encoding="utf-8").count("\n", 0, match.start()) + 1
        if plain:
            parts = plain.split(".")
            if parts[0] == "drama_bot" and len(parts) > 1:
                found.append((line, parts[1]))
        elif dots:
            base = list(rel[:-1])[: len(rel) - 1 - (len(dots) - 1)]
            parts = base + [p for p in module.split(".") if p]
            if parts:
                found.append((line, parts[0]))
        else:
            parts = module.split(".")
            if parts[0] == "drama_bot" and len(parts) > 1:
                found.append((line, parts[1]))
    return found


def top_of(path):
    first = path.relative_to(SRC).parts[0]
    return first.removesuffix(".py")


def test_mid_layers_import_only_foundation_and_themselves():
    violations = []
    for path in py_sources("src/drama_bot"):
        own = top_of(path)
        if own not in MID_LAYERS | FOUNDATION:
            continue
        allowed = FOUNDATION | ({own} if own in MID_LAYERS else set())
        violations += [f"{path.relative_to(REPO)}:{line} {own} imports {target}"
                       for line, target in layer_imports(path) if target not in allowed]
    assert not violations, "\n".join(violations)


def test_foundation_modules_import_nothing_above_them():
    for path in py_sources("src/drama_bot"):
        if top_of(path) in FOUNDATION:
            bad = [t for _, t in layer_imports(path) if t not in FOUNDATION]
            assert not bad, f"{path.name} imports {bad}"


def test_core_planner_media_never_import_each_other():
    for lower in sorted(MID_LAYERS):
        others = MID_LAYERS - {lower}
        for path in py_sources(f"src/drama_bot/{lower}"):
            reached = {t for _, t in layer_imports(path)} & others
            assert not reached, f"{path.relative_to(REPO)} reaches {reached}"


def test_planner_never_names_a_video_provider():
    text_by_file = {p: p.read_text(encoding="utf-8")
                    for p in py_sources("src/drama_bot/planner")}
    for path, text in text_by_file.items():
        code = re.sub(r'""".*?"""', "", text, flags=re.S)
        assert not re.search(r"\b(VideoProvider|H3Provider)\b", code), \
            f"{path.name} refers to a video provider outside its docstrings"


def test_root_contains_only_whitelisted_entries():
    names = {p.name for p in REPO.iterdir()}
    stray = names - ROOT_TRACKED - ROOT_GENERATED - ROOT_LOCAL
    assert not stray, f"entries outside the root whitelist: {sorted(stray)}"
    assert ROOT_TRACKED <= names, f"missing required: {sorted(ROOT_TRACKED - names)}"
    ignored = {line.strip().strip("/") for line in
               (REPO / ".gitignore").read_text().splitlines()
               if line.strip() and not line.strip().startswith(("#", "!"))}
    ignored = {p.removeprefix("**/") for p in ignored}
    for name in (names & (ROOT_GENERATED | ROOT_LOCAL)) - {".git"}:
        assert name in ignored, f"{name} exists locally but is not in .gitignore"


def test_file_size_limits():
    hard, warn = [], []
    for path in py_sources("src", "tests", "scripts"):
        count = len(path.read_text(encoding="utf-8").splitlines())
        if count > HARD_LIMIT_LINES:
            hard.append(f"{path.relative_to(REPO)}: {count}")
        elif count > TARGET_LINES:
            warn.append(f"{path.relative_to(REPO)}: {count}")
    assert not hard, f"over the {HARD_LIMIT_LINES}-line hard limit: {hard}"
    if warn:
        pytest.skip(f"over the {TARGET_LINES}-line target (warning only): {warn}")


def exception_paths():
    register = REPO / "scripts" / "gates" / "header_exceptions.txt"
    rows = [line.split("|") for line in register.read_text().splitlines()
            if line.strip() and not line.startswith("#")]
    return {row[0].strip(): date.fromisoformat(row[2].strip()) for row in rows}


def test_every_source_file_has_the_four_header_elements():
    excepted = exception_paths()
    missing = []
    for path in py_sources("src", "scripts"):
        doc = re.match(r'\s*(?:from __future__[^\n]*\n\s*)?"""(.*?)"""', path.read_text(),
                       re.S)
        text = doc.group(1) if doc else ""
        lacking = [label for label in HEADER_LABELS if label.lower() not in text.lower()]
        if lacking:
            missing.append(f"{path.relative_to(REPO)} lacks {lacking}")
    assert not missing, "\n".join(missing)
    assert not [p for p in excepted if p.startswith(("src/", "scripts/"))], \
        "src and scripts files may not use the header exception register"


def test_test_files_without_headers_are_registered_and_unexpired():
    excepted = exception_paths()
    for path in py_sources("tests"):
        rel = str(path.relative_to(REPO))
        doc = re.match(r'\s*"""(.*?)"""', path.read_text(), re.S)
        text = doc.group(1).lower() if doc else ""
        complete = all(label.lower() in text for label in HEADER_LABELS)
        assert complete or rel in excepted, f"{rel} lacks a header and has no registered exception"
        assert not (complete and rel in excepted), f"{rel} complies; remove its exception"
    expired = [p for p, d in excepted.items() if d <= date.today()]
    assert not expired, f"expired header exceptions: {expired}"


def test_scripts_and_tests_agree_on_rule_constants():
    imports, lines = load_gate("check_imports"), load_gate("check_lines")
    root, headers = load_gate("check_root"), load_gate("check_headers")
    assert set(imports.FOUNDATION) == FOUNDATION
    assert set(imports.LAYERED) == MID_LAYERS
    assert {"VideoProvider", "H3Provider"} <= set(imports.FORBIDDEN_IN_PLANNER)
    assert (lines.HARD_LIMIT_LINES, lines.TARGET_LINES) == (HARD_LIMIT_LINES, TARGET_LINES)
    assert set(root.TRACKED_ENTRIES) == ROOT_TRACKED
    assert set(root.GENERATED_ENTRIES) == ROOT_GENERATED
    assert set(root.LOCAL_ONLY_ENTRIES) == ROOT_LOCAL
    assert len(headers.REQUIRED_MARKERS) == len(HEADER_LABELS)


def test_every_gate_script_exists_and_verify_runs_them_in_order():
    for name in ("imports", "root", "lines", "headers"):
        assert (GATES_DIR / f"check_{name}.py").is_file()
    verify = (REPO / "scripts" / "verify").read_text()
    stages = [verify.index(marker) for marker in
              ('.venv/bin/ruff check', "for gate in imports root lines headers", "-m pytest")]
    assert stages == sorted(stages), "verify must run ruff, then the gates, then pytest"


def test_print_is_only_used_for_json_results():
    """Invariant I6: stdout of a CLI carries JSON results; everything else uses `log`."""
    offenders = []
    for path in py_sources("src/drama_bot"):
        if path.name == "observability.py":
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if re.match(r"\s*print\(", line) and "json.dumps" not in line:
                offenders.append(f"{path.relative_to(REPO)}:{number}: {line.strip()[:60]}")
    assert not offenders, "\n".join(offenders)


def test_tracked_but_ignored_files_are_rejected():
    """r1 F-01: a file git tracks while .gitignore matches it must be reported, not silent."""
    import subprocess

    result = subprocess.run(["git", "ls-files", "-ci", "--exclude-standard"], cwd=REPO,
                             capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    stray = [line for line in result.stdout.splitlines() if line.strip()]
    assert not stray, f"tracked but ignored: {stray}"
