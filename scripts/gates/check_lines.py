"""Gate: Python file size limits (invariant I8).

Responsible for: counting lines of every .py file under src, tests and scripts, failing
above the hard limit and warning above the target.
Not responsible for: function length or nesting depth (reviewed by humans, see AGENTS.md).
Key exports: main, HARD_LIMIT_LINES, TARGET_LINES.
Design and failure semantics: the hard limit is 1000 lines and tests are not exempt. Files
over the 400-line target print a WARN line and still pass, because a mechanical split would
create files whose single responsibility cannot be stated. An empty scan fails.
"""
from __future__ import annotations

import sys

from _common import EXIT_ENV, finish, parse_root, py_files

HARD_LIMIT_LINES = 1000
TARGET_LINES = 400


def main(argv: list[str] | None = None) -> int:
    """Return the gate exit code for src, tests and scripts under the root."""
    root = parse_root(__doc__.splitlines()[0], argv)
    if root is None:
        return EXIT_ENV
    files = py_files(root, "src", "tests", "scripts")
    problems = []
    for path in files:
        count = len(path.read_text(encoding="utf-8").splitlines())
        rel = path.relative_to(root)
        if count > HARD_LIMIT_LINES:
            problems.append(f"{rel} has {count} lines (hard limit {HARD_LIMIT_LINES})")
        elif count > TARGET_LINES:
            print(f"lines: WARN {rel} has {count} lines (target {TARGET_LINES})")
    return finish("lines", problems, len(files))


if __name__ == "__main__":
    sys.exit(main())
