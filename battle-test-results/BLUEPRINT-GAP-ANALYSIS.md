# Blueprint vs Live Experience — Surface-by-Surface Gap Analysis

Date: 2026-12-19 (post Round 1)
Repo: `/home/inxxyth/Desktop/Alchemist` (branch `phase-1-foundation`)
Sources read: `docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md` §§3.1–3.10,
`Alan V1 commercialization blueprint/README.md` + `index.html`/`app.js` view
inventory, `battle-test-results/RESULTS.md`, and the live route/UI code.

> **Headline:** Round 1 proved the **governance and deterministic platform**
> (Gate, approvals, outbox, tenancy, security, connectors, offline fallback,
> UI accessibility, scale). It did **not** prove the blueprint's core product:
> a live LLM-backed proactive chief-of-staff that reasons across systems,
> runs multi-step goals, investigates "why", and brings the prototype's
> richness to the workspace. The bench ran with `MSOE_LLM_EXTERNAL=off` for
> the whole matrix, and the live workspace routes hardcode the offline path.

---

## 1. Surface-by-surface review

| Surface (blueprint §3.3) | Blueprint promise + prototype "wow" | Live now (evidence) | Gap / severity |
|---|---|---|---|
| **Today — the Brief** | Role-scoped morning brief: sentinels, priority cards, "what can wait", school rhythm, approval queue, quick asks; prototype has 15 roles, rich cards and context | `/today` builds only pending approvals + work-queue tasks (`app/routes_gate.py:620-648`); Today UI renders counts/cards but backend has no proactive signals or rhythm (`TodaySurface.tsx`); live screenshot was mostly counts + a single approval card | **P0** — no proactive brief/rhythm/signal cards; appears as a task dashboard, not the proactive brief |
| **Ask & Work** | Complete agentic workspace: Chat/Research with cross-system answers, evidence citations, inline approval cards, tool trace, streaming, uploads, follow-ups; Work mode delegates multi-step goals, builds artifacts, stages approvals, project spaces | Ask/Work writes and reads its own router state (`app/routes_workspace.py:406-411`); chat calls `ask_with_ai(..., env=OFFLINE_ENV)` (`:850-857`) and Work calls `work_with_ai(..., env=OFFLINE_ENV, approvals=None)` (`:828-835`). Offline only answers narrow roster counts; all other questions refuse `PLANNER_UNAVAILABLE`. Work mode only stages an internal task on `stage_work` checkbox (`:787-820`); no LLM goal execution. UI shows plain messages and follow-ups; no inline working plan/approval cards in live output | **P0** — external AI is structurally disabled in live routes, Work cannot stage Gate approvals, and UI does not show agentic evidence/action richness |
| **Investigation Canvas** | Explain "why" across systems: headline, evidence table, charts, hypotheses, controls, data-quality caveats, evidence ledger, recommended actions → approval cards, subscribe, export | `InvestigationServiceV1` is deterministic and supports 5 topics / limited built-in patterns (`domain_engines/investigation/v1.py`); AI planner (`ai_planner.py`) exists for attendance/assessment scopes but is not mounted in the live investigation route; UI has canvas components, but live experience is fixed synthetic investigations rather than arbitrary cross-system research | **P1** — good deterministic substrate, missing live AI planning/narrative and "stage all actions" UX |
| **Work Queue & Approvals** | Shared human+agent task list, handoffs, waiting-on, decision log, approval inbox with rich cards, single/dual approval | Gate router owns `/work-queue/*` and `/approvals` (`app/routes_gate.py`); Ask/Work owns a **separate** `/work/tasks` (`app/routes_workspace.py:987-1110`); UI Ask/Work calls `/work/tasks`, Work Queue calls `/work-queue/tasks` (`web/src/enterprise/app/surfaces/{ask-work,work-queue}/api.ts`) | **P0** — two queues; tasks staged in Ask/Work are not visible in Work Queue/Today, and Work agent has no shared `ApprovalService` to stage actions |
| **Skill Library** | Versioned skills, templates, evals, curator, marketplace, auto-draft from repeated work, promote/rollback | Routes/tests exist for skills, evals, curator, draft/promote/rollback; library UI renders detail with Evals/Versions; marketplace honest 503 (no signer) | **P2** — structural CRUD/evals present; auto-draft/learning loop and marketplace signing not live |
| **Graph & Memory** | Graph explorer with provenance/ACL; five memory stores, staff profile, org memory, learning journey, correct/forget | UI tabs and read-only views render; memory stores/forget/erasure staging exists and was battle-tested; graph shows empty/no records for principal live; no live learning/reflection loop wired | **P2** — controls exist, contents/learning loop are thin or empty |
| **Connect & Admin** | Connector health, access matrix, standing rules, audit, usage/cost/ROI, retention/consent, billing; prototype has connector "schema discovery" and ROI view | Admin tabs and access/compliance/group/advanced controls exist; compliance `not_certified`; connectors honest "not connected"; group console role-denied for signed-in principal; no live ROI/usage/billing content; live OAuth Gmail/Classroom are separate bench tooling, not shown as connected in workspace UI | **P1** — governance surface is honest but connector/ROI "operational layer" story is not visible to a reviewer |
| **Proactivity engine (§3.4)** | Always-on sentinels subscribed to rhythm, priority/noise budgets, push policy, closed-loop cases, autonomy ladder, event triggers | Backend code and unit tests exist: `domain_engines/proactive/engine.py`, `extended_sentinels.py`, `trigger_framework`, cases, worker/scheduler/queue; **live routes use `_EmptyProactiveDataset`** (`app/routes_knowledge.py:328-354`), no scheduler/worker handlers are registered in `app/api.py` or bench startup, and Today ignores signals | **P0** — the highest-value vision is present as unit-tested libraries, not wired as a live loop |
| **Connectors & Work execution (§4.5/§3.9)** | Connect SIS/LMS/ERP/Google; approved actions actually execute through outbox; no good UI data without live connections | ERP simulator is read-only; Gmail/Classroom live read verified via separate battle scripts; Classroom adapter lives in `connectors/classroom`, not surfaced in the app; Gate has no production side-effect handlers registered in the live app, so approved execute returns `422 HANDLER_UNAVAILABLE` (Gmail battle used an in-process registered handler) | **P0/P1** — connectors read successfully but are not in the agent loop/UI; one-click "done" only exists in harness for external send |

---

## 2. Systemic blockers proven by code inspection

1. **External AI is hard-off in live workspace routes.**
   - `app/routes_workspace.py:79` defines `OFFLINE_ENV = {"MSOE_LLM_EXTERNAL": "off"}`.
   - `:828-835` calls `work_with_ai(..., approvals=None, env=OFFLINE_ENV)`.
   - `:850-857` calls `ask_with_ai(..., env=OFFLINE_ENV)`.
   - `build_settings` reads `MSOE_LLM_EXTERNAL` into `Settings.llm_external_off`, but workspace routes never pass runtime env through. Setting external AI on at process start currently still yields offline refusals.
   - Other hardcoded off sites: `app/routes_enterprise.py:406-414` (policy MCP offline transport, voice env off); `app/routes_workspace.py` tests/offline paths must remain.

2. **Work agent has no Gate/approval wiring.**
   - `work_with_ai` requires `approvals: ApprovalService` and calls `approvals.stage(...)` in `stage_work_action` (`domain_engines/investigation/work_agent.py:987`).
   - Workspace router passes `approvals=None` and constructs its own `AuditLog`/`WorkspaceService`/`WorkQueueService` with approvals `None` (`app/routes_workspace.py:406-411`).
   - `build_gate_router` constructs its own `AuditLog`/`ApprovalService`/`OutboxDispatcher`/`WorkQueueService` (`app/routes_gate.py:567-612`). Router states are not shared in `app/api.py:199-202`.
   - Consequence: even with external AI turned on, a Work-mode `stage_work_action` tool call cannot create an approval; if it did, it would land in a different in-memory store than `/approvals`.

3. **Two work queues exist.**
   - Gate: `/api/enterprise/v1/work-queue/tasks` (`app/routes_gate.py:868`); workspace: `/api/enterprise/v1/work/tasks` (`app/routes_workspace.py:987`).
   - UI uses both paths in different surfaces. A task staged from Work mode (workspace service) does not show in Work Queue page (gate service) or `/today` (`work_queue` from gate state).

4. **Proactive engine is not wired to live data or runtime.**
   - Knowledge router default pipeline uses `_EmptyProactiveDataset(group_id, school_id)` (`app/routes_knowledge.py:345-354`).
   - Bench injects `app.state.workspace_dataset`; it does not inject `knowledge_proactive` or a pipeline built from that dataset.
   - `/today` does not query signals/cases/proactive pipeline at all (`app/routes_gate.py:620-648`).
   - Scheduler/worker/queue exist (`app/scheduler.py`, `app/worker.py`, `app/queue.py`) and pass unit tests, but no worker jobs/handlers are registered in `app/api.py` or bench startup; no `sentinel.run` handler exists in production wiring.
   - `TriggerFramework.emit_event` exists (`domain_engines/proactive/engine.py`) but there is no live connector/event ingress calling it.

5. **No live approval execution handlers.**
   - Gate router mounts approval stage/approve/execute but app composition does not register domain outbox handlers. Live `execute` of an approved action returns honest `422 HANDLER_UNAVAILABLE` with zero outbox rows.
   - Gmail battle test registered `ParentMessageHandler` in-process (`bench/battle_gmail.py`); that path is not in production app wiring.
   - Classroom and Gmail reads are verified separately, not exposed as agent tools or connected-system status in the workspace.

6. **UI is honest, accessible, but not the prototype "wow".**
   - Live surfaces: functional tables/cards, plain/bilingual labels, accessible; screenshots prove it.
   - Prototype has: role-switching brief across 15 roles with sentinel cards/rhythm; rich Ask answer with evidence links; full Investigation Canvas with KPIs/driver bars/trend/hypotheses/caveats/evidence ledger/actions; approval card drawer with destination/recipients/policy/hash; skills detail drawer; graph/memory/access matrix/connectors schema discovery/ROI; Arabic content except refusal bodies and a transient SSE reconnect banner observed in live UI.
   - Current live UI shows many of the containers in reduced form (Library detail, Graph tabs, Admin tabs, investigation canvas), but the content is thin because backend routes are offline/deterministic and proactive data is empty.

---

## 3. What Round 1 actually achieved (so we don't lose it)

- Gate/approval invariants: stage → `PENDING_HUMAN_APPROVAL`, approve → `APPROVED`, execute only via explicit route, outbox replay-safe retry/dead-letter, dual control L5, tenancy/RBAC, audit hash chain.
- No unapproved writes: zero write tools, classifier blocks standing external/untrusted actions, prompt injections quarantined, no approvals/outbox created by reads.
- Security/privacy: auth launch/revoke/rate limit, tenant isolation, PII scrub, consent/curfew/template/disclosure gates, secret scan, offline mode green.
- Connections: simulated ERP scale/read-only, live Gmail read + approved own-account send via harness, live Classroom read adapter with injection/PII quarantine.
- UI/scale/release: 7 surfaces authenticated, 21 screenshots, a11y/RTL/mobile, bundle budget, ERP cursor/bounded reads, 421 tests normal + offline, web build/e2e/security scan green.
- Round 1 is the **plumbing baseline**, not the **AI vision proof**.

---

## 4. Definition of "Vision verified" (Round 2 exit)

Vision-verified requires an **external-AI-on** run (free OpenRouter variant default/fallback, key outside repo, no key printed) where:

1. Ask/Research calls a real model, exercises read-only school tools, and returns grounded answers with citations/evidence and trace metadata (no invented numbers, no direct writes).
2. Work mode runs a multi-step goal through tools, stages one or more draft actions in the **shared Gate**, the actions appear in **Work Queue/Today**, a named human approves one-click, execute reaches an outbox `SUCCEEDED` (and Gmail/owned allowlist send where verified), and replay is idempotent.
3. Investigation Canvas returns a blueprint-grade "why" artifact with evidence, controls/caveats and stageable actions (deterministic numbers, AI narrative/hypotheses where applicable).
4. Proactivity runs live: real workspace dataset is wired to the proactive pipeline; scheduler/worker/trigger or deterministic run produces role-scoped signals → Today brief cards/cases with owners/SLA/dedupe; a signal/case can lead to a staged approval; an event injection (absence/fee/clinic/assessment draft) is detected and deduped; cross-tenant and injection cases fail safe.
5. `/today` and UI show the brief, signal cards, and connected systems/connectors in a way a founder can see the prototype promise in the running product, bilingual and accessible.
6. Offline `MSOE_LLM_EXTERNAL=off` still passes all Round 1 gates and never attempts an external call.

---

## 5. Prototype-to-live parity checklist (for visual review)

| Prototype artifact | Live equivalent exists? | Content/UX gap |
|---|---|---|
| Today role selector + brief + sentinels + can-wait + rhythm | Partially (role-aware greeting; no role switch in prod by design) | No sentinel cards/rhythm; Today mostly counts + approvals |
| Ask rich answer (evidence steps, staged actions, follow-ups, chat chips) | Partially | Offline refusals; no real tool-backed narrative; SSE reconnect banner |
| Investigation full canvas | Partially | Deterministic fixed topics; no AI planner/narrative or stage-all actions |
| Approvals rich drawer/card | Partially | Gate cards exist, but live handler execution missing; workspace approvals not shared |
| Work Queue tasks/coordination/decisions | Partially | Split `/work` vs `/work-queue`; coordination/decision content thin |
| Skill drawer/evals/promotion | Partially | CRUD present; auto-draft/learning absent |
| Graph + five memory stores + journey | Partially | Reads/staging present; live graph/memory content thin |
| Access Matrix role×domain | Partially | Admin access tab present; prototype-like full matrix/obligations UI missing |
| Connectors + schema discovery + health | Partially | Honest not-connected; live Google connectors not surfaced in workspace |
| ROI & plan/billing | Minimal/absent in live UI | No live ROI/usage/billing view |
