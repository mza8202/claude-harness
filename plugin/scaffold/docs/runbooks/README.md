# Runbooks

Procedures a **human** executes, usually once and with credentials: provisioning
an account, rotating a key, a first deploy, a data migration by hand. Each step
names the site, the page and the button, and says how to verify it worked.

An agent may draft or update a runbook, but does not run the credentialed steps
itself. Anything that is run routinely belongs in a script instead, with the
runbook pointing at it.

## Naming

Every file here is `NNNN-slug.md`; `README.md` is the only exception. Allocate
the number rather than choosing it:

```sh
python3 scripts/new_doc.py runbooks rotate-api-key   # -> docs/runbooks/0001-rotate-api-key.md
```

The script takes the highest number in the folder and adds one, so a number is
never reused. Rename ok, renumber never — the number is the runbook's
identifier.
