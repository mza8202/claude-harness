#!/usr/bin/env python3
"""Copy the harness scaffold into a target git repository.

    python3 scaffold.py <target-repo> [--force] [--no-workflow] [--dry-run]

- Copies every file under scaffold/ to the same relative path in the target,
  keeping exec bits. An existing file is never overwritten unless --force; the
  skipped ones are reported.
- --no-workflow leaves out .github/ (the optional GitHub Actions workflow).
- Appends `logs/`, `.claude/worktrees/` and the Python cache dirs to the target's .gitignore
  if missing (a cache file in the tree would defeat ci_local's skip proofs).
- Points core.hooksPath at .githooks.
- Prints a summary, then every {{PLACEHOLDER}} left in the scaffolded files, for
  /harness:init to fill in. It does not render placeholders itself.

Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

SCAFFOLD = Path(__file__).resolve().parent / "scaffold"
GITIGNORE_LINES = [
    "logs/",
    ".claude/worktrees/",
    "__pycache__/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".venv/",
]
PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def scaffold_files(no_workflow: bool) -> list[Path]:
    files = []
    for path in sorted(SCAFFOLD.rglob("*")):
        rel = path.relative_to(SCAFFOLD)
        if not path.is_file() or SKIP_PARTS.intersection(rel.parts):
            continue
        if no_workflow and rel.parts[0] == ".github":
            continue
        files.append(rel)
    return files


def git_toplevel(target: Path) -> Path | None:
    out = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    return Path(out.stdout.strip()) if out.returncode == 0 else None


def missing_gitignore_lines(gitignore: Path) -> list[str]:
    existing = set()
    if gitignore.is_file():
        existing = {line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines()}
    return [line for line in GITIGNORE_LINES if line not in existing and f"/{line}" not in existing]


def append_gitignore(gitignore: Path, lines: list[str]) -> None:
    text = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += "\n# claude-harness\n" if text else "# claude-harness\n"
    gitignore.write_text(text + "".join(f"{line}\n" for line in lines), encoding="utf-8")


def find_placeholders(files: dict[Path, Path]) -> dict[str, list[str]]:
    """Placeholder tokens in each file, keyed by token; `files` maps rel path -> file to read."""
    found: dict[str, list[str]] = defaultdict(list)
    for rel, path in files.items():
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for token in sorted(set(PLACEHOLDER.findall(text))):
            found[token].append(rel.as_posix())
    return dict(sorted(found.items()))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Copy the harness scaffold into a git repo.")
    parser.add_argument("target", type=Path, help="root of the target git repository")
    parser.add_argument("--force", action="store_true", help="overwrite files that already exist")
    parser.add_argument("--no-workflow", action="store_true", help="leave out .github/")
    parser.add_argument("--dry-run", action="store_true", help="report, change nothing")
    args = parser.parse_args(argv)

    target = args.target.resolve()
    top = git_toplevel(target) if target.is_dir() else None
    if top is None:
        print(f"scaffold: {target} is not a git repository (run `git init` first)", file=sys.stderr)
        return 1
    if top.resolve() != target:
        print(f"scaffold: {target} is inside {top}; pass the repository root", file=sys.stderr)
        return 1

    verb = "would copy" if args.dry_run else "copied"
    files = scaffold_files(args.no_workflow)
    copied: list[Path] = []
    overwritten: list[Path] = []
    skipped: list[Path] = []
    for rel in files:
        dest = target / rel
        if dest.exists() and not args.force:
            skipped.append(rel)
            continue
        (overwritten if dest.exists() else copied).append(rel)
        if not args.dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SCAFFOLD / rel, dest)  # copy2 keeps the mode, so exec bits survive

    gitignore = target / ".gitignore"
    ignore_lines = missing_gitignore_lines(gitignore)
    if ignore_lines and not args.dry_run:
        append_gitignore(gitignore, ignore_lines)

    if not args.dry_run:
        subprocess.run(
            ["git", "-C", str(target), "config", "core.hooksPath", ".githooks"], check=True
        )

    print(f"scaffold → {target}{' (dry run)' if args.dry_run else ''}")
    print(f"  {verb} {len(copied)} new file(s)")
    for rel in copied:
        print(f"    + {rel.as_posix()}")
    if overwritten:
        print(
            f"  {'would overwrite' if args.dry_run else 'overwrote'} {len(overwritten)} (--force)"
        )
        for rel in overwritten:
            print(f"    ! {rel.as_posix()}")
    if skipped:
        print(f"  skipped {len(skipped)} existing file(s) (pass --force to overwrite)")
        for rel in skipped:
            print(f"    = {rel.as_posix()}")
    if ignore_lines:
        added = "would append" if args.dry_run else "appended"
        print(f"  .gitignore: {added} {', '.join(ignore_lines)}")
    hooks = "would set" if args.dry_run else "set"
    print(f"  git config core.hooksPath .githooks ({hooks})")

    # What the target holds after this run: in a dry run, the copies are still in scaffold/.
    after = {rel: target / rel for rel in files}
    if args.dry_run:
        after.update({rel: SCAFFOLD / rel for rel in copied + overwritten})
    placeholders = find_placeholders(after)
    if placeholders:
        print("\nPlaceholders left to fill:")
        for token, where in placeholders.items():
            print(f"  {{{{{token}}}}}  {', '.join(where)}")
    else:
        print("\nNo placeholders left.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
