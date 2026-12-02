#!/usr/bin/env python3
"""PreToolUse hook on Bash: releases, merges, deploys and pushes to main ask first.

Anything that changes production or a protected branch asks the user, whatever
the permission mode and whatever the allow-list says: a push that lands on a
protected branch or rewrites history (force, delete, mirror, all, prune), a
pull-request merge, a GitHub release, a ``git merge`` while on a protected
branch, and any command starting with one of ``[release_guard].deploy_patterns``.

Prefix rules in settings.json cannot do this alone: ``git push origin HEAD:main``,
``git push origin +x:refs/heads/main`` and a bare ``git push`` on a branch whose
upstream is origin/main all reach main and share no prefix, so this parses the
command. Keep matching ``ask`` rules in settings.json as a backstop anyway.

The decision is "ask", never "deny": the user can always approve. If the
command cannot be parsed it asks when a guarded word appears, and allows
otherwise: a prompt too many costs a click, a missed deploy does not.

``python3 release_guard.py --self-test`` runs its cases.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

sys.dont_write_bytecode = True  # no __pycache__ in the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _common import (  # noqa: E402
    DEFAULTS,
    ConfigError,
    emit_decision,
    git,
    hook_enabled,
    load_config,
    read_payload,
    repo_root,
)

GUARDED_WORDS = re.compile(r"push|deploy|merge|release")

PUSH_VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
REDIRECT = re.compile(r"^\d*(?:>>?|<<?<?|>&|<&|&>>?|>\|)(.*)$")


@dataclass
class GitState:
    """How the guard asks git about a directory; swapped for fakes in the self-test."""

    push_target: Callable[[str | None], str | None]
    """Where a bare ``git push`` from the directory lands, as a branch name, or None."""
    head: Callable[[str | None], str | None]
    """The branch checked out in the directory, or None (detached, unknown)."""


# ---------------------------------------------------------------- parsing


def _substitution_end(command: str, i: int) -> int:
    """Index of the character closing the substitution that starts at ``i``.

    ``i`` points at a backtick or at the ``$`` of ``$(``. Raises ValueError
    when it is never closed.
    """
    n = len(command)
    if command[i] == "`":
        j = i + 1
        while j < n:
            if command[j] == "\\":
                j += 2
                continue
            if command[j] == "`":
                return j
            j += 1
        raise ValueError("unclosed backtick")
    depth, quote, j = 1, None, i + 2
    while j < n:
        c = command[j]
        if c == "\\" and quote != "'":
            j += 2
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    raise ValueError("unclosed $(")


def segments(command: str) -> list[str]:
    """Split at ``&& || ; | &``, newlines, parentheses and backticks outside quotes.

    ``$(...)`` and backtick substitutions inside double quotes are split out as
    segments of their own; single-quoted text is never looked into.
    """
    out: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i, n = 0, len(command)

    def cut() -> None:
        s = "".join(buf).strip()
        if s:
            out.append(s)
        buf.clear()

    while i < n:
        c = command[i]
        if quote == '"' and (c == "`" or command.startswith("$(", i)):
            # Command substitution still runs inside double quotes: check its
            # body as commands of its own, and leave a placeholder behind.
            end = _substitution_end(command, i)
            body = command[i + 1 : end] if c == "`" else command[i + 2 : end]
            out.extend(segments(body))
            buf.append("_")
            i = end + 1
            continue
        if quote:
            buf.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                buf.append(command[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            if command[i + 1] == "\n":  # line continuation
                buf.append(" ")
            else:
                buf.append(command[i : i + 2])
            i += 2
            continue
        if c in "'\"":
            quote = c
            buf.append(c)
            i += 1
            continue
        if c in ";\n()`{}" or (c == "|"):
            if c == "|" and i + 1 < n and command[i + 1] == "|":
                i += 1
            elif c == "|" and buf and buf[-1].endswith(">"):  # `>|` clobber redirect
                buf.append(c)
                i += 1
                continue
            cut()
            i += 1
            continue
        if c == "&":
            prev = command[i - 1] if i else ""
            nxt = command[i + 1] if i + 1 < n else ""
            if nxt == "&":
                cut()
                i += 2
                continue
            if prev in "<>" or nxt == ">":  # 2>&1, &>file
                buf.append(c)
                i += 1
                continue
            cut()
            i += 1
            continue
        buf.append(c)
        i += 1
    if quote:
        raise ValueError("unbalanced quote")
    cut()
    return out


def words_of(segment: str) -> list[str]:
    """shlex tokens with redirections removed."""
    out: list[str] = []
    toks = shlex.split(segment, comments=True)
    i = 0
    while i < len(toks):
        m = REDIRECT.match(toks[i])
        if m:
            i += 1 if m.group(1) else 2  # `>file` vs `> file`
            continue
        out.append(toks[i])
        i += 1
    return out


def strip_prefixes(words: list[str]) -> list[str]:
    """Drop ``VAR=val``, env, command, sudo-ish, timeout, nice and rtk prefixes."""
    i = 0
    n = len(words)
    while i < n:
        w = words[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            i += 1
        elif w in {"command", "builtin", "exec", "nohup", "time", "rtk", "noglob"}:
            i += 1
            while i < n and words[i].startswith("-") and w in {"command", "exec", "time"}:
                i += 1
        elif w == "env":
            i += 1
            while i < n and words[i].startswith("-"):
                i += 2 if words[i] in {"-u", "--unset", "-C", "--chdir", "-S"} else 1
        elif w in {"sudo", "doas"}:
            i += 1
            while i < n and words[i].startswith("-"):
                i += 2 if words[i] in {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t"} else 1
        elif w == "nice":
            i += 1
            while i < n and words[i].startswith("-"):
                i += 2 if words[i] == "-n" else 1
        elif w == "timeout":
            i += 1
            while i < n and words[i].startswith("-"):
                i += 2 if words[i] in {"-s", "--signal", "-k", "--kill-after"} else 1
            i += 1  # the duration
        else:
            break
    return words[i:]


def resolve_dir(base: str | None, target: str) -> str | None:
    if target == "-" or base is None and not os.path.isabs(os.path.expanduser(target)):
        return None
    target = os.path.expanduser(target)
    if "$" in target:
        return None
    return os.path.normpath(os.path.join(base or "/", target))


# ---------------------------------------------------------------- verdicts


def push_verdict(
    args: list[str], target: Callable[[], str | None], protected: set[str]
) -> str | None:
    """Why a ``git push`` (its arguments after ``push``) needs the user, or None."""
    positionals: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positionals.extend(args[i + 1 :])
            break
        if a in PUSH_VALUE_OPTIONS:
            i += 2
            continue
        if re.match(r"^--(?:force|force-with-lease)(?:=|$)", a):
            return "force-pushes"
        if a in {"--mirror", "--all", "--delete", "--prune"}:
            return f"pushes with {a}"
        if re.match(r"^-[A-Za-z]+$", a) and re.search(r"[fd]", a[1:]):
            return f"pushes with {a} (force or delete)"
        if not a.startswith("-"):
            positionals.append(a)
        i += 1

    refspecs = positionals[1:]
    if not refspecs:
        dst = target()
        if dst is None:
            return "pushes, and where it would land could not be determined"
        return f"pushes to {dst}" if dst in protected else None
    for spec in refspecs:
        if spec.startswith("+"):
            return f"force-pushes {spec}"
        if spec.startswith(":"):
            return f"deletes the remote ref {spec[1:]}"
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        dst = dst.removeprefix("refs/heads/")
        if dst in {"HEAD", "@"}:
            resolved = target()
            if resolved is None:
                return "pushes HEAD, and where it would land could not be determined"
            dst = resolved
        if dst in protected:
            return f"pushes to {dst}"
    return None


def git_verdict(
    words: list[str], cwd: str | None, protected: set[str], state: GitState
) -> str | None:
    i = 1
    git_dir = cwd
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C":
            git_dir = resolve_dir(git_dir, words[i + 1] if i + 1 < len(words) else ".")
            i += 2
        elif words[i] in GIT_VALUE_OPTIONS:
            i += 2
        else:
            i += 1
    if i >= len(words):
        return None
    sub, rest = words[i], words[i + 1 :]
    if sub == "push":
        return push_verdict(rest, lambda: state.push_target(git_dir), protected)
    if sub == "merge" and not ({"--abort", "--quit", "--continue"} & set(rest)):
        head = state.head(git_dir)
        if head in protected:
            return f"merges into {head}"
    return None


def gh_verdict(words: list[str]) -> str | None:
    args = [w for w in words[1:] if not w.startswith("-")]
    if args[:2] == ["pr", "merge"]:
        return "merges a pull request"
    if (
        args[:1] == ["release"]
        and len(args) > 1
        and args[1] in {"create", "delete", "edit", "upload"}
    ):
        return "changes a GitHub release"
    if args[:1] == ["api"] and any(
        re.search(r"/pulls/\d+/merge\b|/merges\b|git/refs/heads/", w) for w in words
    ):
        return "merges or moves a branch through the GitHub API"
    return None


def deploy_patterns(config: dict[str, Any]) -> list[list[str]]:
    out = []
    for p in config.get("release_guard", {}).get("deploy_patterns") or []:
        if not isinstance(p, str) or "{{" in p:
            continue
        try:
            toks = shlex.split(p)
        except ValueError:
            continue
        if toks:
            out.append(toks)
    return out


def verdict(
    command: str,
    cwd: str | None,
    config: dict[str, Any] | None = None,
    state: GitState | None = None,
    _depth: int = 0,
) -> str | None:
    """Why ``command`` needs the user's approval, or None when it does not.

    Raises ValueError when the command cannot be tokenized.
    """
    config = config or DEFAULTS
    protected = set(config.get("release_guard", {}).get("protected_branches") or [])
    state = state or real_git(protected)
    patterns = deploy_patterns(config)
    d = cwd
    for segment in segments(command):
        words = strip_prefixes(words_of(segment))
        if not words:
            continue
        cmd = os.path.basename(words[0])
        if cmd in {"cd", "pushd"}:
            d = resolve_dir(d, words[1]) if len(words) > 1 else None
            continue
        for pat in patterns:
            if words[: len(pat)] == pat:
                return f"matches the deploy pattern `{' '.join(pat)}`"
        if _depth < 3 and cmd in SHELLS and "-c" in words[1:-1]:
            why = verdict(words[words.index("-c", 1) + 1], d, config, state, _depth + 1)
        elif _depth < 3 and cmd == "eval" and len(words) > 1:
            why = verdict(" ".join(words[1:]), d, config, state, _depth + 1)
        elif cmd == "git":
            why = git_verdict(words, d, protected, state)
        elif cmd == "gh":
            why = gh_verdict(words)
        else:
            why = None
        if why:
            return why
    return None


# ---------------------------------------------------------------- real git


def real_git(protected: set[str]) -> GitState:
    """A GitState that asks the real git."""

    def head(d: str | None) -> str | None:
        return git(d, "symbolic-ref", "--quiet", "--short", "HEAD") if d else None

    def push_target(d: str | None) -> str | None:
        """Where a bare push from ``d`` lands: a protected push/upstream ref, else HEAD."""
        branch = head(d)
        if not branch or d is None:
            return None
        # A branch made with `git worktree add -b x ... origin/main` tracks
        # origin/main. Whether a bare push then reaches main depends on
        # push.default, so either ref naming a protected branch counts.
        for ref in ("@{push}", "@{upstream}"):
            full = git(d, "rev-parse", "--symbolic-full-name", ref)
            if full:
                remote = re.sub(r"^refs/remotes/[^/]+/", "", full).removeprefix("refs/heads/")
                if remote in protected:
                    return remote
        return branch

    return GitState(push_target=push_target, head=head)


# ---------------------------------------------------------------- self-test


def _const(value: str | None) -> Callable[[str | None], str | None]:
    """A git lookup that ignores its directory and answers ``value``."""

    def lookup(_d: str | None) -> str | None:
        return value

    return lookup


def self_test() -> int:
    config = {
        "release_guard": {
            "protected_branches": ["main", "master"],
            "deploy_patterns": [
                "uv run scripts/deploy.py",
                "make deploy",
                "{{DEPLOY_COMMAND}}",
            ],
        }
    }
    # (command, bare-push target, current branch, expect ask)
    cases: list[tuple[str, str | None, str | None, bool]] = [
        ("git push -u origin feature-x", "feature-x", "feature-x", False),
        ("git push origin feature-x", "feature-x", "x", False),
        ("rtk git push origin worktree-a:worktree-a", "x", "x", False),
        ("git push origin main", "x", "x", True),
        ("git push origin master", "x", "x", True),
        ("git push origin HEAD:main", "x", "x", True),
        ("git push origin x:refs/heads/main", "x", "x", True),
        ("git push origin refs/heads/main", "x", "x", True),
        ("git push origin +feature-x", "x", "x", True),
        ("git push origin +main", "x", "x", True),
        ("git push --force origin feature-x", "x", "x", True),
        ("git push --force-with-lease origin feature-x", "x", "x", True),
        ("git push --force-with-lease=feature-x origin feature-x", "x", "x", True),
        ("git push -f origin feature-x", "x", "x", True),
        ("git push -uf origin feature-x", "x", "x", True),
        ("git push origin :old-branch", "x", "x", True),
        ("git push origin :main", "x", "x", True),
        ("git push origin --delete old-branch", "x", "x", True),
        ("git push -d origin old-branch", "x", "x", True),
        ("git push --mirror origin", "x", "x", True),
        ("git push --all origin", "x", "x", True),
        ("git push", "main", "x", True),
        ("git push", "feature-x", "x", False),
        ("git push origin", "main", "x", True),
        ("git push origin HEAD", "main", "x", True),
        ("git push origin HEAD", "feature-x", "x", False),
        ("git push", None, "x", True),
        ("git push -o ci.skip origin feature-x", "x", "x", False),
        ("git -C ../other push origin master", "x", "x", True),
        ("cd /tmp && git push", "main", "x", True),
        ("cd /tmp; git push origin feature-x", "main", "x", False),
        ("git -c push.default=current push origin feature-x", "x", "x", False),
        ("GIT_TRACE=1 git push origin main", "x", "x", True),
        ("env GIT_TRACE=1 git push origin main", "x", "x", True),
        ("command git push origin main", "x", "x", True),
        ("sudo -u bob git push origin main", "x", "x", True),
        ("timeout 30 git push origin main", "x", "x", True),
        ("git status && git push origin main", "x", "x", True),
        ("make lint || git push origin main", "x", "x", True),
        ("echo hi | git push origin main", "x", "x", True),
        ("sleep 1 & git push origin main", "x", "x", True),
        ("git status\ngit push origin main", "x", "x", True),
        ("git push origin main 2>&1 | tail -5", "x", "x", True),
        ("git push origin feature-x 2>&1 | tail -5", "x", "x", False),
        ("(cd sub && git push origin main)", "x", "x", True),
        ("bash -c 'git push origin main'", "x", "x", True),
        ('sh -c "git push origin HEAD:master"', "x", "x", True),
        ("eval git push origin main", "x", "x", True),
        ("echo $(git push origin main)", "x", "x", True),
        ('echo "$(git push origin main)"', "x", "x", True),
        ('echo "result: $(cd sub && git push origin main) done"', "x", "x", True),
        ('x="`gh pr merge 1`"', "x", "x", True),
        ('echo "$(echo "nested $(git push origin HEAD:main)")"', "x", "x", True),
        ("echo '$(git push origin main)'", "x", "x", False),
        ("echo '`gh pr merge 1`'", "x", "x", False),
        ('echo "$(git status) is clean"', "x", "x", False),
        ("git commit -m 'git push origin main && deploy'", "x", "x", False),
        ('echo "push to main; merge later"', "x", "x", False),
        ("git log --grep 'push origin main'", "x", "x", False),
        ("gh pr merge 159 --squash", "x", "x", True),
        ("gh pr create --draft --title t --body b", "x", "x", False),
        ("gh pr view 159", "x", "x", False),
        ("gh release create v1", "x", "x", True),
        ("gh release view v1", "x", "x", False),
        ("gh api repos/o/r/pulls/159/merge -X PUT", "x", "x", True),
        ("gh api repos/o/r/commits/abc", "x", "x", False),
        ("git merge feature-x", "x", "main", True),
        ("git merge feature-x", "x", "feature-y", False),
        ("git merge --abort", "x", "main", False),
        ("git fetch origin && git merge origin/main", "x", "feature-x", False),
        ("uv run scripts/deploy.py", "x", "x", True),
        ("uv run scripts/deploy.py --env prod", "x", "x", True),
        ("FOO=1 uv run scripts/deploy.py", "x", "x", True),
        ("make deploy", "x", "x", True),
        ("make deploy-docs", "x", "x", False),
        ("uv run scripts/ci_local.py", "x", "x", False),
        ("{{DEPLOY_COMMAND}}", "x", "x", False),
        ("uv run pytest -q && uv run ruff check .", "x", "x", False),
        ("git status && git log --oneline -3", "x", "x", False),
        ("git pull origin main", "x", "main", False),
    ]

    failed = 0
    for command, target, head, expected in cases:
        state = GitState(push_target=_const(target), head=_const(head))
        try:
            got = verdict(command, "/repo", config, state) is not None
        except ValueError as exc:
            got = None
            print(f"FAIL: {command!r} raised {exc}", file=sys.stderr)
        if got != expected:
            failed += 1
            print(
                f"FAIL: {command!r} (bare push -> {target}, on {head}) "
                f"ask={got}, expected {expected}",
                file=sys.stderr,
            )

    # Unparseable commands: ask only when a guarded word appears.
    for command, expected in [
        ("git push origin 'main", True),
        ("echo 'unclosed", False),
        ('echo "$(git push origin main"', True),
    ]:
        got = decide(command, "/repo", config) is not None
        if got != expected:
            failed += 1
            print(f"FAIL: unparseable {command!r} ask={got}, expected {expected}", file=sys.stderr)
    total = len(cases) + 3

    if failed:
        print(f"release_guard self-test: {failed} of {total} failed", file=sys.stderr)
        return 1
    print(f"release_guard self-test: {total} cases pass")
    return 0


# ---------------------------------------------------------------- hook


def decide(command: str, cwd: str | None, config: dict[str, Any]) -> str | None:
    """verdict(), with any internal error turned into "ask if a guarded word appears"."""
    try:
        return verdict(command, cwd, config)
    except Exception:  # noqa: BLE001 - never let a parse error wave a release through
        words = GUARDED_WORDS.search(command) or any(
            " ".join(p) in command for p in deploy_patterns(config)
        )
        return "could not be checked by the release guard" if words else None


def main() -> None:
    payload = read_payload()
    command = (payload.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or not command.strip():
        return
    cwd = payload.get("cwd") or os.getcwd()
    try:
        config = load_config(repo_root(cwd))
    except ConfigError:
        config = DEFAULTS  # a broken harness.toml must not switch the guard off
    if config is None or not hook_enabled(config, "release_guard"):
        return
    why = decide(command, cwd, config)
    if why:
        emit_decision(
            "ask",
            f"This command {why}. Deploys, releases, merges and pushes to a protected "
            "branch always need the user's approval (harness release guard).",
        )


if __name__ == "__main__":
    if "--self-test" in sys.argv[1:]:
        sys.exit(self_test())
    try:
        main()
    except Exception:  # noqa: BLE001 - fail open on anything outside the parser
        pass
    sys.exit(0)
