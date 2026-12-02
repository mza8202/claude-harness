#!/usr/bin/env python3
"""Enforce the two documentation conventions that otherwise decay by hand.

1. Every markdown file under docs/<folder>/ is NNNN-slug.md, its number unique
   within the folder. README.md is the exception: it is the folder index.
2. Every relative markdown link, and every backticked `docs/....md` path, in the
   repository's markdown resolves to a file that exists.

Run by the pre-commit hook and the ci_local `repo` group. Exits non-zero on the
first category that fails, printing every violation in it. Stdlib only.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# Other checkouts (worktrees) are checked in their own right; the rest is
# tooling or build output.
SKIP_PREFIXES = (".claude/worktrees/", ".venv/", "venv/")
SKIP_PARTS = {"node_modules", "dist", "build", ".git", ".venv", "__pycache__"}

NAME = re.compile(r"^(\d{4})-[a-z0-9]+(-[a-z0-9]+)*\.md$")
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
BACKTICKED_DOC = re.compile(r"`(docs/[A-Za-z0-9_./-]+\.md)`")
EXTERNAL = re.compile(r"^(https?:|mailto:|#)")


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        sys.exit("check_docs: not inside a git repository")
    return Path(out.stdout.strip())


def markdown_files(root: Path) -> list[str]:
    """Tracked plus untracked-but-not-ignored markdown, repo-relative."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        sys.exit(f"check_docs: git ls-files failed: {out.stderr.strip()}")
    files = []
    for rel in sorted(set(filter(None, out.stdout.split("\0")))):
        if rel.startswith(SKIP_PREFIXES) or SKIP_PARTS.intersection(rel.split("/")[:-1]):
            continue
        if (root / rel).is_file():
            files.append(rel)
    return files


def naming_errors(root: Path) -> list[str]:
    errors: list[str] = []
    docs = root / "docs"
    if not docs.is_dir():
        return errors
    for folder in sorted(p for p in docs.iterdir() if p.is_dir()):
        seen: dict[str, str] = {}
        for path in sorted(folder.iterdir()):
            name = path.name
            if not name.endswith(".md") or name == "README.md":
                continue
            match = NAME.match(name)
            if not match:
                errors.append(
                    f"docs/{folder.name}/{name}: not NNNN-slug.md (lowercase, hyphen-separated). "
                    f"Create documents with `python3 scripts/new_doc.py {folder.name} <slug>`."
                )
                continue
            number = match.group(1)
            if number in seen:
                errors.append(
                    f"docs/{folder.name}/: {seen[number]} and {name} share the number {number}."
                )
            seen[number] = name
    return errors


def link_errors(root: Path) -> list[str]:
    errors: list[str] = []
    for rel in markdown_files(root):
        path = root / rel
        text = path.read_text(encoding="utf-8", errors="replace")
        for target in MD_LINK.findall(text):
            if EXTERNAL.match(target):
                continue
            bare = target.split("#", 1)[0]
            if not bare:
                continue
            resolved = (root / bare.lstrip("/")) if bare.startswith("/") else (path.parent / bare)
            if not resolved.exists():
                errors.append(f"{rel}: link -> {target}")
        for doc in BACKTICKED_DOC.findall(text):
            if not (root / doc).exists():
                errors.append(f"{rel}: path -> {doc}")
    return errors


def main() -> int:
    root = repo_root()
    errors = naming_errors(root)
    if errors:
        print("Documentation naming:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1

    errors = link_errors(root)
    if errors:
        print("Broken references:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1

    print("docs ok — naming and references check out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
