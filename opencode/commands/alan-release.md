---
description: Run the release gate before the final commit or the Alan branch.
agent: alan-lead
---

Read `opencode/opencode.md`, `opencode/agent/README.md` and
`opencode/templates/release-gate.md` first.

Run the release gate for:

**$ARGUMENTS**

Check the tree, branch, invariants, tests, review, docs and commit plan. Use the
exact commands from the gate. Delegate test execution to `alan-qa` if needed,
and the final adversarial pass to `alan-reviewer`.

Return the signed gate:

```text
RELEASE: PASS | FAIL | BLOCKED
BRANCH:
COMMIT:
TESTS:
REVIEW:
DOCS:
OWNER:
NOTES:
```

Do not commit or push unless the owner explicitly asks. Do not mark PASS without
command output and a clean diff check.
