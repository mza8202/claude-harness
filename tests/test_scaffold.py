"""scaffold.py into a throwaway git repo, then the scaffolded scripts and hook in it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parent.parent / "plugin"
SCAFFOLD_PY = HARNESS / "scaffold.py"


@pytest.fixture
def git_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """Git isolated from the user's global and system config (hooksPath, signing, ...)."""
    home = tmp_path_factory.mktemp("home")
    gitconfig = home / ".gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = Test\n\temail = test@example.com\n"
        "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n"
    )
    env = dict(os.environ)
    env.update(GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1", HOME=str(home))
    env.pop("HARNESS_RELEASE_AGE_ALLOW", None)
    return env


def run(cmd: list[str], cwd: Path, env: dict[str, str], check: bool = True):
    result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise AssertionError(
            f"{cmd} exited {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def scaffold(target: Path, env: dict[str, str], *flags: str):
    return run([sys.executable, str(SCAFFOLD_PY), str(target), *flags], HARNESS, env)


def script(repo: Path, env: dict[str, str], name: str, *args: str, check: bool = True):
    return run([sys.executable, f"scripts/{name}", *args], repo, env, check=check)


@pytest.fixture
def repo(tmp_path: Path, git_env: dict[str, str]) -> Path:
    path = tmp_path / "target"
    path.mkdir()
    run(["git", "init", "-q"], path, git_env)
    return path


@pytest.fixture
def scaffolded(repo: Path, git_env: dict[str, str]) -> Path:
    scaffold(repo, git_env)
    run(["git", "add", "-A"], repo, git_env)
    return repo


# ── scaffold.py ──────────────────────────────────────────────────────────────


def test_copies_every_file_and_sets_hooks_path(repo: Path, git_env: dict[str, str]) -> None:
    out = scaffold(repo, git_env).stdout
    expected = [
        p.relative_to(HARNESS / "scaffold")
        for p in (HARNESS / "scaffold").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    ]
    assert expected
    for rel in expected:
        assert (repo / rel).is_file(), rel
    for name in ("new_doc.py", "check_docs.py", "check_todos.py", "check_large_files.py"):
        assert os.access(repo / "scripts" / name, os.X_OK)
    assert os.access(repo / ".githooks" / "pre-commit", os.X_OK)
    hooks = run(["git", "config", "core.hooksPath"], repo, git_env).stdout.strip()
    assert hooks == ".githooks"
    gitignore = (repo / ".gitignore").read_text().splitlines()
    assert "logs/" in gitignore and ".claude/worktrees/" in gitignore
    assert "__pycache__/" in gitignore and ".venv/" in gitignore
    assert "Placeholders left to fill:" in out
    assert "{{HARNESS_GITHUB_REPO}}" in out and "{{DEPLOY_COMMAND}}" in out


def test_never_overwrites_without_force(repo: Path, git_env: dict[str, str]) -> None:
    (repo / "harness.toml").write_text("# mine\n")
    (repo / ".gitignore").write_text("logs/\n")
    out = scaffold(repo, git_env).stdout
    assert (repo / "harness.toml").read_text() == "# mine\n"
    assert "skipped 1 existing file" in out and "= harness.toml" in out
    assert (repo / ".gitignore").read_text().count("logs/") == 1

    scaffold(repo, git_env, "--force")
    assert (repo / "harness.toml").read_text() != "# mine\n"


def test_no_workflow_and_dry_run(repo: Path, git_env: dict[str, str], tmp_path: Path) -> None:
    out = scaffold(repo, git_env, "--dry-run").stdout
    assert "dry run" in out and "{{HARNESS_GITHUB_REPO}}" in out
    assert not (repo / "harness.toml").exists()
    assert run(["git", "config", "core.hooksPath"], repo, git_env, check=False).returncode != 0

    scaffold(repo, git_env, "--no-workflow")
    assert (repo / "harness.toml").is_file()
    assert not (repo / ".github").exists()


def test_refuses_a_non_repo(tmp_path: Path, git_env: dict[str, str]) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    result = run([sys.executable, str(SCAFFOLD_PY), str(plain)], HARNESS, git_env, check=False)
    assert result.returncode == 1 and "not a git repository" in result.stderr


# ── the scaffolded scripts ───────────────────────────────────────────────────


def test_new_doc_numbers_and_issue_skeleton(scaffolded: Path, git_env: dict[str, str]) -> None:
    first = script(scaffolded, git_env, "new_doc.py", "plans", "Catalog caching").stdout.strip()
    assert first == "docs/plans/0001-catalog-caching.md"
    assert (scaffolded / first).read_text() == "# Catalog caching\n"
    second = script(scaffolded, git_env, "new_doc.py", "plans", "next-one").stdout.strip()
    assert second == "docs/plans/0002-next-one.md"

    # A deleted number is never reused.
    (scaffolded / second).unlink()
    (scaffolded / "docs/plans/0007-gap.md").write_text("# Gap\n")
    third = script(scaffolded, git_env, "new_doc.py", "plans", "after-gap").stdout.strip()
    assert third == "docs/plans/0008-after-gap.md"

    issue = script(scaffolded, git_env, "new_doc.py", "issues", "flaky").stdout.strip()
    text = (scaffolded / issue).read_text()
    for part in ("**Status:** open", "**Priority:**", "## Evidence", "## Reopen when"):
        assert part in text

    bad = script(scaffolded, git_env, "new_doc.py", "nonsense", "x", check=False)
    assert bad.returncode == 1 and "not a docs folder" in bad.stderr


def test_check_docs(scaffolded: Path, git_env: dict[str, str]) -> None:
    script(scaffolded, git_env, "check_docs.py")

    note = scaffolded / "notes.md"
    note.write_text("[ok](docs/plans/README.md#naming) [web](https://x.y) [anchor](#top)\n")
    script(scaffolded, git_env, "check_docs.py")

    note.write_text("see [missing](docs/plans/0099-nope.md)\n")
    broken = script(scaffolded, git_env, "check_docs.py", check=False)
    assert broken.returncode == 1 and "notes.md: link -> docs/plans/0099-nope.md" in broken.stderr

    note.write_text("see `docs/issues/0042-gone.md`\n")
    broken = script(scaffolded, git_env, "check_docs.py", check=False)
    assert broken.returncode == 1 and "path -> docs/issues/0042-gone.md" in broken.stderr
    note.unlink()

    (scaffolded / "docs/plans/Bad Name.md").write_text("# x\n")
    named = script(scaffolded, git_env, "check_docs.py", check=False)
    assert named.returncode == 1 and "not NNNN-slug.md" in named.stderr
    (scaffolded / "docs/plans/Bad Name.md").unlink()

    (scaffolded / "docs/plans/0001-a.md").write_text("# a\n")
    (scaffolded / "docs/plans/0001-b.md").write_text("# b\n")
    dup = script(scaffolded, git_env, "check_docs.py", check=False)
    assert dup.returncode == 1 and "share the number 0001" in dup.stderr


def test_check_docs_skips_ignored_and_worktrees(scaffolded: Path, git_env: dict[str, str]) -> None:
    wt = scaffolded / ".claude/worktrees/other"
    wt.mkdir(parents=True)
    (wt / "x.md").write_text("[broken](nowhere.md)\n")
    (scaffolded / "logs").mkdir()
    (scaffolded / "logs/x.md").write_text("[broken](nowhere.md)\n")
    script(scaffolded, git_env, "check_docs.py")


def test_check_todos(scaffolded: Path, git_env: dict[str, str]) -> None:
    script(scaffolded, git_env, "check_todos.py")

    word = "TO" + "DO"
    src = scaffolded / "src"
    src.mkdir()
    code = src / "app.py"
    code.write_text(f"# {word}: later\n")
    run(["git", "add", "src/app.py"], scaffolded, git_env)
    bare = script(scaffolded, git_env, "check_todos.py", check=False)
    assert (
        bare.returncode == 1 and "src/app.py:1: " in bare.stderr and "names no issue" in bare.stderr
    )

    code.write_text(f"# {word}(ISSUE-0001): later\n")
    missing = script(scaffolded, git_env, "check_todos.py", check=False)
    assert missing.returncode == 1 and "ISSUE-0001 has no docs/issues/0001-*.md" in missing.stderr

    (scaffolded / "docs/issues/0001-x.md").write_text("# X\n")
    script(scaffolded, git_env, "check_todos.py")

    listed = script(scaffolded, git_env, "check_todos.py", "--list").stdout
    assert "ISSUE-0001:" in listed and "src/app.py:1" in listed

    # Lowercase is not a marker; untracked files are out of scope.
    (src / "lower.py").write_text("state = 'todo'\n")
    (src / "untracked.py").write_text(f"# {word}\n")
    script(scaffolded, git_env, "check_todos.py")


def test_check_large_files(scaffolded: Path, git_env: dict[str, str]) -> None:
    script(scaffolded, git_env, "check_large_files.py", "--staged")
    (scaffolded / "big.bin").write_bytes(b"\0" * 600_000)
    (scaffolded / "uv.lock").write_text("x" * 600_000)
    run(["git", "add", "big.bin", "uv.lock"], scaffolded, git_env)
    staged = script(scaffolded, git_env, "check_large_files.py", "--staged", check=False)
    assert staged.returncode == 1 and "big.bin" in staged.stderr and "uv.lock" not in staged.stderr
    tree = script(scaffolded, git_env, "check_large_files.py", check=False)
    assert tree.returncode == 1 and "big.bin" in tree.stderr


# ── the pre-commit hook ──────────────────────────────────────────────────────

needs_ruff = pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff is not installed")


def hook_repo(scaffolded: Path, git_env: dict[str, str], release_age: bool = True) -> Path:
    # check_release_age.py is optional to the hook. With no uv.lock staged it
    # returns at once, so it never reaches PyPI here.
    if not release_age:
        (scaffolded / "scripts/check_release_age.py").unlink(missing_ok=True)
    run(["git", "add", "-A"], scaffolded, git_env)
    run(["git", "commit", "-q", "--no-verify", "-m", "scaffold"], scaffolded, git_env)
    return scaffolded


@needs_ruff
def test_pre_commit_formats_and_commits(scaffolded: Path, git_env: dict[str, str]) -> None:
    repo = hook_repo(scaffolded, git_env)
    (repo / "mod.py").write_text("x=1\n")
    run(["git", "add", "mod.py"], repo, git_env)
    run([str(repo / ".githooks/pre-commit")], repo, git_env)
    assert (repo / "mod.py").read_text() == "x = 1\n"
    assert run(["git", "show", ":mod.py"], repo, git_env).stdout == "x = 1\n"
    run(["git", "commit", "-q", "-m", "add mod"], repo, git_env)  # through core.hooksPath


@needs_ruff
def test_pre_commit_never_rewrites_partially_staged(
    scaffolded: Path, git_env: dict[str, str]
) -> None:
    repo = hook_repo(scaffolded, git_env)
    (repo / "mod.py").write_text("x=1\n")
    run(["git", "add", "mod.py"], repo, git_env)
    (repo / "mod.py").write_text("x=1\ny = 2\n")
    result = run([str(repo / ".githooks/pre-commit")], repo, git_env, check=False)
    assert result.returncode == 1 and "partially staged" in result.stderr
    assert (repo / "mod.py").read_text() == "x=1\ny = 2\n"
    assert run(["git", "show", ":mod.py"], repo, git_env).stdout == "x=1\n"


def test_pre_commit_blocks_a_bare_marker(scaffolded: Path, git_env: dict[str, str]) -> None:
    repo = hook_repo(scaffolded, git_env, release_age=False)
    (repo / "scripts/tool.py").write_text("# " + "FIX" + "ME: soon\n")
    run(["git", "add", "scripts/tool.py"], repo, git_env)
    result = run([str(repo / ".githooks/pre-commit")], repo, git_env, check=False)
    assert result.returncode == 1 and "--no-verify" in result.stderr
