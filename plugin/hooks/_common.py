"""Shared helpers for the harness plugin's hooks.

Every hook reads one JSON payload on stdin, finds the repository it concerns,
and does nothing at all unless that repository's root holds a ``harness.toml``
with the hook switched on. Any internal error allows the tool call: a guard
that breaks editing is worse than no guard.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

CONFIG_NAME = "harness.toml"

DEFAULTS: dict[str, Any] = {
    "harness": {"main_branch": "main"},
    "hooks": {
        "worktree_gate": True,
        "grill_gate": True,
        "format_on_edit": True,
        "release_guard": True,
        "format_globs": ["*.py", "*.pyi"],
        "format_cmds": ["ruff format --quiet {file}", "ruff check --fix --quiet {file}"],
    },
    "release_guard": {
        "protected_branches": ["main", "master"],
        "deploy_patterns": [],
    },
}


class ConfigError(Exception):
    """harness.toml exists but cannot be read or parsed."""


def allow() -> NoReturn:
    """Let the tool call through: exit 0 with no output."""
    sys.exit(0)


def read_payload() -> dict[str, Any]:
    """The hook's stdin JSON; an empty dict when it is missing or malformed."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def git(cwd: str | os.PathLike[str], *args: str, timeout: float = 10) -> str | None:
    """``git -C cwd args…`` stripped stdout, or None when git fails or is absent."""
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def existing_dir(path: str | os.PathLike[str]) -> Path:
    """The nearest existing directory at or above ``path`` (a Write target may not exist yet)."""
    p = Path(path)
    if not p.is_dir():
        p = p.parent
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def repo_root(start: str | os.PathLike[str]) -> Path | None:
    """The work tree's top level containing ``start``, or None outside a work tree."""
    top = git(existing_dir(start), "rev-parse", "--show-toplevel")
    return Path(top) if top else None


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(root: Path | None) -> dict[str, Any] | None:
    """The repo's harness.toml over the defaults; None when the repo has none.

    Raises ConfigError when the file exists but is unreadable or invalid TOML.
    """
    if root is None:
        return None
    path = root / CONFIG_NAME
    if not path.is_file():
        return None
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(str(exc)) from exc
    return _merge(DEFAULTS, data)


def hook_enabled(config: dict[str, Any] | None, name: str) -> bool:
    if config is None:
        return False
    return config.get("hooks", {}).get(name, True) is not False


def emit_decision(decision: str, reason: str) -> None:
    """Print a PreToolUse permission decision ("deny" or "ask")."""
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def run_fail_open(main: Callable[[], None]) -> NoReturn:
    """Run ``main``; any exception allows the call silently."""
    try:
        main()
    except Exception:  # noqa: BLE001 - fail open is the contract
        pass
    sys.exit(0)
