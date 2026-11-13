---
description: Create a bounded implementation plan for a change.
agent: alan-lead
---

Read `opencode/opencode.md` and `opencode/agent/README.md` first.

For this task:

**$ARGUMENTS**

Produce a task brief using `opencode/templates/task-brief.md`:

```text
GOAL:
NON-GOALS:
FILES / AREA:
ACCEPTANCE:
VERIFICATION:
CONSTRAINTS:
```

Then:

1. State which specialists (if any) you will launch and why.
2. Partition files so no two specialists edit the same file in parallel.
3. Name the exact tests/commands that will prove the change.
4. Name the approval/outbox/audit impact, if any.
5. Stop before implementing; wait for confirmation unless the user explicitly
   said to proceed.
