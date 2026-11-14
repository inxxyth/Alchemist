---
description: Start Alan Day 3 — rejection reconciler, artifact templates, and the Day 2 answer-block carry-over. One agent owns both backend and frontend.
agent: alan-lead
---

Start **Alan Day 3 only**. Day 2 is complete and committed
(`feat(alan): answer blocks contract` at `7c31b7a`); the Day 2 gate passed.
Do not re-plan, do not start Day 4, do not touch connectors, voice or Teams.

**You own both the backend and the frontend this day.** There is no frontend
handoff. `alan/**`, `schema.sql`, `main.py` wiring, `web/**`, the vitest suite
and Playwright are all yours. No OpenUI, no generative-UI library, no new
dependency.

Day 2 left one deliberate carry-over: the answer-block frontend. Finish and
commit it **before** starting Day 3 feature work.

## Read first, in this order

1. `AGENTS.md`
2. `opencode/opencode.md`
3. `opencode/agent/README.md`
4. `docs/planning/alan/README.md` — product definition, locked decisions
5. `docs/planning/alan/PLAN.md` §12 (Day 3), §6 (artifacts), §7 (memory),
   §10 (tables), §11 (frontend)
6. Current code: `alan/blocks.py`, `alan/artifact_service.py`,
   `alan/chat_service.py`, `alan/ddl.py`, `agent_memory` DDL,
   `approval_preflight.py`, `action_outbox.py`, the approval execute handler in
   `main.py`, `web/src/lib/chat.ts`, `web/src/components/chat/*`,
   `web/src/components/plugin/*`, `web/e2e/*`

If a normative file is missing, return `BLOCKED` and name it.

## Pre-flight (stop if red, except the known carry-over)

```bash
git status --porcelain        # only web/src/lib/chat.ts may be dirty at the start
git branch --show-current     # alan-v1
git log --oneline -3          # 7c31b7a feat(alan): answer blocks contract
make demo-fast
make test                     # expect 315 pytest (37+104+38+136), 14/14 live
npm --prefix web test         # expect 93 (vitest does not typecheck)
# `npm run build` will fail until §0 adds `blocks: []` to the chat test
# fixture. That is the known carry-over: run the build immediately after §0
# and record the gzip number; it must stay ≤ 200 KB.
python3 -m pytest --collect-only -q | tail -1   # expect 498
git diff --check
```

Also rebuild the API image so the live API serves the committed `blocks`
column: `podman build -t msoe-api:latest .`, then recreate `msoe_api` with
`make demo-fast`. Do this **before** the Playwright run.

If anything other than `web/src/lib/chat.ts` is dirty, or a test fails for a
reason unrelated to the carry-over, stop and report the exact diff. Do not
"fix" unrelated tests.

## 0. Day 2 carry-over — answer blocks in the chat UI

The backend contract is committed: every successful assistant message carries
`blocks: [{kind: metric|table|clause|graph, …}]`, and refusals carry none.
`alan/blocks.py`, the `chat_messages.blocks` column and the Python tests are
done.

Finish the frontend:

- `web/src/lib/chat.ts` already has `AnswerBlock`, `ChatMessage.blocks` and
  `blocksOf()`. Keep them.
- `web/src/lib/chat.test.ts`: add `blocks: []` to the message fixture, then add
  `blocksOf` tests (valid kinds, malformed dropped, empty).
- Create `web/src/components/chat/AnswerBlocks.tsx`:
  - `metric`: label, value, unit, muted source/as-of; testid `alan-block-metric`;
  - `table`: `<table>` with `<caption>`, `<th scope="col">`, row headers,
    horizontal scroll in the card; testid `alan-block-table`;
  - `clause`: "Clause N", title, clause id, pack version; testid `alan-block-clause`;
  - `graph`: the four chips in order + "N path(s)"; testid `alan-block-graph`.
- `MessageBubble.tsx`: render blocks above the grounded sentence, which becomes
  a muted `alan-message-caption`; refusals still render `alan-refusal` and no
  blocks; cancellations render the neutral notice.
- CSS for `.alan-blocks`, `.alan-block*`, `.alan-message-caption`; logical
  properties only; responsive at 360 px; reduced motion respected.
- `web/e2e/chat.spec.ts`: assert a metric block on the roster answer (when it
  is not a refusal) and a clause block on the policy answer; keep the pack
  version assertion; keep the keyboard-only test.
- No new dependency; initial JS ≤ 200 KB gzip.

Commit: `feat(alan): render answer blocks in chat`.

## 1. M1 — rejection note, memory chip, re-stage

The `approval_actions.rejection_reason` column exists but the reject path in
`main.py` does **not** persist `body.note`. Fix that first.

- Persist the human's note to `rejection_reason` on `decision == "reject"`,
  keep the status `REJECTED`, set the resolution timestamp through the existing
  store, and keep the existing audit row. Never accept a note from an
  unauthenticated caller.
- Write a **memory chip** in `agent_memory` on rejection: scope `workflow`,
  key `rejection:<action>`, value `{action, action_id, note, rejected_at}`,
  source `explicit`, confidence `1.0`. The note is PII-scrubbed. Never store
  student facts, contacts, grades or clinic detail in memory.
- Expose the chip read-only to the approval detail response (a
  `rejection` block on the record) so the inbox can show "why it was rejected".
- Add a **human-triggered re-stage** for a rejected action: it must create a
  new `PENDING_HUMAN_APPROVAL` row through the normal staging path, carrying
  the prior note as context. It must not execute, send or write anything, and
  it must not run automatically. Target: < 3 s from the operator's click to the
  new pending row (measure it and record the number).
- Outbox reconciliation: a rejected action never gets an outbox row. A failed
  outbox row stays visible, retryable via `POST /api/v1/outbox/{id}/retry`,
  and is never silently retried. Add a read-only check that reports
  `approval_actions`/`action_outbox` mismatches; do not repair them silently.
- Frontend (existing approval inbox, no redesign): show the rejection note and
  memory chip, and a "Re-stage with this note" button for users with
  `approvals`. The API refuses the action for anyone else; the UI hides it.
- Audit every decision (`EVENT_APPROVAL`) with the note and the re-stage link.

Tests: reject with a note persists it; a chip exists and is scrubbed; re-stage
creates exactly one pending row and no outbox row; a second re-stage does not
duplicate; cross-tenant re-stage is refused; the < 3 s path is measured.

## 2. M4 — artifact template loader and validation (v1)

`alan/artifact_service.py` already renders DOCX/XLSX/PPTX/PDF and reopens them;
`templates/artifacts/*.md` and `artifact_templates` exist. Build the loader and
the validation on top; do not rewrite the renderers.

- `TemplateStore` (new module or a clean section of `artifact_service.py`):
  create/list/activate/rollback a template for a `(school_id, kind)`.
  - `spec_markdown` is required; an optional sample file is accepted.
  - Validate the sample before activating: correct extension/kind, no macros,
    no external links, ≤ `ARTIFACT_MAX_BYTES`, and reopenable by
    `artifact_service.validate`.
  - Version increments on every change; one active template per
    `(school_id, kind)` (the existing partial unique index enforces it).
  - Record `spec_hash` (sha256 of the spec text plus the sample hash) and the
    version on the row.
- Rendering uses the active DB template when one exists, else the shipped
  `templates/artifacts/*.md`; every rendered artifact records `template_id`,
  `template_version` and `spec_hash` (the `chat_artifacts` columns exist).
- An invalid upload is refused **by name** with the failing check
  (e.g. `macro detected in sample.xlsx`). Never silently sanitise it.
- Rollback activates the previous version; the old row stays readable.
- No template management API is required on Day 3 if the service and tests are
  solid; if you add an endpoint, it needs `chat` permission, tenant isolation,
  an audit event and a test.

Tests: four formats still reopen; a template is created, activated, versioned
and rolled back; a macro sample, an external-link sample and an oversized
sample are refused by name; rendering records the template metadata; a school
without a custom template falls back to the shipped spec.

## Non-goals (do not start)

- No artifact viewer, document packs or campaign composer (Days 10–13).
- No general memory feature beyond the rejection chip; no memory drawer.
- No connectors, Gmail/Teams/WhatsApp/Composio (Days 14–16).
- No voice, subagents, proactive worker (Day 4), timetable, sports, fees.
- No approval auto-execution, no send, no portal submit.
- No OpenUI or generative-UI library; no new dependency; no UI redesign.
- No `main.py` growth beyond the existing router/wiring pattern; prefer a
  service module and a thin endpoint.
- No new table. Additive DDL only; no `DROP`.

## Invariants

- Alan reads, explains, renders and proposes. No write tool, no send, no approve.
- Tenant isolation from the session only; never from the body.
- PII scrub before anything reaches a message, a memory chip or a log.
- The rejection note and memory chip never contain student facts or contacts.
- Additive DDL only; mirror every statement in `schema.sql` **and**
  `alan/ddl.py`; apply twice and add the schema test.
- `MSOE_LLM_EXTERNAL=off` works.
- Audit every decision, refusal, re-stage and side effect.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals`, `/attendance` or any existing test.
- Commit locally. Do **not** push unless the founder asks.

## Gate (all must be true)

- The Day 2 carry-over is committed and the plugin renders metric, table and
  clause blocks; roster and policy questions show the right block; a refusal
  shows `NO_EVIDENCE` and no blocks; no placeholder numbers; bundle ≤ 200 KB.
- Reject with a note → the note is persisted → a scrubbed memory chip exists →
  a human can re-stage in < 3 s → exactly one new `PENDING_HUMAN_APPROVAL` row,
  zero outbox rows, no automatic execution.
- Four artifact formats reopen; the template loader versions, activates and
  rolls back; a macro/link/oversize sample is refused by name; rendered
  artifacts record template id, version and spec hash.
- `make test` green (expect ~320+ pytest after the new suites), 14/14 live;
  `npm --prefix web test` and `run build` green; Playwright green for the chat
  blocks and the approval note/re-stage flow; `git diff --check` clean.
- Zero new approval/outbox rows from chat; zero real PII in tests, fixtures,
  logs or screenshots.
- All pre-existing routes still load.

## Commit shape (small, in order)

1. `feat(alan): render answer blocks in chat`
2. `feat(alan): persist rejection notes and memory chips`
3. `feat(alan): human re-stage for rejected actions`
4. `feat(alan): artifact template loader and validation`
5. `test(alan): day 3 reconciler and template suites`

## Report at the end

```text
MILESTONE: ALAN-1 / Day 3
BRANCH: alan-v1
DAY 2 CARRY-OVER: DONE / NOT DONE
TASKS DONE:
FILES CHANGED:
TESTS (exact commands + outputs):
SCHEMA:
UI:
RE-STAGE TIMING:
TEMPLATES:
DECISIONS I MADE:
BLOCKERS / INPUTS NEEDED:
DAY 3 GATE: PASS / FAIL
NEXT (Day 4, not started):
```

## Stop conditions

Stop and report `BLOCKED` if:

- the pre-flight baseline is red for a reason other than the known carry-over;
- a change would execute, send or approve automatically;
- the rejection note or memory chip would need real student data;
- evidence or a template cannot be produced without inventing a value;
- a migration would be destructive;
- a secret or real PII appears in a diff, test, log or screenshot;
- the work drifts into Day 4+ (proactive worker, connectors, voice).
