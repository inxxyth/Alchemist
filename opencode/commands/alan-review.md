---
description: Adversarial review of the current diff.
agent: alan-reviewer
subagent: true
---

Read `opencode/opencode.md` and `opencode/agent/README.md` first.

Review the current diff:

!`git diff --stat && git diff`

Focus on:

- approval bypass or direct send;
- tenant isolation;
- PII/secrets;
- evidence/invention;
- write tools in `agent/`;
- destructive migrations;
- offline path (`MSOE_LLM_EXTERNAL=off`);
- curfew;
- idempotency/outbox;
- missing tests;
- broken routes/contracts.

Return findings in severity order with `file:line`, why it matters, and a
concrete fix. If there are no findings, say exactly which checks you performed
and what you could not verify.

Do not edit code.
