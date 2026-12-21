# Phase 5 evidence — production completion

Started 2026-12-18 on branch `phase-1-foundation` after owner confirmation of
the P5.1 dependency/config approvals and local ephemeral Postgres 16 container
for P5.2 integration tests. Synthetic/sandbox data only; no real
student/parent/staff PII, no secrets, no `.env*`, no destructive migrations, no
new unapproved dependency/config/schema. All existing Phase 0–4 contracts remain
green normal and offline.

## Summary

| Package | Deliverable | Commit |
|---|---|---|
| P5.1 | Approved FastAPI stack/config, fail-closed `app/` skeleton, `/health`, `/ready`, `/api/enterprise/v1/meta`, structured error/refusal envelopes, request IDs, security/CSP/CORS headers, per-client rate-limit hook, ADR 0016 | `0af98e9` |
| P5.2 | Additive first-slice Postgres schema (22 tables), RLS/tenant policies, append-only audit trigger, idempotent migration runner/CLI and tenant transaction helper, ephemeral local Postgres 16 test harness, ADR 0017 | `e22a135` |
| P5.3 | Auth/session, signed host launch, synthetic OIDC/SAML adapters, cookie+CSRF middleware, persisted SCIM, bounded service tokens, tenant/role rejection, auth audit, host contract, ADR 0018 | `1a2dc44` |
| P5.4 | Postgres repositories for approvals/outbox/audit/evidence/CSDM/skills/Today, content-hash binding, replay-safe outbox, hash-chained audit, restart persistence, tenant denial, ADR 0019 | `c3e7fb0` |
| P5.5 | Durable Postgres job queue, worker loop, deterministic scheduler, retries/backoff/dead-letter, heartbeats, circuit breaker, kill switch, tenant RLS, ADR 0020 | `0066c0e` |
| P5.7 | Redacted JSON logs, trace lineage, metrics/SLA/support registry, tenant SIEM NDJSON cursor export, encrypted backup/restore drill + RPO/RTO, read router, ADR 0022 | `9f7b2bb` |
| P5.8 | Synthetic local KMS/D4 field encryption, PII/secret log guard, security middleware headers/CORS/body limits, upload validation/quarantine, offline secret/SBOM scanner, ADR 0023 | `fd7a8c0` |
| P5.9 | Production SPA shell + seven-surface route tree/nav, auth/host/session state machine, EN/AR RTL, accessible responsive design, PWA manifest/service worker, tests/build; preview preserved | `81f0938` |
| P5.19 | Remaining five sentinels + registry/pipeline wiring all 10 to priority/push/Today/cases, ADR 0021 | `2efacae` |
| Integr. | Wire observability router, security middleware and PII log guard into `app/api.py`; integration wiring test | `df4b263` |
| P5.6 | Four surface route modules (gate/today/workqueue/notifications/artifacts, workspace/investigation/skills/marketplace, policy/memory/proactive/comms, admin/group/coordination/analytics/ingestion/GCC/local-inference), mounted behind auth/CSRF, ADR 0024 | `47af65a`, `1562c98`, `2ad1c9b`, `df41b2b`, `349d7c9` |
| P5.10 | Today live surface (`surfaces/today/**`): buckets, why/source/evidence, push budget/quiet-hours, feedback/snooze/accept/dismiss/correct, EN/AR RTL, 22 tests | `da82b5f` |
| P5.11 | Ask & Work workspace (`surfaces/ask-work/**`): Chat/Research+Work modes, threads, finite SSE `Last-Event-ID`, citations/sources, Worked for Xs, read-only approval cards, work tasks/handoff, upload PII warning, 21 tests | `b9a8959` |
| P5.12 | Investigation Canvas (`surfaces/investigate/**`): generic artifact renderer, list/create/detail/subscribe/export JSON+HTML, refusals/flag-off, read-only action cards, 7 tests | `4ee1f9e` |
| P5.13 | Work Queue & Approvals (`surfaces/work-queue/**`): tasks/handoffs/decisions, proof-gated completion, approvals single/dual L5, explicit execute/retry, notifications/quiet-hours, 24 tests | `7ecea51` |
| UI wiring | Render connected P5.10–P5.13 surfaces in AppShell via optional `renderSurface` prop; preserve fallback tests; main mounts them | `22b49e9` |

## P5.1 — Stack approval, config module and service skeleton

Owner approvals (2026-12-18):
- Dependencies added to `requirements.txt`: `fastapi>=0.115`,
  `uvicorn[standard]>=0.30`, `pydantic>=2.7`, `httpx>=0.27`,
  `psycopg[binary]>=3.2`, `python-multipart>=0.0.9`. No frontend dependencies
  added.
- Env names added/documented in ADR 0016: `MSOE_APP_ENV`, `MSOE_DATABASE_URL`,
  `MSOE_TEST_DATABASE_URL`, `MSOE_SESSION_SECRET`, `MSOE_AUTH_MODE`,
  `MSOE_BIND_HOST`, `MSOE_BIND_PORT`, `MSOE_CORS_ORIGINS`,
  `MSOE_HOST_EMBED_ORIGINS`, `MSOE_FEATURE_FLAGS`. No values or `.env*` files
  are stored in the repo; `.env.example` was intentionally not created because
  repository rules forbid touching `.env*`.
- Local ephemeral Postgres 16 via podman (locally cached image, no network pull)
  approved for P5.2 integration tests.

Delivered:
- `app/config.py`: fail-closed parsing with safe errors; production requires
  explicit non-synthetic auth, PostgreSQL URL and >=32-char session secret;
  rejects invalid ports/modes/unknown flags/wildcard or path-bearing origins and
  non-HTTPS origins in production; secrets excluded from repr/public dict.
- `app/api.py`: FastAPI `create_app` factory + module-level `app`;
  `/health`, `/ready`, `/api/enterprise/v1/meta`; structured `ApiError`,
  `Refusal`, validation, HTTP and unhandled-error envelopes; feature flags
  default off; module app fails on invalid process env before serving.
- `app/middleware.py`: pure ASGI request-context middleware with sanitized
  `X-Request-ID`, security headers, CSP `frame-ancestors` from configured host
  origins (default `'none'`), no `X-Frame-Options`, closed-default CORS, and an
  injectable fixed-window rate-limit hook (120 req/60s default on `/api/*`,
  health exempt, deterministic test clock).
- `app/errors.py`, `app/__main__.py`, `evals/phase5/test_p5_1_skeleton.py`.
- ADR:
  `docs/planning/alan/adr/0016-phase5-production-stack-config-api.md`.

### Files added/changed

- `requirements.txt`
- `app/__init__.py`, `app/config.py`, `app/errors.py`, `app/middleware.py`,
  `app/api.py`, `app/__main__.py`
- `evals/phase5/__init__.py`, `evals/phase5/test_p5_1_skeleton.py`
- `docs/planning/alan/adr/0016-phase5-production-stack-config-api.md`

### Schema/migrations

- None in P5.1. No database connection, repo, worker, auth middleware or
  surface route is claimed yet. `/health` reports database as `configured` vs
  `not_configured` only; connectivity readiness and migrations are P5.2+.

### Tests run (exact commands → results)

- Pre-edit baseline:
  `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 evals/phase4 -q`
  → `208 passed`.
- Pre-edit baseline offline:
  `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 evals/phase4 -q`
  → `208 passed`.
- Pre-edit web:
  `cd web && npx tsc --noEmit && npm test -- --run && npm run build`
  → tsc exit 0; 10 test files / 26 tests passed; build green.
- P5.1 narrow normal:
  `python3 -m pytest evals/phase5/test_p5_1_skeleton.py -q`
  → `27 passed` (1 StarletteDeprecationWarning about httpx in TestClient).
- P5.1 narrow offline:
  `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase5/test_p5_1_skeleton.py -q`
  → `27 passed`.
- Phase 5 full current suite normal:
  `python3 -m pytest evals -q`
  → `235 passed` (208 Phase 0–4 + 27 Phase 5).
- Phase 5 full current suite offline:
  `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q`
  → `235 passed`.
- Web re-run after API package addition (web unchanged):
  `cd web && npx tsc --noEmit && npm test -- --run && npm run build`
  → tsc exit 0; 10 test files / 26 tests passed; build green.
- Boot smoke with offline mode:
  `MSOE_BIND_PORT=8791 MSOE_LLM_EXTERNAL=off python3 -m app` + `curl /health`
  → HTTP 200 body had `status: ok`, `llm_external: off`, all flags false,
  `backends.database: not_configured`; `/ready` HTTP 200
  `{"status":"ready","checks":{"config":"ok","database":"not_configured"}}`.
- Invalid config boot gate:
  `MSOE_APP_ENV=production MSOE_AUTH_MODE=oidc python3 -m app`
  → exit 1 before serving: `ConfigError: MSOE_DATABASE_URL is required in production.`
- `git diff --check` → clean before commits.

### Offline/network proof

- P5.1 tests use only FastAPI `TestClient` in-process and explicit in-memory env
  mappings; no network/provider calls, no `.env*` reads.
- `MSOE_LLM_EXTERNAL=off` changes nothing in P5.1 handlers and the boot smoke
  reports `llm_external: off`; the complete 235-test suite is green offline.
- `Status` values in `/health` (`not_configured`) are honest skeleton statuses;
  no production data or fixture/demo content is served.

### Security/red-team results (P5.1 scope)

- Production config rejects missing DB/session secret/auth mode, short secret,
  `local_synthetic` auth, HTTP origins, wildcard/path origins and malformed DB
  URLs; errors name only env vars and never echo values/secrets.
- Secret values never appear in `repr(settings)`, `str(settings)`,
  `to_public_dict()`, validation errors, health/meta responses or 500 envelopes.
- Request validation errors never echo submitted input; unhandled errors emit a
  generic plain-English 500 with request ID and no exception text.
- Refusals use the existing `agent_core.refusal` translator with plain-English
  message, missing items and next steps; machine code remains in metadata.
- Default CSP `frame-ancestors 'none'`, no `X-Frame-Options`, closed CORS;
  configured origins are exact-match scoped. Header `X-Request-ID` rejects
  unsafe/oversized values. Rate limit returns 429 + `Retry-After` and keeps
  health probes available.

### Test-defect note

During P5.1 RED→GREEN, two defects in the new P5.1 test itself were corrected
before green: invalid-config case used `"prod"`, which is a substring of the
allowed value `"production"` in the error message (changed to a distinct invalid
token), and a local Pydantic model under `from __future__ import annotations`
was resolved as a query parameter (moved the model to module scope so the body
validation path is exercised). No production guardrail or assertion was
weakened.

### Known limitations / open decisions (P5.1)

- P5.1 is a skeleton: auth/session/CSRF/SSO/SCIM (P5.3), Postgres migrations
  and RLS (P5.2), repositories/outbox/audit persistence (P5.4), workers (P5.5),
  surface routes/SSE (P5.6), observability/SIEM/backup (P5.7), KMS/upload
  hardening (P5.8), frontend surfaces (P5.9–P5.18), remaining capabilities
  (P5.19–P5.26) and docs/deployment/acceptance (P5.27–P5.30) are not done yet.
- `psycopg[binary]` and `python-multipart` are approved/recorded in
  `requirements.txt` but are not imported by P5.1; local installation is needed
  at P5.2/P5.6 (or by the deployment image build). Existing environment already
  has `fastapi 0.163.0`, `uvicorn 0.54.0`, `pydantic 2.14.3`, `httpx 0.28.1`.
- Provider priority order, live credentials/sandboxes, real data/DPA/legal/pen
  test/GPU/regulator/native-Arabic/commercial gates remain owner/external gates
  E1–E10.

## P5.2 — Additive schema, migrations and RLS (first vertical slice)

Owner approval (2026-12-18): ephemeral local Postgres 16 via podman using the
locally cached `docker.io/library/postgres:16` image (`--pull=never`,
synthetic random ephemeral password, forced cleanup) for integration tests;
`psycopg[binary]` already approved in ADR 0016 and installed locally
(`psycopg 3.3.10`). `requirements.txt` unchanged from P5.1.

Delivered:
- `data/migrations/0002_ent_phase5_slice.sql`: 22 additive tables for first
  vertical slice — service identity; approvals/decisions/tokens/outbox/audit/
  evidence; CSDM entity/bronze batch/watermark/data health/metric definitions
  and results; skills/evals/telemetry/marketplace packs; proactive
  signals/cases/decisions/briefs/tasks.
- RLS enabled on every new table with tenant policies for `group_id` +
  `school_id`; the only group-level nullable-`school_id` table is
  `ent_marketplace_pack` with a documented group-bound policy; tenant-scoped
  foreign keys to `ent_school` and parent tables; append-only trigger on
  `ent_audit_log`.
- `app/db.py`: idempotent sorted migration runner with per-file transactions
  and `tenant_cursor` transaction-local RLS context helper; safe errors with no
  DSN/credentials.
- `app/migrate.py`: `python3 -m app.migrate` CLI using `MSOE_DATABASE_URL`,
  prints only applied file names.
- `evals/phase5/conftest.py`: deterministic ephemeral podman Postgres 16
  fixture (no `--pull`, no network image fetch, no skips; fails loudly if tooling
  missing; DSN repr redacted; non-superuser test role `ent_app_test` with
  test-only grants) plus optional `MSOE_TEST_DATABASE_URL` dedicated test DB.
- `evals/phase5/test_p5_2_schema_rls.py`: migration additive/idempotent checks,
  column/RLS coverage for all 22 tables, cross-tenant SELECT/INSERT denial on
  every new table, same-group sibling-school visibility of group-level pack,
  audit append-only update/delete rejection, CLI redaction/idempotency.
- ADR:
  `docs/planning/alan/adr/0017-phase5-schema-rls.md`.

### Files added (P5.2)

- `data/migrations/0002_ent_phase5_slice.sql`
- `app/db.py`, `app/migrate.py`
- `evals/phase5/conftest.py`, `evals/phase5/test_p5_2_schema_rls.py`
- `docs/planning/alan/adr/0017-phase5-schema-rls.md`

### Tests run (exact commands → results)

- P5.2 narrow:
  `python3 -m pytest evals/phase5/test_p5_2_schema_rls.py -q`
  → `5 passed` (ephemeral podman Postgres 16, container auto-removed; no
  leftover `alan-p5-pg*` containers).
- Full Phase 5/current suite normal:
  `python3 -m pytest evals -q`
  → `240 passed` (208 Phase 0–4 + 27 P5.1 + 5 P5.2), 1 existing
  StarletteDeprecationWarning about TestClient/httpx.
- Full suite offline:
  `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q`
  → `240 passed`.
- Web re-run (web unchanged):
  `cd web && npx tsc --noEmit && npm test -- --run && npm run build`
  → tsc exit 0; 10 test files / 26 tests passed; build green.
- Static/additive guard inside P5.2 test: scans all migration SQL for forbidden
  `DROP TABLE`, `DROP COLUMN`, `DROP SCHEMA`, `TRUNCATE`, `DELETE FROM` (none).
- `git diff --check` clean; no leftover podman test containers.

### Security/RLS proof (P5.2)

- 22 new tables all carry `group_id` and `school_id`, have RLS enabled and have
  an RLS policy; tenant-scoped composite FKs prevent cross-tenant parent links.
- Non-owner role `ent_app_test` sees only own tenant rows: inserting/fetching
  tenant A rows then switching context to tenant B yields count 0 on every new
  table; attempting to insert tenant A rows under tenant B context is rejected
  with RLS `InsufficientPrivilege` on every new table.
- Group-level `ent_marketplace_pack` with `school_id NULL` is visible to a
  sibling school in the same group and hidden/denied cross-group.
- Audit log UPDATE and DELETE are rejected at the database layer with
  `append-only`; original row remains unchanged.
- Migration CLI prints only migration filenames and never DSN/password; test
  fixture repr redacts DSN.
- No real PII/secrets; payloads synthetic; D4 encryption not claimed (P5.8).

### Test-defect note (P5.2)

Initial P5.2 test referenced a non-existent `psycopg.errors.RLSViolation` class;
RLS denials raise `InsufficientPrivilege`, so the assertion was narrowed to that
real class. Fixture was also changed to return a dataclass whose `repr` redacts
the DSN so pytest failure output cannot show even an ephemeral password. No
migration/RLS guardrail was weakened.

### Known limitations / open decisions (P5.2)

- First vertical slice only; tables for comms/receipts/consents/inbound
  conversations, memory/KG/vector/FTS, group config/delegations/benchmarks,
  compliance/retention/DR, coordination, resilience/queue/dead-letter,
  analytics/ingestion/GCC/regulator/partner/local-inference evaluation are
  intentionally deferred to their owning packages (P5.5–P5.26) and will be
  added additively.
- Repositories/audit hash-chain verification/outbox execution are P5.4; auth/
  session/SCIM enforcement is P5.3. Schema existing does not mean those paths
  are wired.
- Migration runner has no separate tracking table; all SQL files must remain
  idempotent. Test harness depends on local podman/cached image or
  `MSOE_TEST_DATABASE_URL` (fails loudly, never skips).
- Existing owner/external gates E1–E10 remain unchanged.

## Wave 2 parallel delivery (2026-12-18)

| Package | Files / contract | Proof |
|---|---|---|
| P5.3 auth | `app/auth.py`, `app/auth_middleware.py`, `app/scim.py`, `app/api.py` wiring, `data/migrations/0003_ent_auth_phase5.sql`, ADR 0018 | `test_p5_3_auth.py` → 12 passed; `test_p5_1_skeleton.py` → 27 passed. Valid/expired/replayed/tampered launch, MFA, synthetic OIDC/SAML with production fail-closed, cookie expiry/revocation, CSRF+Origin for cookie mutations, bearer/API-key CSRF-exempt but bounded, persisted SCIM upsert/deactivate/revoke, client tenant/role header/query rejection, auth failure audit rows without token/secret leaks. |
| P5.4 repositories | `app/repositories.py`, ADR 0019 | `test_p5_4_repositories.py` → 12 passed. Approval hash binding/idempotent replay, outbox replay/retry/dead-letter, hash-chained append-only audit verification/tamper detection, evidence ledger round-trip, CSDM/metrics, skills/evals/telemetry/marketplace with ordered snapshot checksum stability, proactive Today CRUD, restart persistence, cross-tenant denial, no secret/PII leaks. |
| P5.5 workers | `app/queue.py`, `app/worker.py`, `app/scheduler.py`, `data/migrations/0005_ent_worker_queue.sql`, ADR 0020 | `test_p5_5_workers.py` → 12 passed. `FOR UPDATE SKIP LOCKED` claims, idempotent enqueue, lease/heartbeat/visibility timeout, bounded backoff, dead-letter retention, 12 deterministic scheduler families with dedupe, circuit breaker, kill-switch audit, offline worker CLI, tenant isolation/RLS, secret/PII scrubbing. |
| P5.7 observability | `app/observability.py`, `app/siem.py`, `app/backup.py`, `app/observability_router.py`, ADR 0022 | `test_p5_7_observability.py` → 6 passed. PII/secret-redacted JSON logs/safe exceptions, trace lineage request/trace IDs through plan→tool→evidence→approval→outbox→outcome, deterministic metrics/SLA/support, SIEM NDJSON cursor export with no duplicates/tenant isolation, encrypted backup/restore drill with tamper rejection and RPO/RTO metadata, read router auth. |
| P5.8 security | `app/security.py`, `app/security_scan.py`, ADR 0023 | `test_p5_8_security.py` → 28 passed. Synthetic KMS/D4 field encryption with tenant+AAD binding/tamper/rotation, production config fail-closed without echoing values, PII/secret log filter, security headers/CORS/CSRF/body limits, upload magic-byte/path/type/size validation with honest quarantine findings, offline secret/SBOM scanner never printing secrets or reading `.env*`. |
| P5.9 SPA shell | `web/src/enterprise/app/**`, `web/enterprise-app.html`, `web/public/{manifest.webmanifest,icon.svg,service-worker.js}`, multi-entry `web/vite.config.ts` | `cd web && npx tsc --noEmit` exit 0; `npm test -- --run` → 16 files / 70 tests passed (preview 10/26 preserved + 44 new); `npm run build` built both `dist/enterprise-app.html` and `dist/enterprise-review.html`. Seven surface nav/routes, flag-gated visibility, auth/host/session state machine, memory-only credentials/assertions, strict host origin allowlist, EN/AR RTL, accessible skip-link/landmarks/focus states, offline shell SW never caching `/api`, honest unavailable routes (surface content lands P5.10–P5.16). |
| P5.19 sentinels | `domain_engines/proactive/extended_sentinels.py`, ADR 0021 | `test_p5_19_sentinels.py` → 11 passed. All 10 sentinels registered/quiet on clean data; five new sentinels emit source-ref/why signals; wellbeing human-led with D4/role suppression; compliance missing source caveat not invented clause; data-health caveat; priority/dedupe/noise budget/quiet-hours/anti-fatigue; feedback telemetry; precision/recall gate ≥0.8 with throttling; pipeline to Today/cases/tasks/handoffs; tenant isolation. |

### Integration and full gate (exact commands/results)

- `python3 -m pytest evals -q` → `322 passed` (1 existing Starlette/httpx deprecation warning).
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` → `322 passed`.
- `cd web && npx tsc --noEmit && npm test -- --run && npm run build` → tsc exit 0; 16 test files / 70 tests passed; both entries built.
- `test_p5_integration_wiring.py` → 1 passed (observability auth/metrics/support via wired `create_app`, single CSP header, no `X-Frame-Options`, security middleware active).
- No leftover `alan-p5-pg*` podman containers; `git diff --check` clean before commits.

### Wave 3 P5.6 route wiring (2026-12-18)

| Lane | Files / contract | Proof |
|---|---|---|
| A Gate/Today | `app/routes_gate.py` (router factory, in-memory Gate/WorkQueue/Today/notifications/artifacts; approvals stage `PENDING_HUMAN_APPROVAL`, execute/retry only via signed outbox, L5 dual control, unknown handler plain `HANDLER_UNAVAILABLE`) | `test_p5_6_gate_routes.py` → 10 passed normal + offline |
| B Workspace | `app/routes_workspace.py` (Ask/Work threads + finite SSE `Last-Event-ID`, offline only; Work tasks/handoffs; Investigation Canvas with injected dataset only and plain refusal when absent; skills draft/eval/promote/rollback/curator; marketplace signature/quarantine/draft-only/protected-core with signer injected and fail-closed `MARKETPLACE_VERIFICATION_UNAVAILABLE` when absent) | `test_p5_6_workspace_routes.py` → 14 passed normal + offline |
| C Knowledge/Comms | `app/routes_knowledge.py` (policy lookup/refusal no invented clause; ACL graph/memory search/summary; forget staged L5 dual approval; proactive signals/feedback/cases; comms stage + inbound reply stage only with consent/curfew/template/PII/injection checks, zero transport calls) | `test_p5_6_knowledge_routes.py` → 10 passed |
| D Enterprise | `app/routes_enterprise.py` (admin reads + Gate-staged `admin_change` dual-control mutations never applied directly; group scope/small-cell aggregate benchmarks; advisory coordination/analytics; ingestion upload validation/quarantine + uploader≠verifier Gate-staged import; GCC/local-inference honest `not-provisioned`/no credentials; read-only controls) | `test_p5_6_enterprise_routes.py` → 8 passed |
| Wiring | Mounted all four routers plus existing routes in `app/api.py` behind auth/CSRF; ADR 0024 | `test_p5_integration_wiring.py` → 2 passed (anonymous 401, launched reads, CSRF failure/success, policy refusal) |

### Full gate (exact commands/results, wave 3)

- `python3 -m pytest evals -q` → `365 passed` (1 existing Starlette/httpx deprecation warning).
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` → `365 passed`.
- Web unchanged from P5.9: 16 files / 70 tests, `tsc` 0, both entries built.
- No leftover `alan-p5-pg*` containers; `git diff --check` clean before commits.
- Honest limits: most P5.6 route state is in-memory per router for contract tests (not yet wired to Postgres repositories); marketplace signer and workspace dataset must be host-injected; no live Policy MCP/providers/channels; P5.10–P5.18 surface UI, P5.20–P5.26 adapters, P5.27–P5.30 docs/deployment/acceptance and E1–E10 remain.

### Wave 4 surface UI (P5.10–P5.13, 2026-12-18)

- **P5.10 Today** (`22 tests passed`): live `/today` loading/empty/low-signal/ready; five buckets order; why/source/evidence/priority/due; optional push budget/quiet-hours; four feedback actions with CSRF and plain errors; EN/AR/RTL; no bare codes or PII.
- **P5.11 Ask & Work** (`21 passed`): offline Chat/Research + Work modes, persisted threads, SSE incremental parser + Last-Event-ID reconnect, sources/citations, trace duration, read-only approval cards, work tasks/handoff, upload type/size/PII warning, honest unavailable states, AR/RTL.
- **P5.12 Investigation Canvas** (`7 passed`): generic artifact renderer reused across attendance/assessment/clinic/finance/admissions; citations/caveats/DQ/evidence grades/KPI/driver/trend-funnel charts; list/create/subscribe/export JSON/HTML with CSRF; flag-off/refusal/loading/empty; read-only approval cards; HTML escaping; AR/RTL. Implemented by lead after two subagent lanes were blocked by worktree write permissions.
- **P5.13 Work Queue & Approvals** (`24 passed`): task/handoff/decision filters and SLA, Gate+outbox proof-gated completion, approval list/detail with explicit approve/reject/request-changes/execute/retry, CSRF, dual-control L5 state (two distinct approvers, no fake second), failed/dead-letter retry display, notifications/quiet-hours, accessible mobile/RTL.
- **Shell integration** (`22b49e9`): `AppShell` optional `renderSurface` prop renders connected surfaces while keeping honest not-connected fallback for unwired Graph/Memory, Library/Skills, Connect/Admin; `main.tsx` mounts Today, Ask & Work, Investigation Canvas, Work Queue with shared session actor/locale; shell tests verify both connected and fallback paths.
- **Review fixes:** P5.11 test assertions corrected for reconnect-safe flush, copy text and attribute ordering plus strict TS parameters; P5.13 test render helper widened; P5.12 test expected plainText output without "Synthetic" after shared plain-language filter and optional chaining fixed.

### Wave 4 full gate (exact commands/results)

- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → **20 test files / 145 tests passed** (preview 10/26 preserved; P5.9 app shell + 4 new surfaces).
- `cd web && npm run build` → both `dist/enterprise-app.html` and `dist/enterprise-review.html` built with CSS/assets.
- Backend unchanged in wave 4; last backend full gate `365 passed` normal and offline (wave 3), no leftover containers.
- Limits: P5.10–P5.13 are wired to P5.6 in-memory routes; Graph & Memory (P5.15), Library/Skills (P5.14), Connect/Admin (P5.16), advanced views (P5.17), QA/a11y/RTL audit (P5.18), P5.20–P5.26 adapters, P5.27–P5.30 docs/deployment/acceptance and E1–E10 remain. No live browser Playwright run yet.

### Wave 5 surface UI, advanced views and QA (P5.14–P5.18, 2026-12-18)

- **P5.14 Library/Skills/Marketplace** (`7 tests passed`): live `/skills` list normalized from the backend `package` manifest wrapper; skill detail with evals, versions, procedure/references when present, protected-core lock badge, two-key notice and request-promotion/rollback flows; skill draft form; curator view with stale/duplicate review; marketplace package list and signed-pack import form; honest `MARKETPLACE_VERIFICATION_UNAVAILABLE` 503 state when no signer is configured; refusal/loading/empty states, CSRF, AR/RTL.
- **P5.15 Graph & Memory** (`9 tests passed`): temporal graph query with node/edge source links, validity dates and filtered count; five memory-store summary with self-only staff profile marker; ACL-filtered memory search with provenance/confidence/conflict/effective dates; forget request staged with `deleted=false`, dual approval and approval receipt (no direct delete); ACL denial and empty/no-evidence states in plain language; CSRF, AR/RTL.
- **P5.16 Connect & Admin / Group / Compliance** (`9 tests passed`): access matrix with role/domain/data-class and allowed/denied evaluation; standing rules; audit chain/break-glass/outbox; usage/billing/limits/flags/kill-switch; retention, feature-flag and kill-switch changes staged via Gate with `applied=false` and dual-control/approval receipt (never applied directly); group schools and aggregate benchmarks with small-cell suppression displayed as suppressed (not values); compliance pack `not_certified`, findings and recorded DR drills; honest connectors-not-connected state with outbox health and env-name-only secret note; CSRF, AR/RTL.
- **P5.17 Advanced views** (`8 tests passed`): analytics advisory-only banner, early-warning review decisions, forecast/fairness/mock-inspection forms and citation/refusal results; offline voice briefing builder; document quarantine/upload/extraction result shown side-by-side with verification status and next step; ingestion queue counts; parent conversation inbox with read-only replies and Gate-staged draft reply; GCC regional profiles, dialect/regulator status and residency shown `not-provisioned` until external gates; local inference status explicitly `not-provisioned` (`data-provisioned="false"`) with synthetic offline route evaluation only; CSRF, refusal and AR/RTL copy.
- **P5.18 Frontend QA/a11y/RTL/E2E** (`qa.test.ts` 7 tests + Playwright 4 tests): static guard scans production app modules and `enterprise-app.html` for fixture/demo PII strings, preview-harness imports, missing `type` on buttons, missing `alt`, and semantic entry requirements; QA render checks Arabic RTL tablists/labels and plain-language refusal alerts; Playwright smoke verifies all seven authenticated surfaces render without unconnected fallback, library/graph/admin/advanced read-only flows and honest unavailable states, keyboard landmarks/labels on every surface, and Arabic RTL mobile viewport (390px) with no horizontal overflow. `scripts/qa_bundle_budget.mjs` checks gzip budgets (passed: JS total 197,875 B, CSS total 20,522 B, largest JS 81,458 B).
- **Shell integration** (`066a2f9`): `main.tsx` mounts Library, Graph & Memory, Connect & Admin and an admin/advanced view switcher exposing P5.17 at `/connect-admin`; `routes.ts` comments updated; shell tests verify library/graph-memory/connect-admin render through `renderSurface`.
- **Review fixes:** Library records normalized from backend `{package: {...}, status}` shape after live review showed missing names; mobile RTL graph form inputs given `min-inline-size: 0`/`max-inline-size: 100%` to remove 419px overflow at 390px; production form defaults cleared of fixture/demo sample values so the static guard stays meaningful. Four new surfaces were implemented by the lead after subagent write-permission failures; no guardrails weakened.

### Wave 5 full gate (exact commands/results)

- `cd /home/inxxyth/Desktop/Alchemist && python3 -m pytest evals -q` → **365 passed** (1 existing Starlette/httpx deprecation warning).
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` → **365 passed**.
- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → **25 test files / 186 tests passed**.
- `cd web && npm run build` → both `dist/enterprise-app.html` and `dist/enterprise-review.html` built.
- `cd web && node scripts/qa_bundle_budget.mjs` → status `ok`, no failures.
- `cd web && npx playwright test` (synthetic review stack on `http://127.0.0.1:5199/` with Vite `:5173` and FastAPI `:8000`, offline) → **4 passed**.
- Commits: P5.14 `b2b00c2`; P5.15 `8c0a6c2`; P5.16 `0534e12`; P5.17 `09343e4`; shell mount `066a2f9`; P5.18 `3b3e55b`.
- Honest limits: marketplace signer is still not configured in the review backend so pack import is unavailable (503 shown honestly); connector/data-health feed is not wired yet and the Connectors tab says so; P5.6 route state remains mostly in-memory per router; P5.20–P5.26 live adapters/capabilities, P5.27–P5.30 deployment/docs/acceptance and external gates E1–E10 remain open.

### Wave 2 test-defect notes and residual gaps

- P5.4 skill round-trip initially failed because JSONB key reordering changed `SkillPackage.materialize_files()`/`skill.yaml` bytes; fixed in repository by persisting an explicit ordered snapshot JSON string and verifying checksum on load/tamper detection (no assertion weakened).
- P5.9 initial agent hit step limit before tests; resumed agent completed build/typecheck/tests. A minor defense-in-depth note: frontend host-origin allowlist accepts `"*"` if a host contract ever returned it, but backend config validation rejects wildcard origins (`MSOE_HOST_EMBED_ORIGINS`).
- Remaining Phase 5A package: P5.6 full API surface route wiring/SSE is **not yet done**; only meta/auth/host/scim/observability routes are mounted. P5.10–P5.18 surface UI, P5.20–P5.26 remaining adapters/capabilities, P5.27–P5.30 docs/deployment/acceptance, and external owner gates E1–E10 remain open. Cloud/HSM adapter is an explicit fail-closed stub; `python-multipart` is not installed locally so upload validation is bytes-level helper; backup covers first-slice tables only; P5.19 pipeline is in-memory until route/persistence wiring.

### Wave 6 — P5.20–P5.30 adapters, security, deployment, docs and acceptance (2026-12-18)

| Package | Deliverable | Proof |
|---|---|---|
| P5.20 | Certified connector adapters (iSAMS, ManageBac/Faria, Microsoft 365, Google Workspace), tenant-scoped certification/health store with secret-field rejection and drift re-certification, outbound-only Bridge deployment manifest; ADR 0025 | `test_p5_20_connectors.py` → 6 passed |
| P5.21 | Policy MCP runtime from env names only, persistent immutable snapshot store, refresh `policy.published` review task, GCC regulator router with fake transport and fail-closed unconfigured state; ADR 0026 | `test_p5_21_policy_gcc.py` → 6 passed |
| P5.22 | Additive migration `0006_ent_memory_graph.sql` (tenant RLS + FTS), Postgres memory/graph store, export/import on `MemoryService` and `SchoolKnowledgeGraph` with cross-tenant rejection; ADR 0026 | `test_p5_22_memory_persistence.py` → 2 passed (restart/RLS/erasure) |
| P5.23 | Skills production draft-only reflection, eval runner, marketplace signer env helper; slash commands wired into `POST /threads/{id}/messages` when skills flag enabled; ADR 0026 | `test_p5_23_skills_production.py` → 4 passed |
| P5.24 | Gmail/Outlook/WhatsApp Cloud channel adapters, approved templates, verified webhook idempotent receipt/reply, signed staff callback replay protection, tenant-scoped receipt lookup; ADR 0027 | `test_p5_24_parent_channels.py` → 5 passed |
| P5.25 | TTS/transcript/OCR ingestion adapters with offline fallback, injection quarantine and dual-control Gate document import; ADR 0027 | `test_p5_25_voice_ingestion_adapters.py` → 4 passed |
| P5.26 | Inference runtime env status, fail-closed residency gateway, route evaluation store, residency profile export, GCC state persistence with export/import, `infra/local-gpu` contract; ADR 0028 | `test_p5_26_inference_gcc.py` → 5 passed |
| P5.27 | Security/compliance execution pack (`docs/security/*`: README, DPIA, DPA, subprocessors, threat model, runbooks, secure SDLC, ISO/SOC 2 readiness, pen-test scope) with `not_certified`; scanner false-positive fix and clean repo scan; ADR 0029 | `test_p5_27_security_pack.py` → 4 passed; security scan 0 findings |
| P5.28 | Root/web Dockerfiles, nginx proxy, Compose profiles (`dev/staging/private-cloud/on-prem`), env template, migrate/worker/backup/restore scripts, `infra/README.md`; ADR 0029 | `test_p5_28_deployment.py` → 4 passed; `podman-compose ... config` exit 0 |
| P5.29 | ADRs 0025–0030; API reference, operator runbook, school onboarding pack, seven surface user guides, blueprint traceability matrix, final gap-closure report, implementation ledger, planning README update; ADR 0030 | `test_p5_29_docs.py` → 1 passed |
| P5.30 | Deterministic synthetic Postgres seed (`app/seed.py`), seed/reset/demo scripts, idempotent reset preserving append-only audit and other tenants, API+DB+SCIM+worker acceptance, RLS/ACL checks, backup/restore drill, load simulation, Playwright acceptance paths | `test_p5_30_acceptance.py` → 3 passed |

### Wave 6 full gate (exact commands/results)

- `cd /home/inxxyth/Desktop/Alchemist && python3 -m pytest evals -q` → **405 passed** (1 existing Starlette/httpx deprecation warning).
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` → **405 passed**.
- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → **25 test files / 186 tests passed**.
- `cd web && npm run build` → both `dist/enterprise-app.html` and `dist/enterprise-review.html` built.
- `cd web && node scripts/qa_bundle_budget.mjs` → status `ok`, no failures.
- `cd web && npx playwright test` (synthetic review stack `http://127.0.0.1:5199/` → production shell on Vite `:5173` → offline FastAPI `:8000`) → **7 passed** (4 smoke + 3 acceptance critical paths).
- `python3 -m app.security_scan --requirements requirements.txt` → exit 0, `status ok`, 129 files scanned, 0 findings.
- `podman-compose -f infra/compose/compose.yaml --profile dev config` → exit 0 (secrets supplied in env at validation time; not committed).
- `git diff --check` → clean.
- First-pass test defect notes: P5.28 test expected shell-form CMD while Dockerfile uses exec-form JSON (test updated to match exec form); env template safe defaults moved to comments so template lines stay empty; P5.27 test wording avoided false "certified" substring while P5.27 docs remain honest `not_certified`; P5.20–P5.21 test/hygiene caught banned policy token in regulator display names and invalid example scope, fixed in production seed/runtime/test; P5.30 backup count/reset assertions adjusted for shared session DB and correct reset deletion count.
- Review stack note: dev-only launcher `/tmp/opencode/alan_review_launcher.py` serves the production shell `enterprise-app.html` on `http://127.0.0.1:5199/`; backend requires `MSOE_CORS_ORIGINS=http://127.0.0.1:5173,http://127.0.0.1:5199` and host embed origin `http://127.0.0.1:5199`; launcher posts one signed host-launch message after app bootstrap (not repeated) and shows "Welcome, Principal".
- Honest limits: compose image build/start not run offline; most P5.6 route state is still in-memory per router; P5.22/P5.26 persistence modules are not all wired into routes; connector health feed not wired; marketplace signer absent in review (honest 503); backup covers 0001/0002/0005 not 0006; `python-multipart` approved but not installed locally; external gates E1–E10 remain owner/external. No real school data, live provider credentials or certification claim.
- Commits: P5.20 `019b4ea`; P5.21 `36c088c`; P5.22 `58869f3`; P5.23 `1c11f3e`; P5.24 `36ecc88`; P5.25 `820923e`; P5.26 `40a5333`; P5.27 `60d1307`; P5.28 `086fede`; P5.29/P5.30 final commit recorded in git log.

## Durable Skill Library follow-through (2026-12-21)

- PostgreSQL migration `0010_ent_skill_registry_state.sql` adds tenant RLS
  state beside canonical `ent_skill` versions and participates in school backups.
- The synthetic bench returned `200` for an authenticated Skill Library read:
  11 skills, including the seeded attendance outreach skill and the P0
  `attendance.daily_brief` draft. `bash bench/verify_bench.sh` reported
  `BENCH_READY=true`.
- PostgreSQL tests cover tenant isolation, draft and shadow status across
  restarts, rollback history, two warm API instances seeing updated versions,
  reseeding the old synthetic fixture without resetting the tenant, and safe
  refusal when the library is unavailable. The non-owner test role confirms
  RLS filters cross-school rows even when the query does not filter by school.
- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 evals/phase4 evals/phase5 -q`:
  448 passed with and without `MSOE_LLM_EXTERNAL=off`.
- `cd web && npx --no-install tsc --noEmit && npm test -- --run && npm run build`:
  188 tests passed; typecheck and build passed.

## Scheduled reflection and Classroom draft follow-through (2026-12-21)

- `learning.reflect` uses named approval decisions and successful outbox
  receipts for supported attendance workflows. Replays do not increase the
  outcome count. The worker proposes a draft after two verified executions
  and does not activate or schedule it.
- Synthetic PostgreSQL acceptance covers missing execution proof, cross-school
  exclusion, exclusion of message contents and recipients, draft persistence,
  and replay across worker restarts. Bench `python3 -m bench.durable_worker
  --once` completed 3 jobs with 0 failures.
- Google Classroom announcements and coursework request unpublished `DRAFT`
  state. Tests cover the separate Classroom token and request payload for both.
  The live 7A test-course proof staged `apr_000004`, recorded human approval,
  and executed through the production Gate route and durable outbox. Google
  readback confirmed state `DRAFT` and the approved title. A replay returned
  the same provider reference without another execution.
- Model-assisted reflection gets only the workflow summary and count. The
  draft rejects unsafe model notes, and offline reflection makes zero model
  calls. The model boundary is tested with a deterministic transport.
- The enterprise Phase 0–5 gate passed 452 tests in normal and offline modes.
- `cd web && npx --no-install playwright test`: 11 passed on the live synthetic
  bench, including all seven surfaces and Arabic/mobile checks. The connector
  smoke test now checks the rendered states against the authenticated API response.

## Natural-language AI investigation and production UI (2026-12-21)

- Production routes `GET /api/enterprise/v1/investigations/ai/catalog` and
  `POST /api/enterprise/v1/investigations/ai/run` reuse the existing feature
  flags, tenant guards, PII scrub, refusal envelopes and slash-command service.
  The catalog is scoped to the actor's school and reports attendance,
  assessment, school-records and (when configured) policy capabilities.
- `ai_planner` now handles `query_school_records` and `lookup_policy` tool
  calls, returning typed `school_records`/`policy` result items alongside
  artifacts and refusals, deduplicating by kind/topic/scope and reporting
  `planner.tool_names`. Mixed results return `status: "mixed"`.
- The production Investigate surface adds a plain-English question composer
  with example chips, optional scope refinement, clarification chips, follow-up
  chips, `/skills` access, grounded artifact rendering through `AnswerView` and
  `InvestigationCanvas`, school-record fact cards, policy citation cards and
  refusal/loading/error states in EN and AR RTL.
- `evals/phase5/test_p6_ai_investigation_routes.py`: 8 passed (catalog scoping,
  artifact/records/policy results, clarify/refusal, offline/model failure,
  missing data, overrides, tenant isolation, PII scrub, slash commands).
- Full Python gate: `python3 -m pytest evals/phase0 evals/phase1 evals/phase2
  evals/phase3 evals/phase4 evals/phase5 -q` → 462 passed; with
  `MSOE_LLM_EXTERNAL=off` → 462 passed.
- Web: `npx tsc --noEmit` exit 0; `npm test -- --run` → 25 files / 192 tests;
  `npm run build` → both entries built.
- Live bench (external AI on): authenticated free-form question "Which grades
  have overdue fees?" returned seven grounded `school_records` cards; a policy
  question returned the MoE National Child Protection Policy citation card;
  `/skills` rendered the skill command panel; the production UI showed loading,
  results, scope refinement and canvas expansion with no horizontal overflow at
  1400px or 390px and no page errors.
- Platform-wide UI polish (2026-12-21): extended the Investigate design
  cadence through scoped CSS across Today, Ask & Work, Work queue, Skill
  Library, Graph & memory, Connect & admin and Advanced views: forest-green
  gradient hero headers with chart marks, serif display headings, layered
  cards/shadows, pill tab groups, rounded inputs/buttons, focus treatment,
  responsive mobile layouts and RTL typography. Re-verified with TypeScript,
  192 web tests, production build and live Playwright at 1400px/390px in EN and
  AR with no horizontal overflow, no page errors and one `h1` per surface.
- Navbar styling and persistence (2026-12-21): `.alan-app-nav` now carries the
  same forest-green radial gradient card, chart-mark eyebrow, cream active item
  with coral edge, dark-theme link states and rounded mobile strip as the
  Investigate cadence. It sticks below the header on desktop and at the top on
  mobile while main content scrolls. Live Playwright verified at 1400px and
  390px in EN and AR RTL: nav remains in view after scrolling 1600px/1200px,
  document scrollWidth equals clientWidth, one `h1` per surface, no page
  errors. AI policy-card test fixture renamed to a synthetic source to keep the
  hygiene gate clean.
- Planner model default changed to `prime-intellect/intellect-4` in
  `ai_planner.py` and the bench backend default, with override tests updated.
  Live bench question "Which grades have overdue fees?" returned `status:
  artifact` with `planner.used_model=prime-intellect/intellect-4` and the UI
  badge read "Planned with AI · Intellect 4"; no page errors.
