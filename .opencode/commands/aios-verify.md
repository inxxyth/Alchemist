---
description: "Run the verification gate for the current change: harness check, narrow tests widening to the touched area, git diff --check. Report exact results."
agent: aios-lead
---

Verify the current change. Run, in order, and report exact results:

$ARGUMENTS

1. `make harness-check`
2. The narrowest proving test for what changed, then the touched area's suite
   (attendance/security and agentic suites per AGENTS.md; `cd web && npx tsc
   --noEmit && npm test && npm run build` if `web/` changed).
3. `git diff --check` and a scan that no secret/PII is in the diff.

Environment failures (stack down) are recorded as such, never "fixed" by
editing unrelated tests. Verdict: PASS | FAIL | BLOCKED with commands/results.
