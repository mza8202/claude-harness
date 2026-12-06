# Building a Claude Code harness, step by step

A *harness* is everything around the model that makes its work in your repository
predictable: what it reads first, what it may run, what it is stopped from doing,
who it delegates to, and the one command that decides whether work is done.

This guide is the order to build one in, with the reason each layer exists. The
`harness` plugin and the scaffold in this repository are one finished
implementation of it, for Python projects; the steps work for any stack.

> **Easiest path:** install the plugin and run `/harness:init` in your repo (see
> the README). It does steps 1–7 for you and interviews you for the parts only you
> know. Read on to understand what it built, and to grow it afterwards.

---

## Step 1 — A small root `CLAUDE.md`, and progressive discovery

`CLAUDE.md` at the root is loaded into **every** session, so every line costs
context in every task. Put in it only what applies everywhere:

1. One paragraph: what the product is.
2. **Standing rules** — bold one-liners, each with its reason, each naming the
   hook or script that enforces it if one does.
3. **Commands** — the handful that matter, one comment each.
4. **Layout table** — `Path | What it is | Read when working there`, pointing at
   nested files.
5. **Reference documentation — read on demand** — `Topic | Doc` table pointing
   into `docs/`.

Then push everything else *down*:

- **Nested `CLAUDE.md`** in each directory that has its own conventions (an
  independently built package, the tests tree, an infrastructure folder). Claude
  loads it when it works there. Skeleton: what the directory is, Layout,
  **Non-negotiable conventions**, Tests, Commands.
- **`docs/architecture/`** for the long explanations, linked from the Reference
  table. Read only when the task needs them.
- **Skills** for procedures that are used occasionally (their description is
  always visible; their body loads only when invoked).

That chain — root file → nested file → docs → skills — is *progressive
discovery*: Claude always knows where the detail is, without carrying it.

Add an `AGENTS.md` that only points at `CLAUDE.md`, so other agents find the same
instructions without a second copy that drifts.

## Step 2 — Permissions in three tiers

`.claude/settings.json`, committed:

- **allow** the repo's safe commands **by name** (`uv run pytest`,
  `python3 scripts/ci_local.py`, read-only git), not wildcards like `uv run:*` —
  a wildcard lets the next deploy script through unprompted.
- **ask** for anything outward-facing: pushes to main, merges, releases, deploys.
- **deny** reads of `.env` files.

Without the allow list, every pipeline stalls on prompts; without the ask list,
auto mode can ship.

## Step 3 — `docs/` with numbered files, and a checker

```
docs/architecture/   current reference, kept true to the code
docs/plans/          historical intent — not documentation
docs/issues/         the backlog; TODOs point here
docs/runbooks/       procedures a human runs once, with credentials
```

Every file is `NNNN-slug.md`, numbered by a script (`new_doc.py`), never by
hand — two parallel sessions picking "the next number" collide. Rename freely,
renumber never: the number is the identifier.

**A convention without a checker decays.** `check_docs.py` (naming + every
relative link and backticked `docs/…` path resolves) and `check_todos.py` (every
`TODO` reads `TODO(ISSUE-NNNN)` and the issue exists) run in the pre-commit hook
and the gate. Plans go in the repo too: one that lives only in a transcript is
invisible to the next session.

## Step 4 — One gate command

Pick **one** command that means "done": lint, format check, types, tests, doc
checks. Here it is `python3 scripts/ci_local.py`, with groups declared in
`harness.toml`. Then put "run it before reporting done; never report success on a
subset" in `CLAUDE.md` and in the developer agent.

Why one command: anything an agent has to remember, it will eventually skip. A
list of six checks becomes four under time pressure. One command means "all
checks passed" always means the same thing.

When the gate gets slow, make it *scoped* rather than smaller: `ci_local.py`
records each green group in a ledger shared by all worktrees and skips a group
only when a recent pass, on an ancestor commit, already proves it for the current
tree (or the diff since misses the group's paths). `--plan` prints the proof. A
weekly full pass catches anything the scoping rules miss.

Back it with a **pre-commit hook** in `.githooks/` (`git config core.hooksPath
.githooks`): the fast checks, the supply-chain check, secret scanning, and the
formatter on staged files — refusing to auto-fix a partially staged file, which
would sweep unstaged edits into the commit.

## Step 5 — Hooks for the rules that must not be skipped

Write a rule in `CLAUDE.md` first. Promote it to a hook only when breaking it is
expensive. The four here:

| Hook | Event | Why |
|---|---|---|
| `worktree_gate` | PreToolUse Edit/Write | Parallel sessions share the main checkout; edits there collide. Deny and say "EnterWorktree". |
| `release_guard` | PreToolUse Bash | Pushes to main, merges, deploys must reach a human in *every* permission mode. Parses the command — prefix rules miss `HEAD:main`, `+main`, bare `git push`. |
| `grill_gate` | PreToolUse ExitPlanMode | A plan presented before its decisions were asked carries the model's guesses as if they were yours. |
| `format_on_edit` | PostToolUse Edit/Write | Formatting noise never reaches review, and the pre-commit formatter rarely has work. |

Rules for hooks that don't hurt you:

- **Fail open** on internal errors (a crashing hook must not brick the session);
  a release guard fails to *ask*, not to allow.
- **Never deadlock.** Block once per session, or give an escape hatch the *user*
  sets (`CLAUDE_ALLOW_MAIN_EDITS=1`), and say so in the denial message.
- **The denial message is an instruction.** Tell the model exactly what to do
  next.
- **Hooks see tools, not intentions.** The edit gate cannot see `sed -i`; say in
  `CLAUDE.md` that routing around it is not allowed. Keep plain `ask` permission
  rules as a backstop in case the hook is missing.
- **Parse transcripts structurally.** A hook that greps the transcript for an
  opt-out phrase will be disabled by the model *reading the hook's own docs*.
  Trust only the user's text blocks and the assistant's tool calls.
- **Self-tests.** A parser like the release guard ships with `--self-test`, run
  by the test suite.
- **Opt in per repo.** Plugin hooks here act only where `harness.toml` exists,
  so enabling the plugin globally is safe.

## Step 6 — Subagents with narrow roles

Five roles, each a markdown file with a persona, a method, a fixed severity
vocabulary, and "if it's clean say so in a sentence and stop":

- `architect` — two modes: **design** (ends with *Open decisions*) and
  **adversarial review** (assumptions marked verified / unverified / false,
  verdict approve / approve-with-fixes / needs rework).
- `developer` — builds the approved plan, runs the gate, never reports success
  over a red check.
- `qa`, `code-reviewer`, `security` — reviewers. Read-only by tools (no Edit/Write),
  and honest that Bash makes that a convention, not a sandbox.

Use the strongest model where judgement matters, a cheaper one for volume work
(QA, and in `/harness:feature`'s fan-out the scouts and slice developers). The last section of each agent says "read `CLAUDE.md` and the nested one" —
that is what keeps the agents generic and the repo specific.

## Step 7 — Workflows that chain them

`/harness:feature` is the pipeline:

1. architect designs → **the main session grills the Open decisions** (a subagent
   cannot interview the user) → a *second* architect attacks the plan (an author
   reviewing their own plan agrees with itself);
2. developer builds and passes the gate;
3. qa + code-reviewer + security **in parallel**; findings pooled by severity;
   fixes go to the **same** developer and re-reviews to the **same** reviewers
   (`SendMessage`), so nobody re-reports fixed issues; **capped at 3 rounds**,
   then escalate to the human;
4. a fresh architect brings the docs in line with what was actually built.

It never commits. The human reviews the tree.

**Fan-out.** `/harness:feature --agents N` (1–5, default 5) caps how many agents
each stage runs at once; Verify never runs fewer than three, and `--agents 1` is
the serial pipeline above, exactly. With room to spread:

- **Plan:** Sonnet `Explore` scouts, one per area the request touches (up to 3),
  feed the architect; factual questions that come up in the grilling go to
  scouts too. Up to three adversarial reviewers attack the plan in parallel,
  each through a lens — design, security, ops and cost — and the worst verdict
  wins.
- **Build:** at N ≥ 3, and only when the plan's **Work breakdown** has two or
  more slices, an Opus *lead* developer lands the shared contract (types, API
  shapes, migrations, every new dependency) alone, then Sonnet *slice*
  developers build in the same working tree at once. Each owns its listed files
  and their unit tests, edits nothing else, runs no tree-changing git, lints
  only its own files, and never runs the gate; anything it needs elsewhere goes
  in its report as an off-slice edit. A stage-2 qa may write the new integration
  and e2e tests meanwhile. The lead then applies the off-slice edits, fixes the
  seams and runs the gate once.
- **Verify:** qa, security and one code-reviewer per area the diff spans, up to
  the plan's **Parallelism** count. Fix rounds go to each finding's owner —
  slice, qa or lead — and the lead re-runs the gate before the re-check.

Why one tree and not a worktree per slice: the contract must be visible to every
slice the moment the lead lands it, and merging slice branches back would be a
fourth stage nobody wants. File ownership, not isolation, keeps the slices apart;
the architect's adversarial review checks the breakdown for overlaps.

Smaller workflows are just commands or skills: `resolve-pr-comments` is a recipe
(paginate! `--slurp`), `grill-me` is a one-line alias that calls `grilling`.

## Step 8 — Memory, with conventions

Auto-memory lives outside the repo, per user. Keep it useful with the
`memory-conventions` skill: one typed fact per file (`user`, `feedback`,
`project`, `reference`), a one-line index in `MEMORY.md`, a **Why** and a
**How to apply** on each, absolute dates, delete what turns out wrong, and never
save what the repository already says. Anything that should bind everyone goes in
`CLAUDE.md` instead.

## Step 9 — Supply chain

New package versions are where most supply-chain attacks land, and they are
usually caught within days. So:

- `deps_add.py` runs `uv add --exclude-newer <7 days ago>` — it protects the
  *machine*, because by commit time an install has already run.
- the pre-commit `check_release_age.py` diffs `uv.lock` and blocks new versions
  younger than 7 days, and sdist-only versions (they run a build backend on
  install) at any age; it fails closed when PyPI cannot be reached.
- exceptions are set by the human only: `HARNESS_RELEASE_AGE_ALLOW` once, or
  `[supply_chain] allow` in `harness.toml` after review.

---

## Lessons carried over

- A convention without a checker decays.
- Anything an agent has to remember, it will eventually skip — collapse gates
  into one command.
- An ungated layer looks gated: when adding a gate, fix the existing failures in
  the same change, or the gate gets switched off.
- Gates must not deadlock; always name the escape hatch.
- Hooks see tool calls, not Bash side effects; pair each hook with a written rule.
- Keep `ask` permission rules as a backstop beside a parsing hook.
- Treat transcripts as attacker-adjacent input.
- Vendored skills stay byte-identical to upstream, pinned; add behaviour in a
  separate skill.

## Growing it

Add a layer when a failure shows you need it, not before:

- a recurring mistake → a line in the nested `CLAUDE.md`;
- the same mistake again → a checker in the gate;
- an expensive mistake → a hook;
- a recurring multi-step task → a skill;
- a recurring multi-role task → a command chaining agents.
