"""Shared builders for the architecture guard tests and the gate self-tests.

Responsible for: writing a small, fully compliant repository tree into a temp directory,
loading the gate scripts as modules, and running a gate script as a subprocess.
Not responsible for: assertions (the test modules make them) or for touching the real
repository; every helper writes only below the directory it is given.
Key exports: REPO, GATES_DIR, header, make_clean_tree, write_py, load_gate, run_gate,
tree_digest.
Design and failure semantics: the clean tree satisfies every gate, so each test breaks exactly
one rule and expects exactly that gate to turn red while the others stay green. Gates run
as subprocesses with the same interpreter, because that is how scripts/verify runs them;
GATE_TODAY is passed through the environment so expiry tests do not depend on the clock.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATES_DIR = REPO / "scripts" / "gates"
TRACKED_FILES = ("README.md", "AGENTS.md", "pyproject.toml", "uv.lock", "Dockerfile",
                 "compose.yaml", ".dockerignore", ".env.example")


def header(summary: str = "Fixture module.") -> str:
    """Return a module docstring that carries all four header elements."""
    return (f'"""{summary}\n\nResponsible for: being a fixture.\nNot responsible for: real work.\n'
            'Key exports: none.\nDesign and failure semantics: exists only for gate tests.\n"""\n')


def write_py(root: Path, rel: str, body: str = "", *, with_header: bool = True) -> Path:
    """Write a Python file below root (creating directories) and return its path."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((header() if with_header else "") + body, encoding="utf-8")
    return path


def make_clean_tree(root: Path) -> Path:
    """Create a repository layout that passes all four gates and return root."""
    root.mkdir(parents=True, exist_ok=True)
    for name in TRACKED_FILES:
        (root / name).write_text("fixture\n", encoding="utf-8")
    (root / ".gitignore").write_text("var/\nbuild/\nartifacts/\n.venv/\n", encoding="utf-8")
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "index.md").write_text("# index\n", encoding="utf-8")
    pkg = "src/drama_bot"
    for name in ("__init__", "contracts", "config", "observability"):
        write_py(root, f"{pkg}/{name}.py")
    write_py(root, f"{pkg}/core/__init__.py", "from drama_bot.contracts import Identity\n")
    write_py(root, f"{pkg}/planner/__init__.py", "from drama_bot.config import Settings\n")
    write_py(root, f"{pkg}/media/__init__.py", "from drama_bot.observability import log\n")
    write_py(root, f"{pkg}/app.py",
             "from drama_bot.core import x\nfrom drama_bot.planner import y\n"
             "from drama_bot.media import z\n")
    write_py(root, "tests/test_fixture.py", "def test_ok():\n    assert True\n")
    write_py(root, "scripts/tool.py", "print('tool')\n")
    return root


def load_gate(name: str):
    """Import scripts/gates/<name>.py as a module (gates import their sibling _common)."""
    sys.path.insert(0, str(GATES_DIR))
    try:
        spec = importlib.util.spec_from_file_location(f"gate_{name}", GATES_DIR / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(GATES_DIR))


def run_gate(name: str, root: Path, **env: str) -> subprocess.CompletedProcess:
    """Run one gate script against root; returns the finished process (text output)."""
    environment = {**os.environ, **env}
    return subprocess.run([sys.executable, str(GATES_DIR / f"check_{name}.py"),
                           "--root", str(root)], capture_output=True, text=True,
                          env=environment, timeout=60)


def tree_digest(*roots: Path) -> str:
    """Return one SHA-256 over the path and bytes of every file below the given roots."""
    digest = hashlib.sha256()
    for root in roots:
        for path in sorted(p for p in root.rglob("*") if p.is_file()
                           and "__pycache__" not in p.parts):
            digest.update(str(path).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()
