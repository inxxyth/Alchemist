# Phase 3 evidence — Enterprise readiness (synthetic scope complete)

Started 2026-12-17 on branch `phase-1-foundation` after Phase 2 closure.
Synthetic and sandbox data only; no real student/staff/parent PII, no secrets,
no destructive migrations, no new third-party dependency, no new config keys.
All Phase 3 backend contracts run offline with `MSOE_LLM_EXTERNAL=off`.

## Summary

| Package | Deliverable | Commit |
|---|---|---|
| P3.1 | Group console + multi-school tenancy: tenant-scoped per-school rhythm/curfew/locale/retention/budget configuration, time-boxed revocable delegated administration, MFA group-scoped SSO school selection, aggregate-only benchmarks with threshold-5 small-cell and complementary suppression | `fa12b92` |
| P3.2 | Connector SDK (mapping DSL + DQ checks, bounded-retry HTTP client with secret redaction, fake transport/server, contract harness), signed packages + supply-chain scanner + certifier, Schema Discovery Agent (read-only connect → masked introspection → PII/quality/key/join classification → mapping proposals with confidence/questions → read-only canonical view/DQ → data-owner Gate approval → shadow sync/reconciliation → publish → drift pause/change request/re-verify) | `6507bf6` |
| P3.3 | Deployment profiles (cloud/private-cloud/on-prem validated by same code), tenant-scoped BYOK envelope encryption with versioning/rotation/tamper detection, Bridge hardening policy (outbound-only, read-only role, local encryption, ≤24h retention) and encrypted ephemeral buffer | `572bc58` |
| P3.4 | Security/compliance pack (DPIA template, DPA/subprocessor list, incident response and breach notification runbooks, honest `not_certified` readiness checklist), red-team/vulnerability finding register with owner risk acceptance, encrypted backup + restore drill RPO/RTO checks, retention policies/TTL purge, dual-control Gate deletion with receipt, chain-verified incremental SIEM audit export | `b16aa62` |
| P3.5 | Tenant controls (budgets, sliding-window rate limits, feature flags, audited kill switch) and admin console live projections (access matrix, standing rules, data health, retention, usage/cost/ROI, billing surface, audit/outbox, break-glass, applied changes) with ADMIN L5 dual-approval Gate-gated writes and secret-field rejection | `0ded19d` |
| P3.6 | Coordination graph (staff, roles, departments, reporting lines, committees, working hours, routing), task creation/handoff with context+evidence+SLA, waiting-on view, automatic SLA escalation, no-orphan report, advisory-only workload view, time-boxed revocable delegation, commitment tracker, append-only decision log, hash-deduplicated shared briefs, family anti-fatigue cross-staff view, periodic service-identity review | `0a5b6a0` |
| P3.7 | Scale targets validation, deterministic load-test simulation, circuit breaker (closed/open/half-open probe), bounded backpressure queue with retry and visible dead letters, SLA monitor, support metrics and operational runbooks | `776cf5c` |
| P3.8 | Deferred UI surfacing of Phase 2 capabilities (explicitly recorded in execution plan; **not wired** in this slice) | — |

Contracts recorded in
`docs/planning/alan/adr/0014-phase3-enterprise-readiness-contracts.md`.

## Per-package notes

### P3.1 — Group console + multi-school tenancy
- `alan_platform/group_console.py`:
  - `SchoolConfig` and `GroupConsoleService`: per-school rhythm, curfew, locale
    (`en`/`ar`), retention days, monthly budget and push budget; cross-group
    and cross-school attempts fail closed; principals configure/read only their
    own school; group directors use registered schools with explicit
    delegation permissions; delegations expire and are revocable with audit.
  - `GroupBenchmarkService`: aggregate-only cross-school metrics; cells below
    threshold 5 suppressed; when one cell is suppressed the smallest visible
    cell is complementary-suppressed; group total withheld when it would reveal
    a single suppressed cell; directors drill only into assigned schools.
  - `GroupSsoService`: requires MFA-verified group-scoped assertion and active
    assignment before selecting another school.
- Tests: `evals/phase3/test_group_console.py` (3).

### P3.2 — Connector SDK, Schema Discovery, certification
- `connectors/sdk/mapping.py`: `FieldMapping`, `MappingSpec` with transforms,
  PII-class mask option, DQ checks (`required`, `unique`, `non_negative`) and
  read-only canonical view.
- `connectors/sdk/http_client.py`: `UrllibTransport` with mandatory timeout,
  `SdkHttpClient` with retry/backoff for 429/5xx, rejected absolute URLs and
  secret-header redaction; pagination loop guard.
- `connectors/sdk/testkit.py`: `FakeTransport`, `FakeConnectorServer`,
  `contract_report` verifying manifest eligibility, health, reads, fail-closed
  write and mapping DQ.
- `connectors/sdk/signing.py`: `PackageSigner` HMAC-signed packages,
  `SupplyChainScanner` (forbidden automation, dangerous calls, secret literals,
  email/phone PII, write scopes), `ConnectorCertifier` requiring valid
  signature + clean scan + passing contract tests.
- `connectors/discovery/agent.py`: `SchemaDiscoveryAgent`. Read-only scopes and
  env-name credential references only; masked sample rows; classification of
  PII/sensitivity/quality/candidate keys/joins; proposals with confidence and
  human questions; read-only view; Gate `schema_discovery_approval`; shadow
  sync reconciliation; publish only with approved version/fingerprint and
  reconciled report; schema drift opens a change request and pauses claims
  until a new approved version is published.
- Tests: `evals/phase3/test_connector_sdk.py` (4).

### P3.3 — Deployment profile, BYOK, Bridge hardening
- `alan_platform/deployment.py`: `DeploymentProfile` and `DeploymentConfig`
  validation for cloud/private-cloud/on-prem; private/on-prem require
  in-tenant control plane and no inbound ports; on-prem requires BYOK;
  `SyntheticKms` and `ByokKeyManager` with tenant-scoped wrapped envelopes,
  rotation, cross-tenant denial, tamper detection and secret-free audit/repr.
- `connectors/bridge/hardening.py`: `validate_bridge_hardening` (read-only DB
  role, local encryption, ≤24h retention, signed receipts, TLS verification,
  outbound-only, no inbound ports) and `BridgeLocalBuffer` encrypted ephemeral
  store with TTL purge.
- Tests: `evals/phase3/test_deployment_byok_bridge.py` (3).

### P3.4 — Security/compliance pack, DR, retention, export
- `alan_platform/compliance.py`: `compliance_pack`, `build_dpia_pack`,
  `subprocessor_list`, `incident_response_runbook`,
  `breach_notification_runbook`, `readiness_checklist` (explicit
  `not_certified` / external pending); `SecurityProgramme` findings with
  remediation or owner risk-acceptance expiry; `DrDrillService` encrypted
  backup digest and restore drill against RPO 15min/RTO 4h; `RetentionService`
  policies, TTL purge and dual-control L5 high-stakes Gate deletion with
  deletion receipt; `AuditExportService` chain-verified tenant NDJSON export
  with incremental cursor.
- Tests: `evals/phase3/test_compliance_pack.py` (4).

### P3.5 — Admin console + tenant controls
- `alan_platform/tenant_controls.py`: per-tenant monthly budget, sliding-window
  rate limit, feature flags from existing names, audited kill switch; kill
  switch and limits fail closed with typed errors.
- `alan_platform/admin_console.py`: tenant-scoped live `overview` combining
  policy matrix, standing rules, connector health/error budgets, retention,
  traces/ROI, synthetic billing surface, audit/outbox views, break-glass log,
  flags/kill switch, tenant limits and applied changes; `stage_change` uses
  ADMIN L5 dual control through the Gate, rejects secret-like payload keys,
  and `apply_change` requires two distinct approvers.
- Tests: `evals/phase3/test_admin_console_controls.py` (3).

### P3.6 — Coordination graph + Work Queue depth
- `domain_engines/coordination/graph.py`: `OrgGraphService` staff/reporting
  lines/committees/working hours/routing; `CoordinationService` tasks and
  handoffs with required evidence/context, waiting-on view, automatic SLA
  escalation to manager, no-orphan report and advisory-only workload counts;
  `DelegationService` time-boxed (≤30 days) audited/revocable delegation;
  `CommitmentTracker`, append-only `DecisionLog`, hash-deduplicated
  `RollingBriefService`, `FamilyAntiFatigueService` and
  `ServiceIdentityReviewService`.
- Tests: `evals/phase3/test_coordination_graph.py` (3).

### P3.7 — Scale, SLA, DR, supportability
- `alan_platform/resilience.py`: `CapacityTargets` (1–10k students, 50–500
  staff, 10k–500k documents, 1k–100k events/day, p95 targets, 99.9% SLA, RPO
  15min, RTO 4h), deterministic `run_load_test` simulation, `CircuitBreaker`,
  `BackpressureQueue` (retry + visible dead letters), `SlaMonitor`,
  `SupportMetricsService`, `operational_runbooks`.
- Tests: `evals/phase3/test_resilience_scale.py` (3).

### P3.8 — Deferred UI surfacing of Phase 2 capabilities
- The execution plan records an explicit future work package covering
  sentinel-driven Today, proactive case cards and extra investigation topics,
  standing rules/channels and bilingual notices, observability/ROI/pilot
  scorecard and admin console views.
- This Phase 3 slice intentionally does **not** wire the preview front end;
  `/enterprise-review.html` remains as before (live skills only from Phase 2).
  Front-end wiring remains a separate owner-scheduled step.

## Verification

- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 -q`
  → `191 passed`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 -q`
  → `191 passed`.
- Web unchanged in Phase 3: prior `npx tsc --noEmit`, `npm test -- --run` and
  `npm run build` remained green at `a278ed2`.

## Deferred external / owner gates

- Live OIDC/SAML adapters, persistent Postgres/RLS application, production
  `/api/enterprise/v1/*` route wiring, certified production SIS connectors,
  Bridge deployment, real Policy MCP credentials and live transports remain
  external gates from Phases 1–2.
- Real cloud KMS/HSM, SIEM integration, independent pen test and ISO 27001 /
  SOC 2 assessment are not performed here; evidence explicitly reports
  `not_certified`.
- Commercial Phase 3 exit criteria remain owner-reported and are not fabricated
  by coding agents.
- No real school data or pilot shadow deployment until the
  adult/guardian/legal/DPA/security gate is signed.

## Rollback

- Branch: `phase-1-foundation`
- Phase 3 commits: `fa12b92` → `6507bf6` → `572bc58` → `b16aa62` → `0ded19d`
  → `0a5b6a0` → `776cf5c` → docs commit (this file).
- Rollback before release: revert the Phase 3 commits; Phase 0–2 state at
  `a278ed2` remains intact.
