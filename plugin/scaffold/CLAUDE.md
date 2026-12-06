# CLAUDE.md

{{PRODUCT_SUMMARY}}

<!-- Keep this file short: it is loaded into every session. Everything that is
only needed sometimes lives in a nested CLAUDE.md (loaded when Claude works in
that directory) or in docs/ (read on demand, via the Reference table below). -->

## Standing rules

- **Plan first unless the change is very small.** For anything beyond a typo, a
  one-line fix or a config tweak, call `EnterPlanMode`, design the change, and
  present it with `ExitPlanMode`. Build nothing until it is approved.
- **Grill every plan before it is final.** Invoke the `grilling` skill and work
  the design tree with the user. Do not present a plan for approval while a
  decision in it is something you assumed rather than asked. The plugin's
  `grill_gate` hook blocks `ExitPlanMode` once per session to enforce this.
- **Every plan is written into `docs/plans/`** before any code is written,
  including plans approved in plan mode (which land outside the repo — copy them
  in). A plan that exists only in a transcript is invisible to the next session.
- **Never edit the main checkout while it is on `{{MAIN_BRANCH}}`.** Call
  `EnterWorktree` with a short name first. The `worktree_gate` hook denies
  Edit/Write there; it cannot see Bash, so do not write through `sed -i` or
  redirects either. A deliberate edit on `{{MAIN_BRANCH}}` needs
  `CLAUDE_ALLOW_MAIN_EDITS=1`, set by the user.
- **Pushes to `{{MAIN_BRANCH}}`, merges, releases and deploys always ask the
  user.** The `release_guard` hook forces the prompt in every permission mode;
  never route around it (another spelling, a wrapper script, `bash -c`). Pushing
  your own feature branch needs no prompt.
- **`python3 scripts/ci_local.py` is the gate.** Run it before reporting any work
  done. If it fails, the change is not done. Never report success on a subset.
- **When the pre-commit hook blocks a commit, fix and retry — never
  `--no-verify`.**
- **Add dependencies with `python3 scripts/deps_add.py`**, never a bare `uv add`
  or `pip install`: it refuses versions younger than the minimum release age.
  When the release-age check blocks a commit, report the versions it named and
  stop. `HARNESS_RELEASE_AGE_ALLOW` and `[supply_chain] allow` are set by the
  user, never by Claude.
- **Every markdown file under `docs/` is named `NNNN-slug.md`.** Never pick the
  number by hand: `python3 scripts/new_doc.py <folder> <slug>` allocates it.
  `README.md` is the only exception.
- **Every `TODO` names an issue:** `TODO(ISSUE-NNNN)`, and
  `docs/issues/NNNN-*.md` must exist. `scripts/check_todos.py` enforces it.
{{STANDING_RULES}}

## Commands

```bash
python3 scripts/ci_local.py          # every gate, scoped to what changed — run before reporting done; --plan | --full
python3 scripts/new_doc.py <folder> <slug>   # a numbered doc in docs/<folder>/
python3 scripts/deps_add.py <pkg> [--dev]    # uv add, only versions >= the minimum release age
{{COMMANDS}}
```

**`scripts/ci_local.py` is the contract.** It runs the groups declared in
`harness.toml` (`[ci.groups.*]`) in parallel. A group is skipped only when a
recorded green pass from the last 6.5 days already proves it for this content
tree, uncommitted files included; `--plan` shows each group's proof, or why it
runs. The ledger lives in the git common dir, so every worktree shares it.

## Repository layout

| Path | What it is | Read when working there |
|---|---|---|
{{LAYOUT_ROWS}}

## Subagents

From the `harness` plugin. Delegate to them rather than doing their work inline.

| Agent | For |
|---|---|
| `architect` | Designing a change, and adversarially reviewing a plan before it is built |
| `developer` | Implementing an approved plan |
| `qa` | Writing and running tests |
| `security` | Threat-modelling a change — authz, least privilege, secrets, data exposure |
| `code-reviewer` | Correctness, simplicity, idiom, maintainability |

`/harness:feature <description>` runs all five as a pipeline: plan → grill →
adversarial review → build → parallel QA/review/security with a bounded fix loop
→ documentation update. It does not commit. Plan, build and verify fan out to
several agents at once: Sonnet scouts and up to three parallel plan reviewers; an
Opus lead developer plus one Sonnet developer per slice when the plan's work
breakdown splits; one code-reviewer per area when the diff spans several.
`/harness:feature --agents N` (1–5, default 5) caps every stage except verify,
which never runs fewer than three; `--agents 1` is the serial pipeline.

## Reference documentation

Read on demand — none of it is loaded by default.

| Topic | Doc |
|---|---|
| Stack, data flow, environment variables | `docs/architecture/0001-overview.md` |
{{REFERENCE_ROWS}}

`docs/architecture/` is kept true to the code. `docs/plans/` is a historical
record of intent, not a description of the current code — do not trust it as
documentation. `docs/issues/` holds open and deferred work. `docs/runbooks/` holds
procedures a human executes once with credentials.
