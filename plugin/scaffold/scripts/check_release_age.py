#!/usr/bin/env python3
"""Refuse a commit that brings a too-young or sdist-only package version into uv.lock.

A compromised release is usually caught and pulled within days; waiting them
out is the cheapest defence there is. An sdist-only version runs its build
backend on install, which is the code a compromise runs first, so every new
one needs a human's review whatever its age.

    python3 scripts/check_release_age.py                 # the pre-commit hook: staged uv.lock
    python3 scripts/check_release_age.py --lock-old A --lock-new B   # two files (tests)

What is new: each registry (name, version) in the staged uv.lock that HEAD's
copy (and, while a merge is being committed, every MERGE_HEAD's) lacks. Its
upload time comes from PyPI's JSON API, cached for 7 days in
$(git rev-parse --git-common-dir)/harness-ci/pypi-cache.json. When PyPI cannot
be reached, the check FAILS CLOSED and names the versions it could not verify.

Exceptions, both exact `name==version`:
  - HARNESS_RELEASE_AGE_ALLOW=name==ver[,...]: one-off, set by the user, never by Claude;
  - harness.toml [supply_chain] allow: permanent, added by a human after review.

HARNESS_PYPI_FIXTURE=path.json replaces PyPI for tests: a mapping
"name==ver" -> {"uploaded": iso8601, "sdist_only": bool}; a missing key acts as
a network failure. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROG = "check_release_age"
LOCK = "uv.lock"
PYPI_JSON = "https://pypi.org/pypi/{name}/{version}/json"
PYPI_REGISTRIES = ("https://pypi.org/simple", "https://pypi.python.org/simple")
CACHE_DAYS = 7
TIMEOUT_S = 10
CONCURRENCY = 8
DEFAULTS = {"min_age_days": 7, "block_sdist_only": True, "allow": []}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def key(name: str, version: str) -> str:
    return f"{normalize(name)}=={version}"


@dataclass(frozen=True)
class Pkg:
    name: str
    version: str
    registry: str | None  # None: not from a registry (editable, virtual, path, git, url)
    has_wheels: bool

    @property
    def id(self) -> str:
        return key(self.name, self.version)


@dataclass
class Release:
    uploaded: datetime
    sdist_only: bool


class LookupFailed(Exception):
    pass


# ----------------------------------------------------------------- lockfiles


def lock_packages(text: str | None) -> dict[str, Pkg]:
    if text is None:
        return {}
    data = tomllib.loads(text)
    pkgs: dict[str, Pkg] = {}
    for raw in data.get("package", []):
        name, version = raw.get("name"), raw.get("version")
        if not name or not version:
            continue
        source = raw.get("source", {})
        registry = source.get("registry") if isinstance(source, dict) else None
        pkg = Pkg(name, str(version), registry, bool(raw.get("wheels")))
        pkgs[pkg.id] = pkg
    return pkgs


def new_packages(new: dict[str, Pkg], bases: list[dict[str, Pkg]]) -> list[Pkg]:
    """Registry packages in `new` that no base has, by exact name==version."""
    return [
        p
        for k, p in sorted(new.items())
        if p.registry is not None and all(k not in base for base in bases)
    ]


def parse_allow(values: list[str]) -> set[str]:
    out = set()
    for v in values:
        v = v.strip()
        if "==" in v:
            name, _, version = v.partition("==")
            out.add(key(name.strip(), version.strip()))
    return out


# -------------------------------------------------------------------- lookup


def fixture_lookup(path: Path):
    data = json.loads(path.read_text())
    table = {}
    for k, v in data.items():
        name, _, version = k.partition("==")
        table[key(name, version)] = v

    def lookup(pkg: Pkg) -> Release:
        entry = table.get(pkg.id)
        if entry is None:
            raise LookupFailed("network error (fixture has no entry)")
        return Release(parse_iso(entry["uploaded"]), bool(entry.get("sdist_only", False)))

    return lookup


def pypi_lookup(pkg: Pkg) -> Release:
    if not (pkg.registry or "").rstrip("/").startswith(PYPI_REGISTRIES):
        raise LookupFailed(
            f"registry {pkg.registry} is not PyPI; its upload times cannot be checked"
        )
    url = PYPI_JSON.format(name=normalize(pkg.name), version=pkg.version)
    req = urllib.request.Request(url, headers={"User-Agent": "claude-harness-release-age"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise LookupFailed(f"PyPI answered {exc.code} for {url}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise LookupFailed(f"PyPI unreachable: {exc}") from None
    files = data.get("urls") or []
    times = [parse_iso(f["upload_time_iso_8601"]) for f in files if f.get("upload_time_iso_8601")]
    if not times:
        raise LookupFailed("PyPI lists no files for this version")
    sdist_only = not any(f.get("packagetype") == "bdist_wheel" for f in files)
    return Release(min(times), sdist_only)


def parse_iso(value: str) -> datetime:
    t = datetime.fromisoformat(value)  # 3.11+ accepts a trailing Z
    return t if t.tzinfo else t.replace(tzinfo=UTC)


class Cache:
    def __init__(self, path: Path | None, now: datetime):
        self.path, self.now, self.data = path, now, {}
        if path and path.is_file():
            try:
                self.data = json.loads(path.read_text())
            except (OSError, ValueError):
                self.data = {}

    def get(self, k: str) -> Release | None:
        e = self.data.get(k)
        try:
            if e and self.now - parse_iso(e["fetched"]) < timedelta(days=CACHE_DAYS):
                return Release(parse_iso(e["uploaded"]), bool(e["sdist_only"]))
        except (KeyError, TypeError, ValueError):
            pass
        return None

    def put(self, k: str, r: Release) -> None:
        self.data[k] = {
            "uploaded": r.uploaded.isoformat(),
            "sdist_only": r.sdist_only,
            "fetched": self.now.isoformat(timespec="seconds"),
        }

    def save(self) -> None:
        if not self.path:
            return
        cutoff = self.now - timedelta(days=CACHE_DAYS)
        kept = {}
        for k, e in self.data.items():
            try:
                if parse_iso(e["fetched"]) >= cutoff:
                    kept[k] = e
            except (KeyError, TypeError, ValueError):
                continue
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n")
            os.replace(tmp, self.path)
        except OSError:
            pass  # a cache that cannot be written only costs a lookup next time


def resolve(pkgs: list[Pkg], lookup, cache: Cache | None) -> dict[str, Release | LookupFailed]:
    out: dict[str, Release | LookupFailed] = {}
    todo = []
    for p in pkgs:
        hit = cache.get(p.id) if cache else None
        if hit:
            out[p.id] = hit
        else:
            todo.append(p)

    def one(p: Pkg):
        try:
            return p.id, lookup(p)
        except LookupFailed as exc:
            return p.id, exc

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for k, r in pool.map(one, todo):
            out[k] = r
            if cache and isinstance(r, Release):
                cache.put(k, r)
    return out


# --------------------------------------------------------------------- judge


@dataclass
class Block:
    pkg: Pkg
    reason: str
    wait_until: datetime | None = None


def judge(
    pkgs: list[Pkg],
    releases: dict[str, Release | LookupFailed],
    *,
    now: datetime,
    min_age_days: float,
    block_sdist_only: bool,
    allow: set[str],
) -> list[Block]:
    blocks = []
    for p in pkgs:
        if p.id in allow:
            continue
        if block_sdist_only and not p.has_wheels:
            blocks.append(Block(p, "sdist-only in uv.lock: installing it runs its build backend"))
            continue
        r = releases.get(p.id)
        if not isinstance(r, Release):
            blocks.append(Block(p, f"upload time unverified: {r or 'no lookup'}"))
            continue
        if block_sdist_only and r.sdist_only:
            blocks.append(
                Block(p, "PyPI has no wheel for it: installing it runs its build backend")
            )
            continue
        age = now - r.uploaded
        if age < timedelta(days=min_age_days):
            days = age.total_seconds() / 86400
            blocks.append(
                Block(
                    p,
                    f"uploaded {r.uploaded:%Y-%m-%d %H:%M} UTC, {days:.1f} day(s) ago, "
                    f"under the {min_age_days:g}-day minimum",
                    r.uploaded + timedelta(days=min_age_days),
                )
            )
    return blocks


def report(blocks: list[Block]) -> None:
    err = sys.stderr
    print(f"{PROG}: {len(blocks)} new version(s) in uv.lock blocked:", file=err)
    for b in blocks:
        ident = f"{b.pkg.name}=={b.pkg.version}"
        print(f"  {ident}  {b.reason}", file=err)
        first = f"wait until {b.wait_until:%Y-%m-%d %H:%M} UTC, or " if b.wait_until else ""
        if b.reason.startswith("upload time unverified"):
            first = "retry once PyPI is reachable, or "
        print(
            f"    to proceed: {first}the user (never Claude) sets\n"
            f"    HARNESS_RELEASE_AGE_ALLOW={ident},\n"
            f"    or adds {ident!r} to harness.toml [supply_chain] allow after review.",
            file=err,
        )
    print(
        "  Claude: report these versions and stop. Do not set the variable, wait it out,\n"
        "  or swap the version without being asked.",
        file=err,
    )


# ---------------------------------------------------------------------- main


def git(root: Path | None, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def load_config(root: Path | None) -> dict:
    cfg = dict(DEFAULTS)
    if root and (root / "harness.toml").is_file():
        with (root / "harness.toml").open("rb") as fh:
            cfg.update(tomllib.load(fh).get("supply_chain", {}))
    return cfg


def read_opt(path: str | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    return p.read_text() if p.is_file() else None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog=PROG, description=__doc__.split("\n")[0])
    ap.add_argument("--lock-old", help="the old uv.lock (absent file: nothing was locked)")
    ap.add_argument("--lock-new", help="the new uv.lock")
    args = ap.parse_args(argv)

    top = git(None, "rev-parse", "--show-toplevel")
    root = Path(top.stdout.strip()) if top.returncode == 0 else None

    if args.lock_new:
        new_text = read_opt(args.lock_new)
        bases_text = [read_opt(args.lock_old)]
    else:
        if root is None:
            print(f"{PROG}: not inside a git repository", file=sys.stderr)
            return 2
        staged = git(root, "show", f":{LOCK}")
        if staged.returncode != 0:
            return 0  # no uv.lock in the index
        head = git(root, "show", f"HEAD:{LOCK}")
        if head.returncode == 0 and head.stdout == staged.stdout:
            return 0  # unchanged
        new_text = staged.stdout
        bases_text = [head.stdout if head.returncode == 0 else None]
        merge_heads = git(root, "rev-parse", "--git-path", "MERGE_HEAD")
        mh = (root / merge_heads.stdout.strip()) if merge_heads.returncode == 0 else None
        if mh and mh.is_file():
            for sha in mh.read_text().split():
                other = git(root, "show", f"{sha}:{LOCK}")
                bases_text.append(other.stdout if other.returncode == 0 else None)

    try:
        new = lock_packages(new_text)
        bases = [lock_packages(t) for t in bases_text]
    except tomllib.TOMLDecodeError as exc:
        print(f"{PROG}: cannot parse uv.lock: {exc}", file=sys.stderr)
        return 1
    fresh = new_packages(new, bases)
    if not fresh:
        print(f"{PROG}: no new registry versions in uv.lock")
        return 0

    cfg = load_config(root)
    allow = parse_allow(list(cfg["allow"])) | parse_allow(
        os.environ.get("HARNESS_RELEASE_AGE_ALLOW", "").split(",")
    )
    now = datetime.now(UTC)
    fixture = os.environ.get("HARNESS_PYPI_FIXTURE")
    to_check = [p for p in fresh if p.id not in allow]
    if fixture:
        releases = resolve(to_check, fixture_lookup(Path(fixture)), None)
    else:
        cache_path = None
        if root:
            common = git(root, "rev-parse", "--git-common-dir")
            if common.returncode == 0:
                cache_path = (root / common.stdout.strip()) / "harness-ci" / "pypi-cache.json"
        cache = Cache(cache_path, now)
        releases = resolve(to_check, pypi_lookup, cache)
        cache.save()

    blocks = judge(
        fresh,
        releases,
        now=now,
        min_age_days=float(cfg["min_age_days"]),
        block_sdist_only=bool(cfg["block_sdist_only"]),
        allow=allow,
    )
    if blocks:
        report(blocks)
        return 1
    print(f"{PROG}: {len(fresh)} new version(s) in uv.lock pass")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
