---
description: Start Alan Day 2 — chat spine, evidence contract and Overview API. API-first, no connectors, no artifacts, no writes.
agent: alan-lead
---

Start **Alan Day 2 only**. Day 1 is complete (`evidence/alan/day1-gate.json`).
Do not re-plan, do not start Day 3, do not touch connectors, artifacts or voice.

## Read first, in this order

1. `AGENTS.md`
2. `opencode/opencode.md`
3. `opencode/agent/README.md`
4. `docs/planning/alan/README.md` — product definition, locked decisions 1–16
5. `docs/planning/alan/PLAN.md` §12 (Day 2), §4.5 (policy pack + evidence), §10 (chat API), §11 (UI)
6. `docs/planning/alan/CONNECTORS-VOICE.md` §3.2 — only if a connector type is touched
7. Current code: `alan/`, `agent/tools.py`, `agent/runtime.py`, `policy_pack.py`, `main.py` (auth + routing), `schema.sql` (chat tables), `web/src/components/plugin/*`, `web/src/api/client.ts`

If a normative file is missing, return `BLOCKED` and name it.

## Pre-flight (stop if red)

```bash
git status --porcelain          # must be empty
git branch --show-current       # alan-v1
git log --oneline -3
make demo-fast
make test                       # expect 277 pytest (37+104+38+98), 14/14 live
npm --prefix web test           # expect 70
npm --prefix web run build
python3 -m pytest --collect-only -q | tail -1   # expect 460
git diff --check
```

If the baseline is red, stop and report the exact diff. Do not "fix" unrelated
tests.

## Day 2 scope (must ship)

### 1. Chat spine — `alan/router.py`, one `include_router` line in `main.py`

Do **not** grow `main.py`. New routes live in a router.

- `POST /api/v1/chat/threads` — create a thread for the authenticated person.
- `GET  /api/v1/chat/threads` — the caller's threads, school-scoped.
- `GET  /api/v1/chat/threads/{id}` — thread + messages.
- `POST /api/v1/chat/threads/{id}/messages` — append a user message and start one run.
- `GET  /api/v1/chat/threads/{id}/events` — SSE stream (see below).
- `POST /api/v1/chat/threads/{id}/cancel` — cancel the active run.
- `GET  /api/v1/chat/overview` — tiles for the Overview tab.

Rules:

- `school_id` and `person_id` come from the authenticated session; never from
  the body or query string. Reuse `_reject_cross_school` / `_enforce_tenant_school`.
- Permission: `chat` (already in `_PERMISSION_RULES`).
- One active run per thread. Enforce it in the service; if you add a partial
  unique index on `agent_runs(thread_id)`, mirror it in `schema.sql` **and**
  `alan/ddl.py`, apply twice, and add the schema test.
- SSE events are derived from persisted rows (`chat_messages`, `agent_runs`), not
  an in-memory queue, so a reconnect replays safely.
- Audit `EVENT_CHAT` for thread create, message, cancel and refusal.

### 2. Evidence contract — `alan/evidence.py`

Every assistant answer carries either evidence pills or a typed refusal.

```json
{
  "source": "students",
  "as_of": "2026-11-13T06:30:00Z",
  "query_hash": "…",
  "row_count": 412,
  "clause_id": "ATT-4.2",
  "graph_path": "Student→RiskFlag→Standard→Policy",
  "policy_pack_version": "sha256:…"
}
```

- `policy_pack_version` is derived from the **loaded** pack (digest/version in
  `policy_pack`), never a hardcoded string.
- No row, no clause, no graph path → `NO_EVIDENCE` with a code and a reason.
- No invented number, date, name or clause. Ever.

### 3. Deterministic concierge v1

- Slash commands and known phrases first. At minimum: roster count by grade,
  attendance classification for a cohort, policy lookup for a risk type.
- Reuse `agent/tools.py` **read** tools through the existing runtime.
  `propose` tools stay disabled on Day 2: no approval row may be created.
- Free language may fall back to the deterministic router or a refusal — no
  free-form model answer without evidence.
- `MSOE_LLM_EXTERNAL=off` must produce the same answer for the same question.

### 4. Overview API

- `GET /api/v1/chat/overview` returns work-today, needs-you, files, hours from
  real rows (`agent_runs`, `approval_actions`, `chat_artifacts`, `roi_model`).
- Day 1 rows may be zero; zero is a real number, not a placeholder.
- No artifact rows yet (Day 3) — the Files tile may legitimately say 0.

### 5. Frontend — chat and overview (PLAN §11)

- `web/src/lib/chat.ts` + `chat.test.ts`: pure SSE reducer (append, replace,
  reset, reconnect), evidence formatting (pills), refusal rendering, stale
  handling. No React, no fetch in the reducer.
- `web/src/components/chat/{ThreadList,MessageBubble,Composer,EvidenceRail}.tsx`.
- Wire `PluginShell.tsx` Alan tab to the API: thread list, send, transcript,
  evidence pills, refusal card; keep the mic seam and the text fallback.
- Wire `Overview.tsx` tiles and brief to `GET /api/v1/chat/overview`; a zero is a
  real number, a placeholder is not allowed.
- Accessibility in this slice: `aria-live` for new messages and run status,
  `role="log"` on the transcript, Ctrl/Cmd+Enter to send, visible focus, status
  by dot + text.
- Keep `/plugin` and `/chat`; every existing route stays declared.
- `web/e2e/chat.spec.ts`: sign in, ask a roster question, expect a citation
  (clause id + `policy_pack_version`) or a refusal card; assert no console error.
- No new dependency, no chart library, no `dangerouslySetInnerHTML`; keep the
  initial bundle ≤ 200 KB gzip.

### 6. Tests

- `test_alan_chat.py`: thread scoping, one-active-run, cancel, SSE replay,
  cross-tenant denial, no approval/outbox row created.
- `test_alan_evidence.py`: pill shape, pack version present, `NO_EVIDENCE`
  refusal, no invented numbers.
- Add both to the ALAN group in `Makefile`.
- Web: `chat.test.ts` in the existing vitest suite.

## Non-goals (do not start)

- No artifact generation, template loader or document packs (Day 3).
- No connectors, Gmail/Teams/WhatsApp, no Composio calls (Days 14–16).
- No memory, subagents, voice, proactive worker, Teams, timetable, sports.
- No approval execution, no send, no outbox row.
- No new table; the Day 1 chat tables cover this.
- No UI redesign; the calm shell is done.
- No artifact viewer, approval inbox changes or settings pages (Day 3+).

## Invariants

- Alan reads, explains, renders and proposes. No write tool, no send, no approve.
- Tenant isolation from the session only.
- PII scrub before anything reaches a message or a log.
- Additive DDL only; no `DROP`.
- `MSOE_LLM_EXTERNAL=off` works.
- Audit every decision and refusal.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals`, `/attendance` or any existing test.

## Gate (all must be true)

- A roster question answers **in the plugin** with citations that include a
  clause id and `policy_pack_version`, **or** refuses with a `NO_EVIDENCE` card.
- Zero invented numbers in any answer; zero placeholder numbers in the UI.
- SSE delivers events; cancel stops the run; a reconnect replays without
  duplicate messages.
- `/chat/overview` returns tiles computed from rows, and the UI renders them
  with an as-of label.
- Keyboard-only path works for tab switch, thread open, send and read.
- `make test` green (expect ~300 pytest with the new files), `npm --prefix web
  test` and `run build` green, `git diff --check` clean.
- Zero new `approval_actions` / `action_outbox` rows from Day 2 code or tests.
- All pre-existing routes still load.

## Commit shape (small, in order)

1. `feat(alan): chat spine and SSE`
2. `feat(alan): evidence contract and deterministic concierge`
3. `feat(alan): overview API`
4. `feat(alan): chat and overview components`
5. `feat(alan): wire the plugin to chat and overview`
6. `test(alan): day 2 chat and evidence suites`

## Report at the end

```text
MILESTONE: ALAN-1 / Day 2
BRANCH: alan-v1
TASKS DONE:
FILES CHANGED:
TESTS (exact commands + outputs):
EVIDENCE CONTRACT:
SCHEMA:
PLUGIN:
DECISIONS I MADE:
BLOCKERS / INPUTS NEEDED:
DAY 2 GATE: PASS / FAIL
NEXT (Day 3, not started):
```

## Stop conditions

Stop and report `BLOCKED` if:

- the pre-flight baseline is red;
- a change would create an approval or outbox row;
- evidence cannot be produced without inventing a number, clause or name;
- a migration would be destructive;
- a secret or real PII appears in a diff, test, log or screenshot;
- the work drifts into Day 3+ (artifacts, connectors, memory, voice).
