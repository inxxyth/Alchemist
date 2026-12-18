# Alan deployment topology and runbooks (P5.28)

No real cloud provisioning, domain, KMS/HSM, SIEM or secret values are in this
repository. These artifacts are additive deployment contracts; production
accounts, GPU procurement and DPAs remain external gates E1/E5/E9.

## Topology

- `api` (`Dockerfile`): FastAPI production shell on `:8000`, health `/health`,
  migrations applied separately before start.
- `worker` (same image): bounded durable worker `python3 -m app.worker`, offline
  by default (`MSOE_LLM_EXTERNAL=off`).
- `web` (`web/Dockerfile` + `web/nginx.conf`): Vite production build served by
  nginx; proxies `/api` and `/health` to `api`; serves `enterprise-app.html`.
- `postgres`: PostgreSQL 16 for local/dev/staging smoke. In private-cloud/on-prem
  replace with the school/group managed PostgreSQL service and set
  `MSOE_DATABASE_URL`; keep RLS and additive migrations.
- `infra/local-gpu/compose.yaml`: optional GPU inference node contract; not
  provisioned (E5).
- Bridge (`infra/bridge` contract in `connectors/bridge/deployment.py`):
  outbound-only, no inbound ports, local encrypted TTL buffer.

## Compose profiles and commands

```bash
# Validate manifest locally (no containers started)
podman-compose -f infra/compose/compose.yaml --profile dev config

# Start local synthetic stack (requires MSOE_POSTGRES_PASSWORD and MSOE_SESSION_SECRET)
podman-compose -f infra/compose/compose.yaml --profile dev up -d
bash infra/scripts/migrate.sh
bash infra/scripts/worker.sh 1
curl -fsS http://127.0.0.1:8000/health
# Open http://127.0.0.1:8080/enterprise-app.html
```

Profiles `dev`, `staging`, `private-cloud` and `on-prem` share the same images
and env names; operators provide managed services/keys per profile. Validate a
profile with `alan_platform.deployment.validate_deployment_profile(...)` —
private-cloud requires in-tenant control plane; on-prem additionally requires
BYOK/KMS and outbound-only Bridge. Dev defaults do not bypass production config
fail-closed checks.

## Seed / reset / workers

- Deterministic synthetic seed: `bash infra/scripts/seed.sh` (wraps
  `python3 -m app.seed --database-url "$MSOE_DATABASE_URL"`; P5.30; idempotent,
  synthetic only, no real PII).
- Migrations: `bash infra/scripts/migrate.sh` (additive idempotent SQL only).
- Worker: `bash infra/scripts/worker.sh` (bounded one cycle by default; set
  `MSOE_ALAN_DURABLE_WORKER=on` for durable queue operation).
- One-shot local demo: `bash infra/scripts/demo.sh` (migrate + seed + one
  offline worker cycle).
- Demo reset: `bash infra/scripts/reset.sh` deletes only mutable rows for the
  synthetic seed tenants (`syn-group-001` / `syn-school-alpha|beta`), keeps the
  append-only audit log and never touches other tenants; never runs destructive
  DDL. No DROP/TRUNCATE migration exists.

## Backup / restore

```bash
bash infra/scripts/backup.sh syn-group-001 syn-school-alpha /tmp/opencode/backup.json
bash infra/scripts/restore.sh syn-group-001 syn-school-alpha /tmp/opencode/backup.json
```

Uses `SyntheticKms` for local drills; production KMS/HSM is external gate E9.
P5.22 tables (`0006`) are additive; include them in backup scope before real
pilots (documented gap in `docs/security/runbooks.md`).

## Observability hooks

- Structured redacted JSON logs (`app/observability.py`) with request/trace IDs.
- `/health`, `/ready`, `/metrics` (auth/config per `app/observability_router.py`).
- SIEM NDJSON export via `app/siem.py` (cursor, no duplicates); wire to the
  operator SIEM in E9. No live SIEM account exists here.

## Blue/green and rollback notes

1. Deploy new `api`/`worker` image alongside current; run migrations first
   (additive/idempotent, old version stays compatible).
2. Shift traffic to the new `api`/`web` only after `/health` and smoke checks
   pass; workers are idempotent via outbox/queue keys.
3. Rollback: point traffic back to the previous image; because migrations are
   additive, rollback never requires dropping columns/tables. If a feature flag
   or connector misbehaves, use the Gate-staged kill switch/feature flag
   (`POST /api/enterprise/v1/admin/kill-switch` / `feature-flag`) with two named
   approvers. No destructive schema rollback.
4. Never force-push or rewrite shared git history; release verdict/evidence is
   recorded in `docs/planning/alan/evidence/phase-5.md`.
