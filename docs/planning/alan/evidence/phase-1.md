# Phase 1 evidence — Foundation (in progress)

Started 2026-12-16 on branch `phase-1-foundation` after Phase 0 closure. Synthetic and
sandbox data only; no real student/staff PII, no secrets, no legacy route changes.

## P1.1 — Tenancy, identity, SSO/SCIM (started)

### Delivered in first slice
- `alan_platform/identity.py`:
  - canonical role bundles for the blueprint roles (leadership, staff, specialists,
    IT Admin, DPO, group director, auditor);
  - `IdentityClaims` requiring known roles and tenant-bound scopes (`school:<school>`,
    `group:<group>`, `section:<id>`; wildcards and cross-tenant scopes fail closed);
  - `SessionService`: opaque random session tokens with only SHA-256 hashes stored,
    MFA-required establishment, tenant-bound `ActorContext`, TTL expiry, explicit and
    actor-wide revocation, `auth.session.*` audit events without token leakage;
  - `HmacLaunchAssertionVerifier`: signed host/iframe launch assertion with
    time-boxing, nonce replay protection and tenant/scope validation;
  - `ScimDirectory`: IT Admin-only, tenant-scoped, idempotent SCIM user upsert and
    deactivation; role/scope changes and deactivation revoke active sessions; audit
    events carry no user_name/email;
  - service-identity grants bounded to the owner role/tenant, time-boxed and
    recertifiable.
- `data/migrations/0001_ent_identity_tenancy.sql`:
  - additive, idempotent `ent_group`, `ent_school`, `ent_identity`,
    `ent_role_assignment`, `ent_session`, `ent_scim_identity` tables with tenant keys;
  - RLS enabled with `app.group_id` / `app.school_id` policies created in guarded
    `DO` blocks; supporting indexes; no destructive DDL.
- `docs/planning/alan/adr/0010-phase1-session-scim-contract.md` records the contract.

### Tests run (exact commands → result)
- `python3 -m pytest evals/phase1 -q` → `9 passed`.
- `python3 -m pytest evals/phase0 evals/phase1 -q` → `102 passed in 2.00s`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 -q` →
  `102 passed in 1.29s`.
- `cd web && npx tsc --noEmit` → exit 0 (no web changes in this slice).
- `cd web && npm test -- --run` → 31 files / 312 tests passed (Phase 0 baseline).
- `git diff --check` → exit 0.

### Coverage added
- Role bundle completeness and unknown/duplicate role rejection.
- Scope tenant-bound validation; wildcard and cross-tenant scope denial.
- Session establishment MFA gate; token hash storage; authentication; TTL expiry;
  explicit and actor-wide revocation; audit events without token leakage.
- Launch assertion signature tamper, expiry, replay, cross-tenant scope and short
  secret rejection; end-to-end session flow with teacher section scope.
- SCIM idempotent provision, tenant/admin enforcement, authority-change session
  revocation, deactivation revocation and audit count.
- Service identity subset-of-owner, expiry and recertification by owner only.
- Additive migration static contract: `ent_` tables, `IF NOT EXISTS`, no destructive
  statements, RLS + policy guards.

### Open items for next P1.1 slices
- Real OIDC/SAML provider adapters (Entra ID, Google Workspace, Okta/Keycloak) with
  owner-approved configuration/secret names; live provider tests stay synthetic/mocked.
- Persistent Postgres adapters for the in-memory session/SCIM contracts and executing
  the additive migration on the Phase 1 Postgres database (with RLS session settings).
- API auth middleware and `/api/enterprise/v1/auth/*` route wiring behind feature flag
  (route contracts need owner approval per ADR 0002/0009).
- Then P1.2 policy-as-code role × domain matrix, P1.3 Gate hardening, etc. per
  `ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`.

## P1.2 — Policy-as-code matrix + obligations (started)

### Delivered in first slice
- `alan_platform/policy.py`:
  - exhaustive blueprint role x domain summary matrix for the 15 matrix roles
    (aliases cover extra identity bundles such as Bursar, Head of Academic,
    Head of Clinic, DSL and DPO);
  - `evaluate_access(actor, domain, action="read", ...)` returning an immutable
    `PolicyDecision` (allow/deny, normalized level, reason, typed obligations);
  - obligations for field masks (`mask_fields` with D3 identity / D4 clinical and
    safeguarding fields), D4 `field_encryption`, D3/D4 read `audit`,
    `aggregate_only` + `suppress_small_cells` (threshold `5`), `cohort_scope`,
    `pseudonymise`, `draft_only`, `approval_required`, `read_scope` and
    `break_glass_required`;
  - `M*` cells (Principal clinic/counseling) default to masked flags and trends;
    detailed access requires an active break-glass grant (reason, MFA, DPO
    notification, time-boxed) and carries break-glass audit + `notify_dpo`
    obligations; invalid/expired grants fail closed;
  - cross-school/cross-group resource IDs denied and flagged `audit` with
    `denied_cross_tenant`; any non-read action returns deny + `require_approval`
    (no direct writes);
  - multi-role actors receive the strongest assigned matrix cell.
- `docs/planning/alan/adr/0011-phase1-policy-matrix-obligations.md`.

### Tests run (exact commands → result)
- `python3 -m pytest evals/phase1 -q` → `17 passed`.
- `python3 -m pytest evals/phase0 evals/phase1 -q` → `110 passed in 1.65s`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 -q` →
  `110 passed in 1.49s`.
- `cd web && npx tsc --noEmit` → exit 0 (no web changes in this slice).
- `cd web && npm test -- --run` → 31 files / 312 tests passed; build succeeded.
- `git diff --check` → exit 0.

### Coverage added
- Exhaustive role x domain matrix and alias coverage for all identity role bundles.
- Denied cells, no direct write/action (require_approval), cross-tenant denials with audit.
- Cohort/full/aggregate/masked/pseudonymised/workflow/audit cell behaviors and obligations.
- Break-glass grant success and expiry/MFA/DPO-notified failure paths.
- Small-cell suppression default threshold and helper boundary (4 hidden, 5 allowed).
- Multi-role strongest-access selection and immutable decisions/obligations.

### Open items for next P1.2 slices
- Apply field masks and small-cell suppression in governed views / semantic layer.
- RLS integration tests against a Phase 1 Postgres database plus exhaustive
  role x resource x action CI fixtures.
- Wire policy decisions into tool gateway / API middleware (P1.3/P1.4).

## Rollback / branch
- Branch: `phase-1-foundation`
- Phase 0 closure commit: `18f230f`
- Phase 1 P1.1 commit: `0d400b6`
- Phase 1 P1.2 commit: current HEAD after this evidence file (see git log).
