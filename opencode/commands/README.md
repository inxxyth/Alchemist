# Alan commands

These are the reusable slash commands for the Alchemist/Alan workflow. The
canonical files live here; `make opencode-sync` copies them to
`.opencode/commands/`.

| Command | Agent | Purpose |
|---|---|---|
| `/alan-plan <task>` | `alan-lead` | Produce a bounded task brief and route specialists |
| `/alan-status <area>` | `alan-explorer` | Read-only map of an area before planning |
| `/alan-review [scope]` | `alan-reviewer` | Adversarial review of the current diff |
| `/alan-verify [scope]` | `alan-qa` | Run the verification matrix and return a verdict |
| `/alan-handoff` | `alan-lead` | Produce the end-of-task handoff report |
| `/alan-release` | `alan-lead` | Run the final commit / Alan branch readiness gate |
| `/start-day-2` | `alan-lead` | Historical: start Alan Day 2 — chat spine, evidence contract and Overview API (executed) |
| `/start-day-3` | `alan-lead` | Historical: start Alan Day 3 — Day 2 answer-block carry-over, rejection reconciler, artifact templates (executed) |
| `/start-day-4` | `alan-lead` | Start Alan Day 4 — proactive worker v1, the 06:30 GST morning brief and the Overview brief card; one agent owns backend + frontend |
| `/alan-kickoff` | `alan-lead` | Historical: Alan Day 1 kickoff (executed 2026-11-13) |
| `/alan-day1` | `alan-lead` | Alias for `/alan-kickoff` (compatibility) |

Do not edit `.opencode/commands/` directly; edit here and run
`make opencode-sync`.
