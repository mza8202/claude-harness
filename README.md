# claude-harness

A transferable [Claude Code](https://claude.com/claude-code) harness for Python
projects. It has two halves:

- **The `harness` plugin** brings the *behaviour*: agents, workflows, skills and
  guard hooks. It is installed once per machine or project.
- **The scaffold** contains the *files a repository must own*: `CLAUDE.md`,
  `harness.toml`, `docs/`, `scripts/`, the git hooks and `.claude/settings.json`.
  `/harness:init` copies it into a repo and interviews you to tailor it.

[`docs/GUIDE.md`](docs/GUIDE.md) explains the concepts step by step: progressive
discovery, permissions, numbered docs, the single gate, hooks, subagents,
workflows, memory and supply chain. Read it if you want to build or grow a
harness by hand.

## Install

```bash
# from a local clone
claude plugin marketplace add ~/git/claude-harness
# or, once pushed:  claude plugin marketplace add <owner>/claude-harness
claude plugin install harness@claude-harness
```

Then, in the repository you want to set up:

```
/harness:init
```

To try the plugin without installing it, run `claude --plugin-dir ~/git/claude-harness/plugin`.

## What you get

| Piece | Where | What it does |
|---|---|---|
| `architect`, `developer`, `qa`, `security`, `code-reviewer` | `plugin/agents/` | Role subagents with fixed severity scales. The architect has a design mode, which ends with Open decisions, and an adversarial-review mode. |
| `/harness:feature` | `plugin/commands/feature.md` | Runs plan → grill → adversarial review → build → parallel QA/review/security, with at most 3 fix rounds, then a docs update. It never commits. `--agents N` (1–5, default 5) fans stages out: scouts and up to three plan reviewers, a lead developer plus slice developers in one tree, one code-reviewer per area. `--agents 1` is the serial pipeline. |
| `/harness:resolve-pr-comments` | `plugin/commands/` | Fixes GitHub review comments and resolves their threads (paginated). |
| `grilling`, `/harness:grill-me` | `plugin/skills/` | Interviews you on the design tree in rounds. Vendored from [mattpocock/skills](https://github.com/mattpocock/skills) (MIT) at `fe3b143d813e`; keep the files byte-identical. |
| `memory-conventions` | `plugin/skills/` | Typed, one-fact-per-file auto-memory. |
| `/harness:init` | `plugin/skills/init/` | Scaffolds a repo and fills it in. |
| `worktree_gate` | `plugin/hooks/` | Denies Edit/Write in the main checkout while it is on the main branch. Override: `CLAUDE_ALLOW_MAIN_EDITS=1`. |
| `release_guard` | `plugin/hooks/` | Asks before pushes to protected branches, force pushes, merges, releases and deploys. It parses the command and has a `--self-test`. |
| `grill_gate` | `plugin/hooks/` | Blocks `ExitPlanMode` once per session until `grilling` has run. |
| `format_on_edit` | `plugin/hooks/` | Runs `ruff format` and `ruff check --fix` on each edited file. |
| `scripts/ci_local.py` | scaffold | The single gate. Groups come from `harness.toml`, run in parallel, and are scoped by a ledger of recorded green passes shared across worktrees. `--plan` shows the proof for each group. |
| `scripts/check_docs.py`, `check_todos.py`, `check_large_files.py`, `new_doc.py` | scaffold | Numbered docs, link integrity, `TODO(ISSUE-NNNN)`, and a size limit. |
| `scripts/deps_add.py`, `check_release_age.py` | scaffold | Rules on new dependencies: a minimum release age of 7 days, sdist-only versions blocked, fails closed. |
| `.githooks/pre-commit` | scaffold | Runs the checks above, then gitleaks, then ruff on staged files (refusing partially staged files). |

The hooks are **opt-in per repository**: they act only where a `harness.toml`
exists at the repo root, so enabling the plugin globally is safe. The hooks and
scripts use only the Python 3.11+ standard library.

## Develop

```bash
uv run pytest -q                      # hooks, ci_local, supply chain, scaffold
python3 plugin/hooks/release_guard.py --self-test
python3 plugin/scaffold/scripts/ci_local.py --self-test
```

`plugin/scaffold/` is copied verbatim into target repos. Placeholders read
`{{LIKE_THIS}}`, and `scaffold.py` lists the ones left after copying.
