"""Gate self-test: bad fixtures must turn each gate red, clean fixtures green, empty scans red.

Responsible for: proving, in temp directories, that check_imports, check_root, check_lines
and check_headers exit non-zero on a violation and zero on a compliant tree, that an empty
scan fails, that expired or stale header exceptions fail, and that scripts/verify returns the
documented exit codes.
Not responsible for: the real repository's compliance (test_architecture_guard.py and
scripts/verify check that) or for pytest itself.
Key exports: none; pytest collects the test functions.
Design and failure semantics: a gate that passes on a bad fixture is itself a bug, so every
violation kind has a test that expects exit 1 and names the offending file. Fixtures live in
tmp_path only; a digest of src, tests, scripts and docs taken before and after the run proves
the self-test never edits tracked files. verify runs against a temp copy of the scripts so a
deliberately broken tree can never affect the real one.
"""
import os
import shutil
import subprocess

import pytest
from gate_fixtures import REPO, make_clean_tree, run_gate, tree_digest, write_py

GATES = ("imports", "root", "lines", "headers")


@pytest.fixture(autouse=True)
def real_tree_is_untouched():
    before = tree_digest(REPO / "src", REPO / "scripts", REPO / "docs")
    yield
    assert tree_digest(REPO / "src", REPO / "scripts", REPO / "docs") == before


@pytest.fixture
def clean(tmp_path):
    return make_clean_tree(tmp_path / "repo")


@pytest.mark.parametrize("gate", GATES)
def test_clean_fixture_passes_every_gate(clean, gate):
    result = run_gate(gate, clean)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("target", ["planner", "media"])
def test_core_importing_a_sibling_layer_is_red(clean, target):
    write_py(clean, "src/drama_bot/core/bad.py", f"from drama_bot.{target} import thing\n")
    result = run_gate("imports", clean)
    assert result.returncode == 1 and "core/bad.py" in result.stdout
    assert f"must not import {target}" in result.stdout


@pytest.mark.parametrize("form", ["import drama_bot.core.x", "from ..core import x",
                                  "from drama_bot import core"])
def test_every_import_spelling_is_caught(clean, form):
    write_py(clean, "src/drama_bot/media/bad.py", form + "\n")
    result = run_gate("imports", clean)
    assert result.returncode == 1, form
    assert "media/bad.py" in result.stdout


def test_planner_naming_a_video_provider_is_red(clean):
    write_py(clean, "src/drama_bot/planner/bad.py", "from drama_bot.contracts import VideoProvider\n")
    result = run_gate("imports", clean)
    assert result.returncode == 1 and "VideoProvider" in result.stdout


def test_foundation_importing_upward_is_red(clean):
    write_py(clean, "src/drama_bot/contracts_extra.py", "")
    write_py(clean, "src/drama_bot/config.py", "from drama_bot.core import x\n")
    assert run_gate("imports", clean).returncode == 1


def test_entrypoints_may_import_any_layer(clean):
    write_py(clean, "src/drama_bot/runtime.py",
             "from drama_bot.core import a\nfrom drama_bot.planner import b\n"
             "from drama_bot.media import c\n")
    assert run_gate("imports", clean).returncode == 0


def test_stray_root_entry_is_red(clean):
    (clean / "notes.md").write_text("scratch\n")
    result = run_gate("root", clean)
    assert result.returncode == 1 and "notes.md" in result.stdout


def test_missing_required_root_entry_and_unignored_cache_are_red(clean):
    (clean / "AGENTS.md").unlink()
    assert run_gate("root", clean).returncode == 1
    (clean / "AGENTS.md").write_text("x\n")
    (clean / ".pytest_cache").mkdir()
    result = run_gate("root", clean)
    assert result.returncode == 1 and ".pytest_cache" in result.stdout


def test_oversize_file_is_red_and_target_overrun_only_warns(clean):
    write_py(clean, "src/drama_bot/big.py", "x = 1\n" * 1001)
    result = run_gate("lines", clean)
    assert result.returncode == 1 and "big.py" in result.stdout
    (clean / "src/drama_bot/big.py").unlink()
    write_py(clean, "src/drama_bot/mid.py", "x = 1\n" * 450)
    warn = run_gate("lines", clean)
    assert warn.returncode == 0 and "WARN" in warn.stdout


def test_missing_header_or_missing_element_is_red(clean):
    write_py(clean, "src/drama_bot/bare.py", "x = 1\n", with_header=False)
    write_py(clean, "src/drama_bot/partial.py", "", with_header=False)
    (clean / "src/drama_bot/partial.py").write_text(
        '"""Does things.\n\nResponsible for: a.\nKey exports: b.\n"""\n')
    result = run_gate("headers", clean)
    assert result.returncode == 1
    assert "bare.py" in result.stdout and "partial.py" in result.stdout
    assert "not responsible" in result.stdout


def test_a_comment_mentioning_the_labels_is_not_a_header(clean):
    write_py(clean, "src/drama_bot/sneaky.py",
             "# Responsible for: x\n# Not responsible for: y\n# Key exports: z\n"
             "# Design: w\n", with_header=False)
    assert run_gate("headers", clean).returncode == 1


@pytest.mark.parametrize("gate", GATES)
def test_empty_scan_fails_instead_of_passing(tmp_path, gate):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = run_gate(gate, empty)
    assert result.returncode == 1, result.stdout
    if gate != "root":
        assert "scan empty" in result.stdout


@pytest.mark.parametrize("gate", GATES)
def test_nonexistent_root_is_environment_not_applicable(tmp_path, gate):
    assert run_gate(gate, tmp_path / "does-not-exist").returncode == 3


def register(clean, line):
    path = clean / "scripts" / "gates"
    path.mkdir(parents=True, exist_ok=True)
    (path / "header_exceptions.txt").write_text(line + "\n")


def test_header_exception_lifecycle(clean):
    write_py(clean, "tests/legacy_test.py", "x = 1\n", with_header=False)
    assert run_gate("headers", clean).returncode == 1
    register(clean, "tests/legacy_test.py | owner | 2099-01-01")
    assert run_gate("headers", clean).returncode == 0
    expired = run_gate("headers", clean, GATE_TODAY="2100-01-01")
    assert expired.returncode == 1 and "expired" in expired.stdout
    write_py(clean, "tests/legacy_test.py", "x = 1\n")
    stale = run_gate("headers", clean)
    assert stale.returncode == 1 and "already complies" in stale.stdout
    register(clean, "tests/ghost.py | owner | 2099-01-01")
    assert "does not exist" in run_gate("headers", clean).stdout
    register(clean, "not a valid line")
    assert "malformed" in run_gate("headers", clean).stdout


def verify_copy(tmp_path):
    """Copy the real scripts into a temp repo that also has a stub .venv, never the real one."""
    repo = make_clean_tree(tmp_path / "vrepo")
    shutil.copytree(REPO / "scripts", repo / "scripts", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "header_exceptions.txt"))
    bin_dir = repo / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    for tool, body in (("python", f'#!/bin/sh\nexec "{os.sys.executable}" "$@"\n'),
                       ("ruff", "#!/bin/sh\nexit 0\n")):
        (bin_dir / tool).write_text(body)
        (bin_dir / tool).chmod(0o755)
    (repo / ".gitignore").write_text("var/\nbuild/\nartifacts/\n.venv/\n.pytest_cache/\n")
    (repo / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["tests"]\n')
    return repo


def run_verify(repo, *args):
    return subprocess.run(["bash", str(repo / "scripts" / "verify"), *args],
                          capture_output=True, text=True, timeout=120)


def test_verify_exit_codes(tmp_path):
    repo = verify_copy(tmp_path)
    ok = run_verify(repo)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert run_verify(repo, "--bogus").returncode == 2
    partial = run_verify(repo, "--skip-pytest")
    assert partial.returncode == 2 and "PARTIAL" in partial.stderr
    write_py(repo, "src/drama_bot/core/bad.py", "from drama_bot.media import x\n")
    bad = run_verify(repo)
    assert bad.returncode == 1 and "FAILED at stage: gate-imports" in bad.stderr
    shutil.rmtree(repo / ".venv")
    assert run_verify(repo).returncode == 3


@pytest.mark.parametrize("path", ["src/drama_bot/core/bad.py", "scripts/tool.py",
                                  "../outside.py", "tests/../src/drama_bot/app.py"])
def test_header_exception_for_non_test_path_is_rejected_by_the_script_itself(clean, path):
    """r1 F-03: the register may list tests only; the gate script must enforce it alone."""
    write_py(clean, "src/drama_bot/core/bad.py", "x = 1\n", with_header=False)
    register(clean, f"{path} | owner | 2099-01-01")
    result = run_gate("headers", clean)
    assert result.returncode == 1, result.stdout
    assert "only tests/" in result.stdout


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                           *args], capture_output=True, text=True, check=True)


@pytest.mark.skipif(not shutil.which("git"), reason="git required")
def test_tracked_but_ignored_file_is_red_and_untracking_fixes_it(clean):
    """r1 F-01: .DS_Store was committed although .gitignore listed it; the root gate must see it."""
    (clean / ".gitignore").write_text("var/\nbuild/\nartifacts/\n.venv/\n.DS_Store\n")
    (clean / ".DS_Store").write_text("junk")
    git(clean, "init", "-q")
    git(clean, "add", "-f", ".DS_Store", "README.md")
    red = run_gate("root", clean)
    assert red.returncode == 1 and ".DS_Store" in red.stdout and "tracked" in red.stdout
    git(clean, "rm", "--cached", "-q", ".DS_Store")
    assert run_gate("root", clean).returncode == 0


@pytest.mark.skipif(not shutil.which("git"), reason="git required")
def test_nested_tracked_but_ignored_file_is_red(clean):
    (clean / ".gitignore").write_text("var/\nbuild/\nartifacts/\n.venv/\n**/.DS_Store\n")
    (clean / "docs" / ".DS_Store").write_text("junk")
    git(clean, "init", "-q")
    git(clean, "add", "-f", "docs/.DS_Store")
    assert run_gate("root", clean).returncode == 1


@pytest.mark.parametrize("spelling", [".DS_Store", "**/.DS_Store", "/.DS_Store"])
def test_wildcard_gitignore_spellings_all_satisfy_the_root_gate(clean, spelling):
    (clean / ".gitignore").write_text(f"var/\nbuild/\nartifacts/\n.venv/\n{spelling}\n")
    (clean / ".DS_Store").write_text("junk")
    assert run_gate("root", clean).returncode == 0


@pytest.mark.parametrize("spelling", ["# .DS_Store", "!.DS_Store", "**/.DS_Store_other", ""])
def test_comment_negation_and_near_miss_do_not_count_as_ignoring(clean, spelling):
    (clean / ".gitignore").write_text(f"var/\nbuild/\nartifacts/\n.venv/\n{spelling}\n")
    (clean / ".DS_Store").write_text("junk")
    result = run_gate("root", clean)
    assert result.returncode == 1 and ".DS_Store" in result.stdout
