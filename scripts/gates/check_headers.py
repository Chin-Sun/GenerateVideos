"""Gate: every Python file opens with the four-element header (AGENTS.md section 3).

Responsible for: requiring a module docstring that names what the file is responsible for,
what it is not, its key exports, and the design reason with failure semantics; and for
applying the registered, dated exceptions in header_exceptions.txt, which may name test
files only.
Not responsible for: judging whether the prose is good; a reviewer does that.
Key exports: main, missing_markers, load_exceptions, is_test_path, REQUIRED_MARKERS,
EXCEPTIONS_FILE.
Design and failure semantics: markers are matched as labels followed by a colon, in the
module docstring only (parsed with ast, so a comment mentioning a label does not count). An
exception line is `path | owner | YYYY-MM-DD`. The gate FAILS when an exception has expired
(date on or before today; GATE_TODAY overrides the clock for self-tests), when a listed file
now complies (stale entry) or does not exist, when a line is malformed, or when an entry names
anything outside tests/ (src and scripts must have a real header; the rule is enforced here,
not only in the pytest guard). A file without a header and without a live exception fails.
An empty scan fails.
"""
from __future__ import annotations

import ast
import os
import re
import sys
from datetime import date
from pathlib import Path

from _common import EXIT_ENV, finish, parse_root, py_files

EXCEPTIONS_FILE = "scripts/gates/header_exceptions.txt"
REQUIRED_MARKERS = {
    "responsible": re.compile(r"(?<!not )responsible for\s*:", re.I),
    "not responsible": re.compile(r"not responsible for\s*:", re.I),
    "key exports": re.compile(r"key exports?\s*:", re.I),
    "design": re.compile(r"design[^:\n]*:", re.I),
}


def missing_markers(source: str) -> list[str]:
    """Return the names of header elements absent from the module docstring."""
    doc = ast.get_docstring(ast.parse(source)) or ""
    return [name for name, pattern in REQUIRED_MARKERS.items() if not pattern.search(doc)]


def is_test_path(path: str) -> bool:
    """True only for a normalized relative path inside tests/ (no `..`, no absolute path)."""
    parts = Path(path).parts
    return len(parts) > 1 and parts[0] == "tests" and ".." not in parts and not Path(path).is_absolute()


def load_exceptions(root: Path, today: date) -> tuple[dict[str, str], list[str]]:
    """Return ({path: owner}, problems) from the exceptions register; missing file = none."""
    register = root / EXCEPTIONS_FILE
    found: dict[str, str] = {}
    problems: list[str] = []
    if not register.is_file():
        return found, problems
    for number, raw in enumerate(register.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        try:
            path, owner, expires = parts
            expiry = date.fromisoformat(expires)
        except ValueError:
            problems.append(f"{EXCEPTIONS_FILE}:{number}: malformed exception line")
            continue
        if not owner:
            problems.append(f"{EXCEPTIONS_FILE}:{number}: exception for {path} has no owner")
        if not is_test_path(path):
            problems.append(f"{EXCEPTIONS_FILE}:{number}: exception for {path} rejected "
                            "(only tests/ paths may be excepted)")
            continue
        if expiry <= today:
            problems.append(f"{EXCEPTIONS_FILE}:{number}: exception for {path} expired {expires}")
        found[path] = owner
    return found, problems


def main(argv: list[str] | None = None) -> int:
    """Return the gate exit code for src, tests and scripts under the root."""
    root = parse_root(__doc__.splitlines()[0], argv)
    if root is None:
        return EXIT_ENV
    today = date.fromisoformat(os.environ.get("GATE_TODAY") or date.today().isoformat())
    exceptions, problems = load_exceptions(root, today)
    files = py_files(root, "src", "tests", "scripts")
    seen: set[str] = set()
    for path in files:
        rel = str(path.relative_to(root))
        seen.add(rel)
        try:
            missing = missing_markers(path.read_text(encoding="utf-8"))
        except SyntaxError:
            problems.append(f"{rel}: cannot parse")
            continue
        if rel in exceptions:
            if not missing:
                problems.append(f"{rel}: listed as an exception but already complies; remove it")
        elif missing:
            problems.append(f"{rel}: header lacks {', '.join(missing)}")
    problems += [f"{p}: listed as an exception but the file does not exist"
                 for p in sorted(set(exceptions) - seen)]
    return finish("headers", problems, len(files))


if __name__ == "__main__":
    sys.exit(main())
