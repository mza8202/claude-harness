#!/usr/bin/env python3
"""PreToolUse hook on Edit|Write|MultiEdit|NotebookEdit: keep edits off the main checkout.

Several sessions may work in one repository at once. A session that edits the
main checkout while it is on the main branch writes into files another session
may be editing there. This denies such an edit and tells Claude to move into a
worktree on its own branch first (EnterWorktree), then redo it. In a cloud
session (CLAUDE_CODE_REMOTE=true) it says ``git switch -c`` instead.

Allowed: anything outside a git work tree, a linked worktree, a checkout on
another branch, a gitignored path, a repo without harness.toml (or with
``[hooks].worktree_gate = false``), or any edit when CLAUDE_ALLOW_MAIN_EDITS=1.
Any failure here allows the call.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _common import (  # noqa: E402
    emit_decision,
    existing_dir,
    git,
    hook_enabled,
    load_config,
    read_payload,
    run_fail_open,
)


def reason(relative: str, checkout: str, branch: str, cloud: bool) -> str:
    if cloud:
        remedy = [
            f"{relative} is in this cloud session's checkout ({checkout}), which is on `{branch}`.",
            f"Work never lands on `{branch}` directly.",
            "",
            "Run `git switch -c claude/<task>` with a short kebab-case name for this",
            "task, then redo this edit, and say in one line that you moved the work to",
            "that branch.",
        ]
    else:
        remedy = [
            f"{relative} is in the main checkout ({checkout}), which is on `{branch}`.",
            "Other sessions may be editing it, so this session must not.",
            "",
            "Call EnterWorktree now with a short kebab-case `name` for this task: it",
            "creates .claude/worktrees/<name> on a new branch and moves the session",
            "there. Then redo this edit at the same relative path inside the worktree,",
            "and say in one line that you moved the work to that branch.",
        ]
    return "\n".join(
        [
            *remedy,
            "",
            f"If the user explicitly wants this edit on `{branch}`, they can restart Claude",
            "with CLAUDE_ALLOW_MAIN_EDITS=1.",
        ]
    )


def main() -> None:
    if os.environ.get("CLAUDE_ALLOW_MAIN_EDITS") == "1":
        return
    payload = read_payload()
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(target, str) or not target:
        return
    base = payload.get("cwd") or os.getcwd()
    file = Path(os.path.normpath(os.path.join(base, os.path.expanduser(target))))
    d = existing_dir(file)

    top = git(d, "rev-parse", "--show-toplevel")
    if not top:
        return  # not a work tree, or no git
    config = load_config(Path(top))
    if config is None or not hook_enabled(config, "worktree_gate"):
        return

    git_dir = git(d, "rev-parse", "--path-format=absolute", "--git-dir")
    common = git(d, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not git_dir or not common:
        return
    if os.path.realpath(git_dir) != os.path.realpath(common):
        return  # a linked worktree has its own git dir under the common one

    branch = str(config["harness"].get("main_branch") or "main")
    if git(d, "symbolic-ref", "--quiet", "--short", "HEAD") != branch:
        return  # another branch, or detached HEAD

    # Exit 0 means ignored: logs, .env, build output are not part of a branch.
    if git(d, "check-ignore", "--quiet", "--no-index", str(file)) is not None:
        return

    try:
        relative = os.path.relpath(file, top)
    except ValueError:
        relative = str(file)
    cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
    emit_decision("deny", reason(relative, top, branch, cloud))


if __name__ == "__main__":
    run_fail_open(main)
