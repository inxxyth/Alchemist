# ADR 0003 — `ent_` schema prefix and additive migrations

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
New product tables use the `ent_` prefix (for example `ent_approval`,
`ent_outbox_action`, `ent_audit_event`, `ent_evidence_item`, `ent_policy_snapshot`).
Migrations live in `data/migrations/NNNN_<name>.sql` and are additive and idempotent:
`CREATE TABLE IF NOT EXISTS` and `ADD COLUMN IF NOT EXISTS` only. Every new row carries
`group_id` and `school_id` (nullable only for explicitly group-level rows with policy
tests).

## Phase 0 scope
Phase 0 creates no DDL and executes no migrations; its repositories are in-process
synthetic-spike stores so the contracts can be proven without touching PostgreSQL. No
existing table, schema migration or legacy DDL is modified. There is no `DROP`,
`TRUNCATE` or destructive rewrite anywhere in this track.
