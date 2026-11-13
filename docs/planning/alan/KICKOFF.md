# ALAN — Official Implementation Kickoff Prompt (Day 1)

**Status: executed 2026-11-13.** Day 1 gate recorded in
`evidence/alan/day1-gate.json`; the 25-day plan in `PLAN.md` §12 governs Day 2+.
This file is kept as the historical Day 1 instruction and is not re-run.

---

You are the implementation agent for **Alan**, the sovereign school agent and
plugin for **Alchemist**. This is the official pre-championship close build.

Repository: `/home/inxxyth/Desktop/Alchemist`

## Read first, in this order

1. `docs/planning/alan/PLAN.md` — product, plugin, roles, artifacts, memory,
   25-day plan (§12). The 10-day sequence is historical.
2. `docs/planning/alan/CONNECTORS-VOICE.md` — normative addendum:
   sovereign-agent definition, connectors, voice, revised Day 1/2/7.
3. `docs/planning/alan/REVIEW-PROMPT.md` — the review prompt.
4. `docs/planning/alan/BASELINE.md` — the recorded pre-Day-1 baseline and the
   exact environment failures. Treat any listed red suite as a stop condition.
5. If a review report exists (`docs/planning/alan/REVIEW.md` or similar), read
   it and treat every P0/P1 finding as binding for Day 1.
6. Local companions under the founder's gitignored `scratch/` (optional, not
   normative): `EXECUTIVE-QA-PLAN.md`, `PORTAL-AGENT-PRODUCTION-PLAN.md`,
   `AI-GRADING-PLAN.md`.
6. Current code: `agent/`, `main.py`, `schema.sql`, `auth_gibbon.py`,
   `approval_preflight.py`, `audit_log.py`, `roi_model.py`,
   `web/src/pages/Agent.tsx`, `web/src/pages/Executive.tsx`,
   `web/src/components/Layout.tsx`, `web/src/styles.css`, `Makefile`,
   `Dockerfile`, `docker-compose.yml`, `requirements.txt`, tests.

Do not assume a feature exists. Read the code and the plan.

## Mission for tomorrow — Day 1 only

**Day 1 gate:** the official plan is committed, the baseline is green, the Alan
database/API skeleton is in place, the artifact stack generates all four formats,
the plugin shell renders, and the connector/voice spikes are either proven or
recorded as blocked with a fixture fallback.

Do **not** implement Day 2–10. Do not build the full chat, subagents, connectors,
voice or artifact templates beyond the Day 1 gates.

## Guardrails

- Alan reads, explains, renders and proposes. **No writes.**
- No direct email/WhatsApp/portal send. No approval execution.
- No real student data, parent contacts, EIDs, clinic detail or secrets in code,
  tests, screenshots, logs or model prompts.
- No credentials in source. Env var names only. Use synthetic fixtures.
- No destructive migrations. `CREATE TABLE IF NOT EXISTS` / `ADD COLUMN IF NOT
  EXISTS` only. Never `DROP`.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals` or existing tests.
- Do not add a new microservice/container unless the plan says so. Day 1 may add
  Python libraries and a local spike only.
- Ignore the untracked `my-video/` directory. Never add it.
- If a baseline test fails, stop and report. Do not “fix” unrelated tests.
- If a credential or host input is missing, use a fixture/mock and record
  `BLOCKED` with the exact input needed. Never invent a credential.

## Step 1 — Branch and baseline

```bash
git status
git log --oneline -6
git branch --show-current
```

`alan-v1` was created from the closed `grading-v1` tree during prep (ALAN-0).
If it already exists, **do not recreate or reset it** — verify you are on it and
that the tree is clean. A dirty tree is a stop condition.

Run and record exact results:

```bash
make demo-fast
make test
make test-full
npm --prefix web test
npm --prefix web run build
python3 -m pytest --collect-only -q | tail -1
```

Record the exact counts and any pre-existing failures in the ledger. Baseline
must be green before code changes. If it is not, stop.

## Step 2 — Confirm the plan is official (already done in ALAN-0)

The normative plan is already committed under `docs/planning/alan/`:

- `README.md` — index, locked decisions, gates
- `PLAN.md` — product plan
- `CONNECTORS-VOICE.md` — normative addendum (wins on conflict)
- `REVIEW-PROMPT.md` — adversarial review prompt
- `KICKOFF.md` — this file
- `BASELINE.md` — pre-Day-1 baseline record

Verify they exist and match `docs/planning/alan/README.md`. Do **not** re-copy
from `scratch/`; that folder is gitignored and not normative.

The `ALAN-1` ledger amendment is already recorded as `IN_PROGRESS`. Read it
before coding; do not duplicate it.

## Step 3 — Schema and permissions

Implement Day 1 schema in `schema.sql` **and** a runtime `ensure_schema()` in a
new `alan/ddl.py` (idempotent, additive, no drops).

Tables:

- `chat_threads`
- `chat_messages`
- `chat_artifacts`
- `chat_thread_reads`
- `agent_memory`
- `artifact_templates`
- `agent_schedules`
- `connector_accounts`
- `connector_events`
- `voice_sessions`
- `timetable_slots`
- `sports_houses`
- `sports_categories`
- `sports_events`
- `sports_entries`

Extend:

- `approval_actions` with `rejection_reason TEXT` (additive column; powers the
  rejection reconciler — see `ORACLE-BRIEF.md` M1).
- `agent_runs` with `thread_id`, `parent_run_id`, `agent_name`.
- `agent_steps.phase` to include `ROUTE`, `SUBAGENT`, `SYNTHESIS`, `ARTIFACT`,
  `MEMORY`.
- `audit_log.EVENT_TYPES` with `EVENT_CHAT`, `EVENT_ARTIFACT`, `EVENT_MEMORY`.
- `auth_gibbon.ALL_PERMISSIONS` with `chat`, `front_office`,
  `timetable.generate`, `timetable.self`, `sports`.
- Role entries for `headmaster`, `vice_principal`, `front_office`,
  `pe_teacher`, `guest` (least privilege). Keep existing roles unchanged.
- `_PERMISSION_RULES` for `/api/v1/plugin`, `/api/v1/chat`,
  `/api/v1/executive/front-desk` (before the broader `/api/v1/executive/`).

Run the schema twice against the local Postgres and prove idempotency.

## Step 4 — Module skeletons

Create only what is needed for Day 1:

```text
alan/__init__.py
alan/constants.py        # statuses, permissions, roles, event names
alan/ddl.py              # idempotent DDL + ensure_schema()
alan/models.py           # ChatThread, ChatMessage, Artifact, Memory, VoiceSession
alan/tool_manifest.py    # native-tool manifest + parity expectations
alan/artifact_service.py # DOCX/XLSX/PPTX/PDF render stubs + validation
alan/connectors.py       # AlanConnector protocol + Gmail/WhatsApp/Calendar stubs
alan/voice.py            # VoiceSession protocol + push-to-talk spike seam
```

Do not implement the full orchestrator or subagents yet. Create the seams that
Day 2 will use.

## Step 5 — Artifact stack spike

Add to `requirements.txt`:

```text
python-docx>=1.1
python-pptx>=1.0
openpyxl>=3.1
Pillow>=10.0
reportlab>=4.0
pypdf>=4.0
```

Create:

```text
templates/artifacts/PPT-TEMPLATE.md
templates/artifacts/DOC-TEMPLATE.md
templates/artifacts/XLSX-TEMPLATE.md
templates/artifacts/PDF-TEMPLATE.md
```

Use the `PPT-TEMPLATE.md` example from the plan:
title → objectives → prior knowledge → concept → example → guided practice →
independent practice → differentiation → assessment → homework → citations →
closing; 16:9; footer with run ID/as-of.

Build `alan/artifact_service.py` with four functions that produce a small
synthetic file:

- `render_docx`
- `render_xlsx`
- `render_pptx`
- `render_pdf`

Generate all four into `evidence/alan/spike/`, reopen each with its library, and
record:

- file name
- bytes
- SHA-256
- page/slide/sheet count
- “no macros / no external links”
- “template spec hash”

**Gate:** all four open and validate. If PDF cannot be produced, stop and report
the exact library error; do not fake it.

## Step 6 — Plugin shell

Create a minimal plugin shell without building the full UI:

- `web/src/pages/Plugin.tsx` — tabs: `Overview`, `Alan`, `Workbench`.
- `web/src/pages/Chat.tsx` — placeholder chat shell.
- Routes `/plugin` and `/chat`; `/plugin` embedded mode.
- Reuse `Ui.tsx`; do not add a UI library.
- Add the calm design tokens from the plan to `styles.css` (paper/ink/sage/
  terracotta/gold; light/dark; no external fonts).
- Add placeholder infographic components: sparkline, bar, donut.
- Keep existing pages working.

**Gate:** `/plugin` renders with Overview/Alan tabs and an empty state; no
existing route breaks.

## Step 7 — Connector and voice spikes (timeboxed)

### Connectors

- `alan/connectors.py` protocol only.
- Gmail: use a Composio session if configured, read one message; otherwise use
  a fixture. (Historical Day 1 wording said "sandbox credentials"; the shipped
  path is Composio per-person.)
- WhatsApp: verify a synthetic webhook signature and normalize one inbound
  message; use a fixture. No real WhatsApp.
- Calendar: fixture read only.
- No send, no OAuth token storage yet.

### Voice

- Add a **spike** for push-to-talk:
  - browser mic capture seam (`getUserMedia`) in the plugin;
  - a local echo path or LiveKit/Pipecat room if the local stack is available;
  - transcript placeholder;
  - visible mic state: Idle / Listening / Thinking / Speaking / Muted.
- If LiveKit/Pipecat is not available, record `BLOCKED` and leave the UI seam
  with a text fallback. Do not add a cloud key.

**Gate:** one push-to-talk round-trip in the plugin, or a recorded `BLOCKED` with
the exact dependency. No voice approval path.

## Step 8 — Tool parity manifest

Create `alan/tool_manifest.py` listing every existing service and its Alan tool
name. Start with the table in the plan. Add a test that fails if a listed service
has no tool entry, and if a tool has no permission/effect/evidence contract.

Do not implement every tool yet. The manifest is the Day 1 source of truth for
Day 6.

## Step 9 — Day 1 verification

Run:

```bash
python3 -m pytest -q test_alan_schema.py test_alan_artifacts.py \
  test_alan_tool_manifest.py
make test
npm --prefix web test
npm --prefix web run build
git diff --check
git status
```

Also verify:

- schema applies twice;
- four artifact files open;
- plugin shell renders and existing routes still load;
- no new tables contain real PII;
- no secret/token appears in `git diff` or logs;
- no approval/outbox row was created by Day 1 work.

**Gate:** all green, or a precise `BLOCKED` list. Do not proceed to Day 2.

## Step 10 — Commit and report

Commit in small commits:

1. docs plan official.
2. schema + permissions.
3. artifact stack + templates.
4. plugin shell + design tokens.
5. connector/voice spike.
6. tool manifest + tests.

Return exactly this report:

```text
MILESTONE: ALAN-1 / Day 1
BRANCH: alan-v1
TASKS DONE:
  - ...
FILES CHANGED:
  - ...
TESTS (exact commands + outputs):
  - ...
SCHEMA:
  - applied twice: yes/no
  - tables created: ...
ARTIFACTS:
  - DOCX: ... bytes ... sha256 ...
  - XLSX: ...
  - PPTX: ...
  - PDF: ...
PLUGIN:
  - /plugin renders: yes/no
  - existing routes intact: yes/no
CONNECTORS:
  - Gmail: proven / fixture / BLOCKED (reason)
  - WhatsApp: fixture / BLOCKED
  - Calendar: fixture / BLOCKED
VOICE:
  - push-to-talk: proven / BLOCKED (reason)
DECISIONS I MADE:
  - ...
BLOCKERS / INPUTS NEEDED:
  - ...
DAY 1 GATE: PASS / FAIL
NEXT (Day 2, not started): ...
```

## Stop conditions

Stop immediately and report if:

- baseline `make test` / `make test-full` is red before changes;
- a migration would drop or alter existing data destructively;
- a secret or real student record appears in a diff/log/artifact;
- an artifact library cannot be installed or validated;
- a required credential is missing and a fixture cannot substitute;
- a Day 2+ feature is being pulled into Day 1.

Day 1 is complete; the plan moved to v2 (25 working days) on 2026-11-13.
