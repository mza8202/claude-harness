#!/usr/bin/env python3
"""PreToolUse hook on ExitPlanMode: a plan is grilled before it is presented.

Blocks the first attempt to leave plan mode when the ``grilling`` skill has
not run this session, and tells Claude to run it. It blocks at most ONCE per
session (a marker file in the temp dir), so it can never deadlock a session.
The user can also opt out in plain language ("skip the grilling").

The transcript is walked as structured JSONL events, never grepped as text:
file contents and command output land in it as tool results, and matching on
them would let any file that mentions grilling switch the gate off. Only an
assistant ``tool_use`` of the Skill tool counts as grilling, and only text the
user typed counts as an opt-out.

Any failure here allows the call.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True  # no __pycache__ in the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _common import hook_enabled, load_config, read_payload, repo_root, run_fail_open  # noqa: E402

GRILL_SKILLS = {"grilling", "grill-me"}
OPT_OUT = re.compile(r"\b(skip|no|without|don'?t|do not)\b[^.\"\n]{0,24}\bgrill", re.IGNORECASE)

MESSAGE = """This plan has not been grilled yet.

Before calling ExitPlanMode, invoke the `harness:grilling` skill and work the
design tree with the user: ask the whole unblocked frontier in one round, each
question with your recommended answer, and wait for the answers before the
next round. Look facts up yourself rather than asking for anything you could
find in the codebase.

Then fold what you learned into the plan and call ExitPlanMode again.

If the user has said they want to skip this, say so and call ExitPlanMode
again: this gate only fires once per session and will not block you twice.
"""


def scan(lines: list[str]) -> tuple[bool, bool]:
    """(grilled, opted_out) from transcript JSONL lines."""
    grilled = opted_out = False
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        inner = event.get("message")
        message: dict[str, Any] = inner if isinstance(inner, dict) else event
        role = message.get("role") or event.get("type")
        content = message.get("content")

        if role == "assistant" and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") != "tool_use" or block.get("name") != "Skill":
                    continue
                skill = (block.get("input") or {}).get("skill")
                if isinstance(skill, str) and skill.split(":")[-1] in GRILL_SKILLS:
                    grilled = True

        if role == "user":
            # A tool_result is a user-role message carrying file contents, not
            # something the user said. Only plain text counts as their words.
            if isinstance(content, str):
                opted_out |= bool(OPT_OUT.search(content))
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        opted_out |= bool(OPT_OUT.search(str(block.get("text") or "")))
    return grilled, opted_out


def main() -> None:
    payload = read_payload()
    transcript = payload.get("transcript_path")
    session = payload.get("session_id")
    if not transcript or not session or not os.path.isfile(transcript):
        return
    config = load_config(repo_root(payload.get("cwd") or os.getcwd()))
    if config is None or not hook_enabled(config, "grill_gate"):
        return

    key = re.sub(r"[^\w-]", "", str(session))
    marker = Path(tempfile.gettempdir()) / f"harness-grill-gate-{key}"
    if marker.exists():
        return  # we have had our say this session

    with open(transcript, encoding="utf-8", errors="replace") as fh:
        grilled, opted_out = scan(fh.read().split("\n"))
    if grilled or opted_out:
        return

    # If the marker cannot be written we might block twice: this raises, and
    # the fail-open wrapper allows instead.
    marker.write_text(datetime.now(UTC).isoformat())
    sys.stderr.write(MESSAGE)
    sys.exit(2)


if __name__ == "__main__":
    run_fail_open(main)
