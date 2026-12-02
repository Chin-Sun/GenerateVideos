"""Gate: repository root whitelist (AGENTS.md section 1).

Responsible for: listing the root directory and rejecting entries outside the whitelist.
Not responsible for: the contents of allowed directories (other gates cover them), or
files tracked by git outside the root (only the root-level listing and tracked-but-ignored).
Key exports: main, ignore_patterns, is_ignored, tracked_ignored_files, TRACKED_ENTRIES,
GENERATED_ENTRIES, LOCAL_ONLY_ENTRIES.
Design and failure semantics: three groups. Tracked entries are the committed whitelist.
Generated entries (artifacts, build, var) must be gitignored. Local-only entries are tool
caches and secrets that exist on a developer machine; each must also appear in .gitignore
(except .git) so it can never be committed by accident; wildcard spellings such as
`**/.DS_Store` count as listing it. A file git tracks although .gitignore matches it fails. Anything else, such as a stray
notes.md, a log or a screenshot, fails. An empty root fails.
"""
from __future__ import annotations

import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

from _common import EXIT_ENV, finish, parse_root

TRACKED_ENTRIES = frozenset({
    "README.md", "AGENTS.md", "docs", "src", "scripts", "tests", "pyproject.toml", "uv.lock",
    "Dockerfile", "compose.yaml", ".dockerignore", ".env.example", ".gitignore",
})
GENERATED_ENTRIES = frozenset({"artifacts", "build", "var"})
LOCAL_ONLY_ENTRIES = frozenset({
    ".git", ".venv", ".uv-cache", ".pytest_cache", ".ruff_cache", ".agent-teams", ".env",
    ".DS_Store",
})


def tracked_ignored_files(root: Path) -> list[str]:
    """Return relative paths of files tracked by git that are also gitignored (worst case F-01)."""
    if not (root / ".git").is_dir():
        return []
    result = subprocess.run(["git", "-C", str(root), "ls-files", "-ci", "--exclude-standard"],
                            capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def ignore_patterns(root: Path) -> list[str]:
    """Return the root-relevant patterns of .gitignore, normalized for name matching.

    A leading `**/`, a leading `/` and a trailing `/` are stripped, so `**/.DS_Store`,
    `/.DS_Store` and `.DS_Store` all match the root entry `.DS_Store`. Negations and
    comments are skipped.
    """
    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        return []
    patterns = []
    for raw in gitignore.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "!")):
            continue
        while line.startswith("**/"):
            line = line[3:]
        patterns.append(line.strip("/"))
    return patterns


def is_ignored(name: str, patterns: list[str]) -> bool:
    """True when a root entry name matches any normalized .gitignore pattern (glob rules)."""
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def main(argv: list[str] | None = None) -> int:
    """Return the gate exit code for the root directory."""
    root = parse_root(__doc__.splitlines()[0], argv)
    if root is None:
        return EXIT_ENV
    entries = sorted(p.name for p in root.iterdir())
    patterns = ignore_patterns(root)
    problems = []
    for name in entries:
        if name in TRACKED_ENTRIES:
            continue
        if name in GENERATED_ENTRIES | LOCAL_ONLY_ENTRIES:
            if name != ".git" and not is_ignored(name, patterns):
                problems.append(f"{name} is local/generated but missing from .gitignore")
            continue
        problems.append(f"{name} is not in the root whitelist")
    for name in sorted(TRACKED_ENTRIES - set(entries)):
        problems.append(f"{name} is whitelisted as required but missing")
    for tracked in tracked_ignored_files(root):
        problems.append(f"{tracked}: tracked by git but also ignored — run git rm --cached {tracked!r}")
    return finish("root", problems, len(entries))


if __name__ == "__main__":
    sys.exit(main())
