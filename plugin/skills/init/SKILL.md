---
name: init
description: Install the harness scaffold into the current repository and tailor it — CLAUDE.md, harness.toml, docs/, scripts/, git hooks, settings — by interviewing the user. Use when the user runs /harness:init or asks to set up the harness, the gates or the docs structure in a repo.
disable-model-invocation: true
---

# Set up the harness in this repository

You are installing the repo-owned half of the harness (the plugin is the other
half and is already active, or this skill would not be running). Work through the
steps in order and narrate each in one line.

## 1. Preconditions

- The current directory must be inside a git repository. If it is not, ask
  whether to `git init` it.
- Note the current branch. If it is the main branch and the user is not in a
  worktree, call `EnterWorktree` with the name `harness-init` before writing
  anything — the scaffold is a normal change and goes through review like one.
- Check the toolchain and report what is missing (do not install anything):
  `python3 --version` (needs 3.11+), `uv --version`, `ruff --version`,
  `gitleaks version` (optional), `gh --version` (optional).

## 2. Copy the scaffold

Run, from the repository root:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scaffold.py" . --dry-run
```

Show the user what would be created and what already exists (and would be
skipped). Ask whether to keep the optional GitHub Actions workflow
(`.github/workflows/ci.yml`); the default is **no** — the local gate is the
contract, and Actions minutes cost money. Then run it for real, adding
`--no-workflow` unless they want it. Never pass `--force` unless the user asks for
a specific file to be overwritten.

The script prints the `{{PLACEHOLDER}}` tokens left in the copied files. Those are
what the interview fills.

## 3. Interview (use the `grilling` skill's round format)

Look up every *fact* yourself first — read `pyproject.toml`, the directory tree,
existing README, existing CI config, existing test layout. Only *decisions* go to
the user. Ask the whole frontier per round, each question with your recommended
answer. Typical frontier:

1. **Product summary** — one paragraph for the top of `CLAUDE.md` (draft it from
   the README and ask them to correct it).
2. **Layout table** — the top-level source directories, what each is, and which
   ones deserve their own nested `CLAUDE.md` (an independently built or tested
   unit, or one with conventions that differ from the rest).
3. **Commands** — install, run, test, lint, typecheck, build; confirm what you
   inferred from `pyproject.toml`.
4. **CI groups** — the `[ci.groups.*]` in `harness.toml`: which commands, which
   path globs select each group. Start from the defaults (repo, lint, types,
   tests) and adjust to what exists (e.g. drop `types` if there is no type
   checker, add an `integration` group if tests need services).
5. **Release guard** — the project's deploy/release commands, for
   `[release_guard].deploy_patterns`, and the main branch name.
6. **Standing rules** — anything the user always wants enforced or always wants
   to be asked about (each becomes a bold one-liner in `CLAUDE.md`'s Standing
   rules, with its reason).
7. **Plugin source** — if they will push the harness repo to GitHub, its
   `owner/name`, for `{{HARNESS_GITHUB_REPO}}` in `.claude/settings.json`; else
   remove the `extraKnownMarketplaces` block.

## 4. Write the answers in

- Replace every `{{PLACEHOLDER}}`; then `grep -rn '{{' CLAUDE.md AGENTS.md harness.toml .claude docs scripts .githooks`
  must print nothing.
- Create each nested `CLAUDE.md` agreed in step 3 with the skeleton: one line on
  what the directory is, **Layout**, **Non-negotiable conventions**, **Tests**,
  **Commands**.
- Fill in the shipped `docs/architecture/0001-overview.md` (do not create a new
  one with `new_doc.py` — that would be 0002) with the stack, the layout, the data
  flow and the environment variables you found.
- If the project has no deploy command, delete the `{{DEPLOY_COMMAND}}` entries
  from `.claude/settings.json` (`permissions.ask`) and `harness.toml`
  (`deploy_patterns`) rather than filling them.
- Tell the user that each collaborator runs
  `claude plugin install harness@claude-harness --scope project` once:
  `enabledPlugins` in the committed settings suggests the plugin but does not
  install it.
- If `pyproject.toml` lacks `ruff`, `pytest` or the type checker the CI groups
  call, add them as dev dependencies with `python3 scripts/deps_add.py --dev <pkg>`.

## 5. Prove it

Run, and report the real output of each:

```bash
python3 scripts/check_docs.py
python3 scripts/check_todos.py
python3 scripts/ci_local.py --plan
python3 scripts/ci_local.py
```

If existing code fails a newly added gate (lint, types), do **not** loosen the
gate silently: report the count, and ask whether to fix the code now or open an
issue (`python3 scripts/new_doc.py issues <slug>`) and narrow the gate's paths
until it is fixed.

## 6. Finish

Summarise what was created, what the user decided, and what is still open. Do not
commit unless the user asks; say what the commit would contain.
