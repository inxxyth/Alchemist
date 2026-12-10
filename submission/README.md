# Alan by Alchemist — submission pack

This directory is the championship-facing evidence pack. It is written from the
current code and recorded runs, not from the pitch deck.

| File | Purpose |
|---|---|
| [READINESS_REPORT.md](READINESS_REPORT.md) | Requirement matrix, status and ranked gaps |
| [AGENT_CARD.md](AGENT_CARD.md) | The 13 official Agent Card prompts |
| [ARCHITECTURE.md](ARCHITECTURE.md) | One architecture diagram + privacy and oversight |
| [TECHNICAL_DOCUMENTATION.pdf](TECHNICAL_DOCUMENTATION.pdf) | 19-page technical documentation with 10 vector diagrams: context, deployment, request lifecycle, loop, query pipeline, grounding, approval/outbox, events, data model, failure ladder |
| [TEST_REPORT.md](TEST_REPORT.md) | Commands, sample sizes, failures, fixes and retests |
| [COST_PER_TASK.md](COST_PER_TASK.md) | Measured vs assumed cost, with gaps marked |
| [LIMITATIONS_AND_DISCLOSURES.md](LIMITATIONS_AND_DISCLOSURES.md) | Simulated data, known limits, built vs planned |
| [JUDGE_GUIDE.md](JUDGE_GUIDE.md) | No-setup test path, sample inputs, expected results |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) | 120-second storyboard mapped to real features |
| [DECK_SCRIPT.md](DECK_SCRIPT.md) | Word-for-word 4-minute deck narration for the second half of the pitch video |
| [DEMO_PLAN.md](DEMO_PLAN.md) | Demo runbook: clean-state commands, 2-minute recording script, edit, 4-minute deck take, QA and fallbacks |
| [CANVAS_DRAFT.md](CANVAS_DRAFT.md) | Technical Canvas answers; business sections marked |
| [SLIDE_INPUTS.md](SLIDE_INPUTS.md) | Copy-ready material for Slides 4–6 |
| [HUMAN_TODO.md](HUMAN_TODO.md) | Everything only the human can do, with dates |
| [DEPLOYMENT.md](DEPLOYMENT.md) | The public judge-link plan, Fly.io Dubai path and hosting caveats |
| [NOTEBOOKLM_PITCH_PROMPT.md](NOTEBOOKLM_PITCH_PROMPT.md) | The source pack and prompt for generating the pitch deck |

**Prototype type:** Option B — an executable agent workflow with a web
interface that triggers it, shows the plan/steps/tools and returns a grounded
result. The same surface exposes health, refusals and the human approval gate.

**One workflow:** *Investigate Grade 9 across attendance, clinic and grading
over the last month; prepare a written leadership brief.* It is one of the 30
held-out evaluation jobs and passed in the final recheck.

**Status:** prototype complete; public hosting, videos, business validation and
portal upload are human-only.
