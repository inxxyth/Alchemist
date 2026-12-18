# Implementation ledger

This is the operator-facing record of contracts and operations changes. Phase
evidence files contain full per-package proof.

| Area | Contract / operation | Where | Evidence |
|---|---|---|---|
| Production stack | FastAPI/Uvicorn/Pydantic/httpx/psycopg; env names only; fail-closed production config | `app/config.py`, `app/api.py`, ADR 0016 | `evals/phase5/test_p5_1_skeleton.py` |
| Schema/RLS | Additive migrations 0001–0006; tenant RLS; append-only audit trigger | `data/migrations/*.sql`, ADR 0017/0026 | `test_p5_2_schema_rls.py`, `test_p5_22_memory_persistence.py` |
| Auth/SCIM/host | Signed launch, OIDC/SAML synthetic adapters behind config, cookie+CSRF, persisted SCIM, service grants | `app/auth.py`, `app/auth_middleware.py`, `app/scim.py`, ADR 0018 | `test_p5_3_auth.py` |
| Repositories/Gate | Approvals hash binding, replay-safe outbox, append-only audit chain, evidence/CSDM/skills/Today | `app/repositories.py`, ADR 0019 | `test_p5_4_repositories.py` |
| Workers | Durable `FOR UPDATE SKIP LOCKED` queue, bounded worker, deterministic scheduler, dead letters, kill switch | `app/queue.py`, `app/worker.py`, `app/scheduler.py`, ADR 0020 | `test_p5_5_workers.py` |
| Route wiring | All seven-surface API routes mounted behind auth/CSRF/tenant checks | `app/routes_*.py`, `app/api.py`, ADR 0024 | `test_p5_6_*`, `test_p5_integration_wiring.py` |
| Observability/DR | Redacted logs, trace lineage, metrics/SLA, SIEM NDJSON export, encrypted backup/restore RPO/RTO | `app/observability.py`, `app/siem.py`, `app/backup.py`, ADR 0022 | `test_p5_7_observability.py` |
| Security | Synthetic KMS/D4, headers/CORS/CSRF/body limits, upload validation, secret/SBOM scanner | `app/security.py`, `app/security_scan.py`, ADR 0023 | `test_p5_8_security.py`, `test_p5_27_security_pack.py` |
| Production frontend | `enterprise-app.html` shell, seven surfaces, advanced views, EN/AR RTL, PWA | `web/src/enterprise/app/**`, `web/vite.config.ts` | `web/src/enterprise/app/**/*.test.ts`, `web/e2e/*` |
| Adapters/runtime | Certified connectors/Bridge, Policy MCP runtime, memory/graph Postgres, skills production, channel/ingestion adapters, inference/GCC runtime | `connectors/**`, `domain_engines/**`, `agent_core/inference_runtime.py`, `alan_platform/gcc_runtime.py`, ADRs 0025–0028 | `test_p5_20_*`–`test_p5_26_*` |
| Security pack | DPIA/DPA/subprocessors/threat model/runbooks/secure SDLC/ISO-SOC readiness/pen-test scope, `not_certified` | `docs/security/*`, ADR 0029 | `test_p5_27_security_pack.py` |
| Deployment | Dockerfiles, nginx proxy, Compose profiles `dev/staging/private-cloud/on-prem`, env template, migrate/worker/backup/restore/seed/reset/demo scripts | `Dockerfile`, `web/Dockerfile`, `web/nginx.conf`, `infra/*`, ADR 0029 | `test_p5_28_deployment.py`, `test_p5_30_acceptance.py` |
| Operations | Env names (never values), migrations idempotent additive only, backup/restore drill, seed/reset only synthetic tenants, audit append-only kept | `docs/operator-runbook.md`, `infra/README.md`, `app/seed.py` | `test_p5_30_acceptance.py` |
| Acceptance (P5.29/P5.30) | Documentation/ADRs; deterministic synthetic seed, worker/API/DB acceptance, RLS/ACL, backup restore, load simulation, Playwright critical paths | `app/seed.py`, `evals/phase5/test_p5_30_acceptance.py`, `web/e2e/acceptance.spec.ts`, ADR 0030 | `docs/planning/alan/evidence/phase-5.md` |

Compliance status: **not_certified**. Real school data, live credentials,
external audit, legal sign-off and commercial results require gates E1–E10.
