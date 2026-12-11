# Production K–12 RBAC Plan (Layer 1)

**Status:** DELIVERED in working tree (uncommitted; nothing committed yet) — Phase A done; Phase B partially done (dept marker/claims, SIS narrowing deferred); Phase C done-permissive / strict-ready (see §6 status lines and runbook below).
**Owner:** aios-lead (orchestrator). Implementers: bounded subagents per phase.
**Scope:** Alan / Alchemist platform. Tenant identity = existing `school_id` (no rename).

---

## Status update — delivered vs deferred

All DONE items were verified by lead-run suites.

**DONE:**

- RBAC A1/A2/A2.1 — scopes authoritative, execution domain checks, assignment
  overlay + `perm_version` freshness, service keys scoped, sinker provenance.
- Frontend role houses — scope-driven nav/routes/homes, denial page.
- OIDC core + routes — Google/Entra, pre-provisioned identities, tenant allowlist.
- PII central choke + tenant-context pass.
- Curfew queue-and-release worker; atomic execution claim; `OUTCOME_UNCERTAIN`
  guard.
- Absence E2E exactly-once.
- Integrations: WhatsApp template registry + consent/channel P0 fixes; Gmail
  draft endpoint (+ route gate); Outlook fail-closed seam (503, no real toolkit
  exists); Classroom read routes + OAuth + AES-GCM token vault
  (`MSOE_TOKEN_ENCRYPTION_KEY`); Graph assignments read; Teams read/send split.
- Provisioner + schools registry + sandbox (dispatch simulation + LLM block).
- RLS C1–C5 + strict `system_connect` conversions; `MSOE_RLS_MODE` default
  permissive, strict ready with `MSOE_PG_APP_*`; DB policy-pack resolution.

**DEFERRED (honest limits):**

- Outlook real toolkit — Composio has none; Graph delegated tokens via vault is
  the path.
- Provider idempotency keys — Meta/Gmail have none; uncertain rows need human
  reconciliation.
- Classroom key rotation (no dual-key decrypt); token-refresh race across
  workers (needs CAS/lock).
- Strict RLS flipping is an ops decision (set env + restart; runtime role
  grants at deploy); cross-school discovery/claim runs on documented system
  connections.
- Policy-pack/sandbox changes propagate ≤60s/30s (cache TTLs).
- Cold-machine <5-min provisioning unmeasured; warm path only.
- Nothing committed yet (working tree).

### Strict RLS runbook (env)

```bash
MSOE_RLS_MODE=strict            # default: permissive; flipping = set env + restart
MSOE_PG_APP_USER=...
MSOE_PG_APP_PASSWORD=...
MSOE_PG_APP_HOST=...
MSOE_TOKEN_ENCRYPTION_KEY=...   # Classroom OAuth token vault (AES-GCM)
MSOE_GOOGLE_CLASSROOM_CLIENT_ID=...
MSOE_GOOGLE_CLASSROOM_CLIENT_SECRET=...
MSOE_GOOGLE_CLASSROOM_REDIRECT_URI=...
MSOE_OIDC_*=...                 # Google/Entra provider config
MSOE_OUTBOX_OUTCOME_UNCERTAIN_AFTER_S=...
```

Runtime role grants are applied at deploy; cross-school discovery/claim uses
the documented system connections, not the strict runtime role.

---

## 1. Goal

Introduce `domain:action` scopes bound to tenant (`school_id`), optionally narrowed by
campus/class/department, enforced server-side at two bulletproof points:

1. PostgreSQL RLS keyed to `app.current_tenant_id` per request/transaction.
2. Approver-scope re-check at approval execution (and outbox retry), independent of UI.

Frontend changes are first-class so each role sees only the house its keys open.
No unapproved writes; execution remains exclusively
`POST /api/v1/approvals/{action_id}/execute` (+ batch). Offline path
(`MSOE_LLM_EXTERNAL=off`) must keep working.

## 2. Locked decisions

| # | Decision | Locked answer |
|---|---|---|
| 1 | DB account split | App runs as non-superuser runtime role; admin/migrator role only for schema work |
| 2 | Class source of truth | SIS enrolment; Dept Head = own department only (grade-level span deferred) |
| 3 | Reject policy | `<domain>:approve` can reject; proposer can withdraw own pending (never approve) |
| 4 | IT Admin allowlist | `system:admin`, `connector:configure`, `rbac:admin`, system `audit:read` only. Zero student content, zero approvals. Break-glass: principal-only, typed reason, loud audit alarm |
| 5 | Service keys | Roster read + propose/sync for own connector only; never any `:approve` |
| 6 | Cross-school workers | Per-school tenant loop; no bypass account for product workers |
| 7 | Session freshness | `perm_version` checked on sensitive actions; `/me` refetch keeps UI honest |

## 3. Scope model

Actions: `read`, `propose`, `approve`.
Domains: `attendance, cover, family, clinic, grading, roster, policy, connector, system, audit, rbac, outbox`.

| Role | Scopes | Key denials |
|---|---|---|
| Principal / Head | all domains `read/propose/approve` + `policy:override`, `rbac:admin`, full `audit:read` | — |
| VP / Ops Lead | `attendance,cover,family` read/propose/approve + operational `audit:read` | clinic, grading approve, policy |
| Front Office / Registrar | `roster:read`, `attendance:read/propose/approve` (routine), `family:approve` (routine), own `outbox:read` | clinic, grading |
| Nurse / Clinic Lead | `clinic:read/propose/approve` + clinic `audit:read` | grades, campaigns, policy |
| Dept Head / Teacher | own classes/dept: `grading:read/propose/approve`, `attendance:propose`, `cover:propose` | anything outside own roster; `audit:*` |
| School IT Admin | `system:admin`, `connector:configure`, `rbac:admin`, system `audit:read` | all student content, all `:approve` |
| Service key | narrow machine scopes (sync/propose) | all `:approve` |

Data-scope narrowing: tenant-wide → `campus_id` → class/department claims in session.
Teacher visibility = `scopes ∩ own-classes`; nurse = medical subset; IT = no content subset.

## 4. Frozen API contract

`GET /api/v1/me` adds (legacy `permissions` remains for back-compat):

- `scopes: string[]` — `domain:action` strings. Frontend permission source of truth.
- `perm_version: number` — bumps on role/scope changes via RBAC assignment.
- `roles: string[]` — resolved role names.

Role change path: additive table `role_assignments(person_id, school_id, role,
perm_version, updated_at)` + `POST /api/v1/rbac/assign-role` (principal only,
audited). Sensitive endpoints (`execute`, settings writes) reject sessions whose
`perm_version` is stale with a plain-English re-auth message (Rule 10).

## 5. Enforcement layers

1. **Tenant/scope context:** extend `require_api_key` middleware; publish tenant,
   role, scopes via contextvars for modules that never see `Request`.
2. **PostgreSQL RLS:** `set_config('app.current_tenant_id', …, true)` as first
   statement of each transaction via a central cursor helper. Requires runtime
   DB role split (decision 1). Idempotent always-run boot step (not `schema.sql`
   only — it never re-runs on existing DBs).
3. **Execution-time scope check:** in `execute_approval` (covers batch), deny
   *before* the EXECUTED replay shortcut; `force` cannot bypass. Same check in
   `retry_action_outbox` before `_dispatch_side_effect` (currently a second
   dispatch path). Domain derived from `approval_actions.domain`; legacy rows
   resolved from action + payload discriminators, **fail-closed**.
4. **Audit:** additive `domain`, `approved_by_user_id`, `approved_by_role` on
   `approval_actions`; audit_log detail records scope-check outcome and denials.

## 6. Phases

### Phase A1 — scope model, roles, `/me`, RBAC assignment — DONE
Files: `auth_gibbon.py`, `integrations/host_roles.py`, `client.manifest.yml`,
`main.py` (session claims, `/me`, scope-based `_PERMISSION_RULES` translation,
additive DDL boot, `rbac/assign-role`), new `test_rbac_matrix.py`.
- `domain:action` map; `system_admin` + `dept_head` roles; service key scoped.
- Host mappings: IT Administrator → `system_admin`; Head of Department → `dept_head`.
- Fix `normalize_role`: unknown → `guest` (never `teacher`).
- Legacy flat permissions still accepted during transition via translation.

### Phase A2 — execution enforcement, domain stamping, audit — DONE (incl. A2.1: assignment overlay + `perm_version` freshness, service scoped, sinker provenance)
Files: `main.py` (`execute_approval`, batch inherits, `retry_action_outbox`,
`list_pending_approvals` domain filter, `ApprovalStore.resolve` audit fields),
new domain-derivation module, `audit_log.py` if columns needed, tests.
- Domain stamped at stage time where cheap; central derivation otherwise.
- Reject/withdraw per decision 3; `force` cannot bypass scope.

### Phase B — data scoping (backend + frontend) — PARTIAL (dept marker/claims done; SIS narrowing deferred)
Session claims from SIS enrolment; assignment table; agent catalog + route
filtering (`alan/router.py`, `alan/timetable.py`, `agent/{context,school_query,policy}.py`);
teacher/dept-head screens show only own roster. Gated on SIS read path availability.

### Phase C — RLS + DB role split — DONE-PERMISSIVE / STRICT-READY (C1–C5 + strict `system_connect` conversions; `MSOE_RLS_MODE` default permissive, strict ready with `MSOE_PG_APP_*`)
Runtime/migrator roles (`docker-compose.yml`, Neon), route all direct-connect
modules through tenant-setting helper (`audit_log.py`, `action_outbox.py`,
`sis_adapter.py`, `clinic_service.py`, `grading_engine.py`, `agent/trace.py`,
`alan/{brief,chat_service,worker,proactive_worker,durable_worker,events}.py`,
`retention_sweep.py`), additive `school_id` + backfill on `action_outbox`,
idempotent policy boot, per-school GUC loops, pre-auth audit exception,
shadow "would-deny" audit mode before enforcement.

### Frontend (paired with A1/A2 then B) — DONE (role houses: scope-driven nav/routes/homes, denial page)
`web/src/api/types.ts`, `auth/AuthContext.tsx`, `App.tsx`, `lib/branding.ts`,
`components/Layout.tsx`, `Dashboard.tsx`, `ApprovalRejections.tsx`, denial UX.
Role homes: nurse→clinic, front office→outbox queue, IT→system settings,
teacher→own classes. Nav/routes/buttons driven only by `/me` scopes.
Denials answer in plain English (Rule 10). Phase C: zero UI changes.

## 7. Test plan

Backend matrix test (`test_rbac_matrix.py`): every role × domain × action.
Targeted: Front-Office direct-API clinic approve → 403 + audit; service-key
approve → 403; VP clinic → 403; nurse grades → 403; IT clinic/grade read → 403
but connector config → allow; teacher other-class roster denied; cross-tenant
execute denied; retry cannot dispatch out-of-scope; legacy ambiguous rows fail
closed; batch denies only out-of-scope items.

Frontend: per-role nav/home tests; hidden-button direct URL → denial page (no
crash/blank); stale `perm_version` forces re-auth on sensitive action.

Gates: `make harness-check`; `python -m pytest test_agent_policy.py -q`; widen
per touched area; `cd web && npx tsc --noEmit && npm test && npm run build`;
`git diff --check` always.

## 8. Rollback

Additive DDL is revert-safe. Each changeset reverts independently: A1 restores
flat permissions; A2 reverts to prior execution path; B is additive claims;
C removes policies via idempotent `DROP POLICY IF EXISTS` boot + env gate off
(shadow mode retained). No destructive DDL anywhere.

## 9. Non-goals / cuts

No `tenant_id` rename, no JWT/auth rebuild, no connection pool, no Neo4j RLS
(app-level scoping only, stated honestly), no new approve endpoint, no
frontend-invented permissions, no admin RBAC UI beyond `assign-role`, no
table-column sprawl.
