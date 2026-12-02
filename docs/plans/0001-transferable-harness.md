# Plan: a transferable Claude Code harness (`~/git/claude-harness`)

## Context

The storybook-voices repo has a mature Claude Code harness:
- subagents and a `/feature` pipeline;
- grilling before plans;
- hooks (worktree gate, grill gate, format-on-edit, release guard);
- progressive-discovery CLAUDE.md tree;
- numbered `docs/` with checkers, `TODO(ISSUE-NNNN)`;
- one recorded CI gate (`ci:local`);
- typed memory.

The user wants the same concepts in a different, **Python** project, built from scratch: not this repo's source.

Decisions made with the user:
- **Packaging: both.**
  - A Claude Code **plugin** carries behaviour: agents, skills, commands and hooks.
  - A **scaffold** carries the files a repo must own: CLAUDE.md, `docs/`, `scripts/`, `.githooks/`, settings.
- **Location:** a new standalone git repo `~/git/claude-harness`, which is also a local plugin marketplace.
- **Stack:** Python. Hooks and scripts are **stdlib-only python3**, `uv` runs the gates, `ruff` formats.
- **Hooks:** worktree-before-main-edit, grill-before-plan, format-on-edit (ruff), and the full release guard. The release guard is a Python port of the command parser, with self-tests.
- **Gate:** a config-driven port of `ci:local`, with groups in TOML, a parallel pool, a green-pass ledger and path scoping.
- **Plugin content:** the five roles + `/feature`, grilling (+ grill-me alias), resolve-pr-comments, memory conventions.
- **Not carried:** the dev-branch isolated stack, and project-specific rules (PostHog, Clerk, Biome, deploy scripts).
- **Install:** `/harness:init` skill runs `scaffold.py`, then interviews the user to fill in the project-specific parts.
- **Grilling round (Q1–Q10):**
  1. Hooks do nothing unless the repo has `harness.toml`.
  2. The plugin is installed from a local path for now. The scaffolded settings.json lists the marketplace (`extraKnownMarketplaces`/`enabledPlugins`) with a GitHub source placeholder, which works once the user pushes the repo.
  3. Supply chain:
     - `scripts/deps_add.py` runs `uv add` with `--exclude-newer <now-7d>`.
     - A pre-commit `check_release_age.py` diffs `uv.lock` and looks up each new or changed version's upload time on PyPI via the JSON API, with a 7-day cache. It **fails closed when PyPI can't be reached**.
     - **New sdist-only versions are blocked whatever their age.**
     - The one-off override is the env var `HARNESS_RELEASE_AGE_ALLOW=pkg==ver`, which only the user sets.
     - Permanent exceptions go in `harness.toml [supply_chain] allow` as exact `pkg==ver` entries; Claude never adds them unasked.
     - gitleaks runs if it is installed.
  4. An optional `.github/workflows/ci.yml` runs `ci_local.py --full` on PRs. `/harness:init` asks whether to keep it.
  5. Models: opus for architect, developer, code-reviewer and security; sonnet for qa.
  6. The plugin is named `harness`: `/harness:init`, `/harness:feature`, `/harness:grill-me`, `/harness:resolve-pr-comments`.
  7. Docs folders: architecture, plans, issues, runbooks.

## Layout of `~/git/claude-harness`

```
.claude-plugin/marketplace.json        # local marketplace listing plugin "harness"
plugin/
  .claude-plugin/plugin.json
  agents/{architect,developer,qa,security,code-reviewer}.md   # stack-neutral; last section says "read CLAUDE.md + nested"
  commands/{feature,resolve-pr-comments}.md
  skills/grilling/SKILL.md
  skills/grill-me/SKILL.md             # disable-model-invocation alias → grilling
  skills/memory-conventions/SKILL.md   # typed one-fact-per-file memory, MEMORY.md index, Why/How to apply
  skills/init/SKILL.md                 # /harness:init: run scaffold, then interview to fill placeholders
  hooks/hooks.json                     # wires the 4 hooks via ${CLAUDE_PLUGIN_ROOT}
  hooks/{format_on_edit,worktree_gate,grill_gate,release_guard}.py
  hooks/_common.py                     # stdin JSON, fail-open, repo config lookup, deny/ask helpers
scaffold/                              # copied verbatim into a target repo (placeholders {{...}})
  CLAUDE.md                            # product line, Standing rules, Commands, Layout table, Subagents, Read-on-demand table
  AGENTS.md                            # pointer to CLAUDE.md
  harness.toml                         # per-repo config: hook toggles, main branch, formatter cmd, release patterns, [ci.groups]
  .claude/settings.json                # 3-tier permissions (allow named safe cmds, ask deploy/merge/push-main, deny .env reads); enables plugin
  .githooks/pre-commit                 # check_docs, check_todos, large files, ruff on staged (partial-staging safe)
  docs/{architecture,plans,issues,runbooks}/README.md  + issue template
  scripts/{new_doc,check_docs,check_todos,check_large_files,check_release_age,deps_add,ci_local}.py
  .github/workflows/ci.yml             # optional; init asks
scaffold.py                            # copy scaffold → target (no overwrite without --force), set core.hooksPath, render placeholders
docs/GUIDE.md                          # the step-by-step "how to build/grow a harness" the user asked for
docs/plans/0001-transferable-harness.md  # this plan
tests/                                 # pytest: hooks' self-tests, ci_local ledger logic, scaffold into tmp repo
README.md
```

**Opt-in by repo:** each plugin hook does nothing unless the repo has a `harness.toml`. This keeps the plugin safe to enable globally, so the worktree gate never fires in unrelated repos.

## Components (what each port does)

- **Hooks** follow the existing skeleton (`.claude/hooks/worktree-before-main-edit.mjs`): read stdin JSON, **fail open**, and give every hook an escape hatch. Each gives its verdict as `hookSpecificOutput.permissionDecision` (deny/ask), or as exit 2 + stderr for the grill gate.
  - `worktree_gate`: Edit/Write/MultiEdit/NotebookEdit. Allows edits when in a linked worktree, on a non-main branch, or on a gitignored path. Otherwise it denies and says "EnterWorktree". Escape: `CLAUDE_ALLOW_MAIN_EDITS=1`.
  - `grill_gate`: ExitPlanMode.
    - Parses the transcript structurally. It trusts only assistant `Skill` tool_use blocks for `grilling`, plus user text opt-outs, and never `tool_result` (the lesson from issue 0003).
    - Blocks once per session, using a marker file.
  - `format_on_edit`: PostToolUse. Runs `ruff format` + `ruff check --fix` on the edited `.py` file. The command is configurable in `harness.toml`. It is silent and skips when ruff is missing.
  - `release_guard`: Bash. A port of `ask-before-release.mjs`:
    - splits on `&& || ; |` and newlines, tokenizes with shlex, strips env/`command` prefixes;
    - follows `cd` / `git -C`, and resolves a bare `git push` via `@{push}`/`@{upstream}`;
    - "asks" on push to main/master, force/delete pushes, `gh pr merge`, `gh release`, and deploy patterns from `harness.toml`;
    - asks on parse errors if a guarded word is present;
    - `--self-test` runs about 45 cases.
- **Agents/commands:** generalised from `.claude/agents/*.md` and `.claude/commands/feature.md`.
  - Kept: the severity vocabularies, "say what you didn't review, don't pad", and the architect's two modes with Open decisions.
  - Kept in `/feature`: plan → grill → separate adversarial architect → build → parallel qa/review/security → same-instance fixes via SendMessage, ≤3 rounds → docs update. No commit.
  - The gate command becomes `uv run scripts/ci_local.py`. Plans are created via `scripts/new_doc.py plans <slug>`.
- **`ci_local.py`** (about 600 lines, stdlib + `tomllib`):
  - Groups come from `harness.toml` `[ci.groups.<name>]`, each with `cmds` and `paths` globs.
  - Runs in a process pool and logs to `logs/ci/<group>.log`. The first failure cancels the rest.
  - Keeps a lock and a ledger in `$(git rev-parse --git-common-dir)/harness-ci/ledger.json`.
  - A group is skipped when a recorded pass meets all of:
    - same env fingerprint (python version + `uv.lock` hash);
    - under 6.5 days old;
    - on an ancestor of HEAD;
    - on the identical tree (uncommitted files included), or the diff since that pass misses the group's globs.
  - The `repo` group always reruns, and a full pass is forced weekly.
  - Flags: `--plan` (prints each group's proof), `--full`, `--self-test`.
- **Doc tooling:**
  - `new_doc.py` takes the next `NNNN`, never reusing one; issues get the skeleton.
  - `check_docs.py` checks naming and link integrity over relative links plus backticked `docs/…md`.
  - `check_todos.py` enforces `TODO(ISSUE-NNNN)`, and the issue must exist.
  - All of these are ports of the `scripts/*.mjs` equivalents.
- **`/harness:init`:**
  1. Runs `scaffold.py <repo>` and sets `git config core.hooksPath .githooks`.
  2. Grills the user on: the product summary, the layout table rows (and which dirs get a nested CLAUDE.md), the commands, the `[ci.groups]`, the deploy patterns for the release guard, and the main branch name.
  3. Writes the answers into the placeholders.
  4. Creates `docs/architecture/0001-overview.md`.
- **`docs/GUIDE.md`:** the step-by-step order for growing a harness, with the why for each layer:
  1. CLAUDE.md + read-on-demand table
  2. permissions
  3. docs layout + checkers
  4. gate
  5. hooks
  6. agents
  7. `/feature`
  8. memory

  It ends with the lessons list: a convention without a checker decays; gates must not deadlock; hooks don't see Bash; keep `ask` rules as a backstop; parse transcripts structurally.

## Verification

1. `uv run pytest` in `~/git/claude-harness`. It covers:
   - the hook self-tests: release_guard cases, plus the worktree and grill gates fed synthetic stdin and transcripts;
   - the ci_local ledger logic, using temp git repos for same-tree skip, diff-outside-globs skip, the stale-pass rerun and the weekly full pass;
   - scaffold into a temp repo, followed by `check_docs`/`check_todos` passing.
2. End-to-end in a throwaway Python repo under the job tmp dir:
   1. Scaffold it, with a sample `[ci.groups]` (ruff, pytest).
   2. Run `ci_local.py` twice; the second run skips with proof shown in `--plan`.
   3. `claude --plugin-dir ~/git/claude-harness/plugin -p …` checks:
      - an edit on main is denied;
      - ExitPlanMode is blocked once;
      - `git push origin main` prompts;
      - a `.py` edit gets formatted.
3. The repo is committed locally in `~/git/claude-harness` (a new repo, no remote). Pushing to GitHub is left to the user.

## Final report to user

Contents:
- the repo path;
- the install commands: `/plugin marketplace add ~/git/claude-harness`, `/plugin install harness@claude-harness`, then `/harness:init` in the new repo;
- a short summary of the step-by-step guide.
