---
description: Run the full agent pipeline for a feature — architect plans and adversarially reviews, developer builds, QA + code review + security verify in parallel, loop until clean, architect updates the docs
---

# Feature pipeline

Build `$ARGUMENTS` by running the four stages below in order. Do not skip a stage,
do not run stage 3 before stage 2 finishes, and do not do the work yourself — each
stage belongs to its agent.

Tell the user which stage you are entering as you go, in one line. Keep the
narration short; the agents' findings are the interesting part.

---

## Stage 1 — Plan, grill it, then attack it

**If a plan already exists** — the user just came out of plan mode, or pointed at a
file in `docs/plans/` — use it. Do not re-plan. If it came from plan mode it lives
outside the repo, so copy it in first with `python3 scripts/new_doc.py plans <slug>`: every
plan belongs in the repo, under an allocated number, before any code is written. A
plan that came out of plan mode has already been grilled, so skip to the
adversarial review.

**Otherwise**, spawn `architect` in **design mode** with the feature request. It
creates the plan with `python3 scripts/new_doc.py plans <slug>` and ends it with an **Open
decisions** section.

### Then grill the open decisions

**You run this yourself, in the main session — not the architect.** The architect
is a subagent with no channel to the user, so it cannot interview them. It found
the facts; putting the decisions to the user is your job.

Invoke the `grilling` skill (`harness:grilling`), seeded with the plan's **Open decisions**. Work the
design tree in rounds: ask the whole unblocked frontier at once, each question with
your recommended answer, and wait before the next round. If a question turns out to
be answerable from the codebase, send it back to the same `architect` instance
(`SendMessage`) rather than asking the user — a decision is theirs, a fact is not.

When the frontier is empty, send the answers back to the `architect` and have it
revise the plan. Only then move on.

Skip the grilling only if the user has told you to. If they have, say so.

**Then adversarially review it, always** — a plan approved in plan mode has been
approved by a human, not attacked by an architect. Spawn a **second, separate**
`architect` in **adversarial review mode**, with the plan and no other context from
the first one. It must not be the same agent instance: an author reviewing their own
plan agrees with itself.

Give the reviewer the original feature request as well as the plan, so it can check
the plan still solves the thing that was asked for.

Then:

| Verdict | What you do |
|---|---|
| Approve | Go to stage 2. |
| Approve with blocking items fixed | Send the findings back to the **first** architect (`SendMessage`, so it keeps its context), have it revise, then go to stage 2. |
| Needs rework | Revise, then run a **fresh** adversarial review. If a second review also says needs rework, stop and bring both reviews to the user — two failed reviews means the requirement is unclear, not that the plan needs a third pass. |

Show the user the verdict and any blocking findings before you start building.

---

## Stage 2 — Build

Spawn `developer` with:

- the approved plan,
- the adversarial review's accepted findings, so it builds the revised design rather
  than the original,
- an instruction to run `python3 scripts/ci_local.py` before reporting done, and
  to say which groups it skipped and on what proof (`--plan` shows them).

The developer reports what it changed and what it verified. If it reports a check
failing, do not advance to stage 3 — send it back.

---

## Stage 3 — Verify, in parallel, and loop until clean

Spawn **all three in a single message** so they run concurrently:

- `qa` — write and run the tests, then report defects
- `code-reviewer` — quality, simplicity, maintainability
- `security` — threat-model the change

Give each of them the same context: the plan, the developer's report, and the diff
under review (`git diff` for uncommitted work, or the branch range). Tell each one
to review **only this change**, not the whole repo.

### Deciding what goes back

Pool the findings from all three and sort by severity.

- **Blocking** and **Critical/High** → back to the developer. Always.
- **Should fix** / **Medium** → back to the developer, unless it is out of scope for
  this feature — in which case note it for the user and move on.
- **Consider** / **Low** → do **not** loop on these. Collect them and report them to
  the user at the end.

If nothing is blocking, stage 3 is done. Say so and go to stage 4.

### The loop

Send the pooled findings to the **same** `developer` instance via `SendMessage`, so
it still has the context of what it built. When it reports the fixes:

Re-run the three reviewers **via `SendMessage` to the same instances**, not fresh
spawns. They remember what they already flagged, which stops them re-reporting fixed
issues and stops the developer thrashing. Tell each one to:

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

Spawn a fresh `architect` with the final diff and the plan, and have it bring the
documentation back in line with what was actually built — which is often not what
was planned.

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
3. How many fix rounds stage 3 took, and what each reviewer found.
4. The **Consider / Low** findings nobody acted on — these are the user's call.
5. What is still open, if anything.
6. The verification actually run, with real numbers: test counts, lint result,
   build result. Never report a check you did not see pass.

**Do not commit and do not push.** Leave the tree for the user to inspect. Say what
the commit would contain if they want one.
