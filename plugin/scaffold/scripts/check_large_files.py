#!/usr/bin/env python3
"""Refuse any file over the size limit from entering the repository.

A blob committed once stays in every clone for good, so recordings, datasets
and build output belong in object storage or .gitignore.

    python3 scripts/check_large_files.py --staged   # the pre-commit hook: the staged blobs
    python3 scripts/check_large_files.py            # every tracked file on disk

The limit is harness.toml's [large_files] max_kb (default 500, in units of
1000 bytes). [large_files] exempt lists repo-relative paths or bare file names
(uv.lock by default) that may exceed it. Stdlib only.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

DEFAULT_MAX_KB = 500
DEFAULT_EXEMPT = ["uv.lock"]


def git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        print(
            f"check_large_files: git {' '.join(args)} failed: {out.stderr.strip()}", file=sys.stderr
        )
        sys.exit(2)
    return out.stdout


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        sys.exit("check_large_files: not inside a git repository")
    return Path(out.stdout.strip())


def load_config(root: Path) -> tuple[int, set[str]]:
    section: dict = {}
    path = root / "harness.toml"
    if path.is_file():
        with path.open("rb") as fh:
            section = tomllib.load(fh).get("large_files", {})
    return int(section.get("max_kb", DEFAULT_MAX_KB)), set(section.get("exempt", DEFAULT_EXEMPT))


def staged_sizes(root: Path) -> list[tuple[str, int]]:
    names = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=ACMR")
    paths = [p for p in names.split("\0") if p]
    return [(p, int(git(root, "cat-file", "-s", f":{p}").strip())) for p in paths]


def tracked_sizes(root: Path) -> list[tuple[str, int]]:
    paths = [p for p in git(root, "ls-files", "-z").split("\0") if p]
    return [(p, (root / p).stat().st_size) for p in paths if (root / p).is_file()]


def main(argv: list[str]) -> int:
    root = repo_root()
    max_kb, exempt = load_config(root)
    limit = max_kb * 1000
    staged = "--staged" in argv

    files = staged_sizes(root) if staged else tracked_sizes(root)
    too_large = [
        (path, size)
        for path, size in files
        if size > limit and path not in exempt and PurePosixPath(path).name not in exempt
    ]

    if too_large:
        print(f"Files over the {max_kb} KB limit ({limit} bytes):", file=sys.stderr)
        for path, size in too_large:
            print(f"  {path}  {size // 1000} KB ({size} bytes)", file=sys.stderr)
        print(file=sys.stderr)
        print(
            "  Large binaries belong in object storage, generated files in .gitignore.",
            file=sys.stderr,
        )
        print("  A file that genuinely has to be in git goes in harness.toml's", file=sys.stderr)
        print("  [large_files] exempt, with its reason, in the same commit.", file=sys.stderr)
        return 1

    kind = "staged " if staged else ""
    print(f"large files ok — {len(files)} {kind}files within {max_kb} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
