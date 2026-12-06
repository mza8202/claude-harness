---
description: Run the full agent pipeline for a feature — architect plans and adversarially reviews, developers build, QA + code review + security verify in parallel, loop until clean, architect updates the docs. `--agents N` (1–5, default 5) caps how many agents each stage runs at once
---

# Feature pipeline

Build `$ARGUMENTS` by running the four stages below in order. Do not skip a stage,
do not run stage 3 before stage 2 finishes, and do not do the work yourself — each
stage belongs to its agent.

Tell the user which stage you are entering as you go, in one line, and name the
number of agents it is using. Keep the narration short; the agents' findings are
the interesting part.

---

## Fan-out

**Read N first.** `$ARGUMENTS` may carry `--agents N` or `--agents=N` as its first
or last token. Take N from it and drop it from the feature request. With no
`--agents` at all, N is 5. If `--agents` is there but its value is missing or not
a whole number, stop and ask the user for it — never fall back to 5 silently. If
N is below 1 or above 5, clamp it to 1 or 5 and tell the user you did.

**N caps every stage except Verify, which never runs fewer than three. A parallel
build needs N ≥ 3.** N is the most agents running at the same time within one
stage:

| Stage | Count |
|---|---|
| Plan — scouts | `min(areas touched, 3, N)`; **none at N = 1**. With more areas than scouts, a scout takes more than one area |
| Plan — adversarial reviewers | `min(applicable lenses, 3, N)`, at least 1. When capped, take the lenses in the order of the reviewer table |
| Build | The single-developer flow in stage 2 (no lead/slice split, no qa in stage 2), unless N ≥ 3 and the plan's **Work breakdown** has 2 or more slices. Then a lead, plus slice developers up to N − 1 with a stage-2 qa, or up to N without one |
| Verify | `max(3, min(plan's verify count, N))`; 3 when the plan has no **Parallelism** section. qa and security take two places; the rest are code-reviewers |

An **area** is a top-level part of the repository as the root `CLAUDE.md`'s
repository layout table names it — a package, a service, an infrastructure
project. A repo with one area has one scout and one code-reviewer.

**`--agents 1` is the pipeline as it was before fan-out, exactly:** no scouts, no
Parallelism or Work breakdown sections, one adversarial reviewer, one developer
that runs the gate itself, and stage 3's three reviewers in one message.

A stage that fans out does so in **one message with several Agent calls**, so the
agents run at the same time. Never spawn them one message at a time.

N is also the cost dial: at the default, a stage can run up to 5 agents at once.
Scouts, slice developers and `qa` run on Sonnet; the architects, the lead
developer, the code-reviewers and `security` run on Opus.

---

## Stage 1 — Plan, grill it, then attack it

**If a plan already exists** — the user just came out of plan mode, or pointed at a
file in `docs/plans/` — use it. Do not re-plan. If it came from plan mode it lives
outside the repo, so copy it in first with `python3 scripts/new_doc.py plans <slug>`: every
plan belongs in the repo, under an allocated number, before any code is written. A
plan that came out of plan mode has already been grilled, so skip to the
adversarial review.

If N ≥ 3 and that plan has no **Parallelism** or **Work breakdown** section, first
spawn an `architect` in **design mode**, tell it N, and have it add both sections
and change nothing else. That instance is the **first architect** from then on. At
N ≤ 2, leave the plan as it is.

**Otherwise**, scout first, then design.

### Scouts (skipped at N = 1)

Spawn the built-in `Explore` agent for the areas the request touches, up to the
count in the fan-out table, all in one message. Pass each one the Agent tool's
**`model: "sonnet"`** parameter. Tell each to report the existing patterns,
utilities, files and constraints in its areas that bear on the request.

### Design

Spawn `architect` in **design mode** with the feature request, the scouts'
findings (if any) and N. It creates the plan with
`python3 scripts/new_doc.py plans <slug>` and ends it with an **Open decisions**
section. This is the **first architect**.

### Then grill the open decisions

**You run this yourself, in the main session — not the architect.** The architect
is a subagent with no channel to the user, so it cannot interview them. It found
the facts; putting the decisions to the user is your job.

Invoke the `grilling` skill (`harness:grilling`), seeded with the plan's **Open decisions**. Work the
design tree in rounds: ask the whole unblocked frontier at once, each question with
your recommended answer, and wait before the next round. If a question turns out to
be answerable from the codebase, it is a fact, not a decision — do not ask the user:

- A question about the plan's own reasoning goes to the first architect
  (`SendMessage`).
- A factual question about the codebase goes to a scout: one `Explore` agent per
  question, each with `model: "sonnet"`, up to N at once in one message. With more
  questions than N, some scouts take more than one. At N = 1, send factual
  questions to the first architect instead.

When the frontier is empty, send the answers back to the first architect and have
it revise the plan. Only then move on.

Skip the grilling only if the user has told you to. If they have, say so.

### Then adversarially review it, always

A plan approved in plan mode has been approved by a human, not attacked by an
architect. Spawn the reviewers, up to the count in the fan-out table, in one
message. None of them is the first architect: an author reviewing their own plan
agrees with itself. Give each one the original feature request and the plan, and
no other context from the first architect, so it can check the plan still solves
the thing that was asked for.

| Reviewer | Lens | When |
|---|---|---|
| `architect`, **adversarial review mode** | Does the plan meet the request; is the design sound; is the work breakdown sliced correctly | Always. At a count of 1, this is the only reviewer |
| `security` | Threat model of the plan, before any code exists | The plan touches auth, data, PII or infra |
| `architect`, **adversarial review mode** | Ops, cost, the hosting and plan limits in `CLAUDE.md`, rollout | The plan touches infra or deploy |

Pool their findings. The verdict table applies to the combined findings, and the
worst verdict among the reviewers wins:

| Verdict | What you do |
|---|---|
| Approve | Go to stage 2. |
| Approve with blocking items fixed | Send the findings back to the **first** architect (`SendMessage`, so it keeps its context), have it revise, then go to stage 2. If there is no first architect — the plan came in finished — spawn an `architect` in **design mode** to revise it; that instance is the first architect from then on. |
| Needs rework | Revise, then run a **fresh** adversarial review. If a second review round also says needs rework, stop and bring both rounds to the user — two failed reviews means the requirement is unclear, not that the plan needs a third pass. |

Show the user the verdict and any blocking findings before you start building,
along with the plan's **Parallelism** section if it has one. Then **carry on** —
this is not a pause point. `--agents N` is how the user caps the parallelism.

---

## Stage 2 — Build

Use the fan-out table to choose between the two flows below.

### A single developer

Spawn `developer` with:

- the approved plan,
- the adversarial review's accepted findings, so it builds the revised design rather
  than the original,
- an instruction to run `python3 scripts/ci_local.py` before reporting done, and
  to say which groups it skipped and on what proof (`--plan` shows them).

The developer reports what it changed and what it verified. If it reports a check
failing, do not advance to stage 3 — send it back.

### A lead and slices

All developers share this one working tree. **Lead mode** and **slice mode** in
`developer.md` say what each may touch and run; tell every developer its mode.
Keep the lead by `SendMessage` from the contract through integration and every
fix round.

Spawn a **stage-2 qa** only if the work breakdown names new integration or e2e
test files. Without one, its place goes to a slice, and stage 3 spawns a fresh
`qa`. If there are more slices than slice developers, give some developers more
than one slice. Never split a slice between two developers.

1. **Contract.** Spawn the lead in lead mode with the plan, the accepted findings
   and the work breakdown. The lead keeps the agent's own model (Opus): pass no
   `model` parameter. Wait for it to report the contract landed.
2. **Slices.** In one message, spawn:
   - one `developer` in slice mode per slice (or group of slices), each with the
     Agent tool's **`model: "sonnet"`** parameter, given the plan, its slice from
     the work breakdown and the lead's contract report;
   - the stage-2 qa, if there is one: a `qa` in **stage-2 mode** (`qa.md`), given
     the plan and the work breakdown.

   Wait for all of them.
3. **Integrate.** `SendMessage` the lead every slice's report. Once every slice has
   reported, any file is the lead's to edit: it applies the off-slice edits the
   slices reported, fixes the seams between slices, and runs
   `python3 scripts/ci_local.py` once. A gate failure in a test file the stage-2 qa
   wrote goes to that qa by `SendMessage`, not to the lead. If the qa says the test
   is right, the defect goes to the lead, which fixes it or routes it to its owner
   now that the slices are idle. Either way, the lead re-runs the gate afterwards.
   If a check is still failing, do not advance to stage 3 — send it back.

---

## Stage 3 — Verify, in parallel, and loop until clean

Spawn **all the reviewers in a single message** so they run concurrently:

- `qa` — write and run the tests, then report defects
- `code-reviewer` — quality, simplicity, maintainability
- `security` — threat-model the change

That is the floor of three. With a larger verify count, the code-reviewers number
the count minus two. Split the diff between them by area, each told which paths it
reviews; group areas onto one code-reviewer when there are more areas than
code-reviewers. Paths outside every area (`docs/`, `.claude/`, the root) go to the
first code-reviewer. Drop the places the diff cannot use — never run two
code-reviewers over the same paths.

If stage 2 ran a stage-2 qa, do not spawn a new `qa`: continue that one by
`SendMessage`, in the same message as the other spawns, and tell it stage 3 has
begun.

Give each of them the same context: the plan, the developer's report (the lead's,
in a parallel build), and the diff under review (`git diff` for uncommitted work,
or the branch range). Tell each one to review **only this change**, not the whole
repo.

### Deciding what goes back

Pool the findings from all the reviewers and sort by severity.

- **Blocking** and **Critical/High** → back to the developer. Always.
- **Should fix** / **Medium** → back to the developer, unless it is out of scope for
  this feature — in which case note it for the user and move on.
- **Consider** / **Low** → do **not** loop on these. Collect them and report them to
  the user at the end.

If nothing is blocking, stage 3 is done. Say so and go to stage 4.

### The loop

**After a single-developer build,** send the pooled findings to the **same**
`developer` instance via `SendMessage`, so it still has the context of what it
built, and wait for it to report the fixes.

**After a lead-and-slices build,** each round goes:

1. Split the pooled findings by the file they are in and that file's owner in the
   work breakdown. In one message, `SendMessage`:
   - each affected slice the findings in its files;
   - the stage-2 qa the findings in the test files it wrote, as fixes to make
     (`qa.md`: it edits only its files, runs nothing, breaks nothing);
   - the lead everything else: findings in files no slice owns, and findings with
     no single owning file (design-level, or spanning slices).

   None of them runs the gate.
2. Wait for all of them.
3. `SendMessage` the lead the off-slice edits the slices reported. Every slice is
   idle now, so any file is the lead's to edit: it applies them and runs
   `python3 scripts/ci_local.py` once. A red gate is the lead's to fix. A failure
   in a qa-written test file goes to the qa first; if it says the test is right,
   the defect comes back to the lead. Either way the lead re-runs the gate before
   the reviewers re-check. That is part of this round, not a new one.

Either way, re-run the reviewers **via `SendMessage` to the same instances**, not
fresh spawns. They remember what they already flagged, which stops them
re-reporting fixed issues and stops the developers thrashing. Tell the qa it is
**re-checking**, and tell each one to:

1. confirm its own previous findings are actually resolved, and
2. check the fixes did not break anything else.

**Cap the loop at 3 rounds.** If findings still remain after the third round, stop
and bring the user the full picture: what was fixed, what is still open, and which
reviewer is holding it up. Three rounds without convergence usually means two agents
disagree, or the plan was wrong — both are decisions for the user, not for another
lap.

Also stop early and ask the user if a reviewer's finding would require changing the
**plan** rather than the code. That is a stage 1 problem and should not be patched
around in stage 3.

---

## Stage 4 — Documentation

One agent, whatever N is. Spawn a fresh `architect` with the final diff and the
plan, and have it bring the documentation back in line with what was actually
built — which is often not what was planned.

It should update, only where the change actually invalidated something:

- `docs/architecture/*.md` — the relevant doc, not all of them
- the nested `CLAUDE.md` for any directory whose conventions changed
- the root `CLAUDE.md` **only** if a standing rule or the repo layout changed
- `README.md` if commands, env vars or routes changed

Two things it must not do: restate the plan in the docs (docs describe what *is*,
plans describe what was intended), and add a "changelog" section — git already has
one.

---

## Finishing

Report to the user:

1. What was built, and where it lives.
2. The adversarial review verdict, and anything the plan changed because of it.
3. How many agents each stage used.
4. How many fix rounds stage 3 took, and what each reviewer found.
5. Every off-slice edit a slice reported, and whether the lead made it.
6. The **Consider / Low** findings nobody acted on — these are the user's call.
7. What is still open, if anything.
8. The verification actually run, with real numbers: test counts, lint result,
   build result. Never report a check you did not see pass.

**Do not commit and do not push.** Leave the tree for the user to inspect. Say what
the commit would contain if they want one.
