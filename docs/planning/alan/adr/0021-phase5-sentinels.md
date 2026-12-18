# ADR 0021 — Phase 5 P5.19 remaining sentinels and unified proactive pipeline

- Status: accepted for P5.19 synthetic implementation (2026-12-18)
- Date: 2026-12-18
- Branch: `phase-1-foundation`
- Scope: synthetic/sandbox contract only; no real student/staff data, secrets,
  network, LLM calls, new dependency, config key or schema change.
- Related: P2.1 proactive engine (`docs/planning/alan/evidence/phase-2.md`),
  Phase 5 completion plan P5.19, blueprint §3.4.

## Context

Phase 2 P2.1 delivered the rhythm/trigger framework, five read-only sentinels
(Attendance, Academic, Clinic, Admissions, Finance), priority scoring, push
policy, feedback telemetry and the closed-loop case service. P5.19 adds the
remaining five blueprint sentinels and wires all ten through one registry and
pipeline without modifying the existing engine modules.

## Decisions

1. **New module only.** `domain_engines/proactive/extended_sentinels.py` adds
   the five sentinels plus the registry/pipeline. Existing
   `domain_engines/proactive/engine.py`, `today.py` and `rhythm.py` are
   unchanged; the new code subclasses/reuses the existing `_BaseSentinel`,
   `SentinelSignal`, `PriorityEngine`, `PushPolicy`, `SignalPushService`,
   `TriggerFramework`, `CaseLoopService`, `TodayService` and
   `SchoolCalendarConfig` contracts.
2. **Remaining five read-only sentinels.**
   - `WellbeingSafeguardingSentinel` (`wellbeing_safeguarding`): advisory,
     human-led handoff only. It targets `designated_safeguarding_lead` and
     `counselor`, emits no automated decision/action, never copies free-text
     diagnosis/risk/clinical fields into signals, returns nothing for roles
     without counseling access (D4 suppression), and emits only an aggregate
     masked signal for masked/aggregate roles.
   - `StaffingSentinel` (`staffing`): watches absence/cover gaps, visa/document
     expiry and workload thresholds; routes to deputy/HR/principal.
   - `TimetableOpsSentinel` (`timetable_ops`): deterministic room-overlap
     detection from timetable entries plus exam/transport/event ops events;
     routes to exams/operations/deputy/principal and never writes a timetable.
   - `ComplianceSentinel` (`compliance`): watches policy updates, inspection,
     reporting and retention deadlines within a horizon. It verifies policy
     sources and clause IDs against `dataset.policy_fixtures`; missing source
     or missing clause emits a caveat/refusal signal with no invented citation.
   - `DataHealthSentinel` (`data_health`): watches stale syncs from
     `dataset.sync_status` plus sync failures, mapping drift and missing
     fields from tenant-scoped markers. Each signal carries `claims_blocked`,
     `blocks:<dataset>` and `caveat`; `data_health_claim_caveat(...)` exposes
     the caveat for downstream answers.
3. **Tenant-scoped synthetic scenario markers.** New domain scenarios are
   supplied through `SyntheticDataset.markers` keys (`wellbeing_reviews`,
   `staffing_items`, `timetable_entries`, `ops_events`, `compliance_items`,
   `sync_failures`, `mapping_drift`, `missing_fields`). Marker rows must carry
   an explicit `school_id` matching the authenticated actor; missing or
   mismatched tenant IDs are skipped fail-closed. All data remains synthetic.
4. **Single registry and pipeline.**
   `SentinelRegistry` / `build_default_registry()` registers all ten sentinels
   with owner role, SLA hours, follow-up days, per-day noise budget and a
   `human_led` flag. `ProactivePipeline.run(actor, now)` performs:
   rhythm triggers (`TriggerFramework.due_triggers`) -> registry evaluation ->
   dedupe by tenant+sentinel+source key -> per-sentinel daily noise budget ->
   `PriorityEngine` scoring/bucket -> `SignalPushService` (per-role/day
   budget, digest bundling, quiet hours, family anti-fatigue, throttling) ->
   Today signals/tasks -> `CaseLoopService.open_case` handoff with owner,
   SLA and follow-up days.
5. **No silent drops.** Duplicate, noise-budget, throttled, quiet-hours,
   digest, anti-fatigue and snoozed dispositions are recorded in a tenant
   backlog ledger and audited (`proactive.signal.queued`,
   `proactive.signal.deduped`). Push dispositions remain visible in
   `PipelineRun.deliveries`; no signal is silently discarded.
6. **Human gate preserved.** Sentinels and pipeline are read-only. The pipeline
   opens internal cases/tasks/handoffs only; it never stages/approves/executes
   actions, never sends a message and never writes the dataset. Wellbeing
   cases remain in `SIGNAL` state for human-led triage with `human_led=True`
   handoff metadata. SLA sweep escalates untouched cases to `principal`,
   audited.
7. **Feedback and shadow gate.** `ProactivePipeline.evaluate_golden(...)`
   delegates to `SignalPushService.evaluate_sentinel` (precision/recall
   thresholds from `PushPolicy`). Below threshold, the sentinel is throttled
   to shadow-only: delivery disposition `throttled_sentinel`, no Today card,
   no case/task, queued in backlog. `ProactivePipeline.feedback(...)`
   delegates to the existing push feedback path and records per-sentinel
   accept/dismiss/snooze/correct telemetry without altering golden metrics.

## Tests

`evals/phase5/test_p5_19_sentinels.py` (11 tests, synthetic only, offline):
- all 10 sentinels emit nothing on quiet/clean synthetic data and registry
  registers exactly the 10 sentinel IDs;
- each new sentinel emits the expected signal with source refs,
  `why_seeing_this`, priority features and deterministic repeatability;
- wellbeing is human-led/advisory only, suppresses D4/unauthorised-role
  detail, never emits diagnosis/risk/clinical fields, and creates no
  approval/auto-action;
- compliance missing policy source / missing clause emits caveat/refusal and
  never cites invented clause text; valid source cites fixture revision/clause;
- data health stale/failed/mapping/missing-field signals carry claims-blocked
  caveats and the claim caveat helper reports them;
- priority formula/buckets, noise budget suppression, dedupe, quiet hours,
  push budget/digest, backlog recording and no silent drops;
- feedback accept/dismiss/snooze/correct updates per-sentinel telemetry;
- golden labelled 10-sentinel precision/recall >= 0.8 passes and below
  threshold throttles to shadow-only;
- full 10-sentinel pipeline reaches Today cards and case-loop
  cases/tasks/handoffs with owner/SLA/follow-up, no approvals or direct side
  effects, dataset unchanged, SLA escalation audited;
- tenant isolation for signals, Today and cases plus cross-tenant run/feedback
  denial.

Exact bounded command:
`timeout 120 python3 -m pytest evals/phase5/test_p5_19_sentinels.py -q`
Result: `11 passed`.

## Boundaries and deferred limits

- No persistence/Postgres wiring is added here (in-memory contracts only);
  persistence of signals/cases/tasks reuses future repository work in P5.4/P5.5.
- Scenario inputs are synthetic markers until real connectors/data-health
  pipelines populate equivalent records (P5.20–P5.24).
- Policy content remains fixture-driven (`dataset.policy_fixtures`); no real
  policy clauses or policy pack content are embedded.
- Family anti-fatigue is exercised via the shared existing push policy
  contract; new sentinels do not invent external family contact actions.
- `SentinelSignal` has no dedupe-key field upstream; the pipeline derives and
  stores a deterministic dedupe key without changing the engine contract.
- No new config keys, env names, dependencies or schema migrations.
