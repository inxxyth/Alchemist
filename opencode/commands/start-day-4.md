---
description: Start Alan Day 4 — proactive worker v1, the 06:30 GST morning brief and the Overview brief card. One agent owns backend and frontend.
agent: alan-lead
---

Start **Alan Day 4 only**. Day 3 is complete and committed
(`fix(alan): close the template store hardening gaps` at `859a874`); the Day 3
gate passed with `make test` 370 pytest + 14/14 live, 96 vitest, an 11-check
Playwright run and a 128.37 kB gzip bundle.

Do not re-plan. Do not start Day 5 (welfare convergence, data-health breaker).
Do not touch connectors, voice, Teams, campaigns or the artifact viewer.

**You own both the backend and the frontend this day.** There is no frontend
handoff. `alan/**`, `schema.sql`, `main.py` wiring, `web/**`, the vitest suite
and Playwright are all yours. No new dependency, no chart library, no UI
redesign.

Day 3 left **no carry-over**. If the tree is not clean at the start, stop and
report — do not adopt someone else's dirty work.

## Read first, in this order

1. `AGENTS.md`
2. `opencode/opencode.md`
3. `opencode/agent/README.md`
4. `docs/planning/alan/README.md` — product definition and locked decisions
5. `docs/planning/alan/PLAN.md` §5 (Overview, tiles, **§5.4 proactive briefs**),
   §7 (memory), §10 (API and tables), §11 (frontend), §12 (Day 4)
6. Current code: `alan/overview.py`, `alan/chat_service.py`, `alan/blocks.py`,
   `alan/evidence.py`, `alan/concierge.py`, `alan/ddl.py`
   (`agent_schedules`, `agent_runs`), `agent/runtime.py`, `agent/trace.py`,
   `main.py` (startup, `_agent_services`, chat router mount),
   `web/src/components/plugin/Overview.tsx`, `web/src/lib/chat.ts`,
   `web/src/api/{client,types}.ts`, `web/e2e/plugin.spec.ts`
7. `scripts/gibbon/sync_loop.py` — the existing unattended-loop pattern this
   repository already trusts

If a normative file is missing, return `BLOCKED` and name it.

## Pre-flight (all must be green before you change anything)

```bash
git status --porcelain        # empty
git branch --show-current     # alan-v1
git log --oneline -3          # 859a874 fix(alan): close the template store hardening gaps
make demo-fast
make test                     # expect 370 pytest (37+104+38+191), 14/14 live
npm --prefix web test         # expect 96
npm --prefix web run build    # expect tsc clean; initial JS ~128 kB gzip, cap 200 kB
python3 -m pytest --collect-only -q | tail -1   # expect 553
git diff --check
```

Rebuild the API image once (`podman build -t msoe-api:latest .`) then recreate
`msoe_api` with `make demo-fast` **before** any Playwright run, because the
worker and the Overview payload live in the image.

Known, pre-existing, and **out of scope** — do not fix, do not regress, just
report them again if they bite:

- `approval_detail` in `main.py` references `action_school`/`payload` before
  they are defined, so a `PUBLISH_GRADING_RESULT` detail request raises
  `NameError` → 500.
- `requirements.txt` leaves `reportlab`/`pypdf` unpinned.

## 1. The brief is data, not prose

The morning brief must be a list of counted facts, each traceable to a row.
Prose is a rendering of those facts, never a source of them.

- Build it from the school's own tables. Reuse the `alan/overview.py` rule:
  a count comes from a `SELECT COUNT(*)`, and a **missing table is named, not
  reported as zero**.
- Every line carries its source and its as-of date. A line whose source has no
  rows today is **omitted**, not shown as `0` — a zero is only honest when the
  query actually returned zero.
- No model call is required. `MSOE_LLM_EXTERNAL=off` must produce the same
  brief; a deterministic template is the product, not the fallback.
- The brief never invents a policy clause, a student or a count. If a source
  cannot be read, the brief says so in one line and keeps going.

Suggested v1 content (adjust only if a source genuinely does not exist, and say
which):

| Line | Source |
|---|---|
| risk cases by domain | `sen_profiles`, compliance signals already computed in `overview.py` |
| pending approvals waiting | `approval_actions` where `status = 'PENDING_HUMAN_APPROVAL'` |
| overdue clinic follow-ups | `clinic_episodes` / `clinic_visits` |
| grading submissions awaiting moderation | `grading_submissions` |
| attendance escalations due | the attendance ledger / `attendance_logs` |
| unread family items | `family_notifications` |

## 2. Proactive worker v1

`agent_schedules` already exists (`school_id`, `workflow`, `cron`, `timezone`,
`enabled`, `last_run_at`, `next_run_at`, unique on `(school_id, workflow)`).
Use it; do not add a table.

- Seed the `morning_brief` schedule idempotently on startup or on first read:
  `workflow='morning_brief'`, `cron='30 6 * * *'`, `timezone='Asia/Dubai'`,
  `enabled=true`. Seeding twice must not create a second row.
- Implement the worker as an **in-process scheduler thread inside the API**,
  started on the startup hook behind an env flag (default on for the demo,
  off in tests). Do **not** add a container or a microservice.
- The worker must be:
  - **idempotent** — running twice in the same school-day must not produce two
    briefs; key it on school + workflow + the Dubai date;
  - **bounded** — a per-tick wall-clock budget, a per-school timeout and a
    single-threaded loop, so a slow query cannot wedge the API;
  - **offline-safe** — no network, no model, no host write;
  - **read-only** — it must not stage an approval, create an outbox row, send,
    approve or write school data. Staging requires a human click on a later day.
- Expose an on-demand trigger for the demo and for tests:
  `POST /api/v1/chat/briefs/run` with `chat` permission, tenant from the
  session, returning the brief it produced. It runs the same function the
  scheduler runs — one implementation, two callers.
- Record the run so the worklog sees it: an `agent_runs` row with
  `status='SUCCEEDED'` (or `REFUSED` with a reason when a source is missing)
  and an `EVENT_CHAT` audit entry `brief.morning.run`. No fake success.
- Update `agent_schedules.last_run_at` and `next_run_at` on every run.

## 3. Persist and serve the brief

- Persist the brief so the Overview card and the transcript agree. Prefer
  **reusing the Day 3 contract**: write it as an assistant message with typed
  `blocks` (metric/table) in a per-school brief record, plus its evidence
  pills. If you choose a different home, it must still be one row per
  school-day and must still carry the same numbers.
- `GET /api/v1/chat/briefs/latest` returns
  `{status, school_id, as_of, workflow, generated_at, lines: [...], blocks: [...], evidence: [...], policy_pack_version}`.
  Tenant-scoped from the session.
- `alan/overview.py` currently returns a placeholder:
  `"brief": {"status": "NOT_YET", "detail": "The 06:30 GST morning brief starts on Day 4."}`.
  Replace it with the latest persisted brief. When none exists yet, keep an
  honest empty state — `NOT_YET` with a real sentence, never a fabricated
  number.
- Do not add a table. Additive DDL only if a column is genuinely required, and
  then mirror it in `schema.sql` **and** `alan/ddl.py`, apply twice, and extend
  the schema test.

## 4. The Overview brief card

- `web/src/components/plugin/Overview.tsx` gains a **Morning brief** card
  driven by the API payload: the 06:30 GST label, the counted lines, the as-of
  date and a stale badge when the brief is older than a school-day.
- Empty state is a real sentence ("No brief yet. It runs at 06:30 GST."), not a
  spinner forever and not a zero.
- A line with no rows is absent; a brief that refused says why.
- No chart library, no new dependency. CSS/SVG only. Logical properties,
  EN/AR-safe markup, WCAG 2.2 AA: the card is readable, labelled and
  keyboard-reachable.
- testids: `alan-brief` on the card, `alan-brief-line` per counted line, and
  keep the existing `alan-overview` contract. Renaming a testid is a contract
  change.
- The card must not offer a send, approve or stage button. Read-only.

## 5. Tests

Python:

- the brief counts match the rows: seed known rows in a fresh school, assert
  each line's number equals the row count;
- a missing source is named, not zero;
- `MSOE_LLM_EXTERNAL=off` produces the same brief as the default path;
- running the worker twice in one Dubai day produces exactly one brief;
- the on-demand endpoint requires `chat` and is tenant-scoped (another school's
  briefs are invisible);
- the worker creates **zero** `approval_actions` and **zero** `action_outbox`
  rows;
- `agent_schedules` seeding is idempotent (one row after two boots);
- the run is audited and an `agent_runs` row exists.

Web:

- vitest for the brief formatter: a stale as-of, a missing line, an empty
  brief, a refusal;
- Playwright: `/plugin` shows the brief card with a real count and its as-of,
  and the card contains no approve/send control. Keep the whole existing
  `plugin.spec.ts` suite green (13 routes + shell).

## Non-goals (do not start)

- No welfare convergence, no data-health breaker (Day 5).
- No attendance outreach, no family anti-fatigue shield (Day 6).
- No grading moderation, no portal co-sign (Day 7).
- No connectors, Gmail, Teams, WhatsApp, Composio, voice, subagents.
- No campaign composer, artifact viewer or document packs.
- No auto-send of the brief, and no email/WhatsApp transport of any kind.
- No new container, worker service or queue.
- No new table; reuse `agent_schedules`, `agent_runs`, `chat_*`.
- No chart library, no new npm dependency, no UI redesign.
- Do not revisit Day 3's rejection/re-stage/template design.

## Invariants

- Alan reads, explains, renders and proposes. No write tool, no send, no
  approve — a brief is read-only and staging needs a human click.
- The worker must not be able to reach a write path. If it imports
  `approval_store`, `action_outbox`, `mail_transport` or `messaging`, that is a
  design error; assert it in a test.
- Tenant isolation from the session for the API and from the row for the
  worker; never from a body.
- Every number is a row count with a source and an as-of. No invented value,
  no placeholder zero, no "approximately".
- PII: the brief names counts and domains, never a student, guardian, contact,
  grade or clinic detail.
- `MSOE_LLM_EXTERNAL=off` works and is exercised.
- Audit every run; a refused brief is `REFUSED`, not `SUCCEEDED`.
- Additive DDL only; no `DROP`.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals`, `/attendance`, `/chat`, `/plugin` or any existing test.
- Commit locally. Do **not** push unless the founder asks.

## Gate (all must be true)

- At 06:30 GST the brief exists without anyone typing: `make demo-fast`, wait
  or trigger the on-demand run, open `/plugin`, and the Overview shows the
  morning brief with real counts.
- Every number in the brief maps to a row; demonstrate it by changing one
  seeded row and seeing exactly that number move.
- A missing source is named, not zero.
- Zero `approval_actions` and zero `action_outbox` rows are created by the
  worker or by reading the brief.
- It works with `MSOE_LLM_EXTERNAL=off`, and the offline assertion is in the
  suite.
- Running the worker twice in one Dubai day leaves exactly one brief.
- `make test` green (~380+ pytest), 14/14 live; `npm --prefix web test` and
  `run build` green; Playwright green for the plugin and the brief card;
  `git diff --check` clean.
- Zero real PII in tests, fixtures, logs or screenshots.
- All pre-existing routes still load.

## Commit shape (small, in order)

1. `feat(alan): morning brief contract and counting`
2. `feat(alan): proactive worker and schedule seeding`
3. `feat(alan): overview brief card`
4. `test(alan): day 4 brief and worker suites`
5. `docs(alan): record day 4 in the ledger`

If a fix is needed mid-way, make it its own `fix(alan): …` commit rather than
folding it into a feature commit.

## Report at the end

```text
MILESTONE: ALAN-1 / Day 4
BRANCH: alan-v1
TASKS DONE:
FILES CHANGED:
TESTS (exact commands + outputs):
SCHEMA:
WORKER (how it is started, its budget, its idempotency key):
BRIEF (the lines it produces, and the source of each):
ZERO-TYPING PROOF:
OFFLINE PROOF:
UI:
DECISIONS I MADE:
BLOCKERS / INPUTS NEEDED:
DAY 4 GATE: PASS / FAIL
NEXT (Day 5, not started):
```

## Stop conditions

Stop and report `BLOCKED` if:

- the pre-flight baseline is red, or the tree is dirty at the start;
- the brief would need an invented number, a fabricated source or a guessed
  clause;
- the worker would have to stage, send, approve or write school data;
- a change would make a number unattributable to a row;
- a migration would be destructive or require a new table;
- a secret or real PII appears in a diff, test, log or screenshot;
- the work drifts into Day 5+ (welfare convergence, data-health breaker,
  outreach, campaigns, connectors, voice).
