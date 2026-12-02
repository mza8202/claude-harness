#!/usr/bin/env python3
"""PostToolUse hook on Edit|Write|MultiEdit|NotebookEdit: format the edited file.

For a file inside the repository that matches ``[hooks].format_globs`` in
harness.toml, runs each ``[hooks].format_cmds`` entry with ``{file}`` replaced
by the file's path, from the repository root. A command whose binary is not
installed is skipped. Always exits 0 silently: a formatter problem must never
fail the edit.
"""

from __future__ import annotations

import fnmatch
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _common import hook_enabled, load_config, read_payload, repo_root, run_fail_open  # noqa: E402

TIMEOUT_S = 20


def matches(rel: str, globs: list[str]) -> bool:
    name = os.path.basename(rel)
    return any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g) for g in globs)


def resolve_binary(arg0: str, root: Path) -> str | None:
    if os.sep in arg0 or "/" in arg0:
        candidate = arg0 if os.path.isabs(arg0) else str(root / arg0)
        return candidate if os.access(candidate, os.X_OK) else None
    return shutil.which(arg0)


def main() -> None:
    payload = read_payload()
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(target, str) or not target:
        return
    base = payload.get("cwd") or os.getcwd()
    file = Path(os.path.normpath(os.path.join(base, os.path.expanduser(target))))
    if not file.is_file():
        return  # removed or renamed away

    root = repo_root(file.parent)
    if root is None:
        return
    config = load_config(root)
    if config is None or not hook_enabled(config, "format_on_edit"):
        return
    try:
        rel = file.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return  # outside the repository

    hooks = config["hooks"]
    if not matches(rel, list(hooks.get("format_globs") or [])):
        return
    for cmd in hooks.get("format_cmds") or []:
        try:
            argv = [tok.replace("{file}", str(file)) for tok in shlex.split(str(cmd))]
        except ValueError:
            continue
        if not argv:
            continue
        binary = resolve_binary(argv[0], root)
        if binary is None:
            continue
        try:
            subprocess.run(
                [binary, *argv[1:]],
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue  # unformattable mid-edit, or too slow: leave it alone


if __name__ == "__main__":
    run_fail_open(main)
