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
