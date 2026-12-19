# Round 2 Plan — Close the Blueprint "AI Operating Layer" Gaps (LLM-On)

Date: 2026-12-19
Inputs: `battle-test-results/BLUEPRINT-GAP-ANALYSIS.md`,
`battle-test-results/RESULTS.md`, `veyelora-battletest.md`,
`docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md`.

Goal: execute **with a free OpenRouter model** and turn Round 1's deterministic
governance core into the blueprint's live proactive AI operating layer.
Order is highest product impact first; keep all Round 1 guardrails.

---

## P0-1 — Turn external AI on for real in live workspace routes

**Why:** Today the live app ignores `MSOE_LLM_EXTERNAL=on` because routes hardcode
offline env; founder review therefore only sees refusals, not the agent.

**Files:**
- `app/routes_workspace.py` (`OFFLINE_ENV`, `ask_with_ai`/`work_with_ai` calls)
- `app/api.py`, `app/config.py`, `bench/start_review_backend.sh`,
  `bench/review_backend.py`, new optional `~/.config/alan-test/openrouter.conf`
  (outside repo; never print)
- `domain_engines/investigation/ask_agent.py`
- `domain_engines/investigation/work_agent.py`

**Changes:**
1. Stop hardcoding `env=OFFLINE_ENV` for live requests. Pass a runtime env
   mapping that honors `MSOE_LLM_EXTERNAL`/`OPENROUTER_API_KEY`
   (`Settings.llm_external_off` is already parsed). Keep explicit offline tests
   by injecting env/transport; `MSOE_LLM_EXTERNAL=off` must still produce
   deterministic refusals and zero network calls.
2. Support OpenRouter whole-catalogue selection with free defaults/fallback
   (`OPENROUTER_MODEL`/`OPENROUTER_FALLBACK_MODEL`; check existing defaults in
   `ask_agent.py`/`model_gateway.py`). Never commit or log the key; keep budget
   bounded on the key.
3. Add a bench helper (e.g. `bench/with_openrouter_key.sh`) that sources
   `~/.config/alan-test/openrouter.conf` without printing values, and a
   documented switch to start the review backend with external AI on.
4. Ensure `ask_with_ai` uses a real model call + tool loop and surfaces model,
   tool calls, steps, duration in the thread/SSE trace; ensure 422/offline
   behavior stays deliberate.

**Acceptance:** external-AI-on test with a **fake local transport** proves
routing (unit/integration) + one manual free-model live run proves real call,
grounded answer, citations, trace; offline suite still green and no external
call when off. Map: **BT-AI-00, BT-AI-01**.

---

## P0-2 — Share Gate approvals/outbox/queue across routers and wire Work staging

**Why:** Work mode passes `approvals=None`; gate/workspace/knowledge each build
private in-memory services; `/work/tasks` and `/work-queue/tasks` are disjoint.
A multi-step goal cannot become a one-click approval in the live app.

**Files:**
- `app/routes_gate.py`, `app/routes_workspace.py`, `app/routes_knowledge.py`,
  `app/api.py`
- `domain_engines/investigation/work_agent.py`
- `web/src/enterprise/app/surfaces/ask-work/*`,
  `web/src/enterprise/app/surfaces/work-queue/*`

**Changes:**
1. Introduce one shared platform service bundle (audit, approvals, outbox,
   work queue, notifications, proactive pipeline, clock) built once in
   `app/api.py` and injected into gate/workspace/knowledge routers; keep
   per-router defaults only for isolated tests.
2. Pass the shared `ApprovalService` into `work_with_ai`; when the model calls
   `stage_work_action`, stage `PENDING_HUMAN_APPROVAL` with evidence IDs and
   link approval IDs in the assistant message/UI. When `approvals` is absent,
   fail closed with a plain refusal, never an exception.
3. Unify `/work/tasks` and `/work-queue/tasks` (one canonical API, alias the
   other only if needed) so Work mode tasks show in Work Queue and Today.
4. Register real side-effect handlers for approved actions in app composition:
   at minimum parent message dispatch via configured Gmail transport with
   recipient allowlist/verification, using `GateRouteState`/outbox; no handler ->
   keep honest `HANDLER_UNAVAILABLE`. Register Classroom/other handlers only
   read/propose until validated.
5. Add UI inline approval cards/links in Ask/Work messages and make Work Queue
   refresh/show them; keep approve/execute explicit human clicks.

**Acceptance:** fake-transport Work goal stages approval → visible in
`GET /approvals` + Work Queue + Today → approve → execute → outbox SUCCEEDED →
replay no resend; offline/unit + live free-model smoke pass. Map:
**BT-AI-02, BT-AI-06, BT-AI-07**.

---

## P0-3 — Wire the proactive engine into the live dataset, Today and scheduler/worker

**Why:** The blueprint's main selling point (always-on sentinels, briefs, cases,
event-driven proactivity) currently runs only in unit tests against empty data.

**Files:**
- `bench/review_backend.py` (or `app/api.py` service bundle)
- `app/routes_gate.py` (`/today`)
- `app/routes_knowledge.py` (`_pipeline_for` default; proactive routes)
- `app/scheduler.py`, `app/worker.py`, `app/queue.py`, `app/routes_workspace.py`
  (investigation/Today integration)
- `domain_engines/proactive/{engine,extended_sentinels,today}.py`
- UI `TodaySurface.tsx`

**Changes:**
1. Build `ProactivePipeline(dataset=workspace_dataset, calendar=SchoolCalendarConfig
   from tenant/system timezone, audit=shared audit, approvals=shared approvals,
   dispatcher=shared dispatcher)` once per tenant; inject via app state so
   `/proactive/run`, `/signals`, `/cases`, feedback use real workspace data,
   not `_EmptyProactiveDataset`.
2. Extend `/today` to include proactive signals/cases, rhythm/school-day info,
   counts/cards (merged with approvals/tasks) scoped by role; show cards in
   Today UI with "why am I seeing this", accept/dismiss/snooze feedback.
3. Register a real `sentinel.run` job handler and one-shot/bounded worker entry
   in bench/startup (`MSOE_ALAN_EVENT_WORKER=on` or equivalent documented
   flag), scheduler slot → durable queue → worker → pipeline.run + audit;
   verify job dedupe and restart/persistence behavior explicitly (or document
   in-memory limits).
4. Add a deterministic event ingress for bench: sync ingest or test hook emits
   events into `TriggerFramework.emit_event` / pipeline (e.g. attendance
   absence threshold, fee overdue, clinic cluster, assessment draft) and verify
   dedupe, quiet hours, priority, cases and no silent drops.
5. Ensure cases can transition to staged `approval_id` only through shared Gate
   and execute only after approval + outbox proof.

**Acceptance:** live `/proactive/run` against the 732-student dataset yields
role-scoped signals/cases/tasks (attendance/clinic/finance expected), Today API
and UI show brief cards, worker one-shot processes `sentinel.run`, duplicate
event does not duplicate cards, cross-tenant denied, injected content ignored.
Map: **BT-AI-04, BT-AI-05, BT-AI-06**.

---

## P1-1 — Investigation Canvas: AI-planned "why" + blueprint-grade artifact/actions

**Why:** Live canvas is deterministic and limited to fixed topics; blueprint
and prototype rely on rich cross-system investigation with caveats and actions.

**Files:** `app/routes_workspace.py` (investigation endpoints),
`domain_engines/investigation/v1.py`, `ai_planner.py`, `planner.py`,
`today_board.py`/artifact modules, Investigation UI.

**Changes:**
1. Route natural-language "why" questions/Canvas requests through AI planner
   when external AI is on, validating scope with deterministic tools; keep
   deterministic engine for numeric evidence and offline fallback.
2. Return/display blueprint elements: headline finding, confidence/evidence
   grade, driver decomposition, control comparison, data-quality caveats,
   evidence ledger links, recommended actions with "stage all for approval"
   (through shared Gate), follow-up subscription.
3. Ensure numbers are computed by deterministic queries, AI only narrates;
   verify no invented figures and replay hash.
4. Add evaluate fixtures for 2–3 worked examples (attendance drop, assessment
   drop, clinic/finance) with assertions.

**Acceptance:** BT-AI-03 and visual parity for Investigation Canvas; offline
tests remain deterministic.

---

## P1-2 — Ask/Work & Today UI "wow" parity and streaming quality

**Why:** Live UI is clean/accessible but feels like a management dashboard; the
prototype's richness is the founder-review difference.

**Files:** `web/src/enterprise/app/surfaces/ask-work/*`,
`surfaces/today/*`, `surfaces/connect-admin/*`, `web/src/enterprise/app/app.css`,
`web/e2e/battle-ui.spec.ts`, new visual/LLM UI tests.

**Changes:**
1. Render real agent trace while/after running: "Worked for Xs", tool steps,
   evidence chips/links, inline approval cards, suggested follow-ups, outputs/
   sources populated from real thread data; loading/progress state that streams
   or polls and clears cleanly (fix the `Live updates interrupted; reconnecting…`
   banner caused by finite SSE close loops in `AskWorkSurface.tsx`).
2. Role-aware starter prompts/greeting and Today brief; connected-systems cards
   reflecting real Gmail/Classroom/ERP statuses from the app (not bench-only
   scripts); ROI/usage/retention content where honest.
3. Complete Arabic localization for server-provided plain text where safe (or
   bilingual refusal fields) and re-run a11y/RTL/mobile screenshots.
4. Capture EN/AR screenshots side-by-side with prototype views for founder
   review; record gaps in `RESULTS.md`.

**Acceptance:** BT-AI-08 passes; Playwright/bundle/a11y gates remain green.

---

## P1-3 — Evaluation, safety and cost of the live AI path

**Files:** new `evals/phase6/` (or existing `evals/agentic`), `agent_core/model_gateway.py`,
`domain_engines/investigation/*`, `app/security_scan.py`, docs.

**Changes:**
1. Add deterministic contract tests using a fake LLM transport for: grounded
   answer tool loop, Work staging+approval, proactive event→Today→approval,
   injection quarantine, PII scrub before provider, provider error/timeout
   honest fallback, budget/rate cap, offline no-network.
2. Add a golden manual run script for free-model live evaluation (10–15
   questions/goals) recording model id, latency, tokens/cost if any, pass/fail
   and evidence; never write keys/real PII.
3. Confirm OpenRouter free defaults/fallback, model validation before network,
   key rotation/budget instructions in operator docs.

**Acceptance:** BT-AI-09/10 pass; full Round 1 release gate + offline rerun
green; no secret/PII in logs/screenshots.

---

## P2 — Remaining blueprint breadth (after P0/P1)

- Live Policy MCP transport (`PolicyMCPClient` currently offline in routes)
  with cached snapshot provenance; replace hardcoded/offline policy paths
  where claims depend on policy.
- Memory/learning loop (skill auto-draft/reflection, learning journey),
  marketplace signing key deployment, Graph explorer seed/projection.
- Postgres persistence for threads/approvals/tasks/signals/proactive cases;
  today most P5.6 route state is per-process in-memory (documented gap).
- Parent/guardian dispatch productionization across Gmail/Outlook/WhatsApp;
  Microsoft/WhatsApp fixtures remain BLOCKED until credentials exist.
- Voice/transcripts/documents and GCC/residency controls (currently honest
  not-provisioned/offline).

---

## Execution order for a free-model session (suggested, 1 logical commit each)

1. P0-1 red test: external-AI-on route calls fake transport; fix env wiring.
2. P0-2 shared service bundle + Work `approvals` wiring + approval IDs in
   thread; unify work task API.
3. P0-2 register live approved Gmail handler (config-gated, allowlisted own
   address) + unit test.
4. P0-3 inject real dataset into proactive pipeline; `/today` signals/cases;
   worker/scheduler one-shot; deterministic event injection test.
5. P1-1 AI-planned investigation + stage-actions; evaluate fixtures.
6. P1-2 SSE/UI trace/approval cards/connector status + screenshots.
7. P1-3 golden AI eval + security/cost guard tests; run full gate + live
   free-model BT-AI round; update `RESULTS.md`/`round-02.md`.

**Non-negotiables to re-run after every fix:** `MSOE_LLM_EXTERNAL=off` suite,
Round 1 release gate, `git diff --check`, secret/PII scan, no unapproved
approvals/outbox side effects.
