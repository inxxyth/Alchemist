# ADR 0005 — EvidenceItem and evidence ledger

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
`gate/evidence.py` defines the immutable `EvidenceItem` contract:

`evidence_id, metric_id, metric_version, query_id, query_plan_hash, source_system,
source_scope, as_of, row_range_or_aggregate_hash, access_check, calculation, value, unit,
caveats[], citations[]`.

- Counts, averages, rates and deltas are computed deterministically by code in
  `data/csdm/metrics.py` against versioned registry definitions; the model never performs
  arithmetic.
- `EvidenceLedger` is append-only and assigns deterministic sequential IDs.
- Investigation artifacts (`domain_engines/investigation/artifact.py`) carry findings,
  decompositions, hypotheses and actions whose numeric claims must reference ledger IDs;
  `verify_artifact` rejects unknown references, value mismatches and suppressed cells that
  expose a value.
- Small-cell suppression is enforced in the semantic/metric layer (default threshold 5):
  a suppressed cell emits `value=None`, `suppressed=True`, no evidence ID and a caveat.
- Phase 0 metrics: `attendance_rate`, `effective_absence_days`, `avg_assessment_score`
  (published-only), plus `clinic_visit_count`. Undefined metric IDs produce a justified
  `UNDEFINED_METRIC` refusal.
