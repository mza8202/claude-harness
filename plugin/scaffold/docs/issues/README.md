# Issues

The backlog: open bugs, debt and deferred work, one document each. It is what a
debt marker in the code points at — every uppercase TODO, FIXME, HACK or XXX
must read `TODO(ISSUE-NNNN): ...` (any of the four words), and
`docs/issues/NNNN-*.md` must exist. `python3 scripts/check_todos.py` enforces
this in the pre-commit hook and the CI gate; `--list` shows every marker grouped
by issue.

Like plans, issues are a record of what was known at the time, not a
description of the code as it stands.

## Filing one

```sh
python3 scripts/new_doc.py issues flaky-test-run   # -> docs/issues/0001-flaky-test-run.md
```

The new file carries the skeleton: a **Status / Priority / Type / Area** line
(priority P0 production down, P1 this week, P2 soon, P3 someday), then
*The problem or ask*, *Evidence*, *Reproduction*, *Expected result* and, for
deferred items, *Reopen when*. Closing an issue means setting its status to
`closed`, not deleting the file, so the number and any markers' history stay
resolvable.

## Naming

Every file here is `NNNN-slug.md`; `README.md` is the only exception. The script
takes the highest number in the folder and adds one, so a number is never
reused. Rename ok, renumber never — the number is what `TODO(ISSUE-NNNN)` refers
to.
