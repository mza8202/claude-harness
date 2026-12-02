#!/usr/bin/env python3
"""Add a dependency with `uv add`, restricted to versions old enough to trust.

    python3 scripts/deps_add.py httpx
    python3 scripts/deps_add.py --dev pytest-xdist

Runs `uv add --exclude-newer <now - min_age_days> <args...>`, so uv never
resolves a version uploaded within harness.toml [supply_chain] min_age_days
(default 7). The pre-commit check (check_release_age.py) protects the
repository; this keeps a too-young version from being fetched at all. Exits
with uv's exit code. Stdlib only.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROG = "deps_add"
DEFAULT_MIN_AGE_DAYS = 7


def min_age_days() -> float:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    toml = Path(out.stdout.strip()) / "harness.toml" if out.returncode == 0 else None
    if toml and toml.is_file():
        with toml.open("rb") as fh:
            section = tomllib.load(fh).get("supply_chain", {})
        return float(section.get("min_age_days", DEFAULT_MIN_AGE_DAYS))
    return DEFAULT_MIN_AGE_DAYS


def build_command(args: list[str], now: datetime, days: float) -> list[str]:
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ["uv", "add", "--exclude-newer", cutoff, *args]


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    if any(a == "--exclude-newer" or a.startswith("--exclude-newer=") for a in argv):
        print(f"{PROG}: --exclude-newer is set by this script; drop it", file=sys.stderr)
        return 2
    cmd = build_command(argv, datetime.now(UTC), min_age_days())
    print(f"{PROG}: {shlex.join(cmd)}", flush=True)
    try:
        return subprocess.run(cmd, check=False).returncode
    except FileNotFoundError:
        print(f"{PROG}: uv not found on PATH", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
