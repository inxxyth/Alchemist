# ADR 0017 — Phase 5 P5.2 additive schema, migrations and RLS (first vertical slice)

- Status: accepted for P5.2 first vertical slice (owner approved local ephemeral
  Postgres 16 integration tests and `psycopg[binary]` on 2026-12-18)
- Date: 2026-12-18
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox schema only; no real school data, secrets or live
  connections.

## Context

P5.1 added the fail-closed API/config skeleton. P5.2 starts the production
system of record: PostgreSQL with additive migrations, row-level security and
idempotent application. Phase 0–4 services are still primarily in-memory; P5.4
will implement repositories against this schema. Per the Phase 5 plan's
first-session checklist, this ADR covers the **first vertical slice** so the
API can persist identity extensions, the Gate, CSDM/metrics, skills and Today
before later packages add their own tables additively.

## Decisions

1. **Additive idempotent migrations only.** `data/migrations/0002_ent_phase5_slice.sql`
   uses `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, conditional
   `DO` blocks for functions/triggers/policies and `ALTER TABLE ... ENABLE ROW
   LEVEL SECURITY`. No `DROP`, `TRUNCATE`, `DELETE FROM` or column rewrite.
   Existing `0001_ent_identity_tenancy.sql` is unchanged.
2. **Migration runner and tenant context.** `app/db.py` exposes
   `apply_migrations(dsn, migrations_dir=None)` (sorted `*.sql`, one transaction
   per file, idempotent; no DSN/credential in errors or output) and
   `tenant_cursor(conn, group_id, school_id)` (transaction-local
   `set_config('app.group_id'/'app.school_id', ..., true)`; rollback resets
   context). `python3 -m app.migrate` applies migrations using
   `MSOE_DATABASE_URL` and prints only applied file names.
3. **First-slice tables (22 new):**
   - Identity extension: `ent_service_identity`.
   - Gate: `ent_approval_action` (content hash, idempotency, dual-control
     metadata, payload JSONB), `ent_approval_decision`, `ent_approval_token`
     (hash only, never raw token), `ent_action_outbox` (replay-safe unique key,
     retry/dead-letter fields), `ent_audit_log` (hash chain fields),
     `ent_evidence_item`.
   - CSDM/metrics: `ent_csdm_entity`, `ent_csdm_bronze_batch`,
     `ent_csdm_watermark`, `ent_data_health`, `ent_metric_definition`,
     `ent_metric_result`.
   - Skills/marketplace: `ent_skill`, `ent_skill_eval`, `ent_skill_telemetry`,
     `ent_marketplace_pack`.
   - Proactive Today: `ent_proactive_signal`, `ent_proactive_case`,
     `ent_case_decision`, `ent_today_brief`, `ent_proactive_task`.
4. **Tenant isolation by construction.** Every new table carries `group_id` and
   `school_id`; all tables have an RLS policy comparing both to
   `current_setting('app.group_id', true)` / `app.school_id` for reads and
   writes, and tenant-scoped foreign keys to `ent_school(group_id, school_id)`
   / parent composite keys. The single documented group-level exception is
   `ent_marketplace_pack`: `school_id` may be `NULL` for group-shared rows, and
   its policy is `group_id = app.group_id AND (school_id IS NULL OR school_id =
   app.school_id)`. No client-supplied tenant/role is trusted; app code must set
   context through `tenant_cursor` or equivalent.
5. **Append-only audit at the database layer.** A conditional trigger function
   `ent_audit_log_append_only()` raises `ent_audit_log is append-only` on
   `UPDATE`/`DELETE` of `ent_audit_log`; rows remain append-only even for the
   table owner. Hash-chain verification/canonicalization remains P5.4.
6. **No secrets or raw PII in schema payloads.** JSONB payloads are for
   synthetic/domain data and domain contracts; secrets/raw tokens/passwords are
   forbidden (approval tokens persisted as hashes only). D4 field encryption is
   deferred to P5.8; migrations do not claim it.
7. **Integration-test harness (synthetic only).** `evals/phase5/conftest.py`
   starts an ephemeral local Postgres 16 via podman using the locally cached
   `docker.io/library/postgres:16` image with `--pull=never`, a random
   ephemeral synthetic password, random localhost port and forced cleanup;
   `MSOE_TEST_DATABASE_URL` may point at a dedicated test database instead.
   Missing tooling fails loudly (no skip). A non-superuser `ent_app_test` role
   (test-only, with test-only grants) exercises RLS and the audit trigger so
   owner/superuser bypass cannot hide a policy gap. Test fixture repr redacts
   the DSN.
8. **Deferred tables.** Comms/messages/receipts/consents/inbound conversations
   (P5.24), memory/KG/vector/FTS (P5.22), group config/delegation/benchmarks
   (P5.16/P5.26), compliance/retention/DR (P5.7/P5.27), coordination (P5.16),
   resilience/queue/dead-letter (P5.5/P5.8), analytics/ingestion/GCC/regulator/
   partner/local-inference evaluation (P5.17/P5.19–P5.26) are added additively
   by their owning packages rather than guessed now.

## Consequences

- `python3 -m pytest evals -q` runs `240` tests normal and `MSOE_LLM_EXTERNAL=off`
  green against an ephemeral local Postgres 16; the suite auto-cleans its
  container.
- `psycopg` 3.3.10 (`psycopg[binary]` approved in ADR 0016) was installed
  locally for P5.2; `requirements.txt` is unchanged from P5.1.
- P5.4 can implement transactional repositories/audit/outbox/evidence against
  this schema; P5.3 auth/session/SCIM persistence can extend identity tables
  additively. No claim is made that all blueprint schema areas exist yet.
- Migration runner has no tracking table; idempotency is enforced by SQL
  constructs and tested by applying all files twice. If a future migration needs
  data backfill it must be additive/idempotent or use a separate approved
  migration mechanism.
