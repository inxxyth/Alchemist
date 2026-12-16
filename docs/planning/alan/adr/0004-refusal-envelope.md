# ADR 0004 — Justified refusal envelope

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
`agent_core/refusal.py` is the single translator. Every refusal has:

```json
{
  "status": "refused",
  "code": "STALE_DATA",
  "message": "I can't give you a reliable answer ...",
  "missing": ["a fresh attendance sync ..."],
  "next_steps": ["Refresh the ... sync"],
  "audit_id": null
}
```

- The user-facing headline is `message`: plain English explaining what could not be done,
  why, what is missing and what to try next.
- `code` is a stable machine identifier carried only in trace/audit rows and UI data
  attributes (`data-refusal-code`). It never appears in `message`.
- Messages are keyed by locale (`en` now; Arabic keys are added in Phase 2 without
  changing the envelope). Unknown locales fall back to English.
- The envelope is used for missing data, stale data, missing/unavailable policy, ACL and
  tenant denial, undefined metrics, Gate blocks, offline limits, consent, curfew,
  disclosure and untrusted-instruction denials.
