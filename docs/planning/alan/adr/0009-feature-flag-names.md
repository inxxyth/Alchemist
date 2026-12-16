# ADR 0009 — Enterprise feature-flag names and open owner decisions

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
Record proposed flag names in `alan_platform/settings.py` and
`web/src/enterprise/features.ts`; all default `false` in Phase 0:

- `enterprise.today.v1`
- `enterprise.ask_work.v1`
- `enterprise.investigation_canvas.v1`
- `enterprise.skills.v1`

No environment variable or config key is added in Phase 0; flags accept an explicit
mapping supplied by the caller when routes are wired in Phase 1. New config keys require
owner approval before addition.

## Open decisions for the owner (before Phase 1 wiring / later phases)
- Approval-token signing secret storage and Gate/audit persistence backend (Postgres
  schema/RLS migration set).
- Live Policy MCP authentication/transport details and credential storage.
- Whether to reuse any legacy approval/outbox/chat/worker paths via adapter after
  contract tests, or rebuild behind the enterprise namespace.
- Pilot connector selection (one of ManageBac/PowerSchool alongside certified iSAMS +
  Microsoft 365/Google Workspace) and sandbox provisioning.
- Production model catalogue defaults and whether live OpenRouter smoke tests are
  permitted in CI (Phase 0 proves offline determinism only).
- Feature-flag delivery mechanism for the new enterprise route tree.
