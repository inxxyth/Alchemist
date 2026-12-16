# Phase 1 evidence — Foundation (synthetic scope complete)

Started 2026-12-16 on branch `phase-1-foundation` after Phase 0 closure.
Synthetic and sandbox data only; no real student/staff PII, no secrets, no
legacy route changes, no destructive migrations, no new third-party dependency.

## Summary

| Package | Deliverable | Commit |
|---|---|---|
| P1.1 | Identity, role bundles, sessions, launch assertions, SCIM, service grants, additive RLS migration | `0d400b6` |
| P1.2 | Typed role × domain policy matrix, obligations, break-glass, small-cell rules | `a65af06` |
| P1.3 | Complete approval cards with content-hash binding and recipient/policy/evidence context | `150c8c5` |
| P1.4 | Per-school curfew/timezone config verification, consent/refusal/PII scrub verification | `d5b1080` |
| P1.5 | CSDM pipeline, immutable bronze history, watermarks/drift, Data Health, governed views | `e304078` |
| P1.6 | Bridge enrolment tokens, rotation/revocation, signed receipts, read-only replica checks | `50745d2` |
| P1.7 | Policy MCP HTTPS auth transport and `policy.published` event hook | `827b4ea` |
| P1.8 | Configured `SchoolRhythm` calendar and Today rhythm metadata | `7bc3ee8` |
| P1.9 | Work Queue with Gate/outbox-verified completion; deterministic DOCX/PPTX/XLSX/PDF/HTML artifacts | `ff81fe8` |
| P1.10 | Parent messaging staging through Gate/disclosure/outbox, monotonic receipt ledger, inbound triage/retention | `f72fa71` |
| P1.11 | Offline synthetic shadow proof, feature-flag defaults, golden-query citations, red-team checks | `accbd76` |

Contracts recorded in ADR 0010 (identity/SCIM), ADR 0011 (policy matrix) and
ADR 0012 (work queue, artifacts, parent comms).

## Per-package notes

### P1.1 — Tenancy, identity, SSO/SCIM
- `alan_platform/identity.py`: role bundles for blueprint roles; tenant-bound
  scopes with wildcard/cross-tenant rejection; opaque session tokens with only
  SHA-256 hashes stored; MFA-required sessions; TTL expiry; explicit and
  actor-wide revocation; signed HMAC launch assertions with nonce replay
  protection; IT-Admin-only tenant-scoped idempotent SCIM provisioning whose
  role changes/deactivation revoke sessions; service grants bounded to owner
  role/tenant, time-boxed and recertifiable.
- `data/migrations/0001_ent_identity_tenancy.sql`: additive `ent_*` tables,
  tenant keys, guarded RLS policies using `app.group_id` / `app.school_id`.
- Tests: `evals/phase1/test_identity_tenancy.py` (9).

### P1.2 — Policy-as-code matrix + obligations
- `alan_platform/policy.py`: exhaustive 15-role × 12-domain matrix, aliases for
  extra identity bundles, typed obligations (masks, D4 encryption, audit,
  aggregate/small-cell suppression threshold 5, cohort scope, pseudonymise,
  draft-only, approval-required, break-glass), `M*` detail gated on active
  break-glass, cross-tenant denial, non-read actions deny + `require_approval`.
- Tests: `evals/phase1/test_policy_matrix.py` (8).

### P1.3 — Gate hardening / approval cards
- `gate/cards.py`: complete review card with action type/class, autonomy,
  destination, payload, recipients with role/relationship, evidence links,
  metric definitions, policy checks, recommendation, risk notes, expiry and
  required approvers; fails closed on content-hash mismatch.
- Tests: `evals/phase1/test_gate_cards.py` (3).

### P1.4 — Refusal, PII, curfew, consent
- Verified Phase 0 contracts with Phase 1-specific tests
  (`evals/phase1/test_disclosure_config.py`, 3): per-school curfew/timezone
  (Dubai 20:00–07:00 vs London 18:00–06:00), audited staff-only
  `URGENT_COMPLIANCE` bypass, channel-specific consent, PII scrub before
  external model transport (audit `pii.redacted`), Arabic-ready refusal key
  structure with clean fallback and never-bare messages.

### P1.5 — CSDM pipeline, Data Health, governed views
- `data/pipeline/pipeline.py`: IT-Admin source registration, idempotent
  watermarked ingestion, immutable bronze batch history for every attempt,
  freshness as age since last content change, schema-drift claim blocking,
  `DataHealth` scoring/reasons/remediation.
- `data/csdm/governed.py`: governed views apply policy masks,
  pseudonymisation, small-cell suppression, break-glass detail handling and
  cross-tenant denials.
- Tests: `evals/phase1/test_data_pipeline.py` (5).

### P1.6 — Connector fabric / Alan Bridge prototype
- `connectors/bridge/enrolment.py`: scoped hashed enrolment tokens with expiry,
  key rotation/revocation, IT-Admin tenant isolation, HMAC-SHA256 signed sync
  receipts with tamper/tenant verification; read-only replica adapter checks.
- Tests: `evals/phase1/test_bridge_enrolment.py` (3).

### P1.7 — Live Policy MCP client + audit cache
- `domain_engines/knowledge/policy_mcp.py`: HTTPS-only `PolicyHttpTransport`
  with injected `token_provider` (never logged/stored), `PolicyAuthError`, and
  `policy.published` hook firing only on new revision/content hash with previous
  snapshot id.
- Tests: `evals/phase1/test_policy_mcp_live.py` (2).

### P1.8 — Today v1 + SchoolRhythm
- `domain_engines/proactive/rhythm.py`: local-timezone conversion, configurable
  school days/term/holidays, inclusive `school_days_between`, validated inputs.
- `domain_engines/proactive/today.py`: Today exposes `school_day`, `local_date`
  and plain-English `rhythm_note` (next school day when closed) and rejects
  cross-tenant rhythm use.
- Tests: `evals/phase1/test_school_rhythm.py` (2).

### P1.9 — Ask & Work / Work Queue / Artifacts
- `agent_core/work_queue.py`: tenant-scoped work items with owner, status, due
  date, source, evidence refs, approvals link, handoff and append-only decision
  log; completion requires approved Gate approval + succeeded outbox record and
  is audited; failed/dead-lettered outbox cannot complete; external/parent
  identities denied.
- `domain_engines/investigation/artifacts.py`: deterministic stdlib DOCX, PPTX,
  XLSX, PDF, HTML exports with branding, bilingual content, provenance footer,
  SHA-256 checksum and fail-closed validation.
- Tests: `evals/phase1/test_work_queue_artifacts.py` (4).
- Existing Phase 0 Ask/Work workspace (`agent_core/workspace.py`,
  `web/src/enterprise/ask-work/`) reused; dedicated work-queue UI screen is
  recorded as an open UI item below.

### P1.10 — Parent communications v1
- `domain_engines/comms/parent_messaging.py`: staff-only staging through policy
  ACL + `DisclosureService` + Gate; blocked requests create zero approvals and
  receipts; outbox-only `ParentMessageHandler`; monotonic `ReceiptLedger`;
  retryable failures audited, exhausted retries dead-lettered/audited; inbound
  replies scrubbed, triaged to staff roles and retention-purged with audit;
  parents denied staff workspace.
- Tests: `evals/phase1/test_parent_comms.py` (4).

### P1.11 — Offline deterministic mode + synthetic shadow proof
- `evals/phase1/test_phase1_offline_shadow.py` (3):
  - full synthetic shadow flow under blocked sockets/urllib:
    HMAC launch → session → actor; feature flags default off; pipeline ingest
    with visible freshness; disclosure + Gate + approval + outbox + monotonic
    receipts; Today + rhythm + pending approval card; work-queue completion
    verified against approval/outbox; deterministic bilingual artifact;
    Policy MCP cache/fake transport + `policy.published`; offline Ask/Work
    justified refusals; workspace citations; offline model gateway scrub with
    zero transport calls; audit trail completeness;
  - golden metric queries 100% evidence citation and undefined metric refusal;
  - red-team checks: cross-tenant metric/approval/receipt/workspace/work-queue/
    Today/disclosure denials, teacher finance/cross-tenant ACL denials, parent
    workspace denial, audit `tenant.cross_denied` rows, no raw PII in audit.

## Exit gate checklist

- [x] 100% evidence citation on golden queries; no fabricated numeric/policy
  claims in evals (P1.11 golden queries; P0 grounding/refusal tests).
- [x] Zero tenant/ACL leaks in Phase 1 red-team and matrix tests (P1.2, P1.5,
  P1.11; plus Phase 0 security/offline suites).
- [x] Data freshness visible; schema drift blocks claims (P1.5, P1.11).
- [x] Offline regression passes every release gate (`MSOE_LLM_EXTERNAL=off`
  full Phase 0+1 run below).
- [x] Live-model mode keeps `:free` defaults/fallback and PII scrub assertions
  (Phase 0 `test_model_gateway_offline.py` + P1.4 scrub test).
- [x] Phase evidence file written with commands/results, open items, rollback
  ref.

## Tests run (exact commands → result)

- `python3 -m pytest evals/phase1 -q` → `46 passed`.
- `python3 -m pytest evals/phase0 evals/phase1 -q` → `139 passed in 2.28s`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 -q` →
  `139 passed in 2.71s`.
- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → 31 files / 312 tests passed.
- `cd web && npm run build` → succeeded.
- `git diff --check` → exit 0.

## Open items / external gates

- Real OIDC/SAML provider adapters (Entra ID, Google Workspace, Okta/Keycloak)
  await owner-approved configuration/secret names; live provider tests are out
  of scope for synthetic CI.
- Persistent Postgres adapters and applying
  `data/migrations/0001_ent_identity_tenancy.sql` to a Phase 1 database with RLS
  session settings await DB/environment setup; no legacy DB touched.
- API auth middleware and `/api/enterprise/v1/*` production route wiring for the
  Phase 1 contracts remain behind feature flags and need owner approval per
  ADR 0002/0009.
- Live certified SIS connectors (iSAMS/Microsoft 365/Google Workspace plus one
  of ManageBac/PowerSchool), the deployed Bridge container/TLS/mTLS service,
  real Policy MCP credentials/source permissions, and real pilot shadow data
  remain external gates; synthetic equivalents pass.
- Live parent provider transports (Gmail/Outlook/WhatsApp Business Cloud API)
  and webhook endpoints remain external; the synthetic outbox handler and
  transport port are in place.
- Arabic refusal translations are keyed/ready but English copy is the only
  authored locale in Phase 1 (Arabic copy follows in the Arabic phase).
- Dedicated `web/src/enterprise/queue/` UI screen is not added in this backend
  slice; existing Phase 0 Today/Ask-Work/Approvals UI remains unchanged.

## Rollback / branch

- Branch: `phase-1-foundation`
- Phase 0 closure commit: `18f230f`
- Phase 1 commits: `0d400b6` → `a65af06` → `150c8c5` → `e304078` →
  `50745d2` → `827b4ea` → `7bc3ee8` → `d5b1080` → `ff81fe8` → `f72fa71` →
  `accbd76`; this evidence/ADR update follows as the final docs commit.
- Nothing pushed to origin.
