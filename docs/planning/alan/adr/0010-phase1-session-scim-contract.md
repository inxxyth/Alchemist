# ADR 0010 — Phase 1 session, launch assertion and SCIM contracts

- Status: accepted (Phase 1 P1.1 start)
- Date: 2026-12-16

## Decision
- Tenant context comes only from a verified identity assertion or a server-issued
  session token. Protected tenant/role fields supplied by clients or models remain
  rejected by `alan_platform/tenancy.py`.
- `alan_platform/identity.py` owns the P1.1 identity contracts: canonical role bundles,
  `IdentityClaims`, `SessionService`, `HmacLaunchAssertionVerifier`,
  `ScimDirectory`, and time-boxed service-identity grants.
- Session tokens are opaque random values; only their SHA-256 hash is stored. Sessions
  expire after a bounded TTL (default 8 hours), require an MFA-verified assertion, and
  are revoked explicitly or actor-wide when directory authority changes.
- The host/iframe embed launch assertion is HMAC-SHA256 signed, time-boxed, scoped to
  one tenant and nonce-replay protected. OIDC/SAML providers implement the same
  `AssertionVerifier` protocol in a later P1.1 slice without changing the session
  contract; live provider credentials/config are not added here.
- SCIM provisioning is restricted to an IT Admin staff session inside the same tenant.
  Idempotent upsert is keyed by `(group_id, school_id, external_id)`; role/scope
  changes and deactivation revoke active sessions.
- Service identities are bounded to an owner role and tenant, time-boxed, and
  recertified by the owner.
- Additive migration `data/migrations/0001_ent_identity_tenancy.sql` creates `ent_*`
  tables with `group_id`/`school_id`, enables RLS and adds `app.group_id` /
  `app.school_id` policies idempotently. No destructive DDL.

## No new config keys
No environment variable or config key is added in this slice. Clock, secret and
storage are injected by the caller; production deployment wiring is a later P1.1 step.
