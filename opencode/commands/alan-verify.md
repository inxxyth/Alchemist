---
description: Run the verification matrix and return a release verdict.
agent: alan-qa
subagent: true
---

Read `opencode/opencode.md` and `opencode/agent/README.md` first.

Verify:

**$ARGUMENTS**

Run the smallest relevant suite first, then the adjacent suite and the web
checks if `web/**` changed. Use exact commands.

Suggested first pass:

```bash
python -m pytest test_attendance_comms.py test_attendance_api.py \
  test_approval_preflight.py -q
git diff --check
git status --short
```

If `web/**` changed:

```bash
cd web && npx tsc --noEmit && npm test && npm run build
```

Return using `opencode/templates/verification-report.md`:

```text
VERDICT: PASS | FAIL | BLOCKED
COMMANDS:
RESULTS:
FAILURES:
ENVIRONMENT:
ARTIFACTS:
NOTES:
```

Distinguish product failures from environment failures. Do not edit code and do
not claim a pass without the command output.
