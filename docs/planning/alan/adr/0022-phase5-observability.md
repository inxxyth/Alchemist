# ADR 0022 — P5.7 observability, SIEM export, backup/restore and support tooling

- Status: implemented for P5.7 (2026-12-18)
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox telemetry, logs, SIEM export and backup drills;
  no production HSM, no network sink, no new dependency, config key, migration
  or secret.

## Decisions

1. **Structured logging with redaction.** `app/observability.py` provides
   `JsonLogFormatter`, `RedactionFilter`, `build_json_log_handler`,
   `configure_json_logging`, `log_context`, `redact_text`, `redact_value`,
   `redact_mapping` and `safe_exception_info`. Logs are deterministic JSON
   (sorted keys) with request/trace IDs propagated through context variables or
   record extras. PII patterns reuse `alan_platform.pii.scrub_text`; local
   patterns additionally redact DSN credentials, bearer/JWT/API-key tokens,
   secret key/value assignments, sensitive field names and D4 fields. Exception
   logs include only type, optional safe code and a redacted bounded message —
   never tracebacks/args/repr or raw exception text.
2. **Trace lineage.** `TraceLineageRecorder` records the existing
   `plan -> tool -> evidence -> approval -> outbox -> outcome` step vocabulary
   (plus `reflection` from `alan_platform.observability.TRACE_STEPS`) and
   propagates one `request_id` and `trace_id` onto the trace and every span.
   Span refs carry tool/evidence/approval/outbox links; attributes are redacted.
3. **Metrics and read APIs.** `MetricsRegistry` is an in-process thread-safe
   registry with deterministic sorted snapshots for counters, gauges and
   latency histograms (count/sum/min/max/p50/p95) and tenant label filtering.
   `PlatformObservability` composes the existing `ObservabilityService`,
   `SlaMonitor`, `SupportMetricsService`, trace recorder and registry;
   `collect_db_metrics` derives tenant-scoped queue/dead-letter, outbox,
   data-freshness, approval-latency and memory/skill/security-change metrics
   from existing P5.2/P5.5 tables via `tenant_cursor`. No new table needed.
4. **Read router.** `app/observability_router.py::build_observability_router
   (settings, *, platform=None, dsn=None)` is read-only and not mounted in
   `app/api.py` yet (lead-owned wiring). It uses `request.state.auth_actor`
   via `current_actor`; missing actor raises `ApiError` 401. Routes:
   `GET /api/enterprise/v1/observability/metrics`,
   `.../dashboard`, `.../support`, `.../traces/{trace_id}`,
   `.../siem/export` and alias `/api/enterprise/v1/siem/export`. SIEM export
   returns `application/x-ndjson` with `X-Siem-Cursor`/`X-Siem-Next-Cursor`,
   `X-Siem-Count` and `X-Siem-Schema` headers.
5. **SIEM NDJSON export.** `app/siem.py` provides `export_siem_events`
   (`export_siem_ndjson`), `parse_siem_ndjson`, `verify_siem_chain`,
   `encode_cursor`/`decode_cursor` and `PostgresSiemExporter` pull/iter/push
   (`SiemExporter` alias). Cursors are deterministic `siem1:<seq>` tokens; each
   page filters one tenant's `ent_audit_log` with `seq > cursor ORDER BY seq
   ASC LIMIT limit`, so pages cannot skip or duplicate rows. Payload/subject
   fields are redacted; chain hashes/ordering are preserved. Push takes an
   injected callable sink — no built-in network client.
6. **Encrypted tenant backup/restore.** `app/backup.py` exports the
   first-slice tenant tables from migrations 0001/0002/0005 (specified in
   `TENANT_TABLES`) with a schema/version manifest, tenant ids, per-table row
   counts and sorted canonical content hashes. The payload is encrypted through
   the existing `ByokKeyManager`/`SyntheticKms` contract and explicitly marked
   `synthetic_local: true, production_hsm: false` — this is a deterministic
   drill adapter, not a production HSM. The archive manifest carries a
   manifest digest, payload digest, encryption metadata and an authenticated
   envelope; tampered envelope, metadata, counts, hashes, schema or tenant are
   rejected. Restore inserts rows only (`INSERT ... ON CONFLICT DO NOTHING`)
   inside `tenant_cursor`, syncs serial sequences, and verifies restored
   counts/hashes before returning. No DROP/TRUNCATE/DELETE SQL is used; temp
   database cleanup exists only in the test drill. `run_restore_drill` records
   RPO/RTO targets (from `DESIGN_TARGETS`) and observed drill metadata.
7. **CLI.** `python3 -m app.backup export|restore` uses existing
   `MSOE_DATABASE_URL` and `MSOE_SESSION_SECRET` (domain-separated synthetic
   KMS root; never printed) with `--group-id`/`--school-id` and file paths; no
   secret or DSN is accepted in argv or printed. Restore requires migrations
   already applied to the target database.

## Coverage and tests

`evals/phase5/test_p5_7_observability.py` covers log redaction (messages,
extras, exceptions, filter/formatter), lineage request/trace ID propagation
through all six steps with redaction/tenant checks, deterministic metric
snapshots and dashboard/support/SLA wiring, SIEM cursor pagination/no
duplicates/tenant isolation/NDJSON chain/redaction/push, encrypted backup
tamper rejection (tag, row count, tenant, ciphertext), fresh-database restore
drill with tenant-scoped count/hash match and RPO/RTO metadata, and read router
smoke tests (401 missing actor, metrics/dashboard/support/trace/SIEM/invalid
cursor). All tests are offline and synthetic.

## Deferred

- Production SIEM push connector, production KMS/HSM adapter and real
  off-box backup storage remain deployment/external-config work (P5.8/P5.28).
- No migration is added; later packages' tables are not included in the
  first-slice backup list until their owning packages extend it additively.
- Lead mounts `build_observability_router` in `app/api.py`; `app/api.py` was
  intentionally not edited by P5.7.
