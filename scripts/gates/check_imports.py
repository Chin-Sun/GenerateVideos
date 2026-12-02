"""Gate: dependency direction between drama_bot layers (invariants I1 and I2).

Responsible for: parsing every src/drama_bot module with `ast` and rejecting imports that
point against the layering entrypoints -> core/planner/media -> contracts/config/observability.
Not responsible for: third-party imports, runtime behaviour, or entrypoint-to-entrypoint
imports (entrypoints compose everything and may import any layer).
Key exports: main, FOUNDATION, LAYERED.
Design and failure semantics: rules are mirrored by tests/test_architecture_guard.py, which
reads the source text without `ast`; change both together. core, planner and media may import
only the foundation modules and their own package, so no mid layer can reach another. planner
must also never import the name VideoProvider: an LLM proposes and never calls a provider.
Relative imports are resolved against the file's package, so `from ..media import x` cannot
hide a violation. An empty scan fails.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from _common import EXIT_ENV, finish, parse_root, py_files

FOUNDATION = frozenset({"contracts", "config", "observability"})
LAYERED = frozenset({"core", "planner", "media"})
PACKAGE = "drama_bot"
FORBIDDEN_IN_PLANNER = frozenset({"VideoProvider", "H3Provider"})


def layer_of(top: str) -> str:
    """Classify a top-level name under drama_bot as foundation, a mid package, or entry."""
    if top in FOUNDATION:
        return "foundation"
    return top if top in LAYERED else "entry"


def targets(node: ast.AST, package_parts: list[str]) -> list[str]:
    """Return the top-level drama_bot names an import statement reaches."""
    if isinstance(node, ast.Import):
        parts = [a.name.split(".") for a in node.names]
        return [p[1] for p in parts if p[0] == PACKAGE and len(p) > 1]
    assert isinstance(node, ast.ImportFrom)
    if node.level:
        base = package_parts[: len(package_parts) - (node.level - 1)]
    else:
        base = []
    module = (node.module or "").split(".") if node.module else []
    full = base + module if node.level else module
    if not full or full[0] != PACKAGE:
        return []
    if len(full) > 1:
        return [full[1]]
    return [alias.name for alias in node.names]  # `from drama_bot import x`


def check_file(path: Path, root: Path) -> list[str]:
    """Return the violations of one module."""
    rel = path.relative_to(root / "src")
    package_parts = list(rel.parts[:-1])
    top = rel.parts[1] if len(rel.parts) > 1 else "__init__"
    top = top.removesuffix(".py")
    own = layer_of(top)
    if own == "entry":
        return []
    allowed = FOUNDATION | ({top} if own != "foundation" else frozenset())
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        return [f"{rel}: cannot parse ({exc.msg})"]
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        for target in targets(node, package_parts):
            if target not in allowed:
                problems.append(f"{rel}:{node.lineno}: {own} must not import {target}")
        if top == "planner" and isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in FORBIDDEN_IN_PLANNER:
                    problems.append(f"{rel}:{node.lineno}: planner must not import {alias.name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    """Scan src/drama_bot and return the gate exit code."""
    root = parse_root(__doc__.splitlines()[0], argv)
    if root is None:
        return EXIT_ENV
    files = py_files(root, "src/drama_bot")
    problems: list[str] = []
    for path in files:
        problems += check_file(path, root)
    return finish("imports", problems, len(files))


if __name__ == "__main__":
    sys.exit(main())
