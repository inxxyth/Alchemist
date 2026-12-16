# ADR 0002 — New enterprise API namespace

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
New enterprise product routes use `/api/enterprise/v1/*`. Existing `/api/v1/*` routes and
their tests remain unchanged. Phase 0 adds no server routes; it only records the namespace
and exposes the client prefix constant `ENTERPRISE_API_PREFIX` in
`web/src/enterprise/api/client.ts`.

## Rules
- Additive routes only; never rewrite or remove legacy routes in this track.
- Actor/tenant context is injected server-side from the authenticated session on every
  enterprise route; client-supplied `group_id`, `school_id`, `actor_id`, `role_ids` or
  `scopes` are rejected (see `alan_platform/tenancy.py` and the tool gateway).
- Route wiring is Phase 1 work behind the feature flags in ADR 0009.
- Reusing an existing approval/outbox/thread path requires an ADR plus contract tests
  proving content-hash binding, token validation, replay safety and tenant isolation.
