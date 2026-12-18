# ADR 0019 — Phase 5 P5.4 PostgreSQL repositories, audit, outbox and evidence

- Status: implemented for P5.4 first vertical slice (2026-12-18)
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox persistence over the existing P5.2 first-slice
  schema; no new migration, dependency, config key or secret.

## Context

P5.2 added the 22 additive `ent_*` tables, RLS policies, the append-only
`ent_audit_log` trigger and `app.db.tenant_cursor`. The Phase 0–4 domain
services in `gate/`, `data/` and `domain_engines/` are in-memory. P5.4 adds
PostgreSQL persistence adapters that reuse those domain contracts without
duplicating business rules or changing the in-memory services/tests.

## Decisions

1. **Single module, tenant-bound bundle.** `app/repositories.py` exposes
   `EnterpriseRepositories(conn, group_id=..., school_id=...)` with
   `approvals`, `outbox`, `audit`, `evidence`, `csdm`, `skills`, `proactive`
   and `service_identities` repositories. `EnterpriseRepositories.for_actor`
   derives the tenant from `ActorContext`. Every operation uses
   `app.db.tenant_cursor` (transaction-local RLS context) and also carries
   explicit `group_id`/`school_id` predicates. `transaction()` yields a bundle
   bound to one cursor so multi-repository writes commit or roll back atomically;
   calling methods without it opens one transaction per call.
2. **No new migration.** All P5.4 requirements are persisted in existing P5.2
   tables. Artifact metadata storage and the artifact table are deferred to the
   package that adds the artifact schema (per ADR 0017 deferred-table list);
   no schema was guessed here.
3. **Approval binding and token hygiene.** `ApprovalRepository.stage` accepts
   an existing `gate.approvals.Approval` in `PENDING_HUMAN_APPROVAL` only,
   recomputes `compute_content_hash` and rejects mismatches with
   `ContentHashMismatch`. Duplicate `idempotency_key` + identical content
   returns the stored approval without inserting a second row; different
   content raises `GateError(code="IDEMPOTENCY_CONFLICT")`. `save` updates an
   existing approval, rejecting post-staging content changes unless the domain
   `edit_content` contract (higher version + `DRAFT`) applies, and detects
   content tampering on read. Only `SHA-256(raw token)` is stored in
   `ent_approval_token`/`approval_token_hash`; raw tokens are never persisted.
   Decisions persist through `record_decision`, which re-verifies the stored
   content hash and binds the decision to it.
4. **Replay-safe outbox and retry state.** `OutboxRepository.save` uses the
   existing `(group_id, school_id, approval_id, idempotency_key)` uniqueness,
   rejects cross-approval idempotency reuse, and returns a stored `SUCCEEDED`
   record result unchanged on replay without inserting or overwriting rows.
   Failure/retry/dead-letter fields (`status`, `attempts`, `max_attempts`,
   `result`, `last_error`, `next_attempt_at`, `dead_letter`,
   `compensation_note`) round-trip through `StoredOutboxEntry`.
5. **Hash-chained append-only audit.** `AuditRepository` is insert-only (no
   update/delete API). It reuses `gate.audit._hash_event` and `GENESIS_HASH`
   so the canonical record hash matches the in-memory contract. Appends take a
   transaction-local advisory lock per tenant, obtain the DB sequence value,
   read the tenant chain tip, hash the UTC-normalised event and insert once.
   `verify_audit_chain(events)` / `AuditRepository.verify_chain()` check strict
   seq order, unique event ids, `prev_hash` linkage, timezone-aware times and
   recomputed `record_hash`; a forged or altered row returns `False`. The P5.2
   `ent_audit_log` trigger continues to reject UPDATE/DELETE at the database.
6. **Evidence ledger.** `EvidenceRepository` persists/loads domain
   `EvidenceItem` objects (including `query_plan_hash`,
   `row_range_or_aggregate_hash`, access checks, caveats and synthetic
   citations); duplicate identical saves are idempotent, conflicting ids raise
   a safe conflict error. JSONB scalar/text fields round-trip the domain
   `calculation` string and `value`.
7. **CSDM/skills/Today CRUD.** Repositories wrap existing contracts:
   CSDM entities (validated against `CANONICAL_ENTITY_NAMES`), bronze batches,
   watermarks, `DataHealth`, `MetricDefinition`/`MetricResult`;
   `SkillPackage`/`SkillRecord`, evals, telemetry and `MarketplacePack`
   (school-scoped and documented group-level `school_id NULL` packs); proactive
   `Signal`, `Task`, `TodayView` briefs and `CaseRecord` with append-only case
   decisions. Stored cross-table payloads are JSON snapshots of the domain
   objects, not a second rules engine.
8. **Safe failures and tenant isolation.** Typed `RepositoryError` subclasses
   carry stable codes and plain-English messages; database/RLS/unique/FK
   errors are translated without interpolating SQL parameters, ids, tokens or
   payload text. Repository methods validate record tenants against the bound
   tenant before SQL; RLS remains the backstop. Cross-tenant reads return
   `None`/empty and forged cross-tenant writes are denied by RLS.

## Coverage and tests

`evals/phase5/test_p5_4_repositories.py` runs against the existing ephemeral
Podman Postgres 16 `pg_db` fixture as non-superuser `ent_app_test`. It covers:
approval staging/decisions/token hash, content-hash mismatch rejection,
duplicate approval/outbox replay, outbox failure/retry/dead-letter fields,
audit chain verification/tamper detection/append-only trigger, evidence ledger
round-trip with citations, CSDM/metrics CRUD, skills/evals/telemetry/
marketplace CRUD, proactive Today signal/task/brief/case CRUD, cross-tenant
read/write probes for every repository, secret/PII non-leakage in rows/errors,
and a full synthetic flow reopened on a fresh connection (restart persistence
plus continued audit chain).

## Deferred

- Artifact metadata storage (no artifact table in the P5.2 first slice; add
  additively with the artifact-owning package).
- Durable worker/queue loops, API routes/SSE and auth enforcement remain
  P5.5/P5.6/P5.3. Media/KMS encryption (D4 field encryption) remains P5.8.
- Existing in-memory services and their tests are untouched; production route
  wiring will compose these repositories with the domain services.
