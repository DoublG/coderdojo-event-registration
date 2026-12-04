"""Fails when a function of the site is over MAX_COMPLEXITY, counted the way
the figures in CODING_STANDARDS.md count it (radon's cyclomatic complexity:
every `and`/`or`, comprehension and conditional expression is a path).

Ruff's C901 (mccabe) counts fewer paths, so it let functions of 51 through
at its limit of 20 (4 December 2026); this gate runs next to it in the Code
audit workflow and locally:

    python quality/complexity_gate.py

Seeders and import commands are left out, as for Ruff (development only)."""

import subprocess
import sys
from pathlib import Path

from radon.complexity import cc_visit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from summarize import kind  # noqa: E402

MAX_COMPLEXITY = 20
LEFT_OUT = ("/migrations/", "/tests/", "docs/", "loadtest/", "user-journeys/", "staticfiles/", "media/")


def site_files() -> list[str]:
    # git from the PATH: run by a developer or in CI, never by the site.
    command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"]
    files = subprocess.run(command, capture_output=True, text=True, check=True).stdout.split()  # noqa: S603, S607
    return [
        path
        for path in files
        if Path(path).exists()
        and not path.endswith("tests.py")
        and not any(part in "/" + path for part in LEFT_OUT)
        and kind(path) != "seed or import (development only)"
    ]


def too_complex() -> list[tuple[str, int, str, int]]:
    found = []
    for path in site_files():
        for block in cc_visit(Path(path).read_text()):
            # A class's own figure is its methods' together; each method counts alone.
            if type(block).__name__ == "Class":
                continue
            if block.complexity > MAX_COMPLEXITY:
                found.append((path, block.lineno, block.fullname, block.complexity))
    return found


def main() -> int:
    found = too_complex()
    for path, line, name, complexity in found:
        # GitHub's annotation format, readable in a terminal too.
        print(
            f"::error file={path},line={line}::{name} has a complexity of {complexity} (over {MAX_COMPLEXITY}): split it"
        )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
