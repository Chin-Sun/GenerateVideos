"""Test isolation: credentials exported in a developer shell must never reach a test.

Responsible for: proving that, whatever the parent shell exports, the autouse fixture in
conftest.py removes every credential variable the production code reads directly, and that
a subprocess re-run of pytest really starts from a polluted environment (positive control).
Not responsible for: how individual tests set their own fake values with monkeypatch.
Key exports: none; pytest collects the test functions.
Design and failure semantics: the production code reads PP_API_KEY and FEISHU_* straight from
os.environ (runtime.bridge_credentials, media.provider, media.feishu), beyond the DRAMA_ and
PPMODEL_ names Settings knows. Clearing only the latter left half the credentials visible
(audit r2 F-01). The positive control runs a child pytest with fake secrets exported and
fails if the child cannot see them without the fixture, so the negative cannot pass vacuously.
"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from gate_fixtures import REPO

CREDENTIAL_NAMES = ("PP_API_KEY", "PPMODEL_API_KEY", "PPMODEL_BASE_URL", "FEISHU_APP_ID",
                    "FEISHU_APP_SECRET", "FEISHU_ENCRYPT_KEY", "FEISHU_VERIFICATION_TOKEN",
                    "DRAMA_PPAPI_API_KEY", "DRAMA_LLM_API_KEY", "DRAMA_LLM_ENABLED")


def test_no_credential_variable_is_visible_inside_a_test():
    leaked = [name for name in CREDENTIAL_NAMES if name in os.environ]
    assert not leaked, f"credentials visible to tests: {leaked}"


def run_child(tmp_path: Path, with_conftest: bool) -> subprocess.CompletedProcess:
    """Run a child pytest whose test reports which fake credentials it can see."""
    (tmp_path / "test_probe.py").write_text(textwrap.dedent('''
        import os

        def test_probe():
            names = ("PP_API_KEY", "FEISHU_APP_SECRET", "DRAMA_LLM_API_KEY")
            seen = [n for n in names if n in os.environ]
            print("SEEN=" + ",".join(seen))
    '''))
    if with_conftest:
        (tmp_path / "conftest.py").write_text((REPO / "tests" / "conftest.py").read_text())
    env = {**os.environ, "PP_API_KEY": "fake-secret", "FEISHU_APP_SECRET": "fake-secret",
           "DRAMA_LLM_API_KEY": "fake-secret"}
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider",
                           str(tmp_path / "test_probe.py"), "--rootdir", str(tmp_path)],
                          capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)


def seen_names(result: subprocess.CompletedProcess) -> set[str]:
    line = next(ln for ln in result.stdout.splitlines() if "SEEN=" in ln)
    return {n for n in line.split("SEEN=", 1)[1].split(",") if n}


def test_polluted_shell_is_cleaned_by_conftest_and_control_proves_pollution(tmp_path):
    control = run_child(_fresh(tmp_path / "control"), with_conftest=False)
    assert seen_names(control) == {"PP_API_KEY", "FEISHU_APP_SECRET", "DRAMA_LLM_API_KEY"}, \
        "positive control failed: the child did not start from a polluted environment"
    isolated = run_child(_fresh(tmp_path / "isolated"), with_conftest=True)
    assert isolated.returncode == 0, isolated.stdout + isolated.stderr
    assert seen_names(isolated) == set(), "conftest left credentials visible"


def _fresh(path: Path) -> Path:
    path.mkdir()
    return path
