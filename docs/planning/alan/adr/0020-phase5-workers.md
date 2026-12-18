# ADR 0020 — Phase 5 P5.5 durable workers, scheduler and Postgres job queue

- Status: accepted for P5.5 (implementation + synthetic integration tests)
- Date: 2026-12-18
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox only; no real school data, secrets or live providers.
  No new dependency, env/config key or external service was added.

## Context

P5.1–P5.2 delivered the fail-closed API skeleton and additive first-slice
Postgres schema/RLS. P5.5 adds the durable background execution layer the
Phase 5 plan requires: Postgres-backed jobs, a worker entrypoint with retries,
dead letters, leases, heartbeat, circuit breaker and kill-switch integration,
and a deterministic scheduler for background job families. Existing Phase
services remain in-memory; this package does not implement their repositories
or domain handlers (P5.4 and later packages own those).

## Decisions

1. **Additive tenant-scoped schema (`data/migrations/0005_ent_worker_queue.sql`).**
   Three new tables, each with `group_id` + `school_id`, composite tenant FK to
   `ent_school(group_id, school_id)`, `ALTER TABLE ... ENABLE ROW LEVEL
   SECURITY` and a tenant policy comparing both settings:
   - `ent_worker_job`: job id, tenant, type, JSONB payload, status
     (`PENDING|CLAIMED|SUCCEEDED|DEAD_LETTER`), attempts/max_attempts,
     `visible_at`/`next_attempt_at`, `leased_by`/`lease_expires_at`/
     `heartbeat_at`, sanitized `last_error`, dead-letter flag/time, JSONB
     result, tenant-unique `idempotency_key`, created/updated/completed times.
   - `ent_scheduler_run`: one row per tenant + deterministic `schedule_key`
     (unique) recording `job_type`, `scheduled_for`, `job_id` and status.
   - `ent_worker_heartbeat`: per-tenant/worker health heartbeat and cumulative
     processed/failed/dead-letter counters.
   No group-level rows are defined. DDL is idempotent `CREATE ... IF NOT
   EXISTS` plus conditional `DO` blocks; no destructive SQL. Existing
   migrations `0001`/`0002` are untouched.
2. **Queue semantics (`app/queue.py`, `PgJobQueue`).**
   - Every operation uses `app.db.tenant_cursor` (transaction-local RLS
     context) and also filters explicitly by `group_id`/`school_id` for
     defense in depth even under a table-owner connection.
   - `enqueue` is idempotent on `(group_id, school_id, idempotency_key)` via
     `ON CONFLICT DO NOTHING` + lookup; duplicates return the existing job with
     `created=False` and never mutate it.
   - `claim` uses `FOR UPDATE SKIP LOCKED` inside the tenant transaction.
     Expired `CLAIMED` leases are returned to `PENDING` for another attempt
     (with `worker.job_lease_expired` audit) or dead-lettered once
     `attempts >= max_attempts` (with `worker.job_dead_lettered` audit).
     Claiming increments `attempts`, sets `leased_by`, `heartbeat_at` and
     `lease_expires_at = now + lease_seconds`.
   - `heartbeat` extends the lease only for the current live lease owner;
     `complete` requires the current owner and stores a JSONB result; `fail`
     requires the current owner and either requeues with bounded exponential
     backoff (`retry_base_seconds * 2^(attempts-1)`, capped by
     `retry_max_seconds`) or moves to `DEAD_LETTER` at `max_attempts`.
     `release` returns an unexecuted claimed job to `PENDING` (refunding the
     attempt when requested, used for circuit-open deferral/stop).
   - Dead letters remain queryable (`dead_letters`, `list_jobs`, `stats`); no
     job row is deleted or silently dropped.
   - All timestamps come from an injectable aware-datetime `clock`; SQL writes
     use explicit clock values so tests are deterministic.
3. **Audit rows.** `append_audit_event` writes tenant-scoped rows into the
   append-only `ent_audit_log` (hash chained per tenant using the previous
   tenant record hash) for worker success/failure/dead-letter/lease-expiry/
   circuit-open/kill-switch events and scheduler completion/kill-switch events.
   Free-text errors/reasons pass through `sanitize_text`: DSNs, Bearer/secret
   key-value patterns and PII patterns (email/phone/ID) are redacted and text
   is truncated. Payloads are never logged, and audit payloads are scrubbed.
4. **Worker (`app/worker.py`).**
   - `HandlerRegistry` maps `job_type` to an internal callable
     `handler(job, now) -> JSON-serializable result`. There is no agent tool,
     direct send, approval execution or write path in this module; missing
     handlers fail the job through retry/dead-letter rather than dropping it.
   - `Worker.run_once(group_id, school_id)` claims a bounded batch, checks the
     tenant kill switch, runs per-job-type `alan_platform.resilience.
     CircuitBreaker` instances (open circuit defers the job with refunded
     attempt and audit), retries failures with backoff, completes successes,
     writes audit rows, and persists health heartbeat/counters.
   - `Worker.run(tenants=..., max_iterations=..., stop_event=...)` is bounded:
     it requires `max_iterations` or a `stop_event`; `stop_event` stops before
     the next iteration and releases any unprocessed claimed jobs.
   - `Worker.health()` returns safe JSON-style status (`ok`/`degraded`,
     registered job types, circuit states, counters, heartbeat, offline mode)
     with no DSN or connection details; `repr` never includes connection data
     or payloads.
   - Entrypoint: `python3 -m app.worker --once` runs one bounded cycle and
     prints a safe JSON summary. It supports repeatable `--tenant
     GROUP_ID:SCHOOL_ID` (or `--group-id`/`--school-id`), `--max-iterations`,
     `--batch-size`, `--lease-seconds`, `--poll-interval`, `--offline`, and
     `--worker-id`. Without `MSOE_DATABASE_URL` it exits bounded with a
     plain-English error (exit 2, no DSN). With a DB it uses existing approved
     `load_settings()` env names only; no new config keys.
   - `MSOE_LLM_EXTERNAL=off` / `--offline` selects deterministic offline worker
     mode: no network/provider calls, reported as `"llm_external": "off"`.
     Jobs/handlers operate only over the local Postgres connection.
5. **Scheduler (`app/scheduler.py`).**
   - Registers deterministic `ScheduledJobType(name, interval_seconds,
     payload_factory)` entries. Default families cover rhythm events, sentinel
     runs, case SLA sweeps, notification digests, policy refresh, retention/TTL
     purge, backup metadata, learning reflection, connector sync/alerts and
     local-inference/benchmark evaluation.
   - `compute_due(now)` floors the injected clock to each interval to derive a
     deterministic `schedule_key` (`job_type:slot_epoch`) and excludes slots
     already recorded in `ent_scheduler_run` for the tenant. If an optional
     `SchoolRhythm` is supplied, `rhythm.events` skips non-school days using
     its `is_school_day` method.
   - `run_due(now)` writes each due slot's job idempotently (scheduler
     idempotency key `scheduler:<schedule_key>`), records `ent_scheduler_run`
     with `ON CONFLICT DO NOTHING`, and writes `scheduler.run_completed`.
     Re-running the same slot (or a second scheduler instance) never creates
     duplicate jobs or rows; a crash between enqueue and run-recording remains
     safe because enqueue itself is idempotent.
   - Kill switch: when `TenantControlService.require_operational` raises
     `TenantPaused`, the scheduler writes `scheduler.kill_switch_blocked` and
     enqueues nothing. Queue `claim`/`enqueue` also honor an attached controls
     service and raise `TenantPaused`.
6. **Backpressure and bounds.** Postgres is the bounded durable buffer; workers
   claim at most `batch_size` jobs per cycle (1–1000) and defer rather than
   drop overflow/circuit-open/stopped work. In-memory retry/dead-letter is not
   used as the source of truth; rows stay in Postgres until explicitly
   succeeded or marked dead-letter.

## API summary

- `PgJobQueue(conn, *, clock, lease_seconds=60, retry_base_seconds=30,
  retry_max_seconds=3600, default_max_attempts=3, controls=None)`:
  `enqueue(...) -> EnqueueResult`, `claim(...) -> tuple[Job]`,
  `heartbeat(...) -> Job|None`, `complete(...) -> Job`,
  `fail(...) -> Job`, `release(...) -> Job`, `get`, `list_jobs`,
  `dead_letters`, `stats`, `find_by_idempotency_key`, `append_audit`,
  `record_heartbeat`, `get_worker_heartbeat`.
- `Worker(queue, *, worker_id, registry, controls, clock, lease_seconds,
  batch_size, circuit_failure_threshold, circuit_recovery_seconds, offline,
  stop_event)`: `register`, `run_once`, `run`, `health`.
- `Scheduler(conn, *, group_id, school_id, queue=None, controls=None,
  clock, job_types=None, rhythm=None)`: `register_job_type`, `compute_due`,
  `run_due`, `job_types`.

## Tests and evidence

New test suite `evals/phase5/test_p5_5_workers.py` (ephemeral local Postgres 16
fixture from `evals/phase5/conftest.py`, non-owner `ent_app_test` role, fake
clock, synthetic tenant ids only) covers:

- enqueue/claim/complete happy path, duplicate idempotency key no duplicate
  job, lease heartbeat extension, non-owner heartbeat/complete rejection;
- visibility timeout reclaim after crash with lease-expiry audit;
- bounded exponential backoff retry schedule and max-attempt dead-letter;
- kill switch stops claiming/processing and writes `worker.kill_switch_blocked`
  audit, then resumes after release; direct queue claim raises `TenantPaused`;
- worker heartbeat health persistence, `llm_external: off`, repo-safe repr,
  bounded `run`/`stop_event`, and CLI `--once` JSON summary without DSN;
- cross-tenant job isolation (visibility/claim/complete/heartbeat/stats and
  tenant-scoped idempotency keys);
- PII/secret/DSN scrubbing in `last_error`, audit payload and logs;
- circuit breaker defers a claimed job (refunded attempt) then recovers;
- scheduler default job families, deterministic slot keys, duplicate/runs
  idempotency across instances, custom job type, scheduler kill-switch audit,
  scheduler tenant isolation;
- additive migration static guard (no forbidden destructive tokens), columns,
  RLS enabled/policies, and cross-tenant direct SQL denial.

Exact commands and results:

- `python3 -m pytest evals/phase5/test_p5_5_workers.py -q`
  → `12 passed` (ephemeral podman Postgres 16 auto-removed; no skips/network).
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase5/test_p5_5_workers.py -q`
  → `12 passed`.
- `timeout 10 python3 -m app.worker --once` (no DB env)
  → bounded exit 2 with plain-English JSON error and no DSN.
- Static scan of `0005_ent_worker_queue.sql` for `DROP TABLE`, `DROP COLUMN`,
  `DROP SCHEMA`, `TRUNCATE`, `DELETE FROM` → none present.

### Test-defect note

First narrow run had two test-side defects before green: the CLI expectation
looked for `llm_external` in the aggregate `Worker.run` result (added the field
to the safe summary), and the custom-scheduler slot timestamp was asserted
against the initial clock instead of the advanced clock. No guardrail or
production behavior was weakened.

## Known limitations / open decisions

- Domain handlers for the scheduler job families are intentionally not
  implemented here; later packages register real deterministic internal
  handlers. A job with no registered handler fails visibly through retry and
  dead-letter.
- Audit hash chain is per tenant and computed without a cross-tenant lock;
  transaction-level chain verification/repository integration remains P5.4.
- CLI tenant discovery queries `ent_school`; under RLS without a context it
  may return no rows, so deployments should pass explicit `--tenant` pairs
  until P5.4/P5.6 wiring supplies tenant enumeration.
- Retention/purge/backup rows are scheduled placeholders for their owning
  packages; no destructive deletion is performed by this package.
