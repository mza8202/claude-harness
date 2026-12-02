#!/usr/bin/env python3
"""Allocate the next sequential filename under docs/<folder>/ and create the file.

    python3 scripts/new_doc.py plans catalog-caching
    -> docs/plans/0017-catalog-caching.md

Every markdown file under docs/ is named NNNN-slug.md so the number carries the
order things were written. README.md is the exception: GitHub renders it as the
folder index, so it stays unnumbered. The folder must be one of harness.toml's
[docs] folders. Stdlib only.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

DEFAULT_FOLDERS = ["architecture", "plans", "issues", "runbooks"]

# The issue skeleton. Status/Priority/Type/Area on one line so a grep finds them.
ISSUE_BODY = """
**Status:** open · **Priority:** P? · **Type:** ? · **Area:** ?

<!--
Status:   open | deferred | closed
Priority: P0 (production down) | P1 (this week) | P2 (soon) | P3 (someday)
Type:     bug | feature | chore | debt
Area:     the part of the codebase it concerns
-->

## The problem or ask

## Evidence

<!-- Log lines, a traceback, an error-tracking link, a commit. -->

## Reproduction

## Expected result

## Reopen when

<!-- Deferred items only: the condition that brings this back. Delete otherwise. -->
"""


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        sys.exit("new_doc: not inside a git repository")
    return Path(out.stdout.strip())


def load_config(root: Path) -> dict:
    path = root / "harness.toml"
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: python3 scripts/new_doc.py <folder> <slug>", file=sys.stderr)
        print("       python3 scripts/new_doc.py plans catalog-caching", file=sys.stderr)
        return 1

    root = repo_root()
    folders = load_config(root).get("docs", {}).get("folders", DEFAULT_FOLDERS)
    folder, slug = argv[0], " ".join(argv[1:]).strip()

    if folder not in folders:
        print(
            f"error: '{folder}' is not a docs folder; one of: {', '.join(folders)}", file=sys.stderr
        )
        print("  (the list is [docs] folders in harness.toml)", file=sys.stderr)
        return 1

    kebab = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")
    if not kebab:
        print(f'error: "{slug}" has no usable characters for a filename', file=sys.stderr)
        return 1

    directory = root / "docs" / folder
    directory.mkdir(parents=True, exist_ok=True)

    # Highest existing number wins, so a deleted file never gets its number
    # reused and the sequence stays monotonic.
    highest = max(
        (int(m.group(1)) for p in directory.iterdir() if (m := re.match(r"^(\d{4})-", p.name))),
        default=0,
    )
    target = directory / f"{highest + 1:04d}-{kebab}.md"
    if target.exists():
        print(f"error: {target.relative_to(root)} already exists", file=sys.stderr)
        return 1

    title = kebab.replace("-", " ")
    title = title[:1].upper() + title[1:]
    target.write_text(f"# {title}\n" + (ISSUE_BODY if folder == "issues" else ""), encoding="utf-8")
    print(target.relative_to(root))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
