# Phase 5+ Completion Plan — production, frontend and remaining blueprint

| Field | Value |
|---|---|
| Status | **ENGINEERING COMPLETE (synthetic/staging scope) — P5.1–P5.30 delivered; external gates E1–E10 pending** |
| Date | 2026-12-17 (plan); execution started 2026-12-18 |
| Baseline | Branch `phase-1-foundation`, commit `d46dc37` (Phase 0–4 synthetic contracts); P5.1 `0af98e9`; P5.2 `e22a135`; wave 2 `c3e7fb0`…`df4b263`; P5.6 `47af65a`…`349d7c9`; wave 4 `da82b5f`…`22b49e9`; wave 5 `b2b00c2`…`3b3e55b` |
| Normative source | [`ENTERPRISE-K12-AGENT-BLUEPRINT.md`](ENTERPRISE-K12-AGENT-BLUEPRINT.md) (blueprint wins on conflict) |
| Existing build plan | [`ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`](ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md) (Phase 0–4 synthetic technical track) |
| Purpose | Close the remaining ~75–85% of the blueprint: production API/DB/workers, full seven-surface frontend, remaining functionality/integrations, enterprise/security/deployment, docs and end-to-end acceptance — while keeping every external/legal/commercial gate explicit |

---

## Fresh-session bootstrap — READ THIS FIRST

This section exists so a new coding session with no conversation memory can
start safely, without confusing synthetic Phase 0–4 contracts for a production
platform, without inventing symbols, and without waiting for owner decisions
that are still open.

### Where you are

- **Real working repository:** `/home/inxxyth/Desktop/Alchemist` — branch
  `phase-1-foundation`. Do not work in the OpenCode worktree copy
  (`/home/inxxyth/.local/share/opencode/worktree/...`) unless the owner moves
  the session there first.
- **Plan baseline:** commit `bb3f03a` (bootstrap plan). Phase 5 execution
  started 2026-12-18: **P5.1–P5.19 are DONE** (evidence
  `docs/planning/alan/evidence/phase-5.md`; ADRs 0016–0024). Working tree
  should be clean; nothing is pushed to origin.
- **This file is the scope contract for Phase 5+:** `PHASE-5-COMPLETION-PLAN.md`
  (relative to repo root: `docs/planning/alan/PHASE-5-COMPLETION-PLAN.md`).
  The blueprint remains normative if this plan conflicts with it; fix the plan
  by ADR before coding rather than silently diverging.
- **Status:** P5.1–P5.30 are delivered at synthetic/staging scope (see
  `evidence/phase-5.md`, `FINAL-GAP-CLOSURE.md`, `BLUEPRINT-TRACEABILITY.md`).
  External gates E1–E10 remain owner/external actions; do not claim certification
  or real-school readiness.

### Read order for a fresh session (bounded, do not dump whole files)

1. This bootstrap section, then §0–§11 of this file.
2. `docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md` — read the 0.3 final
   decisions, §3 product blueprint, §4 architecture, §5.6 build order, §7
   delivery roadmap, §9 open items and Appendix D. This file explains how the
   remaining gaps close; the blueprint is normative.
3. `docs/planning/alan/ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md` — Phase 0–4
   work packages/invariants already executed as synthetic contracts.
4. `docs/planning/alan/README.md`, `docs/planning/alan/evidence/phase-4.md`,
   ADRs `0014`/`0015`, and the repository `AGENTS.md`.
5. Local state files: `.claude/state/todo.md`, `.claude/state/ledger.md`,
   `docs/planning/alan/evidence/phase-5.md` (create it when the first Phase 5
   package starts). Read `.claude/requirements.md`; treat
   `.claude/boundaries.json` and `.claude/validate.cmd` as read-only/legacy
   (see verification note below).

### Current truth — verify, do not hallucinate

As of Phase 5 completion (P5.1–P5.30, 2026-12-18):

- **Phase 0–4 synthetic contracts exist** in `alan_platform/`, `agent_core/`,
  `gate/`, `domain_engines/`, `data/`, `connectors/`, `evals/`. There are 208
  passing Python tests in `evals/phase0`–`evals/phase4`; Phase 5 adds 197
  tests in `evals/phase5/` (405 total; auth, repositories, workers, security,
  observability, wiring, schema/RLS, sentinels and four routed surface lanes;
  P5.2/P5.5 start an ephemeral local Postgres 16 via podman or use
  `MSOE_TEST_DATABASE_URL`). Web has 25 Vitest files / 186 tests, builds both
  `enterprise-app.html` and `enterprise-review.html`, bundle budget passes and
  the Playwright smoke suite passes against the local synthetic review stack.
- **Do not rebuild the domain logic.** Reuse existing service classes,
  functions and models (read the actual files and use `rg -n <symbol>` /
  `grep -n "class \|def "` before referencing a symbol). The existing services
  are predominantly **in-memory**; Phase 5 adds persistence/API/UI/workers
  around them and must preserve every invariant.
- **P5.1–P5.30 production foundation, surfaces, adapters/runtime contracts, security pack, deployment artifacts, docs and synthetic acceptance exist (external gates remain):**
  `app/` has config, auth/session/SCIM/host launch, security middleware/KMS/D4
  helper, observability/SIEM/backup, Postgres repositories, worker
  queue/scheduler, migration runner/CLI, all P5.6 route modules mounted behind
  auth/CSRF/SSE (`/today`, `/approvals`, `/work-queue/*`, `/notifications`,
  `/artifacts`, `/threads`, `/work/tasks`, `/investigations`, `/skills`,
  `/marketplace/*`, `/policy/*`, `/graph/*`, `/memory/*`, `/proactive/*`,
  `/comms/*`, `/admin/*`, `/group/*`, `/coordination/*`, `/analytics/*`,
  `/ingestion/*`, `/gcc/*`, `/local-inference/*`, `/controls/*`), `/health`,
  `/ready`, `/meta`, `/auth/*`, `/host`, `/scim/v2/Users`, `/observability/*`
  and migrations 0001–0003/0005. Most P5.6 route state is in-memory per router
  (not yet fully Postgres-persisted); marketplace signer/workspace dataset are
  host-injected and fail closed when absent; connector data-health feed is not
  wired yet and renders honestly as not connected. The production shell under
  `web/src/enterprise/app/` mounts all seven surfaces via `renderSurface`:
  Today (P5.10), Ask & Work (P5.11), Investigation Canvas (P5.12), Work Queue
  & Approvals (P5.13), Library/Skills/Marketplace (P5.14), Graph & Memory
  (P5.15), Connect & Admin/Group/Compliance (P5.16), with advanced
  analytics/ingestion/parent-inbox/GCC/local-inference views reachable from
  Connect & Admin (P5.17). P5.18 adds the QA static guard, Playwright smoke,
  bundle budget and a11y/RTL/mobile checks. The legacy preview harness
  (`web/enterprise-review.html` + `web/scripts/enterprise_preview_api.py`)
  remains for old preview tests only and is not the founder review target.
  P5.20–P5.26 add certified connector/Bridge, Policy MCP/GCC, memory/graph
  persistence, skills production, channel/ingestion adapters and inference/GCC
  runtime contracts (fake transports; live credentials remain E3/E5/E10).
  P5.27–P5.30 add `docs/security/*`, `infra/` containers/compose/scripts, ADRs
  0016–0030, API/operator/onboarding/user docs, traceability/gap reports,
  deterministic `app.seed` synthetic seed/demo/reset and full-stack acceptance
  tests. Honest limits: most P5.6 routes remain in-memory, connector health feed
  is not wired, marketplace signer absent in review, backup covers 0001/0002/
  0005 not 0006, `python-multipart` not installed locally, compose config
  validates but image build/start was not run offline.
- **No real school data, no paid pilots, no certification/pen-test/DPA/legal
  sign-off, no commercial results** exist. Those are external gates E1–E10 in
  §7, not coding tasks.
- **Do not trust memory for verification state:** run the baseline commands
  below at the start of a session. If a baseline test fails before you changed
  anything, stop and report it; do not "fix" unrelated tests.

### Baseline verification commands (expected green before P5.10+ edits)

```bash
cd /home/inxxyth/Desktop/Alchemist
python3 -m pytest evals -q
MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q
cd web && npx tsc --noEmit && npm test -- --run && npm run build
```

Expected baseline: `365 passed` in both Python runs (208 Phase 0–4 + 157
Phase 5; P5.2/P5.5 start an ephemeral local Postgres 16 via podman cached image
or use `MSOE_TEST_DATABASE_URL`); web typecheck exit 0, `25` test files / `186`
tests passed, both `enterprise-app.html` and `enterprise-review.html` built;
`node scripts/qa_bundle_budget.mjs` status ok; Playwright smoke 4 passed when
the local synthetic review stack is running.
`.claude/validate.cmd` is a legacy file referencing purged legacy modules
(`main.py`, etc.) and is read-only/not the current product gate — do not edit
it; use the current commands above and Phase 5 evidence commands.

### Hard constraints for every fresh session

- **Synthetic/sandbox data only.** Never commit real student/parent/staff PII,
  secrets, `.env*`, tokens or MCP headers. Never read/print `.env*` or
  environment dumps. Use `@example.invalid` synthetic emails and `syn-*` ids.
- **No unapproved additions.** No new third-party dependency, config key,
  build target, cross-layer edge or public schema/wire change without the owner
  confirming it first (P5.1 has a specific approval list; ask in chat before
  editing if confirmation is not visible in the session). Additive DDL only;
  never `DROP`/`TRUNCATE`/rewrite existing data.
- **Guardrails never relax:** approval Gate (`PENDING_HUMAN_APPROVAL` → only
  approved execution + replay-safe outbox), no direct send, no write tool in
  `agent_core`, evidence-or-justified-refusal with plain-language messages (no
  bare machine codes), tenant isolation on every read/write, PII scrub/curfew/
  consent, `MSOE_LLM_EXTERNAL=off` deterministic offline path, append-only audit,
  high-stakes L5 dual control. No hardcoded policy content or demo stories in
  production paths.
- **Do not touch/reintroduce:** `.env*`, `.claude/boundaries.json`,
  `.claude/validate.cmd`, `~/.claude/**`, `web/node_modules/`, `web/dist/`
  (generated), `scratch/`, `my-video/`, or legacy names `main.py`, `agent/`,
  `alan/`, legacy connector drivers/SPAs. Do not force-push, rewrite history,
  or push to origin.
- **Approval/verification discipline:** red test first → smallest change →
  narrow test → package suite → full gate; record exact commands/results in
  `docs/planning/alan/evidence/phase-5.md`; update
  `.claude/state/todo.md` (≤25 lines) at package start/end; one logical change
  per commit; `git diff --check` clean; no tests weakened/skipped to pass.
  `$HOME/.claude/bin/git-save.sh` may not exist — if absent use normal local
  git commits and record the checkpoint hash in `todo.md`.

### Fresh-session execution protocol

1. **Orient:** verify repo path/branch/status/log, read the read-order docs,
   run baseline commands, read `.claude/state/todo.md` and latest
   `evidence/phase-5.md` if present.
2. **Confirm next action:** P5.1's dependency/config list is approved in ADR 0016,
   and P5.2's ephemeral local Postgres 16 container (cached image, synthetic
   data only) was approved 2026-12-18. If a new package needs any other
   dependency/config/schema/wire change, ask in one concise message first. Then
   amend `.claude/state/todo.md` with the package goal, in-scope files, proving
   tests and rollback ref.
3. **Execute one package at a time** in the order in §8 (start P5.1 → P5.2 →
   P5.3–P5.6 → P5.7–P5.8, then frontend/capability packages in parallel lanes
   once API contracts are stable; P5.27–P5.30 last). Do not start a later
   package before the current package's narrow/offline gate is green.
4. **Prove:** baseline tests + new package tests normal and
   `MSOE_LLM_EXTERNAL=off`; web tsc/tests/build whenever web touched; run
   migration idempotency/RLS/security gates when relevant; write/refresh
   `evidence/phase-5.md` and update planning README/ledger as contracts change.
5. **Seal:** commit locally with a focused message; record commit and rollback
   hash in `todo.md`/evidence; leave working tree clean; report exact commands
   and results.
6. **If context is lost/compacted:** re-read this bootstrap section,
   `evidence/phase-5.md`, `.claude/state/todo.md` and the current package's
   files before editing. Never rely on remembered conversation; never claim a
   package is done without test evidence.

### Common confusion traps (do not repeat)

- "Phase 0–4 complete" means **synthetic backend contracts complete**, not
  production platform or frontend complete.
- "Preview running" is a stdlib in-memory review harness, not FastAPI/Postgres
  production and not the seven-surface app.
- "208 tests passing" is hypothetical/local synthetic proof, not real school
  validation, commercial ROI or certification.
- "OpenRouter is configured" only refers to env-name wiring/product provider;
  keys live in ignored local `.env` files and must never be printed or
  committed. `MSOE_LLM_EXTERNAL=off` must remain zero-call deterministic for
  every critical path.
- P5.1's dependency/config/env-name list is **approved** (ADR 0016, 2026-12-18);
  P5.2's local ephemeral Postgres 16 container is approved for P5.2 integration
  tests. Any new dependency/config/schema/wire change in a later
  package still requires explicit owner confirmation before coding. If the owner
  approved only part, implement only that part and ask about the rest.
- Do not assume a new file/module/class exists because this plan names a
  concept; inspect the actual tree first. New packages/files are allowed only
  per the current package's todo plan and architectural boundary rules.

---

## 0. Honest baseline and what "almost 100%" means

Current state (2026-12-17):

- **Synthetic backend contracts:** ~60–65% of blueprint behavioural contracts exist as tested in-memory Python services (208 tests). Gate, refusal, tenancy, policy matrix, CSDM pipeline, Policy MCP client, memory/KG, 5 sentinels, investigation v1, skills + marketplace, parent comms, coordination, compliance, resilience, analytics, voice/docs, local-inference router and GCC config are present as contracts.
- **Production platform:** ~10–15%. There is no production FastAPI app, no runtime Postgres/RLS, no durable workers/queue, no real connectors/Policy MCP/provider channels, no deployed Bridge, no real KMS/SIEM/observability stack.
- **Frontend:** ~15–20%. `/enterprise-review.html` is a synthetic review preview (Today, Ask & Work, Approvals, Investigate, Skills) backed by an in-memory preview API. Work Queue, Graph/Memory, full Connect/Admin, dynamic proactive Today, analytics/marketplace/ingestion/admin surfaces are not built or wired.
- **Blueprint delivery/commercial/legal:** ~0–10%. No real school data, paid pilots, entity/DPA, pen test, certification, live SSO or measured ROI.

This plan uses three completion tiers so nobody can confuse code readiness with external gates:

| Tier | Meaning | Who completes |
|---|---|---|
| **A — Production code complete** | Persistent app, API, workers, all seven surfaces, integration adapters, deployment manifests, evals/security tests, docs — all runnable locally/staging on synthetic data and offline mode. | Coding agents (this plan) |
| **B — Activation-ready** | Real provider adapters are implemented and tested against synthetic/fake servers; activation only needs approved credentials/sandboxes and smoke runs. | Coding agents prepare; owner supplies credentials/accounts and approves config keys |
| **C — External/owner gates** | Legal/entity/DPA/DPIA, real school pilot/data, paid contracts, independent pen test/ISO/SOC, GPU procurement, live regulator credentials, native Arabic review, brand/trademark. | Founder/owner + external advisors; cannot be honestly completed by an agent |

**Target:** complete all of Tier A, finish all Tier B adapters/tests, and package Tier C evidence/checklists. Blueprint "100%" can only be claimed after Tier C is signed; until then the honest claim is "production-ready, activation-ready, synthetic-verified".

### Reuse, do not rebuild

Existing synthetic modules under `alan_platform/`, `agent_core/`, `gate/`, `domain_engines/`, `data/`, `connectors/`, `evals/` and existing React components under `web/src/enterprise/` are the reusable domain layer. Production work wraps them with persistence, routes, auth, workers and UI; it must not duplicate business rules or weaken any Phase 0–4 invariant.

---

## 1. Gap-to-package traceability

| Blueprint gap | Current state | Closing packages |
|---|---|---|
| Production experience API, route namespace, auth/tenancy, SSE, host embed | Preview stdlib server only; no FastAPI app | P5.1, P5.3, P5.6 |
| Persistent Postgres schema/RLS/repositories/audit/outbox/evidence | In-memory stores; one migration file unapplied | P5.2, P5.4 |
| Durable workers, scheduler, events, sentinels/cases/routines/follow-ups | In-memory services; no worker process | P5.5 |
| Remaining 5 sentinels and dynamic proactive Today | 5/10 sentinels; preview Today is fixture-backed | P5.19, P5.10 |
| Full frontend seven surfaces, mobile/PWA/Teams/WhatsApp/email/voice | Preview has 5 surfaces + fixtures; no Work Queue/Graph/Memory/Connect-Admin/wizards | P5.9–P5.18 |
| Connector fabric tiers 1–3, Bridge deployment, Schema Discovery, certification | SDK/synthetic adapters/fake servers only | P5.20 |
| Live Policy MCP + GCC regulator connectors | Client/cache/transport with fake tests; no live credentials | P5.21 |
| Memory/KG persistence, retrieval/vector/FTS, embeddings, learning loop | In-memory stores/graph; no DB/Neo4j/pgvector | P5.22 |
| Skills auto-draft reflection, eval runner, curator/marketplace production wiring | Backend contracts; no background worker/API/UI wiring | P5.23, P5.14 |
| Real parent channels, Teams/WhatsApp approvals, receipts/webhooks, digests | Synthetic transport/channel rendering only | P5.24, P5.13 |
| Voice/meeting/multimodal production adapters, two-way inbox UI | Ports/contracts only; no provider adapters | P5.25, P5.17 |
| Local inference GPU deployment, model routing production config, GCC productization | Router/config/profile only; no GPU/providers/live regulators | P5.26, P5.21 |
| Security/compliance execution, deployment profiles, SIEM, DR, support | Templates/contracts only; no manifests/stack/audit | P5.7, P5.8, P5.27, P5.28 |
| Docs/ADRs/traceability/evidence | Phase 0–4 docs only | P5.29 |
| Full-stack synthetic seed, demo, E2E/acceptance/release gate | Per-module tests + preview harness | P5.30 |
| Legal/entity/DPA/DPIA, paid pilots, independent audits, GPU procurement, live regulator access, native Arabic review, brand, pricing | Not started (owner/external) | E1–E10 |

---

## 2. Pre-execution decisions and owner approvals (start of tomorrow)

Do not write production code until these are confirmed:

1. **Dependency approval:** propose adding minimal backend/test dependencies to `requirements.txt` or `pyproject.toml`: `fastapi`, `uvicorn[standard]`, `pydantic`, `psycopg[binary]`, `httpx` (API tests/provider fake servers), `python-multipart` (uploads). Frontend already has React 19, Vite, React Router, Vitest, Playwright — no new UI library. Owner approves exact list/versions before P5.1.
2. **Config keys approval:** propose env names only (never values/secrets) for DB, auth mode/session secret, policy/regulator endpoints, provider credentials, feature flags, test DB. Record in ADR before adding.
3. **Persistence/deployment choices:** Postgres as system of record with RLS; use Postgres-backed job/outbox queue first (defer Redis/NATS until scale requires); graph can start in Postgres/JSONB with Neo4j adapter behind a port when available; artifact store local filesystem adapter for dev/tests with S3-compatible port for production.
4. **Auth choice for staging:** local synthetic dev auth + signed host-launch, with OIDC/SAML adapters behind config; real provider credentials are Tier B/C.
5. **Provider priority order:** confirm which connectors/channels are first for lighthouse workflows (suggested: iSAMS or ManageBac/Faria + Microsoft 365/Google Workspace; Gmail/Outlook/WhatsApp Business; Teams transcript; Policy MCP).
6. **Environment:** confirm local Postgres (podman/compose) availability for integration tests; keep in-memory tests first-class and offline mode green.

---

## 3. Phase 5A — Production core, persistence and API

### P5.1 — Stack approval, config module and service skeleton
- Add approved dependencies/config names; create `app/` (or accepted package name per ADR) FastAPI entrypoint, config validation, structured error/refusal envelopes, CORS/CSP/host-embed headers, `/health` and `/ready`, `/api/enterprise/v1/*` router skeleton, request IDs, rate-limit hooks.
- Dev commands: install, migrate, seed, run API, run workers, test. `.env.example` with env names only; never commit secrets.
- **Acceptance:** app starts locally, `/health` returns mode/backend status, invalid config fails before boot, existing pytest suite stays green, no legacy paths reintroduced.

### P5.2 — Production schema, additive migrations and RLS
- Additive migrations for all `ent_*` tables covering: identity/sessions/tenancy/service identities; policy snapshots/citations; approvals/tokens/outbox/audit/evidence; CSDM canonical entities/bronze batches/watermarks/data health/metrics; comms messages/receipts/consents/inbound conversations; skills/versions/evals/marketplace packs/telemetry; memory stores/graph/vector/FTS/learning proposals; proactive signals/cases/tasks/decisions/follow-ups/notifications; artifacts; group config/delegations/benchmarks; tenant controls/budgets/flags/kill switch; compliance/retention/deletion receipts/findings/DR drills; coordination graph; resilience/queue/dead-letter; analytics/ingestion/GCC/regulator/partner/local-inference evaluation records.
- Every table carries `group_id`/`school_id` (nullable only for documented group-level rows); RLS policies and session setting tests; migrate-twice idempotency test; no `DROP`/`TRUNCATE`/destructive rewrite.
- **Acceptance:** migration idempotency + RLS cross-tenant denial tests pass against Postgres; schema review ADR.

### P5.3 — Auth, session, SSO/SCIM and host embed middleware
- Session cookie/CSRF/rate-limit middleware; signed host-launch endpoint; OIDC/SAML adapter interfaces with synthetic local provider; SCIM provisioning routes persisted; MFA-required group SSO; service identities bounded to owner/tenant; auth failures audited; client-supplied tenant/role rejected.
- **Acceptance:** auth matrix tests (valid/expired/replayed/cross-tenant/CSRF/role denial); host iframe/theme contract; real provider smoke scripts gated by credentials/env (Tier B).

### P5.4 — Postgres repositories, transactional audit/outbox/evidence
- Repository implementations for every existing service port; transactional writes; content-hash approval binding; replay-safe outbox; hash-chained audit; artifact metadata; evidence ledger; idempotency keys; crash/restart persistence tests.
- Keep in-memory repositories for fast unit tests; add Postgres integration fixtures.
- **Acceptance:** full synthetic flow survives app restart; duplicate approval/outbox replay returns stored result; cross-tenant repository probes fail; audit chain verifies.

### P5.5 — Durable workers, scheduler and event queue
- Postgres-backed job/outbox queue with retry/backoff/dead-letter/visibility; worker entrypoint; scheduler for rhythm events, sentinel runs, case SLA sweeps, notification digests, policy refresh, retention/TTL purge, backup metadata, learning reflection, connector sync/alerts, local-inference/benchmark evaluation.
- Circuit breaker/backpressure/kill-switch integration; worker health/heartbeat; no silent drops; offline deterministic worker mode.
- **Acceptance:** deterministic fake-clock worker tests; crash/retry/dead-letter tests; scheduler dedupe/idempotency; kill switch stops processing and audit rows recorded.

### P5.6 — Production API route wiring (all contracts under `/api/enterprise/v1/*`)
- Typed request/response schemas and routes for: health/catalog; Today; Ask/Work threads + SSE streaming; Investigate (create/get/list/subscribe/export); approvals (stage/list/get/approve/reject/request-changes/execute/retry); artifacts; work queue/tasks/handoffs/decision log; notifications; skills (list/get/activate/studio/draft/evals/curator/promote/rollback/marketplace/packs); policy lookup/citations; memory/graph/retrieval/forget; proactive signals/cases/feedback; comms (stage/list/receipts/inbound conversations/replies); admin/group/compliance/retention/DR/SIEM; coordination/org; analytics/reports; ingestion/voice/transcripts; GCC/regional/regulator/partners; local-inference status/evaluation; feature flags/controls.
- OpenAPI schema; SSE last-event-id; pagination/filtering; uniform plain-English refusal envelopes; feature flags default off except approved surfaces; route-level tenant/ACL tests.
- **Acceptance:** route smoke tests + contract tests for every service; no route bypasses Gate/ACL/tenant/refusal; `MSOE_LLM_EXTERNAL=off` critical paths work; no fixture/canned production content.

### P5.7 — Observability, SIEM export, backup/restore and support tooling
- JSON structured logs with PII redaction; request/trace IDs through plan→tool→evidence→approval→outbox→outcome; metrics endpoint (latency, error budgets, queue/dead-letter, data freshness, approval latency, sentinel precision, memory/skill changes); admin dashboard read API; SIEM NDJSON export/cursor + push/pull interface; encrypted backup/restore scripts and restore drill; support metrics; SLA monitor wiring.
- **Acceptance:** trace contains no raw PII; metrics/counters test; SIEM export chain/cursor test; restore drill produces matching tenant-scoped data and RPO/RTO record.

### P5.8 — Production hardening, secrets and security middleware
- Secret/env config validation; secret manager/KMS adapter interface with synthetic local implementation for tests and cloud/HSM adapter stubbed to external config; field encryption for D4; PII logging guard; security headers/CSP/CORS/CSRF; upload limits/type validation/quarantine; dependency/SBOM/secret scan script; rate limits and tenant budgets enforced at API/worker; red-team regression suite in CI.
- **Acceptance:** secret values never appear in logs/errors/reprs/prompts/fixtures; upload attacks blocked; D4 field encryption/tamper tests; all security tests green offline.

---

## 4. Phase 5B — Full frontend product (seven surfaces + advanced views)

Build the real app under `web/src/enterprise/` (or accepted app route) using existing components/styles, one surface per package, wired to real API (with deterministic mock transport for UI tests). No canned production stories; all demo fixtures isolated under preview/test only.

### P5.9 — Production SPA shell, auth/embed, design system, AR/EN/RTL, responsive/PWA
- Route tree and navigation for all seven surfaces; role-aware greeting/home; login/host-embed/session handling; loading/empty/error/refusal states; responsive/mobile/PWA baseline; accessible keyboard/focus/ARIA; RTL layout QA; plain-English refusal rendering through `AnswerView`/refusal translator; feature flags hide unapproved surfaces.
- **Acceptance:** tsc/build/Vitest/Playwright shell tests; AR/RTL component tests; no bare machine-code headlines.

### P5.10 — Today live surface
- Role-scoped live Today from sentinels/signals/priority/approvals/tasks/rhythm; buckets (DECIDE_NOW/APPROVE/REVIEW_TODAY/FYI/WATCHING); "why you're seeing this", source deep links, evidence counts, push budget/quiet-hours state, feedback/snooze/accept/dismiss/correct; morning brief/weekly pack views; explicit low-signal/empty states.
- **Acceptance:** component + integration tests with real API fixtures; no hardcoded cards; role/tenant variations; source links resolve.

### P5.11 — Ask & Work complete workspace
- Persisted project/thread history; Chat/Research and Work modes sharing identity/thread state; streaming SSE replies; rich formatting; evidence citations/source panel; tool/run trace ("Worked for Xs"); inline approval cards; follow-ups; uploads with PII warning/redaction preview; @mentions; slash commands/skills; "watch this"/"explain this number"; Work mode progress/resumable tasks/outputs/artifacts/handoff; project spaces.
- **Acceptance:** Playwright flows for ask→answer→citation→approval card; work thread resume after reload; upload/redaction test; offline/refusal states; SSE reconnect.

### P5.12 — Investigation Canvas, templates and exports
- Generic multi-topic Canvas wired to investigation records: headline finding, confidence, evidence table/citations, charts (driver tree/trend/cohort/funnel), caveats/data-quality notes, graded evidence, recommended actions with approval cards, subscribe/follow-up, history versions, export buttons (DOCX/PPTX/XLSX/PDF/HTML) with school branding/provenance footer.
- **Acceptance:** generic schema renders synthetic attendance/assessment/clinic/finance/admissions topics; export downloads validated; replay hash shown; no per-topic hardcoded component.

### P5.13 — Work Queue & Approvals + notifications
- Shared task list (agent/human/waiting-on/handoffs/routines), owner/due/source/evidence, SLA/escalation, decision log; approval inbox single/dual approval cards, batch approval preview, reject/request-changes with reason, approve→execute→outbox/result, retry/dead-letter visibility; notification center/digests/quiet-hours; mobile-responsive approvals; Teams/WhatsApp/mobile web channel status (live webhooks per P5.24).
- **Acceptance:** Playwright approval lifecycle incl. L5 dual control and replay; queue completion requires approved Gate+outbox proof; notification badge/digest tests.

### P5.14 — Library, Skill Studio and Marketplace UI
- Skills catalog/library (plain-English summaries, checks/evals badges, usage/ROI), Skill Studio diff/procedure/queries/templates/evals review, `/create skill` flow, promotion/rollback/two-key review, curator dashboard (stale/duplicates/pin/lock/archive), templates library, policy references, marketplace browse/import quarantine scan/certify/install/draft/share/telemetry; protected-core lock indication.
- **Acceptance:** component/Playwright flows for draft→review→promotion (no self-activation); marketplace import→quarantine→scan→certify→draft install; refusal states; AR/RTL.

### P5.15 — Graph & Memory explorer
- Graph explorer for temporal school graph with node/edge source links/as-of/ACL; "What Alan knows" five stores, staff profile edit/reset, org memory provenance/confidence/conflict/effective dates, memory approval queue, TTL/forget/reset/erasure receipt status, learning journey timeline, vector/FTS search ACL-filtered.
- **Acceptance:** role-scoped graph/memory views; cross-tenant/ACL denial UI states; forget/reset flows; no student memorisation surfaces.

### P5.16 — Connect & Admin, Group Console and compliance
- Connector/data-health view (freshness, sync logs, mapping, schema drift, quarantine, certification/version, error budget); Access Matrix live view (role×domain, field masks, obligations); standing rules admin; audit/outbox/break-glass log; usage/cost/ROI/billing; retention/consent; tenant budgets/rate limits/feature flags/kill switch; admin Gate-gated writes with dual approval; group console (school registry, per-school rhythm/curfew/locale/retention/budgets, delegated admin, group SSO selection, aggregate benchmarks with small-cell suppression); compliance pack/DPIA/runbooks/DR drills/findings; SIEM export controls.
- **Acceptance:** every admin mutation stages Gate approval and requires two distinct approvers where required; secrets never render; tenant/group isolation tests; group benchmark suppression tests UI.

### P5.17 — Advanced surfaces: analytics, voice/ingestion, parent inbox, GCC/local inference
- Analytics: forecasts with caveats/model card, early-warning review queue (advisory only, no auto action), fairness review/small-cell display, cover optimisation proposal review, mock inspection Q&A with citations/refusals.
- Voice/ingestion: AR/EN voice briefing player/download/offline status, transcript ingest/proposal review, document quarantine/upload/extraction side-by-side verification/import approval, two-way parent conversation inbox + draft reply staging.
- GCC/local inference: regional config (country/timezone/school week/dialect/curfew/residency), dialect profile/fallback, regulator connector status, partner directory, residency profile/route evaluation dashboard with honest `not-provisioned` labels.
- **Acceptance:** each view renders from API records and refusals; no claims of provisioned GPU/regulators; PII scrubbing/dual-control visible.

### P5.18 — Frontend QA, accessibility, RTL, E2E
- Expand Vitest/component coverage; Playwright smoke for all seven surfaces + critical actions; accessibility audit (keyboard/focus/contrast/labels); RTL/Arabic layout tests; mobile viewport tests; error/offline/refusal states; performance budget; no fixture/demo text in production paths (static guard).
- **Acceptance:** `npx tsc --noEmit`, `npm test`, `npm run build`, Playwright suite green; accessibility/RTL checklists recorded.

---

## 5. Phase 5C — Remaining blueprint functionality and live adapters

### P5.19 — Remaining five sentinels + proactive wiring
- Add Wellbeing/Safeguarding (human-led, no automated decisions; DSL/counselor routing), Staffing (absence/cover/visa/workload), Timetable/Ops (room/exam/transport/event clashes), Compliance (policy updates/inspection/reporting/retention), Data Health (sync failure/freshness/mapping drift/missing fields) sentinels; each with tenant scope, `why_seeing_this`, source IDs, small-cell/ACL rules, noise budget, feedback/telemetry, shadow precision/recall gate.
- Wire all 10 sentinels through triggers→priority→push/notifications→Today→case loop; persist signals/cases; add golden labelled scenarios for precision/recall.
- **Acceptance:** all 10 sentinels read-only tests; tenant/D4 suppression; noise budget/feedback; dynamic Today integration.

### P5.20 — Connector fabric production tiers, Bridge deployment and certification
- Implement production connector adapters in priority order: certified native (iSAMS, ManageBac/Faria, Microsoft 365, Google Workspace, then PowerSchool/Veracross/Engage/Classera/Canvas/Moodle as demand dictates) against fake servers/synthetic clones; universal API adapter configuration; read-only live DB/CDC replica adapter; isolated pilot file-drop remains pilot-only.
- Package/deploy Bridge: outbound TLS/mTLS service/container config, scoped enrolment token rotation/revocation, signed receipts, local encryption/TTL, retry/dead-letter, no inbound ports; schema discovery workflow end-to-end on synthetic clone with Gate approval, shadow reconciliation, certification/publish/drift pause; persistent connector registry/certifications/health.
- **Acceptance:** contract test harness per connector (manifest, auth, reads, fail-closed writes, DQ/mapping, pagination/retry); Bridge signed receipt/tamper/no-inbound tests; live sandbox smoke scripts gated by credentials (Tier B).

### P5.21 — Live Policy MCP and GCC regulator connectors
- Production config/credential env names; scheduled refresh + `policy.published` → policy change task; persistent immutable snapshots/citations; cache fallback/as-of/caveat and refusal tests; real endpoint smoke script (Tier B/C); GCC regulator connectors reuse same client/route with env-name credentials; policy citations rendered in UI/answers/exports; no hardcoded policy pack.
- **Acceptance:** live/fake transport tests, cache/revision/effective-date validation, unavailable→stale-caveat→refusal, no policy content in repo.

### P5.22 — Memory/KG persistence and retrieval
- Persist five memory stores, temporal graph, embeddings/vector index and FTS; ACL-tagged retrieval before scoring; source precedence/conflict resolution; TTL purge/retention jobs; staff reset/forget/TTL/erasure receipts; learning loop from verified outcomes with human promotion/rollback; graph query API for UI; no student-fact memorisation guard.
- **Acceptance:** Postgres/Neo4j adapter tests; ACL leakage red-team; erase propagation across stores/index/graph; restart persistence.

### P5.23 — Skills productionization
- Auto-draft reflection worker from verified outcomes (proposal only, no activation); deterministic eval runner CLI/API for packages; curator scheduled metrics/staleness/consolidation/archive; persist registry/versions/evals/marketplace packs/certifications/telemetry; group sharing/marketplace catalog; slash-command handling exposed through production API and channel adapters.
- **Acceptance:** draft-only creation; eval failures block promotion; rollback/audit; marketplace quarantine/certify/draft install; repeated-work draft suggestion test.

### P5.24 — Real parent channels, staff approval channels and notifications
- Gmail/Outlook/WhatsApp Business Cloud API transport adapters behind existing `MessageTransport`/disclosure/Gate path; approved template registry; provider send/retry/dead-letter/receipt statuses; webhook signature verification/idempotency for delivery/read receipts and inbound replies; parent conversation threading/purge; Teams/WhatsApp/mobile staff approval channel adapters with signed callback replay protection; email digest/notification delivery; curfew/consent/PII/anti-fatigue unchanged.
- **Acceptance:** fake-provider contract tests + webhook replay/signature tests; blocked requests create zero provider calls/approvals; live sandbox smoke checklists (Tier B/C).

### P5.25 — Voice, meetings, multimodal ingestion productization
- TTS provider port/adapter (offline script remains deterministic); Teams/meeting transcript import connector port + proposal extraction; photo/PDF OCR/extraction provider port with quarantine and dual-control verification; UI-backed review queues; deeper two-way parent communication persistence; injection/PII/audit controls unchanged.
- **Acceptance:** fake TTS/transcript/OCR server tests; offline fallback; injection quarantine; uploader≠verifier; Gate-staged import; no direct writes.

### P5.26 — Local inference production config and GCC productization
- Production model gateway/router config with env-name settings; local GPU node deployment manifests/health checks and evaluation harness (hardware/procurement Tier C); route/latency/cost/quality evaluation stored; DPA/residency profile export; GCC regional configuration persisted and applied to all domain defaults (rhythm/curfew/locale/calendar/benchmarks); partner/regulator workflows; cross-school aggregate benchmarks persisted.
- **Acceptance:** router fail-closed/offline/ZDR tests; regional config tests across countries; admin views; no hardcoded UAE assumptions.

---

## 6. Phase 5D — Enterprise readiness, docs and acceptance

### P5.27 — Security and compliance execution pack
- Complete DPIA/DPA/subprocessor templates and school-facing pack; threat model and red-team suite against production API/UI; vulnerability management and secure SDLC checklist; dependency/SBOM/secret scanning; incident response/breach notification runbooks; backup/DR drill evidence; retention/deletion receipts; ISO 27001/SOC 2 readiness map with explicit `not_certified` until external audit; pen-test scope/evidence pack.
- **Acceptance:** internal security/red-team tests green; no `certified` claim; all runbooks link to executable scripts; evidence file.

### P5.28 — Deployment topology, manifests and runbooks
- Additive deployment artifacts: Dockerfile(s), Compose profiles for dev/staging/private-cloud/on-prem (with external managed services documented), env templates, migration/seed/worker commands, healthchecks, backup/restore scripts, observability config hooks, blue/green/rollback notes; no real cloud provisioning/secrets committed.
- **Acceptance:** clean-machine local compose smoke (`make`/documented command) starts app+Postgres+worker; restore/backup drill passes; private/on-prem config validation matches Phase 3 profile.

### P5.29 — Documentation, ADRs and traceability
- New ADRs for dependency/stack, production schema/RLS, API wiring/auth, channel adapters, local inference/deployment; API reference; operator/admin runbook; school onboarding/security/DPIA/DPA docs; user guides for seven surfaces; update planning README, AGENTS/instructions if needed (no secrets), `docs/IMPLEMENTATION-LEDGER.md`; blueprint traceability matrix with honest status; `evidence/phase-5.md` per package with exact commands/results; final gap-closure report.

### P5.30 — Full-stack synthetic seed, demo and acceptance gate
- Deterministic Postgres seed from synthetic generator (no real PII); demo/reset scripts; full-stack E2E tests (API+DB+worker+frontend); offline regression with `MSOE_LLM_EXTERNAL=off`; load/scale simulation against design targets; backup/restore drill; security/ACL matrix; Playwright critical paths; final release gate command list and evidence.
- **Acceptance:** all Python tests, web tsc/tests/build, Playwright, migration idempotency, offline suite, red-team, restore drill and `git diff --check` green; release verdict written.

---

## 7. External / owner gates (E1–E10 — cannot be completed by coding agents)

| # | Gate | Engineering preparation | Owner/external action needed |
|---|---|---|---|
| E1 | Adult/guardian/entity/legal + DPIA/DPA/PDPL sign-off | DPIA/DPA templates, data map, security pack, school onboarding pack | Engage UAE counsel; appoint guardian/adult representative; sign DPAs/DPIA; corporate entity/contracting capacity |
| E2 | Real school pilot/data activation | Env-driven activation, consent/curfew/PII/tenancy gates, pilot runbook, shadow→L3 scorecard | Design-partner LOIs, sponsored no-fee pilot, adult-approved real-data gate, school IT/DPO review |
| E3 | Real SSO/connectors/Policy MCP/provider credentials & sandboxes | Auth/connector/provider adapters + fake-server tests + smoke scripts | Provide accounts, credentials via approved secret store, vendor sandbox access, live endpoint details |
| E4 | Independent pen test, red team, ISO 27001/SOC 2 | Internal red-team suite, evidence pack, remediation register, readiness checklist | Contract independent assessor; close/accept findings; certification decision |
| E5 | UAE-local GPU procurement + residency/DPA update | Local-inference router/deployment manifests/health/eval harness | Procure GPU/cloud node (e.g. Azure UAE North); execute DPA/residency update; benchmark |
| E6 | Native Arabic/dialect content review | AR/EN UI, dialect profiles, RTL QA, translation keys/templates | Native reviewer sign-off for UAE/GCC Arabic content and dialect wording |
| E7 | Brand/domain/trademark | Working name config only | Decide final brand/domain/trademark check |
| E8 | Commercial validation, pricing, paid pilots, contracts | ROI ledger/pilot scorecard/monthly report outputs | Founder sales, bespoke quotes, paid annual contracts, measured ≥12h/week saved |
| E9 | Real production cloud provisioning & live monitoring | Deployment manifests, SIEM/OTel hooks, runbooks | Cloud account/region, KMS/HSM, SIEM, on-call/support setup |
| E10 | Independent policy source permissions | Live Policy MCP/regulator connectors + cache/citation UI | Obtain MoE/emirate/GCC regulator access/authentication/permissions |

---

## 8. Execution order and dependency graph

Recommended order (one logical change/commit per package; evidence updated each package):

1. **Day 1 / P5.1–P5.2:** dependency/config approval → FastAPI skeleton → migrations/RLS. Gate: app boots, migration idempotency/RLS tests pass.
2. **P5.3–P5.6:** auth/session → repositories/audit/outbox persistence → workers/scheduler → API routes/SSE. Gate: existing synthetic flows run through HTTP + Postgres + restart.
3. **P5.7–P5.8:** observability/SIEM/backup + hardening/secrets. Gate: metrics/restore/security tests green.
4. **P5.9–P5.18 in parallel with P5.19–P5.26 once API contracts are stable:** frontend surfaces first (P5.9–P5.16), then advanced views (P5.17–P5.18); build UI against typed API contracts while backend packages land.
5. **P5.19–P5.26:** remaining sentinels/integrations/adapters; each adapter sits behind a port and is tested with fake servers before any real credential.
6. **P5.27–P5.30:** security/deployment/docs/seed/E2E acceptance; then external gates E1–E10 as owner unblocks them.
7. **Never start a new package before the previous package's narrow tests and offline gate pass; update evidence on completion.**

Milestone gates:
- **M1 Production core:** P5.1–P5.8 complete; API+Postgres+worker runs synthetic flows; restart/migration/RLS/security green.
- **M2 Seven surfaces:** P5.9–P5.18 complete; every surface usable against real API; Playwright smoke green.
- **M3 Blueprint capability:** P5.19–P5.26 complete; all 10 sentinels, connector tiers/Bridge, live-adapter contracts, memory/skills/comms/voice/GCC operational with synthetic/fake providers.
- **M4 Release readiness:** P5.27–P5.30 complete; deployment, docs, security pack, full-stack acceptance and evidence done; external gates E1–E10 tracked as owner actions.

---

## 9. Definition of done and release gate for Phase 5

- All P5 packages have tests in the repo and `docs/planning/alan/evidence/phase-5.md` entries with exact commands/results.
- `python -m pytest evals -q` green normal and with `MSOE_LLM_EXTERNAL=off`; migrations idempotent; RLS cross-tenant tests green.
- `cd web && npx tsc --noEmit && npm test -- --run && npm run build` green; Playwright critical-surface suite green.
- API/DB/worker/restart/backup-restore/load tests green against local Postgres; no real PII/secrets committed; hygiene/secret/PII scans clean.
- Zero unapproved writes; Gate token/content-hash/outbox/audit invariants hold; refusals plain English/Arabic; no hardcoded policy/demo content in production paths; offline mode still works.
- Deployment manifests/runbooks/ADR/API/user/operator docs updated; planning README and ledger updated; gap-closure matrix shows each blueprint gap `done synthetic` / `done staging` / `external gate pending` honestly.
- Nothing pushed to origin; no force-push; rollback refs recorded per commit.

---

## 10. Risks and non-negotiables

- **Do not weaken guardrails to make production wiring faster:** no direct send, no write tool, no Gate bypass, no client-supplied tenant/role, no destructive migration, no secrets in code/logs/prompts.
- **Do not build UI against fabricated/canned production data:** preview fixtures stay test/preview-only; production routes return live tenant-scoped records, explicit empty states or justified refusals.
- **Approval gate for scope:** any new dependency/config key/schema/wire change not listed above requires owner approval before coding.
- **Keep offline path first-class:** CI and release gates always run `MSOE_LLM_EXTERNAL=off`.
- **Provider work is fake-first:** real credentials/sandboxes never enter code; live smoke tests are gated by env and recorded as Tier B/C.
- **Honesty:** do not claim certification, live school readiness, paid pilot results or 100% blueprint until the corresponding E gate is signed/evidenced.

---

## 11. Tomorrow's first-session checklist

1. Confirm dependency approval list (P5.1) and config env names; confirm local Postgres availability.
2. Create ADR 0016 for production stack/schema/API/auth/config.
3. Execute P5.1 skeleton and `/health`; commit.
4. Execute P5.2 migrations/RLS for the first vertical slice (identity, approvals/outbox/audit, CSDM, skills, Today) then expand per package; commit per package.
5. Keep the preview running on synthetic data while building the production app; do not delete existing Phase 0–4 tests.
6. Track every open owner decision in `.claude/state/todo.md` / evidence file; ask before adding any unapproved dependency/config/schema change.
