# Alan Enterprise API reference

Base path: `/api/enterprise/v1` (plus `/health`, `/ready`, and the OpenAPI
schema at `/api/enterprise/v1/openapi.json`). The authenticated API is
tenant-scoped from the verified session/assertion; client-supplied `group_id`,
`school_id` or `role` fields are rejected.

## Authentication and request rules

- **Host launch:** `POST /auth/launch` with a signed host assertion establishes
  a session cookie and CSRF cookie. `POST /auth/verify`, `POST /auth/revoke`,
  `POST /auth/group-sso` and `GET /auth/whoami` complete the lifecycle.
- **Cookie mutations:** require `X-CSRF-Token` matching the CSRF cookie; simple
  GET/HEAD requests need only the session cookie.
- **Bearer/API-key/service tokens:** accepted for server-to-server calls within
  the granted tenant/scopes and are CSRF-exempt but bounded/audited.
- **Host embed:** `GET /host` returns only the safe host + theme contract.
- **SCIM:** `/scim/v2/Users` supports list/create/get/update/deactivate/revoke
  with persisted directory rows.
- **Errors:** `{"error": {"code", "message", "request_id", "details"?}}` with
  plain-language `message`. Refusals use `{"refusal": {...}}`; never a bare
  machine code as user-facing copy. Request IDs are returned in `X-Request-ID`.

## Core route groups

| Group | Prefix / examples | Notes |
|---|---|---|
| Ops/meta | `GET /health`, `GET /ready`, `GET /meta` | Health is auth-free; ready reports config/database state. |
| Auth/host | `/auth/*`, `GET /host` | Signed launch, synthetic OIDC/SAML adapters behind config, session cookie + CSRF. |
| SCIM | `/scim/v2/Users*` | Upsert/deactivate/revoke, tenant scoped. |
| Today | `GET /today` | Five buckets, why/source/evidence/priority, push budget/quiet-hours. |
| Approvals/Gate | `GET/POST /approvals`, `POST /approvals/{id}/approve|reject|request-changes|execute|retry` | Every mutation is `PENDING_HUMAN_APPROVAL`; execute/retry only through signed outbox; L5 dual control. |
| Work queue | `/work-queue/tasks|handoffs|decisions`, `/notifications*`, `/artifacts*` | Proof-gated completion, explicit notifications, artifact rendering. |
| Workspace | `/threads*`, `/work/tasks*` | Chat/Research/Work modes, finite SSE `GET /threads/{id}/events` with `Last-Event-ID`, offline deterministic path. |
| Investigations | `/investigations*` | Injected dataset only; plain refusal when dataset absent; JSON/HTML export. |
| Skills/marketplace | `/skills*`, `/marketplace/packs*` | Live list/detail/evals/draft/promote/rollback/curator; default-draft loop; signed pack import fails closed `MARKETPLACE_VERIFICATION_UNAVAILABLE` when signer absent. |
| Policy | `POST /policy/lookup` | Policy MCP/offline contract; no invented clause, refusal when no evidence. |
| Graph/memory | `GET/POST /graph/query`, `POST /memory/search`, `GET /memory/summary`, `POST /memory/forget` | ACL-filtered, tenant-scoped; forget is Gate-staged dual approval, never direct delete. |
| Proactive | `/proactive/signals|run|feedback`, `/proactive/cases*` | All 10 sentinels, cases/decisions; human-led wellbeing. |
| Comms | `/comms/stage|messages|receipts|inbound/*` | Staged only with consent/curfew/template/PII/injection checks; no direct send. |
| Admin/control | `/admin/access-matrix|standing-rules|audit|outbox|usage|retention|drills|compliance-pack`, `/admin/retention-policy|feature-flag|kill-switch`, `/controls/features` | Mutations are Gate-staged with approval receipts and `applied=false`; compliance reports `not_certified` until external audit. |
| Group | `/group/schools|delegations|metrics|benchmarks` | Aggregate-only benchmarks with small-cell suppression. |
| Coordination | `/coordination/graph|staff|workload|tasks|decisions` | Advisory workload/commitment routing. |
| Analytics | `/analytics/forecast|early-warning*|fairness|cover-proposals|mock-inspection` | Advisory-only outputs; early-warning review explicit. |
| Ingestion | `/ingestion/voice-briefing|transcripts*|documents*|queue` | Upload validation/quarantine; imports Gate-staged dual control. |
| GCC | `/gcc/regions|dialects|regulators|partners|residency` | Regional profiles and honest `not-provisioned` external integrations. |
| Local inference | `GET /local-inference/status`, `POST /local-inference/evaluate` | `not-provisioned` until GPU gate E5; synthetic offline route evaluation. |
| Observability | `/observability/metrics|dashboard|support|traces/{id}`, `/siem/export` | Auth-guarded, redacted; SIEM NDJSON cursor export. |

## Approval, outbox and audit invariants

1. Any proposed mutation is staged as `PENDING_HUMAN_APPROVAL` with content hash
   binding, idempotency key, evidence and policy checks.
2. Approval decisions and explicit execute/retry are audited; the outbox is
   replay-safe with retries/dead-letter and compensation notes.
3. `force=true` is an explicit audited override and cannot bypass medication
   safety or tenancy.
4. There is no write tool in the agent runtime and no direct
   email/WhatsApp/portal send route; all sends use the approved dispatch path.
5. Tenant isolation is enforced at middleware, route and Postgres RLS layers.
   Cross-school headers/query/body fields are rejected.
6. Offline mode (`MSOE_LLM_EXTERNAL=off`) uses deterministic template/refusal
   paths with zero external network calls.
