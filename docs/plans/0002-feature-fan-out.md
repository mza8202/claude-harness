# Plan: `/harness:feature` fans its stages out to 1–5 agents

## Context

`/harness:feature` ran one agent per stage, except Verify's three reviewers.
The source repo (storybook-voices, its plan 0161, PR #332) has since let plan,
build and verify each run up to N agents at once. This ports that behaviour into
the plugin, made generic: no project names, the `uv`/ruff/mypy/pytest toolchain,
`scripts/ci_local.py` as the gate, and "areas" taken from the root `CLAUDE.md`'s
layout table.

## What changes

- `plugin/commands/feature.md`: a Fan-out section (`--agents N`, default 5,
  clamped to 1–5, a missing value asks); Sonnet `Explore` scouts before design
  and for factual grilling questions; up to three lensed adversarial reviewers
  (design, security, ops/cost), worst verdict wins; a lead-and-slices build at
  N ≥ 3 with two or more slices; one code-reviewer per area in Verify, up to the
  plan's Parallelism count; fix rounds routed to each file's owner. `--agents 1`
  is the previous pipeline, exactly.
- `plugin/agents/architect.md`: Parallelism and Work breakdown sections (design
  step 7, only at N ≥ 3) and a work-breakdown check in adversarial review.
- `plugin/agents/developer.md`: slice mode (own files only, no tree-changing
  git, own-file lint, no gate, scoped mypy/pytest) and lead mode (lands the
  contract and dependencies, integrates, owns every gate run).
- `plugin/agents/qa.md`: stage-2 mode (writes only the new integration/e2e
  tests while slices build; runs and breaks nothing until stage 3).
- `docs/GUIDE.md`, `README.md`, `plugin/scaffold/CLAUDE.md`: describe the
  fan-out. Plugin version 0.2.0.

## Decisions

- One shared working tree, not a worktree per slice: the contract must be
  visible to every slice at once, and merging slice branches back would be a
  fourth stage. File ownership keeps slices apart; the adversarial review checks
  the breakdown for overlaps.
- Sonnet for scouts, slice developers and qa; Opus for architects, the lead,
  code-reviewers and security.

## Verification

`uv run pytest -q` and `uv run ruff check .` in this repo; the prose is checked
by reading it against the source commit.
