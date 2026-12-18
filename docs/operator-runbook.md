# Alan operator and admin runbook

This runbook covers local, staging, private-cloud and on-prem operation of the
synthetic/staging Alan stack. Real credentials live in your secret manager or
process environment; never create `.env*` files inside the repository.

## Prerequisites and approved environment names

- Python 3.12+ with `requirements.txt` packages (approved stack: FastAPI,
  Uvicorn, Pydantic, httpx, psycopg, python-multipart).
- PostgreSQL 16 (local podman container for dev/tests, or managed Postgres).
- Podman/Docker only for the optional compose stack.
- Env names (values are operator-provided, never committed):
  `MSOE_APP_ENV`, `MSOE_AUTH_MODE`, `MSOE_DATABASE_URL`,
  `MSOE_TEST_DATABASE_URL`, `MSOE_SESSION_SECRET`, `MSOE_BIND_HOST`,
  `MSOE_BIND_PORT`, `MSOE_CORS_ORIGINS`, `MSOE_HOST_EMBED_ORIGINS`,
  `MSOE_FEATURE_FLAGS`, `MSOE_LLM_EXTERNAL`; adapter credentials listed in
  `infra/compose/env.template` (env names only).

## Start, migrate, seed and verify

```bash
# Local backend (review/dev)
MSOE_LLM_EXTERNAL=off python3 -m app
# or via compose (requires operator-provided MSOE_POSTGRES_PASSWORD,
# MSOE_SESSION_SECRET and MSOE_DATABASE_URL):
podman-compose -f infra/compose/compose.yaml --profile dev config
podman-compose -f infra/compose/compose.yaml --profile dev up -d
bash infra/scripts/migrate.sh
bash infra/scripts/seed.sh          # deterministic synthetic seed (P5.30)
bash infra/scripts/worker.sh 1      # bounded offline worker cycle
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

Frontend build: `cd web && npm ci && npx tsc --noEmit && npm test -- --run &&
npm run build`; the production shell entry is `enterprise-app.html` (legacy
`enterprise-review.html` is preview-only). Nginx proxies `/api` and `/health`
to `api:8000` (see `web/nginx.conf`).

Production config is fail-closed: `MSOE_APP_ENV=production` requires a
non-synthetic `MSOE_AUTH_MODE`, PostgreSQL URL and a >=32-character session
secret. Wildcard/path origins are rejected; production origins must be HTTPS.
The app never prints secret values in errors or logs.

## Roles and tenant scope

- Group-level roles (`group_director`) can read aggregate group schools and
  benchmarks; school roles are bound to the authenticated school.
- Tenant identity comes from the verified session/assertion; never from
  client-supplied tenant/role parameters.
- Access matrix, standing rules and audit/outbox summaries are available to
  admins under `/admin/*`. Admin mutations (retention, feature flag, kill
  switch) are Gate-staged changes requiring two distinct approvers; the route
  returns `applied=false` until executed through the Gate.

## Feature flags, kill switch and offline mode

- Flags are set in `MSOE_FEATURE_FLAGS` (comma-separated allowlisted names) and
  default off. Missing flag => surface renders an honest unavailable state.
- Emergency pause: stage `POST /api/enterprise/v1/admin/kill-switch` (dual
  control); workers skip paused tenants and audit the block.
- `MSOE_LLM_EXTERNAL=off` is first-class for CI/review/production fallback: no
  outbound model/provider network calls; deterministic templates/refusals.
- Never enable real provider credentials without gate E3 sign-off.

## Data lifecycle: backup, restore, retention, reset

```bash
# Encrypted synthetic tenant backup/restore drill (SyntheticKms locally)
bash infra/scripts/backup.sh syn-group-001 syn-school-alpha /tmp/opencode/backup.json
bash infra/scripts/restore.sh syn-group-001 syn-school-alpha /tmp/opencode/backup.json
# Seed or reset only synthetic demo tenants (no DROP/TRUNCATE DDL)
bash infra/scripts/seed.sh
bash infra/scripts/reset.sh
```

- Migrations are additive/idempotent SQL under `data/migrations/` (no `DROP`,
  no destructive rewrites). Run `python3 -m app.migrate` before app start.
- Retention policy changes are Gate-staged. Erasure/forget requests create
  dual-approval Gate items and deletion receipts; production KMS/HSM and
  offsite backup retention remain gate E9.
- `reset.sh` deletes only the documented synthetic seed tenants and re-seeds;
  it never alters other tenants or schema.

## Observability, incidents and security

- Structured redacted JSON logs (`app/observability.py`), request/trace IDs,
  `/observability/*`, `/metrics` and SIEM NDJSON export with cursor (no
  duplicates, tenant scoped).
- Incident response, breach notification, DR, retention and secure SDLC
  procedures: `docs/security/runbooks.md`, `docs/security/secure-sdlc.md`.
- Security scan/SBOM: `python3 -m app.security_scan --requirements requirements.txt`.
- Runbooks link executable modules: `app/security.py`, `app/backup.py`,
  `app/security_scan.py`, `app/migrate.py`.
- Compliance status is **not_certified** until independent pen test/audit (E4);
  legal/DPIA/DPA sign-off is E1.

## Deploy and rollback

1. Apply additive migrations first; old version remains compatible.
2. Deploy new `api`/`worker`/`web` images; wait for `/health` and smoke checks.
3. Roll back by pointing traffic to the previous image; use Gate-staged kill
   switch/feature flag if a feature misbehaves. Never drop columns/tables.
4. Record exact release gate output in `docs/planning/alan/evidence/phase-5.md`.
