"""check_release_age.py and deps_add.py, offline: a fixture stands in for PyPI."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "plugin" / "scaffold" / "scripts"
CHECK = SCRIPTS / "check_release_age.py"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


def pkg(name: str, version: str, *, wheels: bool = True, source: str | None = None) -> str:
    src = source or '{ registry = "https://pypi.org/simple" }'
    block = f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {src}\n'
    block += f'sdist = {{ url = "https://files/{name}-{version}.tar.gz" }}\n'
    if wheels:
        block += f'wheels = [{{ url = "https://files/{name}-{version}-py3-none-any.whl" }}]\n'
    return block + "\n"


def lock(*pkgs: str) -> str:
    project = '[[package]]\nname = "me"\nversion = "0.1.0"\nsource = { editable = "." }\n\n'
    return 'version = 1\nrequires-python = ">=3.11"\n\n' + project + "".join(pkgs)


def iso(days_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()


@pytest.fixture
def env(tmp_path: Path):
    """Writes the locks, the fixture and harness.toml; returns a runner."""

    def runner(old: str | None, new: str, fixture: dict, *, allow=(), env_allow=None):
        (tmp_path / "harness.toml").write_text(
            "[supply_chain]\nmin_age_days = 7\nblock_sdist_only = true\n"
            f"allow = {json.dumps(list(allow))}\n"
        )
        if old is not None:
            (tmp_path / "old.lock").write_text(old)
        (tmp_path / "new.lock").write_text(new)
        (tmp_path / "pypi.json").write_text(json.dumps(fixture))
        e = {k: v for k, v in os.environ.items() if k != "HARNESS_RELEASE_AGE_ALLOW"}
        e["HARNESS_PYPI_FIXTURE"] = str(tmp_path / "pypi.json")
        if env_allow:
            e["HARNESS_RELEASE_AGE_ALLOW"] = env_allow
        return subprocess.run(
            [
                sys.executable,
                str(CHECK),
                "--lock-old",
                str(tmp_path / "old.lock"),
                "--lock-new",
                str(tmp_path / "new.lock"),
            ],
            cwd=tmp_path,
            env=e,
            capture_output=True,
            text=True,
            check=False,
        )

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return runner


OLD = lock(pkg("requests", "2.31.0"))


def test_old_enough_passes(env):
    out = env(OLD, lock(pkg("requests", "2.32.0")), {"requests==2.32.0": {"uploaded": iso(30)}})
    assert out.returncode == 0, out.stderr


def test_too_young_blocks_with_date_and_how_to_proceed(env):
    out = env(OLD, lock(pkg("requests", "2.32.0")), {"requests==2.32.0": {"uploaded": iso(2)}})
    assert out.returncode == 1
    assert "requests==2.32.0" in out.stderr
    assert "under the 7-day minimum" in out.stderr
    assert "wait until" in out.stderr
    assert "HARNESS_RELEASE_AGE_ALLOW=requests==2.32.0" in out.stderr
    assert "never Claude" in out.stderr


def test_sdist_only_in_lock_blocks_whatever_its_age(env):
    new = lock(pkg("requests", "2.31.0"), pkg("oldpkg", "1.0", wheels=False))
    out = env(OLD, new, {"oldpkg==1.0": {"uploaded": iso(900)}})
    assert out.returncode == 1
    assert "sdist-only" in out.stderr


def test_sdist_only_on_pypi_blocks(env):
    new = lock(pkg("requests", "2.31.0"), pkg("odd", "1.0"))
    out = env(OLD, new, {"odd==1.0": {"uploaded": iso(900), "sdist_only": True}})
    assert out.returncode == 1
    assert "no wheel" in out.stderr


def test_allow_list_in_toml_passes(env):
    new = lock(pkg("requests", "2.32.0"))
    out = env(OLD, new, {"requests==2.32.0": {"uploaded": iso(1)}}, allow=["Requests==2.32.0"])
    assert out.returncode == 0, out.stderr


def test_allow_env_passes_and_is_exact(env):
    new = lock(pkg("requests", "2.32.0"), pkg("idna", "3.9"))
    fixture = {"requests==2.32.0": {"uploaded": iso(1)}, "idna==3.9": {"uploaded": iso(1)}}
    out = env(OLD, new, fixture, env_allow="requests==2.32.0, idna==3.8")
    assert out.returncode == 1
    assert "idna==3.9" in out.stderr
    assert "requests==2.32.0" not in out.stderr
    out = env(OLD, new, fixture, env_allow="requests==2.32.0,idna==3.9")
    assert out.returncode == 0, out.stderr


def test_offline_fails_closed(env):
    out = env(OLD, lock(pkg("requests", "2.32.0")), {})
    assert out.returncode == 1
    assert "unverified" in out.stderr
    assert "requests==2.32.0" in out.stderr


def test_unchanged_lock_passes_without_lookup(env):
    out = env(OLD, OLD, {})
    assert out.returncode == 0, out.stderr


def test_first_lock_treats_everything_as_new(env):
    out = env(None, lock(pkg("requests", "2.32.0")), {"requests==2.32.0": {"uploaded": iso(1)}})
    assert out.returncode == 1


def test_non_registry_sources_are_skipped(env):
    new = OLD + pkg("local", "0.1", wheels=False, source='{ path = "../local" }')
    new += pkg("fromgit", "0.2", wheels=False, source='{ git = "https://x/y?rev=1#abc" }')
    out = env(OLD, new, {})
    assert out.returncode == 0, out.stderr


def _commit_repo(tmp_path: Path) -> Path:
    root = tmp_path / "r"
    root.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@example.com"],
        ["config", "user.name", "t"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def test_staged_mode(tmp_path):
    root = _commit_repo(tmp_path)
    (root / "uv.lock").write_text(OLD)
    subprocess.run(["git", "add", "uv.lock"], cwd=root, check=True)
    fixture = tmp_path / "pypi.json"
    fixture.write_text(json.dumps({"requests==2.31.0": {"uploaded": iso(100)}}))
    e = {**os.environ, "HARNESS_PYPI_FIXTURE": str(fixture)}
    e.pop("HARNESS_RELEASE_AGE_ALLOW", None)

    def check():
        return subprocess.run(
            [sys.executable, str(CHECK)], cwd=root, env=e, capture_output=True, text=True
        )

    assert check().returncode == 0  # first commit: requests is new and old enough
    subprocess.run(["git", "commit", "-qm", "lock"], cwd=root, check=True)
    assert check().returncode == 0  # nothing staged
    (root / "uv.lock").write_text(lock(pkg("requests", "2.32.0")))
    subprocess.run(["git", "add", "uv.lock"], cwd=root, check=True)
    out = check()
    assert out.returncode == 1  # fixture lacks 2.32.0: fails closed
    assert "unverified" in out.stderr


def test_cache_round_trip(tmp_path):
    mod = load("check_release_age")
    now = datetime.now(UTC)
    cache = mod.Cache(tmp_path / "c.json", now)
    rel = mod.Release(now - timedelta(days=10), False)
    cache.put("a==1", rel)
    cache.save()
    again = mod.Cache(tmp_path / "c.json", now)
    assert again.get("a==1") == rel
    later = mod.Cache(tmp_path / "c.json", now + timedelta(days=8))
    assert later.get("a==1") is None


def test_deps_add_command():
    mod = load("deps_add")
    cmd = mod.build_command(["httpx", "--dev"], datetime(2026, 3, 10, 12, 0, tzinfo=UTC), 7)
    assert cmd == ["uv", "add", "--exclude-newer", "2026-03-03T12:00:00Z", "httpx", "--dev"]


def test_deps_add_refuses_its_own_flag():
    out = subprocess.run(
        [sys.executable, str(SCRIPTS / "deps_add.py"), "--exclude-newer", "2020-01-01", "x"],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 2
