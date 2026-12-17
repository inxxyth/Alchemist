# ADR 0013 — Phase 2 intelligence compounding contracts

- **Status:** accepted (synthetic Phase 2)
- **Date:** 2026-12-17
- **Context:** Phase 2 makes Alan proactive, investigative, memory-backed and
  skill-compounding while preserving every Phase 0/1 invariant (Gate, outbox,
  audit, tenancy, PII, curfew, evidence-or-refusal, offline fallback, additive
  DDL). No new dependency or config key is introduced.

## Decisions

1. **Proactive engine (`domain_engines/proactive/engine.py`)**
   - `SchoolCalendarConfig` is tenant-configurable and includes terms, week
     pattern, exam/report/parent/fee/re-enrollment/admissions/inspection/
     Ramadan-short-day/holiday/policy-review windows; `SchoolRhythm` remains the
     Phase 1 base calendar.
   - Sentinels are read-only, emit `SentinelSignal` objects with bounded scoring
     factors, `why_seeing_this`, source ids, small-cell-safe aggregates and no
     raw D4/clinical details. Scoring is
     `(Impact × Urgency × RoleRelevance × Confidence × Actionability) ÷ (Effort + NoiseRisk)`.
   - `SignalPushService` records a disposition for every signal (`pushed`,
     `partial_digest`, `digest_bundled`, `held_quiet_hours`,
     `family_anti_fatigue`, `snoozed`, `throttled_sentinel`); quiet hours are
     20:00–07:00 in the school timezone with explicit audited urgent bypass;
     precision/recall evaluation throttles low-quality sentinels to shadow.
   - `CaseLoopService` enforces ordered transitions; approval execution requires
     an APPROVED Gate approval and SUCCEEDED outbox record; every case has a
     thread id and owner; SLA sweep escalates audited; learning emits proposals.

2. **Investigation v1 (`domain_engines/investigation/v1.py`)**
   - Reuses the Phase 0 artifact schema; adds clinic/finance/admissions topics
     and patterns trend/change-point, driver decomposition, cohort/control,
     exception list, forecast, funnel and root-cause case file.
   - Deterministic statistics (Wilson interval, mean CI, change point, OLS
     forecast), DQ-first refusals, small-cell suppression, stigmatising-label
     rejection, persisted schema-versioned records with replay hashes and
     follow-up subscriptions; actions stage only via the Gate.

3. **Memory / KG v1 (`domain_engines/memory/`)**
   - Five stores; student facts rejected; derived metric views recomputed on
     read with citations/as-of; memory is never evidence.
   - Retrieval and vector search apply ACL/effective-date/owner filters before
     context assembly; injection/invisible Unicode is quarantined; conflicts are
     flagged and resolved by source precedence; low-risk staff preferences only
     auto-save, all other writes need approved `memory_write` Gate approval.
   - Graph nodes/edges require source refs, reject free-text/PII properties,
     enforce stricter clinic/safeguarding roles, support temporal filtering and
     policy snapshot ingestion. Forgetting covers TTL/staff reset/snapshots and
     right-to-erasure receipts across stores/vector/sessions/graph.
   - Learning only from verified outcomes with human promotion and rollback.

4. **Skills (`domain_engines/skills/engine.py`, `p0.py`)**
   - Package layout includes `skill.yaml`, `SKILL.md`, `queries/`, `checks/`,
     `templates/`, `evals/`, `references/` and optional sandboxed `tools/`.
   - Lifecycle advances one step at a time; shadow/active require valid evals
     and clean security/PII scan; group-scoped/two-key packages require a second
     distinct named human; versions have diff summaries and one-click rollback;
     protected core skills cannot be edited/deprecated/archived; curator reports
     usage/staleness/duplicates and archives stale non-protected/pinned/unlocked
     skills.
   - `/create skill` creates draft only from verified thread context; the
     promotion ladder is chat → create_skill → draft_skill → local_automation →
     cloud_automation with declared limits/quiet hours/failure alerts/dry-run
     and no autonomy-ceiling raise or Gate bypass; local/cloud reuse the existing
     orientation paths (no new scheduler).

5. **Approvals expansion (`gate/channels.py`, `gate/standing_rules.py`)**
   - Mobile web/Teams/WhatsApp channels share `ApprovalService`, bind decisions
     to the content hash, support HMAC-signed time-boxed replay-protected
     callbacks, L5 dual control, audited decision logs; notification priority
     and quiet hours never change approval state.
   - Standing rules are principal/IT-admin managed, internal reversible only,
     exact action/destination scoped, time-bound (≤90 days), daily rate-limited,
     revocable and audited; external/record-write/high-stakes/admin actions are
     always denied.

6. **Eval harness / observability / ROI (`alan_platform/evaluation.py`,
   `observability.py`, `roi.py`)**
   - Harness records golden scenarios (exact synthetic truth, 100% evidence
     citation, zero fabricated claims), matrix checks, nine red-team vectors and
     regression fixtures per open finding.
   - Observability provides tenant-scoped Work Traces, cost/latency, connector
     health/freshness, error budgets, approval latency, sentinel precision and
     admin dashboard; ROI ledger rejects nonzero unapproved writes and produces
     monthly ROI & Trust reports.

7. **Bilingual AR/EN (`agent_core/refusal.py`, `alan_platform/i18n.py`,
   `web/src/enterprise/i18n/`)**
   - Arabic translations for all refusal codes and localized missing/next-step
     labels; English remains default; unknown locales fall back to English.
   - Arabic parent templates, bilingual policy citation display, GST date
     formatting, RTL-safe truncation and additive React RTL notice component;
     machine codes stay in attributes/trace only.

8. **Shadow → L3 promotion (`alan_platform/promotion.py`)**
   - Thresholds cover shadow precision/recall/accuracy/noise/citation and ROI
     acceptance/follow-up outcomes, with zero unapproved writes and named-human
     Gate approval (`promotion_to_l3`). Trust score is advisory; rollback returns
     to shadow audited. Pilot scorecard reports measured synthetic metrics and
     marks commercial criteria owner-reported.

## Consequences

- All Phase 2 services remain synthetic/in-memory adapters; persistent Postgres
  adapters, production API route wiring, real provider webhooks/transports and
  native Arabic content review remain external gates.
- Phase 0/1 contracts stay compatible; the only changed existing test is the
  Phase 1 Arabic-already-ready expectation, now updated because P2.7 wires
  Arabic copy.
