# ADR 0014 — Phase 3 enterprise-readiness contracts (synthetic scope)

- Status: accepted for synthetic/sandbox scope
- Date: 2026-12-17
- Branch: `phase-1-foundation`

## Context

Phase 3 makes the platform operable for school groups and enterprise buyers
without weakening the Gate, tenant isolation, PII or offline contracts. All
work in this phase is synthetic-contract code and tests; live connectors, real
customer data, production deployment and independent certification remain
external gates.

## Decisions

1. **Group tenancy is additive and aggregate-only.** `GroupConsoleService`
   keeps per-school configuration keyed by `(group_id, school_id)`. Delegation
   is explicit, permission-bounded, time-boxed (max 90 days), revocable and
   audited. `GroupBenchmarkService` is aggregate-only and suppresses cells
   under the default threshold 5, adding complementary suppression when a
   single small cell would otherwise be recoverable. `GroupSsoService` selects
   a school only from group-scoped MFA-verified assertions and active
   assignment.
2. **Connector SDK is read-only by contract.** The SDK exposes a manifest,
   mapping DSL with DQ checks, bounded-retry HTTP client (timeouts, backoff,
   redacted secrets), in-memory fake transport/server, HMAC-signed packages,
   deterministic supply-chain scanner and a contract-test helper. Connector
   writes only fail closed through the Gate path.
3. **Schema Discovery is a staged workflow with human approval.** Discovery
   connects read-only with least-privilege scopes and env-name credential
   references; samples are masked by PII class; mappings carry confidence and
   human questions; approval is a Gate `schema_discovery_approval`; publish
   requires an approved content-hash-bound payload plus a reconciled shadow
   sync; schema drift opens a change request and pauses claims until a new
   version is approved and published.
4. **Deployment profiles share code; BYOK/Bridge hardening are contracts.**
   Cloud, private-cloud and on-prem profiles are validated with the same
   function. Private/on-prem require control plane in the tenant's tenancy and
   no inbound ports. BYOK envelope encryption is tenant-scoped, versioned,
   rotatable and tamper-evident; the synthetic KMS adapter is not a production
   HSM. Bridge hardening requires read-only DB roles, local encryption, ≤24h
   disk retention, signed receipts, TLS verification and outbound-only
   operation.
5. **Compliance evidence never claims certification.** The compliance pack
   labels DPIA/DPA/subprocessor entries and runbooks as synthetic templates
   requiring DPO/legal review; readiness evidence explicitly reports
   `not_certified` and `external_pending` for independent pen test and ISO/SOC
   audits. Deletion is dual-control L5 high-stakes through the Gate and issues
   a deletion receipt without storing the raw subject reference.
6. **Admin writes use the Gate; reads are live projections.** The admin
   console combines policy matrix, standing rules, connector health, retention
   policies, traces/ROI, audit/outbox views, break-glass and tenant controls.
   All admin mutations (`role_assignment`, `connector_change`,
   `school_config`, `retention_policy`, `feature_flag`, `kill_switch`) are
   staged as `admin_change` ADMIN L5 actions requiring two distinct approvers
   before application. Secrets are rejected in payloads.
7. **Coordination is advisory, not surveillance.** Org graph routing uses
   roles, departments, reporting lines and working hours. Tasks always carry
   an owner, evidence and SLA; overdue SLAs escalate automatically. Workload
   views are explicitly advisory-only and never for performance monitoring.
   Delegation is time-boxed (max 30 days), audited and revocable. Decision log
   is append-only. Shared briefs deduplicate by content hash across staff.
   Family anti-fatigue counts messages across staff per family/day.
8. **Scale targets are validated deterministically.** `CapacityTargets`
   validates the blueprint ranges (1–10k students, 50–500 staff, 10k–500k
   documents, 1k–100k events/day, p95 <15s simple / <120s deep, 99.9% pilot SLA,
   RPO ≤15min, RTO ≤4h). Load simulation is explicitly synthetic planning
   evidence, not a production benchmark. Backpressure queues never silently
   drop: retry then dead-letter; circuit breakers fail closed and allow one
   half-open probe; tenant rate/budget limits and kill switch fail closed.

## Consequences

- Phase 3 backend/contract slice is testable offline with no new third-party
  dependency, config key, schema drop or network access.
- Front-end surfacing of Phase 2 (sentinels-driven Today, proactive case
  cards, extra investigation topics, channels/standing rules, observability/ROI
  /pilot scorecard, bilingual notices) and admin/coordination UI remain an
  explicit deferred work package (P3.8 in the execution plan), not wired in
  this slice.
- Production connectors (ManageBac/Faria, Veracross, Engage, Classera,
  Canvas/Moodle as demand dictates), real cloud KMS/HSM, SIEM integration,
  independent pen test and ISO/SOC audit remain owner/external gates.
