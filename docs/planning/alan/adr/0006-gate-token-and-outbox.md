# ADR 0006 — Gate approval token and replay-safe outbox

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
`gate/approvals.py`, `gate/action_classifier.py`, `gate/outbox.py`, `gate/disclosure.py`
and `gate/audit.py` implement the Gate contract for the Phase 0 spike.

- Action classes: `READ`, `ANALYZE`, `DRAFT_INTERNAL`, `INTERNAL_WRITE`,
  `EXTERNAL_SEND`, `RECORD_WRITE`, `HIGH_STAKES`, `ADMIN`; autonomy `L0`–`L5`.
  High-stakes action types require `HIGH_STAKES` + `L5` and two distinct named human
  approvers; external sends and record writes require `L3` and cannot use `L4`.
- `content_hash` is SHA-256 over canonical `{action_type, payload, destination,
  recipients}`. Approvals are bound to that hash; editing after approval resets the item
  to `DRAFT`, clears the token/approvers and records `approval.invalidated`.
- The approval token is HMAC-SHA256 signed with an injected secret (never committed) and
  binds approval id, tenant, content hash, idempotency key, action type and expiry.
  Forged, expired, mismatched or superseded tokens fail closed and audit `token.rejected`.
- Outbox idempotency is scoped to `(group_id, school_id, idempotency_key)`. Replay of a
  `SUCCEEDED` action returns the stored result without re-executing. Failures are
  `FAILED` and require an explicit retry; reaching `max_attempts` marks `DEAD_LETTER`.
  Dry-run returns a plan without consuming idempotency.
- Handlers are `GuardedHandler`s; calling them directly without a dispatcher lease raises
  `DirectHandlerCallRejected`.
- Audit is append-only and hash-chained; events include approval decisions, outbox
  attempts, refusals/denials, PII redaction counts, curfew bypasses and tenant denials.
- Phase 1 will persist these contracts with additive `ent_` tables/RLS and may adapt
  legacy approval/outbox paths only after equivalent contract tests pass.
