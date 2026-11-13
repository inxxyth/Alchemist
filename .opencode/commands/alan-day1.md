---
description: Start Alan Day 1 using the official kickoff prompt and gate.
agent: alan-lead
---

Read, in this order:

1. `opencode/opencode.md`
2. `opencode/agent/README.md`
3. `docs/planning/alan/PLAN.md` if present, otherwise
   `scratch/ALAN-FINAL-PLAN.md`
4. `docs/planning/alan/CONNECTORS-VOICE.md` if present, otherwise
   `scratch/ALAN-SOVEREIGN-CONNECTORS-VOICE.md`
5. `docs/planning/alan/KICKOFF.md` if present, otherwise
   `scratch/ALAN-IMPLEMENTATION-KICKOFF-PROMPT.md`

If the Alan plan cannot be found, return `BLOCKED` and name the missing file.

Execute **Day 1 only** from the kickoff prompt. Do not start Day 2–10.

Before coding:

1. Confirm the branch and baseline. If `grading-v1` is dirty, stop and report.
2. Confirm `alan-v1` does not already exist.
3. Record the exact baseline test results.
4. Move the normative Alan plan into `docs/planning/alan/` as the first commit.

Then follow the Day 1 steps: schema/permissions, module skeletons, artifact spike,
plugin shell, connector/voice spikes, tool manifest, verification.

Return the exact Day 1 report from the kickoff prompt, including `DAY 1 GATE:
PASS / FAIL`, `BLOCKERS / INPUTS NEEDED`, and `NEXT (Day 2, not started)`.

Stop immediately if the baseline is red, a secret/PII appears, a migration is
destructive, or a required input cannot be substituted with a fixture.
