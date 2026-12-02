# Architecture

Reference documentation, read on demand. It describes the system **as it is
now**, and is kept true: a change that makes a document here wrong updates it
in the same commit. The always-loaded rules live in the `CLAUDE.md` files: one
at the repo root, and one in each directory the root's layout table names.

| Doc | Covers |
|---|---|
| [0001-overview.md](0001-overview.md) | Stack, layout, how a request or job flows through the code, where data lives |

Operational procedures — things a human runs once, with credentials — are in
[`docs/runbooks/`](../runbooks/README.md).

Historical planning documents are in [`docs/plans/`](../plans/README.md); open
issues and deferred work are in [`docs/issues/`](../issues/README.md). Neither
is kept current — treat them as a record of what was intended at the time, not
as a description of the code as it stands.

## Naming

Every markdown file under `docs/` is `NNNN-slug.md`, numbered per folder in the
order the documents were written. `README.md` is the exception — GitHub renders
it as the folder index, so it stays unnumbered.

Allocate the number rather than choosing it:

```sh
python3 scripts/new_doc.py architecture data-model   # -> docs/architecture/0002-data-model.md
python3 scripts/new_doc.py issues flaky-test-run     # -> docs/issues/0003-flaky-test-run.md
```

The script takes the highest number in the folder and adds one, so a deleted
document never has its number reused and the sequence stays monotonic. Rename
ok, renumber never — the number is the document's identifier.
`python3 scripts/check_docs.py` (in the pre-commit hook and the CI gate) checks
the naming and that every link resolves.

A new document here gets a row in the table above.
