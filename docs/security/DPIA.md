# Data Protection Impact Assessment (DPIA) template

Status: **template — not executed** (owner/legal gate E1). Complete with UAE
counsel and the school's DPO before any real school pilot or real data.

## 1. Processing summary

- Controller: the school / education group.
- Processor: Alchemist/Alan operator (entity and contract pending E1).
- Purpose: school operations assistance (attendance, clinic, grading,
  communications) with named-human approval for every write/send.
- Data subjects: students, guardians, staff (synthetic data only today).

## 2. Data map (verify before real data)

| Domain | Data classes | Source | Purpose | Retention | Notes |
|---|---|---|---|---|---|
| Roster/SIS | D1–D3 | SIS connector/Bridge | Read-only operational context | School policy | No real data yet |
| Attendance | D1–D2 | SIS/attendance routes | Follow-up evidence and proposed actions | School policy (default policy configurable) | Human-approved updates only |
| Clinic | D3–D4 | Clinic routes/forms | Closed episodes, medication safety gates | School policy | Consent/allergy hard gate |
| Grading | D2–D3 | Grading routes | Moderation/publish proposals | School policy | Two-key publish |
| Comms | D3 | Family inbox/channel adapters | Approved parent messages | Ledger + TTL policy | PII scrub + curfew |
| Memory/KG | D1–D3 (no student facts) | Policy/verified outcomes/staff preferences | Grounded retrieval | TTL + erasure receipts | Student memorisation blocked |
| Telemetry/logs | D0–D1 | API/worker observability | Security/operations | Configurable | Redacted logs |

## 3. Necessity and proportionality

- Data minimisation: fields are masked, PII scrubbed before prompts/logs/sends.
- Purpose limitation: read/explain/propose; all writes go through the Gate.
- Residency: GCC residency profiles and local inference contract exist; real
  cloud/GPU provisioning and DPA updates remain E5/E9.
- Automated decisions: analytics/early-warning are advisory only; no automated
  decision or auto-send is enabled.

## 4. Risk register (initial)

| Risk | Likelihood | Impact | Mitigation | Residual |
|---|---|---|---|---|
| Cross-tenant leak | Low (RLS/tests) | High | tenant_cursor RLS, explicit tenant predicates, ACL tests | Verify in pilot + pen test |
| PII in logs/prompts/sends | Low (scrub tests) | High | `alan_platform.pii`, prompt scrub, disclosure, curfew | Native review |
| Unapproved write/send | Low (Gate tests) | High | Gate + outbox + no write tools + audit chain | External audit |
| Bridge/local node compromise | Medium (unprovisioned) | High | outbound-only, local encryption, TTL, signed receipts | E5/E9 |
| Policy hallucination | Low | High | immutable snapshots, citations, refusal envelope | Live Policy MCP E10 |
| Vendor/subprocessor risk | Medium | Medium | register + DPA templates; no live subprocessors contracted | E1 |

## 5. Consultation and sign-off

- DPO/guardian representative: __________________ date: __________
- School IT/security: __________________ date: __________
- UAE counsel/legal entity: __________________ date: __________ (pending E1)
- Decision: [ ] approved [ ] approved with conditions [ ] rejected
