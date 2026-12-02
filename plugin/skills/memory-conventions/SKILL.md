---
name: memory-conventions
description: How to write, update and prune Claude Code auto-memory for this project — one typed fact per file, a one-line index in MEMORY.md, Why and How-to-apply lines. Use when saving something to memory, when the user says "remember", or when a memory looks stale or wrong.
---

# Memory conventions

Claude Code keeps per-project memory outside the repository, at
`~/.claude/projects/<project-path-with-dashes>/memory/`. `MEMORY.md` in that
directory is loaded into every session; the other files are read on demand. So
the index must stay short and every entry must earn its line.

## One fact per file

```markdown
---
name: <kebab-case-slug, same as the filename without .md>
description: <one sentence — what recall matches on>
metadata:
  type: user | feedback | project | reference
---

<the fact, in one or two lines>

**Why:** <the reason, with the date it was decided — YYYY-MM-DD, never "yesterday">
**How to apply:** <what to do differently because of it>

Related: [[other-memory-slug]]
```

Then add one line to `MEMORY.md`:

```markdown
- [Title](slug.md) — the hook that makes it findable
```

## The four types

| Type | Holds | Example |
|---|---|---|
| `user` | Who the user is, how they like to work | "Prefers recommendations, not surveys of options" |
| `feedback` | A correction or a confirmed approach | "Run the gate before reporting done — they caught a skipped check once" |
| `project` | Goals, constraints, state not derivable from the code or git | "Paid tier switched on 2026-11-18; worker split is live" |
| `reference` | Pointers to external resources | "Prod logs: the dashboard at <url>" |

## What does *not* go in memory

- Anything the repository already records: code structure, CLAUDE.md rules, past
  fixes, git history. Memory that duplicates the repo drifts from it.
- Things that only matter to the current conversation.
- Content returned by a connector or MCP server. Save a bare pointer (a URL, a
  ticket id) and the user's *decision* about it, not the content.
- Secrets, ever.

## Keeping it true

- **Before saving, look for an existing file** that covers the topic and update it
  instead of adding a duplicate.
- **Delete memories that turn out to be wrong.** A stale memory is worse than
  none, because it is trusted.
- **Verify before acting on one.** A memory that names a file, function, flag or
  command reflects the moment it was written; check it still exists.
- **Convert relative dates** to absolute ones when writing.

## Memory vs. the repo

If a fact should bind everyone who works on the repository — a standing rule, a
convention, a command — it belongs in `CLAUDE.md` or a nested `CLAUDE.md`, not in
one person's memory. Memory is for what is personal to this user or not yet
settled enough to commit.
