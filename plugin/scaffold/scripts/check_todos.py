#!/usr/bin/env python3
"""Every debt marker in the code names the issue that tracks it.

A bare marker is a promise nobody can find again. The backlog is docs/issues/,
so the marker points there, e.g. ``# <MARKER>(ISSUE-0004): parse the body``
where <MARKER> is one of the four uppercase words this script looks for, and
docs/issues/0004-*.md must exist. Only the uppercase words count.

Scope: git ls-files under harness.toml's [todos] paths, plus scripts/ and
.githooks/.

    python3 scripts/check_todos.py          # fail on a bare marker or a missing issue
    python3 scripts/check_todos.py --list   # every marker, grouped by issue

Stdlib only, so the pre-commit hook runs it before any install.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

DEFAULT_PATHS = ["src", "scripts", "tests"]
ALWAYS = ["scripts", ".githooks"]

# Built from fragments so this file's own source never matches.
WORDS = ["TO" + "DO", "FIX" + "ME", "HA" + "CK", "X" + "XX"]
MARKER = re.compile(r"\b(" + "|".join(WORDS) + r")\b(\(ISSUE-(\d{4})\))?")
ISSUE_FILE = re.compile(r"^(\d{4})-.+\.md$")


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        sys.exit("check_todos: not inside a git repository")
    return Path(out.stdout.strip())


def scope(root: Path) -> list[str]:
    path = root / "harness.toml"
    paths = DEFAULT_PATHS
    if path.is_file():
        with path.open("rb") as fh:
            paths = tomllib.load(fh).get("todos", {}).get("paths", DEFAULT_PATHS)
    return sorted({p.rstrip("/") for p in [*paths, *ALWAYS]})


def tracked_files(root: Path, paths: list[str]) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *paths],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        print(f"check_todos: git ls-files failed: {out.stderr.strip()}", file=sys.stderr)
        sys.exit(2)
    return [p for p in out.stdout.split("\0") if p and (root / p).is_file()]


def find_markers(root: Path) -> list[dict]:
    markers = []
    for rel in tracked_files(root, scope(root)):
        data = (root / rel).read_bytes()
        if b"\0" in data:
            continue  # binary
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            for match in MARKER.finditer(line):
                markers.append(
                    {
                        "path": rel,
                        "line": number,
                        "word": match.group(1),
                        "issue": match.group(3),
                        "text": line.strip(),
                    }
                )
    return markers


def main(argv: list[str]) -> int:
    root = repo_root()
    markers = find_markers(root)

    if "--list" in argv:
        by_issue: dict[str, list[dict]] = defaultdict(list)
        for marker in markers:
            by_issue[marker["issue"] or "none"].append(marker)
        for issue in sorted(by_issue):
            print("No issue:" if issue == "none" else f"ISSUE-{issue}:")
            for m in by_issue[issue]:
                print(f"  {m['path']}:{m['line']}  {m['text']}")
        if not markers:
            print("No debt markers.")
        return 0

    issues_dir = root / "docs" / "issues"
    known = (
        {hit.group(1) for p in issues_dir.iterdir() if (hit := ISSUE_FILE.match(p.name))}
        if issues_dir.is_dir()
        else set()
    )

    problems = []
    for marker in markers:
        if not marker["issue"]:
            problems.append(f"{marker['path']}:{marker['line']}: {marker['word']} names no issue")
        elif marker["issue"] not in known:
            where, issue = f"{marker['path']}:{marker['line']}", marker["issue"]
            problems.append(f"{where}: ISSUE-{issue} has no docs/issues/{issue}-*.md")

    if problems:
        print("Debt markers must name an issue in docs/issues/:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        print(file=sys.stderr)
        print(
            f"  Write {WORDS[0]}(ISSUE-NNNN): ..., where docs/issues/NNNN-*.md exists.",
            file=sys.stderr,
        )
        print("  python3 scripts/new_doc.py issues <slug>   # files a new one", file=sys.stderr)
        return 1

    print(f"debt markers ok — {len(markers)} found, each naming an issue")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
