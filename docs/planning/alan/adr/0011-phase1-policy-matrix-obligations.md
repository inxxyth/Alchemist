# ADR 0011 — Phase 1 typed policy matrix and obligations

- Status: accepted (Phase 1 P1.2 start)
- Date: 2026-12-16

## Decision
- `alan_platform/policy.py` is the typed, deterministic policy-as-code module for
  the blueprint role x domain matrix (Principal, Deputy/Academic, Head of Year,
  Teacher, Attendance Officer, Registrar, Admissions, Counselor, Nurse, SENCO,
  Finance/Bursar, HR/Operations, IT Admin, Group Director, Auditor/Inspector),
  with identity role aliases mapped onto matrix rows.
- `evaluate_access(actor, domain, action="read", ...)` returns an immutable
  `PolicyDecision` with allow/deny, normalized level, reason and typed
  obligations:
  - field masks for masked roles (D3 identity fields; D4 clinical/safeguarding
    fields), field encryption for D4 domains, audit for D3/D4 reads;
  - aggregate-only with small-cell suppression threshold default `5`;
  - cohort scope, pseudonymised sample, draft-only, approval-required workflow
    obligations for communications/config;
  - cross-tenant resource IDs denied and flagged for audit;
  - any non-read action denied with a `require_approval` obligation (no direct
    writes; actions must go through the approval Gate).
- Break-glass detail access is only available for `M*` cells with an active
  `BreakGlassGrant` (reason, MFA, DPO notified, time-boxed); valid grants produce
  break-glass audit + DPO notification obligations. Principal sees flags and
  aggregate trends by default.
- Multi-role actors receive the strongest assigned matrix cell; obligations are
  deduplicated and immutable.

## Follow-ups
P1.2 remaining slices: governed views / field mask application, data-layer RLS
integration, exhaustive role x resource x action CI fixtures, and OPA/Cedar
decision only if required later (no new dependency now).
