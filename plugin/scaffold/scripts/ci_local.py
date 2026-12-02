#!/usr/bin/env python3
"""Run every CI gate locally, skipping the groups a recorded green pass proves.

    python3 scripts/ci_local.py              # the groups the ledger cannot prove
    python3 scripts/ci_local.py --full       # every group
    python3 scripts/ci_local.py --plan       # each group's proof, or why it runs; run nothing
    python3 scripts/ci_local.py --group lint # only the named group(s), still scoped
    python3 scripts/ci_local.py --self-test  # the pure logic, no git needed

Groups come from harness.toml [ci.groups.<name>]: `cmds` (shell strings run in
sequence from the repository root), `paths` (git-style globs, anchored at the
root: `*` stays inside a directory, `**` crosses directories) and `always`.

The content tree is the git tree of the working copy, uncommitted and untracked
(but not ignored) files included, written through a throwaway index. A group is
skipped when the ledger holds a green pass of it that has

  - the same environment fingerprint (python version, uv.lock, harness.toml);
  - an age under [ci] max_age_hours;
  - a commit that is HEAD or an ancestor of HEAD;
  - the identical content tree, or (unless the group is `always`) a tree whose
    diff to this one touches none of the group's paths.

When no full pass (every group green in one run) was recorded within
[ci] full_every_days, everything runs. The ledger lives in
$(git rev-parse --git-common-dir)/harness-ci/, so every worktree shares it, and
a lock there allows one run at a time. Stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROG = "ci_local"
DEFAULT_MAX_AGE_HOURS = 156
DEFAULT_FULL_EVERY_DAYS = 7
DEFAULT_LOG_DIR = "logs/ci"
PRUNE_DAYS = 30
TAIL_LINES = 40
GROUP_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


# --------------------------------------------------------------------- globs


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """A git-style glob, anchored at the repository root, as a regex.

    `**/` matches zero or more directories, a trailing `/**` everything below,
    any other `**` anything at all; `*` and `?` never cross a `/`; `[...]` is a
    character class. A pattern ending in `/` means everything below it.
    """
    if pattern.endswith("/"):
        pattern += "**"
    pattern = pattern.lstrip("/")
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern.startswith("**", i):
                i += 2
                if pattern.startswith("/", i):
                    out.append("(?:.*/)?")
                    i += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = pattern.find("]", i + 2 if pattern.startswith("[!", i) else i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = pattern[i + 1 : j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out) + r"\Z")


def matches_any(path: str, patterns: Iterable[re.Pattern[str]]) -> bool:
    return any(p.match(path) for p in patterns)


# -------------------------------------------------------------------- config


@dataclass
class Group:
    name: str
    cmds: list[str]
    paths: list[str]
    always: bool = False
    regexes: list[re.Pattern[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.regexes = [glob_to_regex(p) for p in self.paths]


@dataclass
class Config:
    groups: dict[str, Group]
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS
    full_every_days: float = DEFAULT_FULL_EVERY_DAYS
    log_dir: str = DEFAULT_LOG_DIR


class Fatal(Exception):
    """A usage, config or environment error: exit 2."""


def parse_config(data: dict) -> Config:
    ci = data.get("ci", {})
    groups: dict[str, Group] = {}
    for name, raw in ci.get("groups", {}).items():
        if not GROUP_NAME.match(name):
            raise Fatal(f"group name {name!r} must match {GROUP_NAME.pattern}")
        cmds, paths = raw.get("cmds", []), raw.get("paths", [])
        if not (isinstance(cmds, list) and all(isinstance(c, str) for c in cmds)) or not cmds:
            raise Fatal(f"[ci.groups.{name}] cmds must be a non-empty list of strings")
        if not (isinstance(paths, list) and all(isinstance(p, str) for p in paths)):
            raise Fatal(f"[ci.groups.{name}] paths must be a list of strings")
        groups[name] = Group(name, cmds, paths, bool(raw.get("always", False)))
    if not groups:
        raise Fatal("harness.toml defines no [ci.groups.<name>]")
    return Config(
        groups=groups,
        max_age_hours=float(ci.get("max_age_hours", DEFAULT_MAX_AGE_HOURS)),
        full_every_days=float(ci.get("full_every_days", DEFAULT_FULL_EVERY_DAYS)),
        log_dir=str(ci.get("log_dir", DEFAULT_LOG_DIR)),
    )


# ----------------------------------------------------------------------- git


def git_try(root: Path, *args: str, env: dict | None = None) -> str | None:
    """stdout of a git command, or None if it failed."""
    out = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, env=env, check=False
    )
    return out.stdout if out.returncode == 0 else None


def git(root: Path, *args: str, env: dict | None = None) -> str:
    """stdout of a git command; a failure is fatal."""
    out = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, env=env, check=False
    )
    if out.returncode != 0:
        raise Fatal(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def repo_root() -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        raise Fatal("not inside a git repository")
    return Path(out.stdout.strip())


def git_path(root: Path, *args: str) -> Path:
    """`git rev-parse` output as an absolute path (relative in a plain checkout)."""
    return (root / git(root, "rev-parse", *args).strip()).resolve()


def head_commit(root: Path) -> str | None:
    out = git_try(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    return out.strip() if out else None


def content_tree(root: Path, work_dir: Path, log_dir: str) -> str:
    """The tree id of the working copy, uncommitted and untracked files included."""
    index = git_path(root, "--git-path", "index")
    work_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="index.", dir=work_dir)
    os.close(fd)
    try:
        if index.is_file():
            shutil.copyfile(index, tmp)
        else:
            os.unlink(tmp)  # git creates a fresh index itself
        env = {**os.environ, "GIT_INDEX_FILE": tmp}
        git(root, "add", "-A", env=env)
        if log_dir.strip("/"):  # a log dir that is tracked or not ignored must not move the tree
            git(root, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", log_dir, env=env)
        return git(root, "write-tree", env=env).strip()
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


# ------------------------------------------------------------------- ledger


def now_utc() -> datetime:
    return datetime.now(UTC)


def parse_time(value: str) -> datetime | None:
    try:
        t = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def fingerprint(root: Path) -> str:
    h = hashlib.sha256()
    h.update(sys.version.encode())
    for name in ("uv.lock", "harness.toml"):
        path = root / name
        h.update(b"\0" + name.encode() + b"\0")
        h.update(path.read_bytes() if path.is_file() else b"<absent>")
    return h.hexdigest()


def load_ledger(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        print(f"[{PROG}] ignoring unreadable ledger {path}: {exc}", file=sys.stderr)
        return []
    entries = data.get("entries", []) if isinstance(data, dict) else []
    return [e for e in entries if isinstance(e, dict)]


def save_ledger(path: Path, entries: list[dict], now: datetime) -> None:
    cutoff = now - timedelta(days=PRUNE_DAYS)
    kept = [e for e in entries if (t := parse_time(e.get("timestamp", ""))) and t >= cutoff]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"version": 1, "entries": kept}, indent=1) + "\n")
    os.replace(tmp, path)


# -------------------------------------------------------------------- proofs


@dataclass
class Context:
    """What a proof is checked against; the git questions are callables for testing."""

    tree: str
    head: str | None
    fingerprint: str
    now: datetime
    max_age: timedelta
    is_ancestor: Callable[[str | None], bool]
    changed_files: Callable[[str], list[str] | None]


@dataclass
class Decision:
    run: bool
    reason: str


def check_entry(group: Group, entry: dict, ctx: Context) -> tuple[bool, str]:
    """Whether one ledger entry proves the group, and why (not)."""
    when = parse_time(entry.get("timestamp", ""))
    if when is None:
        return False, "unreadable timestamp"
    age = ctx.now - when
    if entry.get("fingerprint") != ctx.fingerprint:
        return False, "environment changed (python, uv.lock or harness.toml)"
    if age > ctx.max_age:
        return False, f"last pass {fmt_age(age)} old, over {fmt_age(ctx.max_age)}"
    if not ctx.is_ancestor(entry.get("commit")):
        return False, f"last pass on {short(entry.get('commit'))}, not an ancestor of HEAD"
    where = f"passed {fmt_age(age)} ago on {short(entry.get('commit'))}"
    if entry.get("tree") == ctx.tree:
        return True, f"{where}, identical tree {short(ctx.tree)}"
    if group.always:
        return False, "always-group and the tree changed"
    changed = ctx.changed_files(entry.get("tree", ""))
    if changed is None:
        return False, "cannot diff against the last pass's tree"
    hits = [p for p in changed if matches_any(p, group.regexes)]
    if hits:
        more = f" (+{len(hits) - 1} more)" if len(hits) > 1 else ""
        return False, f"changed since last pass: {hits[0]}{more}"
    return True, f"{where}; {len(changed)} changed file(s), none match its paths"


def decide(group: Group, entries: list[dict], ctx: Context) -> Decision:
    mine = [e for e in entries if e.get("group") == group.name]
    if not mine:
        return Decision(True, "no recorded pass")
    mine.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
    first_reason = None
    for entry in mine:
        ok, reason = check_entry(group, entry, ctx)
        if ok:
            return Decision(False, reason)
        first_reason = first_reason or reason
    return Decision(True, first_reason or "no usable pass")


def full_pass_due(entries: list[dict], now: datetime, every: timedelta) -> bool:
    for e in entries:
        t = parse_time(e.get("timestamp", ""))
        if e.get("full") and t is not None and now - t <= every:
            return False
    return True


def fmt_age(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600
    return f"{hours:.1f}h" if hours < 48 else f"{hours / 24:.1f}d"


def short(sha: str | None) -> str:
    return sha[:10] if sha else "(no commit)"


# ------------------------------------------------------------------- locking


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextlib.contextmanager
def run_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            try:
                pid = int(path.read_text().strip() or "0")
            except (OSError, ValueError):
                pid = 0
            if pid and pid_alive(pid):
                raise Fatal(f"another run (pid {pid}) holds {path}") from None
            with contextlib.suppress(FileNotFoundError):
                path.unlink()  # stale: its owner is gone
            continue
        with os.fdopen(fd, "w") as fh:
            fh.write(str(os.getpid()))
        try:
            yield
        finally:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        return
    raise Fatal(f"could not take the lock {path}")


# ------------------------------------------------------------------- running


class Runner:
    """Runs groups as parallel lanes; the first failure kills every other lane."""

    def __init__(self, root: Path, log_dir: Path, jobs: int):
        self.root, self.log_dir, self.jobs = root, log_dir, jobs
        self.cancel = threading.Event()
        self.procs: dict[str, subprocess.Popen] = {}
        self.lock = threading.Lock()

    def run_group(self, group: Group) -> str:
        log = self.log_dir / f"{group.name}.log"
        with log.open("wb", buffering=0) as fh:
            for cmd in group.cmds:
                if self.cancel.is_set():
                    return "CANCELLED"
                fh.write(f"$ {cmd}\n".encode())
                proc = subprocess.Popen(
                    cmd,
                    shell=True,
                    cwd=self.root,
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                with self.lock:
                    self.procs[group.name] = proc
                    cancelled = self.cancel.is_set()
                if cancelled:  # kill_all's snapshot may have missed this one
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGKILL)
                rc = proc.wait()
                with self.lock:
                    self.procs.pop(group.name, None)
                if self.cancel.is_set():
                    return "CANCELLED"
                if rc != 0:
                    fh.write(f"\n[{PROG}] exit {rc}: {cmd}\n".encode())
                    return "FAIL"
        return "PASS"

    def kill_all(self) -> None:
        with self.lock:
            self.cancel.set()
            procs = list(self.procs.values())
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for proc in procs:
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, sig)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and any(p.poll() is None for p in procs):
                time.sleep(0.05)

    def run(self, groups: list[Group]) -> dict[str, str]:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        results: dict[str, str] = {}
        width = max(len(g.name) for g in groups)
        with ThreadPoolExecutor(max_workers=max(1, self.jobs)) as pool:
            started = {g.name: time.monotonic() for g in groups}
            futures: dict[Future, Group] = {pool.submit(self.run_group, g): g for g in groups}
            pending = set(futures)
            try:
                while pending:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done:
                        g = futures[fut]
                        if fut.cancelled():
                            status = "CANCELLED"
                        else:
                            try:
                                status = fut.result()
                            except Exception as exc:  # noqa: BLE001 - report, never hang
                                status = "FAIL"
                                with (self.log_dir / f"{g.name}.log").open("a") as fh:
                                    fh.write(f"\n[{PROG}] {exc!r}\n")
                        results[g.name] = status
                        secs = time.monotonic() - started[g.name]
                        print(f"[{PROG}] {g.name:<{width}}  {status:<9} {secs:6.1f}s", flush=True)
                        if status == "FAIL" and not self.cancel.is_set():
                            for other in pending:
                                other.cancel()
                            self.kill_all()
            except KeyboardInterrupt:
                for other in pending:
                    other.cancel()
                self.kill_all()
                raise
        return results


def tail(path: Path, lines: int = TAIL_LINES) -> str:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


# ---------------------------------------------------------------------- main


def build_context(root: Path, work_dir: Path, cfg: Config, now: datetime) -> Context:
    head = head_commit(root)
    tree = content_tree(root, work_dir, cfg.log_dir)

    def is_ancestor(commit: str | None) -> bool:
        if not commit:
            return True  # a pass from before the first commit holds for any history
        if not head:
            return False
        out = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, head],
            cwd=root,
            capture_output=True,
            check=False,
        )
        return out.returncode == 0

    def changed_files(old_tree: str) -> list[str] | None:
        if not old_tree:
            return None
        out = git_try(
            root,
            "diff-tree",
            "-r",
            "--name-only",
            "-z",
            "--no-renames",
            old_tree,
            tree,
        )
        return None if out is None else [p for p in out.split("\0") if p]

    return Context(
        tree=tree,
        head=head,
        fingerprint=fingerprint(root),
        now=now,
        max_age=timedelta(hours=cfg.max_age_hours),
        is_ancestor=is_ancestor,
        changed_files=changed_files,
    )


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog=PROG, description=__doc__.split("\n")[0])
    ap.add_argument(
        "--plan", action="store_true", help="print each group's proof or reason; run nothing"
    )
    ap.add_argument("--full", action="store_true", help="run every selected group")
    ap.add_argument(
        "--group", action="append", default=[], metavar="NAME", help="only this group (repeatable)"
    )
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="groups run at once")
    ap.add_argument("--self-test", action="store_true", help="check the pure logic and exit")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.jobs < 1:
        raise Fatal("--jobs must be at least 1")

    root = repo_root()
    toml_path = root / "harness.toml"
    if not toml_path.is_file():
        raise Fatal(f"{toml_path} not found")
    with toml_path.open("rb") as fh:
        cfg = parse_config(tomllib.load(fh))
    unknown = [g for g in args.group if g not in cfg.groups]
    if unknown:
        raise Fatal(f"unknown group(s): {', '.join(unknown)} (have: {', '.join(cfg.groups)})")
    selected = [cfg.groups[g] for g in cfg.groups if not args.group or g in args.group]

    work_dir = git_path(root, "--git-common-dir") / "harness-ci"
    ledger_path = work_dir / "ledger.json"
    now = now_utc()
    ctx = build_context(root, work_dir, cfg, now)
    entries = load_ledger(ledger_path)

    full_due = full_pass_due(entries, now, timedelta(days=cfg.full_every_days))
    decisions: dict[str, Decision] = {}
    for g in selected:
        if args.full:
            decisions[g.name] = Decision(True, "--full")
        elif full_due:
            decisions[g.name] = Decision(
                True, f"no full pass in the last {cfg.full_every_days:g} day(s)"
            )
        else:
            decisions[g.name] = decide(g, entries, ctx)

    width = max(len(g.name) for g in selected)
    print(f"[{PROG}] tree {short(ctx.tree)}  HEAD {short(ctx.head)}  env {ctx.fingerprint[:10]}")
    for g in selected:
        d = decisions[g.name]
        print(f"[{PROG}] {'RUN ' if d.run else 'SKIP'} {g.name:<{width}}  {d.reason}")
    to_run = [g for g in selected if decisions[g.name].run]
    if args.plan:
        return 0
    if not to_run:
        print(f"[{PROG}] every group is proven by the ledger; nothing to run")
        return 0

    log_dir = root / cfg.log_dir
    with run_lock(work_dir / "lock"):
        results = Runner(root, log_dir, args.jobs).run(to_run)
        passed = [g for g in to_run if results.get(g.name) == "PASS"]
        all_green = len(passed) == len(to_run)
        full = all_green and len(passed) == len(cfg.groups)
        stamp = now_utc().isoformat(timespec="seconds")
        fresh = load_ledger(ledger_path)  # re-read: another worktree may have written
        fresh += [
            {
                "group": g.name,
                "tree": ctx.tree,
                "commit": ctx.head,
                "fingerprint": ctx.fingerprint,
                "timestamp": stamp,
                "full": full,
            }
            for g in passed
        ]
        save_ledger(ledger_path, fresh, now_utc())

    if all_green:
        print(f"[{PROG}] {len(passed)} group(s) green{' (full pass)' if full else ''}; recorded")
        return 0
    failed = [g for g in to_run if results.get(g.name) == "FAIL"]
    for g in failed:
        log = log_dir / f"{g.name}.log"
        print(
            f"\n[{PROG}] {g.name} FAILED — last {TAIL_LINES} lines of {log}:\n{tail(log)}",
            file=sys.stderr,
        )
    return 1


# ----------------------------------------------------------------- self-test


def self_test() -> int:
    cases = [
        ("**", "a/b/c.py", True),
        ("**/*.py", "x.py", True),
        ("**/*.py", "a/b/x.py", True),
        ("**/*.py", "a/b/x.pyc", False),
        ("*.py", "x.py", True),
        ("*.py", "a/x.py", False),
        ("src/**", "src/a/b.py", True),
        ("src/**", "srcx/a.py", False),
        ("src/", "src/a.py", True),
        ("pyproject.toml", "pyproject.toml", True),
        ("pyproject.toml", "sub/pyproject.toml", False),
        ("a/**/b.txt", "a/b.txt", True),
        ("a/**/b.txt", "a/x/y/b.txt", True),
        ("file?.txt", "file1.txt", True),
        ("file?.txt", "file/.txt", False),
        ("[ab].py", "a.py", True),
        ("[!ab].py", "a.py", False),
        ("[!ab].py", "c.py", True),
        ("a+b(c).py", "a+b(c).py", True),
    ]
    failures = [
        f"glob {pat!r} vs {path!r}: expected {want}"
        for pat, path, want in cases
        if bool(glob_to_regex(pat).match(path)) != want
    ]

    now = datetime(2026, 1, 10, tzinfo=UTC)
    ctx = Context(
        tree="T2",
        head="H",
        fingerprint="F",
        now=now,
        max_age=timedelta(hours=156),
        is_ancestor=lambda c: c in ("H", "P"),
        changed_files=lambda t: {"T1": ["docs/x.md"]}.get(t),
    )
    py = Group("py", ["true"], ["**/*.py"])
    rep = Group("repo", ["true"], ["**"], always=True)

    def entry(**kw):
        base = {"group": "py", "tree": "T2", "commit": "P", "fingerprint": "F"}
        base["timestamp"] = (now - timedelta(hours=kw.pop("hours", 1))).isoformat()
        return {**base, **kw}

    checks = [
        (decide(py, [], ctx).run, True, "no entry runs"),
        (decide(py, [entry()], ctx).run, False, "identical tree skips"),
        (decide(py, [entry(tree="T1")], ctx).run, False, "diff outside globs skips"),
        (decide(rep, [entry(group="repo", tree="T1")], ctx).run, True, "always reruns on change"),
        (decide(rep, [entry(group="repo")], ctx).run, False, "always skips on same tree"),
        (decide(py, [entry(hours=200)], ctx).run, True, "stale reruns"),
        (decide(py, [entry(fingerprint="X")], ctx).run, True, "new env reruns"),
        (decide(py, [entry(commit="Z")], ctx).run, True, "non-ancestor reruns"),
        (decide(py, [entry(tree="T9")], ctx).run, True, "undiffable reruns"),
        (full_pass_due([entry(full=True)], now, timedelta(days=7)), False, "recent full"),
        (full_pass_due([entry(full=True, hours=200)], now, timedelta(days=7)), True, "old full"),
        (full_pass_due([entry(full=False)], now, timedelta(days=7)), True, "no full"),
    ]
    failures += [f"{name}: got {got}" for got, want, name in checks if got != want]
    for f in failures:
        print(f"[{PROG}] self-test FAIL: {f}", file=sys.stderr)
    if failures:
        return 1
    print(f"[{PROG}] self-test ok ({len(cases)} globs, {len(checks)} proof cases)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Fatal as exc:
        print(f"[{PROG}] {exc}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
