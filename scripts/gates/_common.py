"""Shared helpers for the gate scripts: arguments, file discovery and reporting.

Responsible for: the common `--root` argument, the exit-code constants, listing Python
files under a root, and turning a violation list into an exit code.
Not responsible for: any rule itself (each check_*.py owns its rules) or for running pytest.
Key exports: EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_ENV, parse_root, py_files, finish.
Design and failure semantics: exit 0 means every rule held over a non-empty scan; 1 means a
violation or an EMPTY scan (a gate that scanned nothing proves nothing, so it fails); 2 means
bad arguments (argparse); 3 means the environment does not apply (root is not a directory).
Uses only the standard library so a gate never depends on the project being installed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

EXIT_OK, EXIT_FAIL, EXIT_USAGE, EXIT_ENV = 0, 1, 2, 3
SKIP_DIRS = frozenset({
    ".git", ".venv", ".uv-cache", ".pytest_cache", ".ruff_cache", "__pycache__",
    ".agent-teams", "var", "build", "artifacts", "node_modules",
})


def parse_root(description: str, argv: list[str] | None) -> Path | None:
    """Parse `--root`; return None (caller exits EXIT_ENV) when it is not a directory."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    root = parser.parse_args(argv).root.resolve()
    if not root.is_dir():
        print(f"gate: root is not a directory: {root}", file=sys.stderr)
        return None
    return root


def py_files(root: Path, *subdirs: str) -> list[Path]:
    """List .py files under the given subdirectories of root, skipping caches and outputs."""
    found: list[Path] = []
    for sub in subdirs:
        base = root / sub
        if base.is_dir():
            found += [p for p in sorted(base.rglob("*.py"))
                      if not SKIP_DIRS & set(p.relative_to(root).parts)]
    return found


def finish(name: str, violations: list[str], scanned: int) -> int:
    """Print the verdict and return the exit code; an empty scan is a failure."""
    if scanned == 0:
        print(f"{name}: FAIL scan empty (0 items scanned); the gate would prove nothing")
        return EXIT_FAIL
    for line in violations:
        print(f"{name}: {line}")
    print(f"{name}: {'FAIL' if violations else 'ok'} ({scanned} scanned, "
          f"{len(violations)} violations)")
    return EXIT_FAIL if violations else EXIT_OK
