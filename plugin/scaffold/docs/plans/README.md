# Plans

One document per plan, written **before** any code. A plan approved in plan mode
lands outside the repo by default; copy it in here before building. A plan that
exists only in a session transcript is invisible to the next person and the next
session.

These are a **historical record of intent**, not documentation. Once built, the
code and [`docs/architecture/`](../architecture/README.md) are the truth; a plan
is never updated to match what was built, and must not be trusted as a
description of the current code.

## Naming

Every file here is `NNNN-slug.md`; `README.md` is the only exception. Allocate
the number rather than choosing it:

```sh
python3 scripts/new_doc.py plans catalog-caching   # -> docs/plans/0001-catalog-caching.md
```

The script takes the highest number in the folder and adds one, so a number is
never reused. Rename ok, renumber never — the number is the plan's identifier,
and commits and other documents refer to it ("plan 0012").
