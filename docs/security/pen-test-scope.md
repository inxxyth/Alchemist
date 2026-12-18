# Independent penetration test and red-team scope

Status: **scope/evidence pack only — no independent test performed** (external
gate E4). Internal automated red-team tests are listed in `threat-model.md`.

## In scope for an external assessment

- Production FastAPI surface under `/api/enterprise/v1/*`, auth/SCIM/host
  launch/session/CSRF/Origin handling.
- Tenant isolation and PostgreSQL RLS across all migration `0001`–`0006` tables.
- Gate approval/outbox/audit chain: replay, tamper, dual-control bypass,
  direct-send attempts, idempotency and dead-letter handling.
- Connector/certified/universal/Bridge adapters: auth failures, SSRF/URL
  validation, outbound-only enforcement, signed receipts, pagination/retry,
  data mapping/small-cell suppression.
- Policy MCP snapshot validation/cache stale caveat/refusal; GCC regulator
  connectors.
- Memory/KG ACL leakage, student-fact memorisation guard, erasure propagation.
- Comms: disclosure/consent/curfew/PII scrub, template enforcement, webhook
  signature/replay, provider failure/dead-letter.
- Skills reflection/eval/promotion/marketplace signing and quarantine.
- Local inference fail-closed/ZDR/offline behavior.
- Web SPA: auth/host embed origin allowlist, XSS/reflected content, RTL/mobile,
  accessibility, CSP/security headers, static no-fixture guard.

## Out of scope / not provisioned

Live cloud/IAM, real school data, vendor production environments, physical
security and social engineering (unless separately contracted).

## Evidence pack to provide assessor

- This repository commit hash and `docs/planning/alan/evidence/phase-5.md`.
- `python3 -m pytest evals -q` normal and `MSOE_LLM_EXTERNAL=off`.
- `cd web && npx tsc --noEmit && npm test -- --run && npm run build`.
- `cd web && npx playwright test` smoke (review stack) + bundle budget output.
- `python3 -m app.security_scan --requirements requirements.txt` JSON.
- Migration idempotency/RLS test output and backup/restore drill output.
- Threat model and red-team test map (`threat-model.md`).

## Rules of engagement (to be completed with assessor)

Scope URLs/accounts, test window, emergency contact, data handling (synthetic
or approved test tenant only), evidence handling and retest window.
