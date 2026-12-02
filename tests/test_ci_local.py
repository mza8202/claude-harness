"""ci_local.py against throwaway git repos: proofs, scoping, the ledger, failure."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "plugin" / "scaffold" / "scripts" / "ci_local.py"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def append_cmd(marker: Path, name: str) -> str:
    """A shell command that records one run of `name` in `marker`."""
    code = f"open({str(marker)!r}, 'a').write({name!r} + chr(10))"
    return f"{sys.executable} -c {json.dumps(code)}"


def write_toml(repo: Path, marker: Path, extra_groups: str = "", **ci) -> None:
    ci_lines = "\n".join(f"{k} = {v}" for k, v in ci.items())
    (repo / "harness.toml").write_text(
        f"""
[ci]
log_dir = "logs/ci"
{ci_lines}

[ci.groups.repo]
always = true
paths = ["**"]
cmds = [{json.dumps(append_cmd(marker, "repo"))}]

[ci.groups.py]
paths = ["**/*.py"]
cmds = [{json.dumps(append_cmd(marker, "py"))}]

[ci.groups.docs]
paths = ["docs/**"]
cmds = [{json.dumps(append_cmd(marker, "docs"))}]
{extra_groups}
"""
    )


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    marker = tmp_path / "runs.txt"
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    write_toml(root, marker)
    (root / ".gitignore").write_text("logs/\n")
    (root / "app.py").write_text("x = 1\n")
    (root / "docs").mkdir()
    (root / "docs" / "a.md").write_text("# a\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root, marker


def run(cwd: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def runs(marker: Path) -> list[str]:
    if not marker.exists():
        return []
    names = sorted(marker.read_text().split())
    marker.unlink()
    return names


def ledger_path(root: Path) -> Path:
    common = git(root, "rev-parse", "--git-common-dir").strip()
    return (root / common).resolve() / "harness-ci" / "ledger.json"


def ledger(root: Path) -> list[dict]:
    return json.loads(ledger_path(root).read_text())["entries"]


def age_entries(root: Path, hours: float, group: str | None = None) -> None:
    path = ledger_path(root)
    data = json.loads(path.read_text())
    stamp = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
    for e in data["entries"]:
        if group is None or e["group"] == group:
            e["timestamp"] = stamp
    path.write_text(json.dumps(data))


def test_self_test() -> None:
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "--self-test"], capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr


def test_first_run_runs_all_and_records(repo):
    root, marker = repo
    out = run(root)
    assert out.returncode == 0, out.stdout + out.stderr
    assert runs(marker) == ["docs", "py", "repo"]
    entries = ledger(root)
    assert sorted(e["group"] for e in entries) == ["docs", "py", "repo"]
    assert all(e["full"] for e in entries)
    head = git(root, "rev-parse", "HEAD").strip()
    assert {e["commit"] for e in entries} == {head}
    assert (root / "logs" / "ci" / "py.log").is_file()


def test_second_run_on_identical_tree_skips_all(repo):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    out = run(root)
    assert out.returncode == 0, out.stderr
    assert runs(marker) == []
    assert "nothing to run" in out.stdout
    assert out.stdout.count("identical tree") == 3


def test_uncommitted_change_outside_globs_reruns_only_matching(repo):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    (root / "app.py").write_text("x = 2\n")  # uncommitted: py and repo, not docs
    out = run(root)
    assert out.returncode == 0, out.stderr
    assert runs(marker) == ["py", "repo"]
    assert "none match its paths" in out.stdout


def test_untracked_file_counts(repo):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    (root / "docs" / "new.md").write_text("new\n")
    assert run(root).returncode == 0
    assert runs(marker) == ["docs", "repo"]


def test_commit_after_pass_still_scoped(repo):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    (root / "docs" / "a.md").write_text("# changed\n")
    git(root, "commit", "-qam", "docs")
    assert run(root).returncode == 0
    assert runs(marker) == ["docs", "repo"]


def test_stale_entry_reruns(repo):
    root, marker = repo
    write_toml(root, repo[1], max_age_hours=24)
    git(root, "commit", "-qam", "max age")
    assert run(root).returncode == 0
    runs(marker)
    age_entries(root, hours=30, group="py")
    out = run(root)
    assert out.returncode == 0, out.stderr
    assert runs(marker) == ["py"]
    assert "old, over" in out.stdout


def test_full_pass_forced_weekly(repo):
    root, marker = repo
    write_toml(root, repo[1], max_age_hours=1000, full_every_days=7)
    git(root, "commit", "-qam", "cfg")
    assert run(root).returncode == 0
    runs(marker)
    age_entries(root, hours=8 * 24)
    out = run(root, "--plan")
    assert "no full pass in the last 7 day(s)" in out.stdout
    assert run(root).returncode == 0
    assert runs(marker) == ["docs", "py", "repo"]


def test_partial_run_is_not_full(repo):
    root, marker = repo
    assert run(root, "--group", "py").returncode == 0
    assert [e["full"] for e in ledger(root)] == [False]
    # No full pass yet, so the next plain run still runs everything.
    assert run(root).returncode == 0
    assert runs(marker) == ["docs", "py", "py", "repo"]


def test_env_change_reruns(repo):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    (root / "uv.lock").write_text("version = 1\n")
    out = run(root, "--plan")
    assert out.stdout.count("environment changed") == 3


def test_plan_prints_proofs_and_runs_nothing(repo):
    root, marker = repo
    out = run(root, "--plan")
    assert out.returncode == 0
    assert out.stdout.count("RUN ") == 3
    assert runs(marker) == []
    assert not ledger_path(root).exists()
    assert run(root).returncode == 0
    runs(marker)
    (root / "app.py").write_text("x = 3\n")
    out = run(root, "--plan")
    assert "SKIP docs" in out.stdout
    assert "RUN  py" in out.stdout
    assert "changed since last pass: app.py" in out.stdout
    assert runs(marker) == []


def test_failure_exits_1_kills_others_and_records_nothing_for_them(repo, tmp_path):
    root, marker = repo
    extra = """
[ci.groups.bad]
paths = ["**"]
cmds = ["echo boom-output; false"]

[ci.groups.slow]
paths = ["**"]
cmds = ["sleep 30"]
"""
    write_toml(root, marker, extra_groups=extra)
    git(root, "commit", "-qam", "groups")
    start = time.monotonic()
    out = run(root, "--jobs", "8")
    assert out.returncode == 1
    assert time.monotonic() - start < 20
    assert "boom-output" in out.stderr
    assert "bad FAILED" in out.stderr
    groups = {e["group"] for e in ledger(root)} if ledger_path(root).exists() else set()
    assert "bad" not in groups
    assert "slow" not in groups
    assert not any(e["full"] for e in ledger(root)) if groups else True


def test_unknown_group_is_an_error(repo):
    root, _ = repo
    out = run(root, "--group", "nope")
    assert out.returncode == 2
    assert "unknown group" in out.stderr


def test_linked_worktree_shares_ledger(repo, tmp_path):
    root, marker = repo
    assert run(root).returncode == 0
    runs(marker)
    wt = tmp_path / "wt"
    git(root, "worktree", "add", "-q", "-b", "feature", str(wt))
    out = run(wt, "--plan")
    assert out.returncode == 0, out.stderr
    assert out.stdout.count("SKIP") == 3
    (wt / "app.py").write_text("y = 1\n")
    assert run(wt).returncode == 0
    assert runs(marker) == ["py", "repo"]
    assert ledger_path(wt) == ledger_path(root)
    assert len(ledger(root)) == 5


def test_stale_lock_is_taken_over(repo):
    root, marker = repo
    lock = ledger_path(root).parent / "lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    dead = subprocess.Popen(["true"])
    dead.wait()
    lock.write_text(str(dead.pid))
    assert run(root).returncode == 0
    assert not lock.exists()


def test_live_lock_refuses(repo):
    root, _ = repo
    lock = ledger_path(root).parent / "lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(["sleep", "30"])
    try:
        lock.write_text(str(holder.pid))
        out = run(root)
        assert out.returncode == 2
        assert "holds" in out.stderr
    finally:
        holder.kill()
        holder.wait()
