---
description: how to fix and resolve GitHub PR review comments
---

## Fixing and Resolving PR Review Comments

In a cloud session (`CLAUDE_CODE_REMOTE=true`) there may be no `gh`. Use the
GitHub MCP tools for the same steps instead: `pull_request_read` for the review
comments and threads, `resolve_review_thread` to resolve one.

1. Fetch inline review comments from the PR (`--paginate --slurp`, or anything
   past the first 30 is missed):
```bash
gh api --paginate --slurp repos/{owner}/{repo}/pulls/{PR_NUMBER}/comments | python3 -c "
import json, sys
data = json.load(sys.stdin)
for c in (c for page in data for c in page):
    print(f\"FILE: {c['path']}  line:{c.get('line','?')}\")
    print(f\"USER: {c['user']['login']}\")
    print(f\"BODY: {c['body']}\")
    print('---')
"
```

2. Fetch the review thread IDs (needed to resolve conversations):
```bash
gh api graphql -f query='
{
  repository(owner: "{owner}", name: "{repo}") {
    pullRequest(number: {PR_NUMBER}) {
      reviewThreads(first: 100) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          comments(first: 1) {
            nodes { body path line }
          }
        }
      }
    }
  }
}'
```

   If `hasNextPage` is true, run it again with
   `reviewThreads(first: 100, after: "<endCursor>")` until it is false.

3. Analyze each comment, apply the appropriate code fix, and run tests/lint to verify.

4. After fixing each issue, resolve its GitHub conversation thread:
```bash
gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: "{THREAD_ID}"}) { thread { isResolved } } }'
```

Replace `{THREAD_ID}` with the `id` from step 2 (e.g. `PRRT_kwDORLFmYc5yIMr2`).
Repeat for every thread that was addressed.
