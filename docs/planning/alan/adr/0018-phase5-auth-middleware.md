# ADR 0018 — Phase 5 P5.3 auth, session, SSO/SCIM and host-embed middleware

- Status: accepted for P5.3 (2026-12-18); synthetic/local providers only
- Branch: `phase-1-foundation`
- Scope: synthetic data only; no real provider credentials/config keys, no
  secrets or real PII.

## Context

P5.1 added the fail-closed API skeleton and P5.2 the first Postgres/RLS schema.
Phase 0–4 already defined the identity, session, host-launch, SCIM directory and
bounded service-grant contracts in `alan_platform/identity.py` and
`alan_platform/tenancy.py`. P5.3 wires those contracts into the production API
using only the already-approved env names (`MSOE_AUTH_MODE`,
`MSOE_SESSION_SECRET`, `MSOE_DATABASE_URL`, `MSOE_HOST_EMBED_ORIGINS`,
`MSOE_CORS_ORIGINS`). No new dependency, config key or new env name is added.

## Decisions

1. **Auth runtime reuses existing contracts.** `app/auth.py` wraps
   `SessionService`, `HmacLaunchAssertionVerifier`, `IdentityClaims`,
   `ScimDirectory`, `register_service_identity`/`ServiceGrant` and
   `GroupSsoService` rather than duplicating guardrails. Tenant/role context is
   only taken from a verified assertion, server-issued session or bounded
   service grant; `IdentityClaims`/`ActorContext` validation and
   `reject_untrusted_context` remain the source of truth.
2. **Sign-in modes and synthetic local adapters.** `MSOE_AUTH_MODE` selects:
   `host_launch` (HMAC-signed host-launch assertion), `local_synthetic` (local
   signed provider), `oidc` / `saml` (adapter interface `SsoProviderAdapter`
   with synthetic local implementations `SyntheticOidcAdapter` /
   `SyntheticSamlAdapter`). In `production`, `oidc`/`saml` use
   `UnconfiguredSsoAdapter` and fail closed with a plain-English
   `AUTH_NOT_CONFIGURED` 503 rather than silently using a synthetic provider;
   `local_synthetic` remains forbidden by config. Keys are purpose-derived from
   `MSOE_SESSION_SECRET` (launch, provider, CSRF); secrets/tokens never appear in
   repr, logs, audit rows or response bodies.
3. **Sessions, cookies and CSRF.** `POST /api/enterprise/v1/auth/launch` verifies
   the signed assertion through `SessionService`, sets an HttpOnly
   `alan_session` cookie (opaque random token; only its SHA-256 hash is kept by
   the session contract) and a readable `alan_csrf` cookie. Cookie-authenticated
   mutations require `X-CSRF-Token` matching the server-derived CSRF value
   (plus an Origin check when the header is present). Bearer/`X-API-Key`
   service credentials are CSRF-exempt but must pass active, unexpired,
   owner/tenant-bounded service-grant checks. Session expiry, revocation and
   `POST /api/enterprise/v1/auth/revoke` fail closed.
4. **Middleware boundary.** `app/auth_middleware.py` protects
   `/api/enterprise/v1/*` by default while keeping `/health`, `/ready`,
   `/api/enterprise/v1/meta`, `/api/enterprise/v1/host`, the signed sign-in
   entrypoints and dev docs/openapi public (documented for P5.1 compatibility).
   Protected context supplied by clients via `X-Group-ID`, `X-School-ID`,
   `X-Actor-*`, `X-Role*`, `X-Scopes` or query equivalents is rejected with a
   plain-English `UNTRUSTED_CONTEXT` 403. Errors use the existing structured
   envelope, request ID and security headers; auth failures with a known tenant
   are audited in `ent_audit_log`, while unauthenticated failures are logged
   safely without tenant rows (no FK-unsafe guessed tenant).
5. **Audit sink.** When `MSOE_DATABASE_URL` is set, `PostgresAuditSink` appends
   to `ent_audit_log` inside `tenant_cursor` with hash-chain fields, recording
   event type, reason code and request ID only (never tokens, assertions,
   secrets or headers). Local/no-DB mode uses the existing in-memory `AuditLog`.
   Auth failure events include `auth.csrf.failed`, `auth.context_rejected`,
   `auth.role_denied`, `auth.service_denied`, `auth.session_failed` and
   `auth.launch_failed`/`auth.group_sso_denied`.
6. **SCIM provisioning routes are persisted.** `app/scim.py` exposes
   `/api/enterprise/v1/scim/v2/Users` (`POST` upsert, `PUT` update, `GET` list /
   single, `DELETE` deactivate, `POST .../revoke`) restricted to an IT Admin
   staff session in the same tenant via `ScimDirectory._require_admin` and
   `ensure_tenant`. Upserts are idempotent by `(group_id, school_id,
   external_id)`; role/scope changes and deactivation revoke in-memory sessions
   and persisted `ent_session` rows, writing `ent_identity`,
   `ent_scim_identity` and `ent_role_assignment`. If no database is configured
   the routes refuse loudly with `SCIM_NOT_CONFIGURED` instead of silently using
   memory. Client-supplied tenant fields are rejected by strict Pydantic schemas.
7. **Group SSO requires MFA.** `POST /api/enterprise/v1/auth/group-sso` verifies
   an assertion then delegates to `GroupSsoService.select_school`, preserving
   MFA, group-scope/group-director and delegated-assignment checks. Denials are
   audited when claims identify a tenant; no session is issued by this endpoint
   yet (selection contract only, full switch flow is P5.6).
8. **Service identities.** `issue_service_token` uses
   `register_service_identity` (roles/scopes subset of owner, same tenant,
   future expiry); tokens are random and only their SHA-256 hash is persisted
   in `ent_service_identity.token_hash`. Expired/revoked tokens fail closed and
   failure is audited with the grant tenant. Recertify/revoke require the owner;
   raw tokens are never stored, logged or returned by API routes.
9. **Host iframe/theme contract.** Existing middleware emits CSP
   `frame-ancestors` from `MSOE_HOST_EMBED_ORIGINS` and never sends
   `X-Frame-Options`. `GET /api/enterprise/v1/host` reports those origins,
   cookie/CSRF names, SameSite/Secure policy and the authenticated actor's
   locale/timezone theme (or null when anonymous), with no tenant data or
   secrets.
10. **Additive migration.** `data/migrations/0003_ent_auth_phase5.sql` adds only
    `ADD COLUMN IF NOT EXISTS` / `CREATE UNIQUE INDEX IF NOT EXISTS` columns to
    existing tenant-scoped tables (`ent_scim_identity`, `ent_service_identity`);
    no new tenant table, no RLS weakening, no `DROP`/`TRUNCATE`/rewrite, and
    0001/0002 are untouched.

## Open owner decisions / deferred

- Real OIDC/SAML providers and SCIM bearer provisioning need approved env names
  and secret-store wiring (issuer/client id/secret, SAML metadata/cert, SCIM
  token); only the adapter interface and synthetic local provider exist now.
- A dedicated host-launch shared secret (separate from `MSOE_SESSION_SECRET`)
  and production session-store persistence (e.g. distributed session lookup)
  are deferred; P5.4/P5.6 own repository/session persistence and route wiring.
- `MSOE_API_KEY` style static client keys were not added; bearer/API-key paths
  validate bounded service-grant tokens only.
