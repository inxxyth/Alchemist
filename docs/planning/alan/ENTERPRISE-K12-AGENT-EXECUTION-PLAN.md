# Alan Enterprise K-12 — Phase-by-Phase Technical Execution Plan

| Field | Value |
|---|---|
| Status | Execution contract for coding agents |
| Source of truth | [`ENTERPRISE-K12-AGENT-BLUEPRINT.md`](ENTERPRISE-K12-AGENT-BLUEPRINT.md) v1.1 (founder review 2026-12-15) |
| Scope | Technical build only: platform, data, connectors, Gate, agent core, domain engines, surfaces, evals, deployment readiness |
| Out of scope | Founder/legal/commercial activities in blueprint §7 Phase 0 and §6 (interviews, pricing, contracts, entity setup, sales) |
| Baseline | Phase 0–2 enterprise build on synthetic data (legacy prototype code purged 2026-12-17); blueprint D1/§5 remains normative |
| Rule | The blueprint is normative. If this plan and the blueprint conflict, the blueprint wins; fix this plan by ADR before coding |

---

## 0. How a coding agent must use this document

1. **Read first:** `AGENTS.md`, `docs/planning/alan/README.md`, the blueprint sections referenced by the current phase, and `.claude/boundaries.json` / `.claude/validate.cmd` if present in the working tree.
2. **One work package at a time.** Execute packages in the order listed inside a phase. Do not start the next phase until its exit gate passes and the evidence file is written.
3. **Plan before editing.** Record the current package in `.claude/state/todo.md` (goal, exact files, proving tests, rollback ref). Files in that plan are the touch budget.
4. **Red → green → verify.** Write/extend the failing test first, quote the failure, make the smallest change, then run narrow → module → full gate. Never weaken, skip, retry, or loosen a test to get green.
5. **Additive only.** Additive DDL (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`), additive routes, additive packages. Never rewrite, drop, truncate, or restructure legacy code to fit this plan.
6. **No silent decisions.** Ask before adding a third-party dependency, a new config key, a new build target, a cross-layer edge, or a public API/DB schema change not already specified here.
7. **No real data until the external gate is signed.** Until the adult/entity/DPA/security gate is in place, all builds, fixtures, demos, and tests use synthetic or sandbox data only. Never put real student/parent PII or secrets in code, tests, fixtures, logs, prompts, or screenshots.
8. **Update evidence and hand off.** Each completed phase writes `docs/planning/alan/evidence/phase-<n>.md` (test commands + results, decisions, open issues, rollback ref). Do not use the legacy root `evidence/` directory for source evidence.
9. **Commit discipline.** One logical change per commit; `git diff --check` clean; never force-push, never rewrite shared history, never commit secrets or unrelated dirty-tree work. Do not commit or push unless the owner asks.

---

## 1. Phase map

This plan maps the blueprint build order (§5.6) onto the delivery roadmap (§7). The technical track can run ahead on synthetic data while commercial/legal gates are open.

| Phase | Blueprint reference | Technical outcome | Duration guide | Entry dependency |
|---|---|---|---|---|
| **0 — Contract & synthetic spike** | §5.6 steps 1–7 (thin slice); §7 Phase 0 / first 90 days | Frozen contracts + end-to-end synthetic proof of Gate, refusal, Policy MCP cache, deterministic metric, investigation artifact, Today, Ask & Work, skill draft, connector-tier interface | 1–2 weeks of coding effort (inside §7 Phase 0's 3–4 weeks) | None; synthetic data only |
| **1 — Foundation** | §5.6 steps 1–4; §7 Phase 1 (8–10 weeks) | Multi-tenant platform, SSO/SCIM, policy-as-code + RLS, hardened Gate, CSDM + metrics + Data Health, connector fabric + Bridge prototype, live Policy MCP client, Today/Ask & Work/Queue/Artifacts v1, parent comms, offline path | 8–10 weeks | Phase 0 exit; adult/entity/DPA/security gate signed **before** any pilot school real data |
| **2 — Intelligence compounding** | §5.6 steps 5–6; §7 Phase 2 (8–12 weeks) | Proactive engine + 5 sentinels, investigation engine + Canvas, memory/KG v1, skills engine + 10 P0 skills + promotion ladder, mobile/Teams/WhatsApp approvals, eval harness, AR/EN, shadow→L3 ramp | 8–12 weeks | Phase 1 exit; synthetic school fixture stable |
| **3 — Enterprise readiness** | §5.6 step 7; §7 Phase 3 (10–12 weeks) | Group console + multi-school tenancy, connector SDK/certification/Schema Discovery, private/on-prem profile + BYOK + Bridge hardening, security/compliance pack, admin console, coordination graph, SLA/DR | 10–12 weeks | Phase 2 exit; group design partner access for non-prod validation |
| **4 — Network & depth** | §7 Phase 4 (ongoing) | Skill marketplace/packs, advanced analytics, voice/transcript/ingestion, deeper parent comms, UAE-local GPU inference, GCC expansion | Ongoing | Phase 3 exit; commercial validation and procurement decisions |

**External gates that are not coding work but block production use:**

- Guardian/authorized-adult and legal/entity/DPA/PDPL setup before paid pilots, invoicing, or real student data.
- Policy MCP source access/authentication and permissions for live MoE/emirate content.
- Local UAE GPU procurement timing after pilot economics validate.
- Brand name/domain/trademark decision (use "Alan"/"Alchemist" as working names only until decided).

**Deferred provider-channel note (future work — Teams / Google Classroom / WhatsApp):**
Staff-channel webhooks for Teams, Google Classroom and WhatsApp are not wired
yet. When those providers are added, inbound staff slash commands must dispatch
through the same `agent_core.skill_commands.SkillCommandService` before any
model call: `/skills`, `/skill info <id>`, `/skill activate <id>`,
`/skill use <id> [request]`, `/<id> [request]` and `/create skill <name>`.
They inherit the same named-human activation roles, security scan + evals,
plain-English refusals, Gate staging and skill autonomy-ceiling rules; no
channel may bypass the Gate or widen skill permissions/autonomy. Add the
channel adapters only when the provider integrations and external gates are
approved.

---

## 2. Global invariants and contracts

### 2.1 Non-negotiable invariants

| ID | Invariant | Required enforcement / test |
|---|---|---|
| I1 | **No unapproved write.** Every mutation or external side effect is staged `PENDING_HUMAN_APPROVAL` and executes only through the approval endpoint + replay-safe outbox. | Gate unit/integration tests: no token → no execution; direct handler call rejected; approval content hash mismatch rejected; replay returns stored result; reject executes nothing. |
| I2 | **No direct send.** Email/Outlook/WhatsApp/portal sends go only through the approved dispatch path. Handlers never send directly. | Transport calls fail closed unless called by outbox dispatcher with a valid approval token; static/import guard on agent code. |
| I3 | **No `write` tool in `agent_core/`.** Model-facing tools are `read` or `propose` only. | Tool registry test rejects any tool declaring `write`; guardrail fires before any write handler. |
| I4 | **Evidence or justified refusal.** Missing data/policy/permission/safety block must never yield a guess or a bare machine code. | Every refusal returns natural-language reason + missing requirement + next step; machine code only in trace/audit/`data-refusal-code`; UI test rejects bare-code headlines. |
| I5 | **Tenant isolation.** Every read/write is scoped by `school_id`/`group_id` from the authenticated session; client/model-supplied IDs are rejected. | RLS + policy tests; cross-tenant negative tests; IDOR tests; tenant-scoped caches, embeddings, vectors, graph queries, FTS, backups. |
| I6 | **PII scrub, curfew, channel consent.** Outbound text is scrubbed; parent comms only via school-verified Gmail/Outlook/WhatsApp Business Cloud API approved templates; curfew 20:00–07:00 GST configurable; only audited explicit `URGENT_COMPLIANCE` bypasses; no silent channel fallback. | Deterministic PII/curfew/consent tests; no network in offline mode; bypass audit assertion. |
| I7 | **Live policy grounding only.** Policy citations come from the custom Policy MCP with source/revision/effective date and immutable cached snapshots. Never ship or fall back to a hardcoded UAE policy pack. | MCP unavailable → cached snapshot with explicit as-of + caveat, or justified refusal; scan tests fail on bundled policy content. |
| I8 | **Additive DDL only.** `CREATE TABLE IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS`; never DROP/truncate/destructive rewrite. | Migration review + idempotency test; no `DROP`/`TRUNCATE` in new migrations. |
| I9 | **Offline deterministic path.** `MSOE_LLM_EXTERNAL=off` must run core briefs, metrics, approvals, refusals, and audit with zero external network calls. | Offline regression suite with network mocked/failing; every release gate includes it. |
| I10 | **Audit everything.** Approval decisions, side effects, refusals, auth failures, PII redactions, break-glass, policy denials, memory/skill changes, connector actions. | Append-only audit/evidence tables; tests assert rows for each category; no UI "sent/done" without matching decision + outbox/audit row. |
| I11 | **OpenRouter / PII scrub / bounded spend.** Whole catalogue selectable; malformed model IDs fail before network; default and fallback `:free`; per-tenant/user/task budgets; strict PII scrubbing and/or ZDR; no model training on school data. | Gateway tests: invalid ID no network; default/fallback free; PII scrubber called before every external call; budget/loop cap kills runaway tasks; offline mode zero calls. |
| I12 | **High-stakes human decision.** Safeguarding, SEN placement, discipline, grade publication, fee escalation/exclusion, role changes, data deletion are never automated; dual control where policy requires. | Action-class policy tests: L5 requires two named approvers; forbidden automations cannot be staged as single-approval. |
| I13 | **Disclosure + action classifier outside the model.** Pre-send classifier checks sensitivity/recipients; separate classifier confirms proposed action matches request/standing rule; untrusted content cannot approve actions. | Red-team tests: untrusted email/doc/memory cannot trigger action; never-share tier blocks; recipient mismatch blocks. |
| I14 | **No production demo content.** No hardcoded Grades 8 story, synthetic numbers, example roles, canned narratives, or fixture records in production paths. | Static grep/fixture guard + tests: unknown tenant returns explicit empty state or justified refusal; generic renderer tests with multiple topics. |
| I15 | **No RPA and no production file drop.** Production connector tiers are 1 certified native, 2 universal API, 3 live read-only DB/CDC replica; file drop is pilot/testing only and isolated. | Connector registry test rejects production file-drop/RPA registration; dependency scan for browser automation packages (none allowed without approval). |

### 2.2 Repository layout decision

The blueprint target layout (§5.5) is the architectural seam. Apply these concrete decisions (the legacy prototype was purged on 2026-12-17; only the Phase 0–2 enterprise packages remain):

```text
alan_platform/          # NOT top-level `platform/` — that shadows Python's stdlib module
  tenancy.py identity.py auth.py policy.py audit.py settings.py
agent_core/             # orchestrator, planner, context builder, tool gateway, verifier,
                        # refusal engine, model gateway
domain_engines/
  proactive/            # rhythm, sentinels, priority, briefs, follow-ups
  investigation/        # hypotheses, metric plans, stats integrity, evidence packs
  skills/               # registry, studio, curator, lifecycle, promotion ladder
  memory/               # five stores, graph, retrieval, learning loop
  knowledge/            # live Policy MCP client, versioned policy cache, clauses
gate/                   # approvals, action classifier, disclosure, outbox, evidence ledger
data/
  csdm/                 # canonical schemas, mappings, DQ, semantic views, metrics registry
  pipeline/             # live read-only replica/CDC ingestion, reconciliation
connectors/             # Phase 0–2 subset: sdk/, registry/, certified/, universal/,
                        # bridge/, pilot_file/ (isolated pilot proof only)
evals/                  # golden scenarios, synthetic school generator, ACL matrix, red team
web/                    # enterprise review SPA (src/enterprise/) + preview API (scripts/)
infra/                  # deployment profiles, local inference, observability config
```

Rules:

- **Removed legacy paths:** `main.py`, `agent/`, `alan/`, legacy connector drivers and old SPA pages were purged on 2026-12-17. Do not reintroduce those names or import removed modules; keep new packages self-contained.
- **No `rpa/` package. No production `csv_drop`/file-drop path in the new registry.** Production registry contains tiers 1–3 only; `connectors/pilot_file/` stays isolated for pilot/testing and never registers for production.
- **New API namespace:** `/api/enterprise/v1/*` for product routes; the local preview harness lives in `web/scripts/enterprise_preview_api.py`. Production route wiring remains an external gate. If an existing approval/outbox/thread contract is reused, record the reuse in an ADR and prove the new contract with tests.
- **Migrations:** new files under `data/migrations/NNNN_<name>.sql`, additive only, idempotent, tenant columns on every table. Never drop or rewrite existing data.
- **New product tables** use the `ent_` prefix (e.g. `ent_approval`, `ent_outbox_action`, `ent_audit_event`, `ent_evidence_item`, `ent_policy_snapshot`) unless an existing table is deliberately reused by ADR. Every row carries `group_id` and `school_id` (nullable only for truly group-level rows with policy tests).
- **Frontend:** surfaces live under `web/src/enterprise/` with their own API client and tests; `web/enterprise-review.html` is the review entry page. Do not reintroduce the purged legacy SPA pages.

### 2.3 Shared contracts

#### Actor and tenant context

Injected server-side on every request/tool call; never accepted from request body, query, model output, or client-supplied tenant/role IDs:

```text
ActorContext {
  actor_id, actor_type (staff|service|auditor|external_recipient),
  role_ids[], group_id, school_id, scopes[],
  session_id, locale, timezone, purpose, break_glass?
}
```

- Service identities are scoped to an owner role and recertified; never broader than the owner role. No superuser agent.
- Tool gateway rejects missing scope, cross-tenant IDs, or model-supplied role/tenant changes.
- Retrieval (memory, graph, documents, FTS, vectors) is ACL-filtered **before** context assembly.

#### Justified refusal envelope

Internal response has a stable machine code and structured metadata; user-facing text is plain English/Arabic:

```json
{
  "status": "refused",
  "code": "NO_EVIDENCE",
  "message": "I can't answer that yet because the attendance sync for Grade 8 is 26 hours stale. Refresh the PowerSchool sync or ask IT to re-run it, then try again.",
  "missing": ["fresh attendance sync", "three unmarked sessions"],
  "next_steps": ["Refresh the SIS sync", "Ask the attendance officer to mark the missing sessions"],
  "audit_id": "aud_..."
}
```

- `code` is never the headline; `message` explains what could not be done, why, and what to try next.
- UI carries the machine code only in `data-refusal-code` / trace panels. `agent_core/refusal.py` is the single translator.
- Missing policy, stale data, ACL denial, undefined metric, blocked Gate action, and offline-mode limits all use this contract.

#### Evidence ledger record

```text
EvidenceItem {
  evidence_id, metric_id, metric_version, query_id, query_plan_hash,
  source_system, source_scope, as_of, row_range_or_aggregate_hash,
  access_check, calculation, value, unit, caveats[], citations[]
}
```

- Deterministic SQL/code computes counts, averages, rates, joins, deltas. The model never invents arithmetic.
- Every numeric or policy claim in an answer/investigation must cite `evidence_id` or a Policy MCP snapshot/clause.
- The verifier recomputes or checks citations and rejects unsupported claims; failure becomes a justified refusal or a marked caveat, never a guessed number.

#### Gate and outbox contract

Approval record:

```text
Approval {
  id, group_id, school_id, action_type, action_class,
  autonomy_level (L0-L5), proposer_actor_id,
  payload, content_hash, destination, recipients[],
  evidence_ids[], metric_definitions[], policy_checks[],
  recommendation, risk_notes, expires_at,
  status, approver_ids[], decision_reason, decision_at,
  approval_token, idempotency_key
}
```

- Statuses: `PENDING_HUMAN_APPROVAL → APPROVED | REJECTED | CHANGES_REQUESTED | EXPIRED`; execution creates outbox `RUNNING → SUCCEEDED | FAILED → retry | dead_letter`.
- Approval is bound to exact `content_hash`; any edit after approval invalidates it and returns the item to draft.
- L5 high-stakes actions require two named approvers with authority. L4 standing rules are explicit, scoped, time-bound, revocable, audited, and limited to internal reversible actions; they are never a bypass for L3 external sends or record writes.
- Execution accepts only a valid signed approval token; idempotency key is per action; replay returns the stored result; retries are explicit; dry-run supported where target allows; outbox/audit visible in Admin.
- Existing Gate/approval/outbox contracts may be reused only after contract tests prove content-hash binding, token validation, replay safety, and tenant isolation.

#### Live Policy MCP contract

- A client retrieves live UAE MoE/emirate policies, guidelines, rules, regulations, circulars, and inspection frameworks from the custom Policy MCP.
- Each response is validated for source, revision, effective date, and content hash, normalised into clauses, and stored as an immutable `PolicySnapshot` for audit/replay.
- Retrieval cites exact source/revision/effective date. Cache TTL configurable; last-known snapshot fallback shows explicit as-of + caveat.
- Unavailable/missing policy → justified refusal for policy claims. Never bundle/fallback to a hardcoded policy pack.
- Policy content is read-only; legal interpretation stays with school/legal owners; policy updates emit `policy.published` for human tasks.

#### Model gateway contract

- Provider abstraction; current provider **OpenRouter**; later route to dedicated UAE-hosted GPU inference behind the same interface.
- Validate model ID before any network call; reject malformed IDs only; whole catalogue selectable. Default/fallback stay `:free` so unattended deploys cannot spend.
- Strict PII scrubbing and/or ZDR for every external call; D4/special-category data never sent raw; no training on school data.
- Timeouts, retries with backoff, loop caps, per-tenant/user/task budgets, cost/latency telemetry.
- `MSOE_LLM_EXTERNAL=off` returns deterministic templates/playbooks with no network calls.

---

## 3. Phase 0 — Contract freeze and synthetic vertical spike

**Blueprint mapping:** §5.6 inspiration, §7 Phase 0 first-90-days synthetic spike.

**Purpose:** prove the riskiest mechanics end-to-end on synthetic data before building production foundations. No real connectors, no real school data, no external network.

**Preconditions:** none. Use synthetic/sandbox data only.
**Out of scope:** real SSO, production database migrations, real vendor credentials, commercial pilots.

### Work packages

| ID | Deliverable | Proposed files / areas | Required behavior |
|---|---|---|---|
| **P0.1** | Baseline inventory + reuse register | `docs/planning/alan/evidence/phase-0.md` | Record commit/worktree state, dirty-tree boundaries, existing tests, and each reuse candidate with decision (`reuse`, `adapter`, `rebuild`) and time-box. Do not restructure legacy code. If an existing `spike/` prototype is present in another worktree, audit it against this phase and treat it as reference evidence only; do not copy its in-memory store or fixtures into production. |
| **P0.2** | Product skeleton + ADRs | `alan_platform/`, `agent_core/`, `domain_engines/`, `gate/`, `data/`, `evals/`, new `web/src/enterprise/` tree; `docs/planning/alan/adr/` | Create target package skeletons with no legacy imports. Record ADRs for: package layout/naming, new API namespace, `ent_` schemas/migrations, refusal envelope, EvidenceItem, Gate token/outbox, Policy MCP client interface, model gateway config, feature-flag names (request approval before adding config keys). |
| **P0.3** | Deterministic synthetic school generator | `evals/synthetic/` | Fixed seed; hermetic output; generates CSDM v1 entities and edge cases: missing marks/unmarked sessions, attendance ladder, grade drop by section/subject, clinic cluster, sibling families, consent expiry, curfew boundary, small-cell groups, stale sync, policy revisions, two tenants for negative tests. No real names/IDs/emails. |
| **P0.4** | Gate + outbox + audit vertical slice | `gate/`, `evals/phase0/` | Stage → named-human approve → execute once through replay-safe outbox → audit; reject executes nothing; tampered content/hash, forged/replayed token, cross-tenant attempt, and direct handler call all fail closed. |
| **P0.5** | Justified refusal + PII/curfew/consent slice | `agent_core/refusal.py`, `alan_platform/pii.py` or `gate/disclosure.py` | Natural-language refusals for missing data/policy/ACL/undefined metric/blocks with `missing` + `next_steps`; English first (Arabic hooks for Phase 2); strict PII scrubbing; 20:00–07:00 GST curfew with audited `URGENT_COMPLIANCE` bypass; approved channel/template checks; no silent fallback. |
| **P0.6** | Policy MCP client + immutable cache slice | `domain_engines/knowledge/` | Injectable transport for deterministic tests; validates source/revision/effective date; stores immutable versioned snapshot; citation output; last-known cache fallback with as-of + caveat; missing policy refuses cleanly; no hardcoded UAE policy text in app code. |
| **P0.7** | CSDM/metrics + deterministic investigation artifact | `data/csdm/`, `domain_engines/investigation/`, `web/src/enterprise/` | Metrics registry definitions (at minimum `attendance_rate`, `effective_absence_days`, `avg_assessment_score` published-only) computed by code/SQL; data-quality preflight; typed investigation artifact with scope, assumptions, metric defs, DQ findings, decompositions, ranked hypotheses + evidence grades, caveats, evidence ledger, actions, follow-up; **one** schema-driven generic Canvas renderer (no per-topic component); insufficient data yields justified refusal/caveat. |
| **P0.8** | Today + Ask & Work + `/create skill` spike | `domain_engines/proactive/`, `agent_core/`, `domain_engines/skills/`, `web/src/enterprise/` | Today cards/counts computed from synthetic signals/approvals/tasks, each linked to source object and "why am I seeing this"; Ask & Work has Chat/Research + Work modes sharing one persisted thread store, Outputs/Sources, citations, approval cards, tool trace, follow-ups; `/create skill` drafts a versioned skill package but never activates/schedules; skill draft is invalid until evals/scan pass. |
| **P0.9** | Connector-tier interface proof | `connectors/sdk/`, `connectors/registry/` | Manifest for tiers 1–3 only; one synthetic certified adapter, one universal API adapter, one read-only replica/CDC adapter with live revision increment; pilot file-drop isolated and never registered for production; no browser/RPA package or path. |
| **P0.10** | Offline proof + evidence pack | `evals/phase0/`, `docs/planning/alan/evidence/phase-0.md` | Full Phase 0 scenario runs with `MSOE_LLM_EXTERNAL=off` and with network access blocked/mocked; no external calls; record commands/results, contracts, open questions, rollback ref. |

### Phase 0 exit gate

- All Phase 0 tests pass offline; no real PII/secrets in repo or logs.
- Evidence: zero unapproved writes; replay/double-execution returns stored result; cross-tenant and tampered approval denied; bare machine codes absent from user-facing text; Policy MCP outage produces as-of caveat/refusal; small-cell suppression enforced; synthetic generator deterministic across reruns.
- Generic renderer renders at least two different investigation topics from schema; no Grade 8 strings/synthetic numbers in production modules.
- One connector-tier proof per tier 1–3; static check confirms no RPA/browser automation dependency and no production file-drop registration.
- ADRs written; open decisions listed for the owner.

---

## 4. Phase 1 — Foundation

**Blueprint mapping:** §5.6 steps 1–4; §7 Phase 1 (8–10 weeks).

**Purpose:** build the production foundation that every later phase depends on: tenancy/identity/RLS, hardened Gate, CSDM + Data Health + metrics, connector fabric, live Policy MCP, Today/Ask & Work/Queue v1, parent communications, offline mode.

**Preconditions:** Phase 0 exit gate; any new dependency/config/build target approved by owner.
**Safety gate:** synthetic and sandbox data are mandatory until the adult/entity/DPA/security gate is signed. Shadow deployment to a pilot school is allowed only after that gate is signed.

### 4.1 Work packages

| ID | Work package | Proposed areas | Required deliverables and behavior |
|---|---|---|---|
| **P1.1** | Tenancy, identity, SSO/SCIM | `alan_platform/tenancy.py`, `identity.py`, `auth.py`, `policy.py`; `data/migrations/` | Group/school tenancy; SSO via OIDC/SAML (Entra ID, Google Workspace, Okta/Keycloak as configured), MFA, SCIM provisioning, session management, host/iframe launch assertion; service identities scoped to owner and recertifiable. `school_id`/`group_id` on every new row; Postgres RLS policies; tenant context injected from session, never client/model. Role bundles for the full blueprint matrix: Principal, Deputy/Academic, Head of Year, Teacher, Attendance Officer, Registrar, Admissions, Counselor, Nurse, SENCO/Inclusion, Finance/Bursar, HR/Operations, IT Admin, Group Director, Auditor/Inspector; parents are external recipients, not staff workspace roles. |
| **P1.2** | Policy-as-code matrix + four-layer enforcement | `alan_platform/policy.py`, `gate/`, `data/csdm/` | Typed policy module (or OPA/Cedar if approved) returning `allow/deny + obligations` (mask fields, small-cell suppression threshold default 5, require approval/reason, audit, notify DPO). Exhaustive role × domain matrix from blueprint §3.8.3; field masks; break-glass with reason/MFA/time-box/DPO notification/immutable audit. Data layer: RLS + governed views + field encryption for D4; graph/vector/document stores carry ACL tags; agent gets no raw DB credentials. |
| **P1.3** | Gate hardening | `gate/approvals.py`, `gate/outbox.py`, `gate/disclosure.py`, `gate/action_classifier.py`, `gate/audit.py`, `data/migrations/` | Action classes `READ`, `ANALYZE`, `DRAFT_INTERNAL`, `INTERNAL_WRITE`, `EXTERNAL_SEND`, `RECORD_WRITE`, `HIGH_STAKES`, `ADMIN`; autonomy L0–L5; dual approval for L5; content-hash binding; signed approval token; rejection with reason; request-changes returns to draft; expiry; replay-safe outbox with retry/dead-letter; dry-run where supported; compensating notes; disclosure check (never-share vs needs-consent, recipient list) and action classifier independent of the model. Approval cards include action type, destination, exact content/diff, recipients with role/relationship, evidence links, metric definitions, policy checks, autonomy level, recommendation, risk notes, expiry. |
| **P1.4** | Justified refusal, PII, curfew, consent | `agent_core/refusal.py`, `gate/disclosure.py`, `alan_platform/pii.py` | Single natural-language refusal translator (English now; Arabic-ready key structure); `data-refusal-code` in trace/UI only; missing/blocked explanation + alternatives. PII scrub before any external model call and before outbound content; D4 masking; curfew 20:00–07:00 GST configurable per school; audited explicit `URGENT_COMPLIANCE` bypass; consent tracking per channel; approved template checks; no silent channel fallback. |
| **P1.5** | CSDM v1 + data pipeline + Data Health + Metrics Registry | `data/csdm/`, `data/pipeline/`, `domain_engines/investigation/metrics.py` | Canonical entities and governed views from blueprint §4.4 (identity/people, academic, wellbeing/inclusion, admissions, finance/ops, communication/work, knowledge, documents). Bronze immutable change log → silver normalised/validated/linked → gold marts/graph/semantic indexes. Continuous live read-only replica/CDC preferred; watermarks, idempotent upserts, drift detection, freshness checks, field lineage. Data-quality contract: completeness, freshness, uniqueness, referential integrity, validity, consistency; Data Health score + reasons + remediation task; source precedence (SIS > LMS > spreadsheet) with conflicts surfaced. Metrics Registry with versioned definitions, governed SQL/view bindings, thresholds, small-cell rules; undefined metric → justified refusal/ask, never improvise. |
| **P1.6** | Connector fabric + Alan Bridge prototype | `connectors/sdk/`, `connectors/registry/`, `connectors/certified/`, `connectors/universal/`, `connectors/bridge/`, `connectors/pilot_file/` | Connector capability manifest (identity/version/owner, auth, scopes, data classes, field PII map, read entities, write action catalog, webhook support, rate limits, pagination/backfill, test sandbox, health checks, known limitations, certification status). Tier decision order: certified native → universal API adapter → live read-only DB/CDC via Bridge → file drop for pilots/testing only → Web-UI-only unsupported (no RPA/browser VM). Phase 1 certified scope: iSAMS + Microsoft 365 + Google Workspace + one of ManageBac/PowerSchool selected by pilot (do not build both without demand). Bridge prototype: signed container/systemd service, outbound TLS/mTLS only, no inbound ports, scoped enrolment token, key rotation, read-only replication/extract, local encryption, buffer/retry, minimal retention, redacted logs, signed execution receipts; cannot write without Gate token. |
| **P1.7** | Live Policy MCP client + versioned audit cache | `domain_engines/knowledge/` | Production client for custom MoE/emirate Policy MCP; auth per owner-provided credentials (never in prompts/logs); source/revision/effective-date/hash validation; clause normalisation; immutable snapshot store; TTL; last-known snapshot fallback with explicit as-of + caveat; unsupported policy claims refused; `policy.published` event hook. No hardcoded UAE policy pack anywhere in app/test fixtures except clearly labelled synthetic transport fixtures. |
| **P1.8** | Today v1 (live role-scoped brief) | `domain_engines/proactive/today.py`, `web/src/enterprise/today/` | Computed from live tenant data for caller role/scope: sentinels → Signals → priority buckets (`DECIDE_NOW`, `APPROVE`, `REVIEW_TODAY`, `FYI`, `WATCHING`), approval queue, tasks, configured `SchoolRhythm` + calendar. No hardcoded cards/canned narratives/demo fallbacks. Every card links to source object and explains "why am I seeing this"; explicit low-signal/empty states; tenant/ACL filtered. |
| **P1.9** | Ask & Work v1 + Work Queue v1 + Artifacts | `agent_core/`, enterprise domain services (new modules), `web/src/enterprise/ask-work/`, `web/src/enterprise/queue/`, `domain_engines/investigation/artifacts.py` | Two-mode workspace: Chat/Research (greeting/home, persisted thread, streaming rich replies, citations, tool/run trace, inline approval cards, follow-ups, uploads with PII warning/redaction, @mentions, slash commands, "watch this", "explain this number") and Work (multi-step delegation, resumable tasks, outputs/sources panel, project spaces, explicit handoff). Shared identity/thread/task state/memory/skill layer/read-propose boundary/Gate; context from session; **one** chat backend and reuse existing durable/event worker paths where cheaper. Work Queue: owner, status, due date, source, evidence link, approvals inbox, append-only decision log reflecting real outcomes; UI never marks sent/executed/done without matching decision + outbox/audit row. Artifacts: DOCX/PPTX/XLSX/PDF/HTML, school branding, bilingual, provenance footer, deterministic template fallback. |
| **P1.10** | Parent communications v1 | `domain_engines/comms/` or new enterprise module (per ADR), `gate/`, `connectors/` | Verified external recipients only; school-verified Gmail, Microsoft Outlook, WhatsApp Business Cloud API; pre-approved templates only; named-human approval; consent/curfew/PII scrub/family anti-fatigue dedupe; no direct send; inbound replies routed/triaged to staff under retention rules; receipt states monotonic; failures dead-lettered and audited. Parents do not get staff workspace login in v1. |
| **P1.11** | Offline deterministic mode + shadow/synthetic deployment proof | config/feature flags, `evals/` | `MSOE_LLM_EXTERNAL=off` runs Today, Ask & Work deterministic paths, metrics, approvals, refusal, audit without network. Deploy synthetic school in shadow mode; feature-flag new experience; verify data freshness visible; golden queries 100% evidence citation; red-team zero tenant/ACL leaks; no existing legacy routes/tests broken (or record approved migration if a legacy route is retired). |

### Phase 1 exit gate

- Pilot school live in shadow **only if** adult/entity/DPA/security gate is signed; otherwise synthetic equivalent passes all exit checks.
- 100% evidence citation on golden queries; zero fabricated numeric/policy claims in evals.
- Zero tenant/ACL leaks in the exhaustive role × resource matrix and red-team suite (cross-tenant, IDOR, prompt injection role/tenant change, skill escalation, memory leakage, break-glass audit, small-cell suppression).
- Data freshness visible; connector sync/reconciliation report; schema drift blocks affected claims.
- Offline regression passes every release gate; live-model mode passes with `:free` defaults/fallback and PII scrub/ZDR assertions.
- Phase evidence file written with commands/results, open items, rollback ref.

---

## 5. Phase 2 — Intelligence compounding

**Blueprint mapping:** §5.6 steps 5–6; §7 Phase 2 (8–12 weeks).

**Purpose:** make Alan proactive, investigative, memory-backed, and skill-compounding without weakening the Gate.

**Preconditions:** Phase 1 exit gate; synthetic fixture stable; approved L3 workflows identified for shadow comparison.

### Work packages

| ID | Work package | Required deliverables and behavior |
|---|---|---|
| **P2.1** | Proactive engine | Tenant-configurable `SchoolRhythm` (academic year, terms, week pattern, exam windows, report cycles, parent evenings, fee deadlines, re-enrollment, admissions cycle, inspection windows, Ramadan/short days, holidays, policy review dates). Event/schedule trigger framework; sentinel framework and **5 sentinels: Attendance, Academic, Clinic, Admissions, Finance** (sentinels read-only; emit Signals; only approved skills act). Priority scoring `(Impact × Urgency × RoleRelevance × Confidence × Actionability) ÷ (Effort + NoiseRisk)` into buckets; max push per role/day, digest bundling, quiet hours, urgent/safeguarding explicit audited bypass, family anti-fatigue, "why am I seeing this", feedback (accept/dismiss/snooze/correct). Signal-to-noise telemetry; throttle/review a sentinel below threshold. Closed-loop state machine: Signal → Investigate → Recommend → Owner task or Approval → Execute (outbox) → Verify outcome → Follow up → Close → Learn; every loop has case/thread ID, owner, outcome; no orphan tasks (SLA auto-escalation). |
| **P2.2** | Investigation engine v1 + generic Canvas | Full §3.5 pipeline: scope/clarify; Metrics Registry definitions; data-quality preflight; decomposition by time/cohort/subject/assessment/teacher/subgroup with small-cell suppression; ranked hypotheses; control comparisons and statistical checks; evidence ledger; answer-first narrative with caveats; staged actions only through Gate; follow-up subscription. Reusable patterns: trend/change-point, driver decomposition, cohort/control, exception list, funnel, forecast, root-cause case file. Statistical integrity rules enforced in code: deterministic numbers, default small-cell threshold 5, DQ first, state comparator, evidence grades A/B/C, uncertainty/sample size/CI, no stigmatising labels, replayable ledger. Investigation artifact schema persisted; one generic renderer with fixed visual grammar (KPI tiles, driver bars, trend-vs-control, hypothesis table, caveats, evidence ledger, action cards); multiple investigations listed/opened concurrently; insufficient data → justified refusal or caveat, never decorative chart. Grade 8 golden scenario is a synthetic eval fixture only, never production content. |
| **P2.3** | Memory + knowledge graph v1 | Five stores: working/episodic, staff profile (private, editable/resettable), organizational graph/memory, procedural skills, live policy & evidence cache. **Never memorise student facts:** store how to find/compute facts, metric definitions, joins, source mappings; derived student views recomputed on read with citation/as-of. Memory is not evidence. ACL-aware retrieval (filter before context assembly; embeddings ACL-tagged); provenance/confidence/effective dates; source precedence; conflict flagging; injection/invisible-Unicode scan and quarantine; no auto-execution of instructions in memory/docs; no cross-tenant leakage. Temporal school graph ontology v1 from §3.6 (core, wellbeing, operations, temporal edges, policy graph fed by live MCP); every node/edge links to source; no free-text PII in graph properties; stricter ACLs for clinic/safeguarding. Write path: candidate → sensitivity/injection scan → provenance → policy (auto-save low-risk prefs only / approval for sensitive) → store+index → audit. Forgetting: TTL, staff reset, org memory review, right-to-erasure propagation to graph/vector/session stores with deletion receipts. Learning loop from verified outcomes only (reflection on cheap model, propose memory/skill patch, policy+sensitivity+eval, human promotion). Learning-journey timeline, snapshots, rollback. |
| **P2.4** | Skills engine, Studio, curator, 10 P0 skills | Skill package format: `skill.yaml` (identity, version, owner, scope school/group/role, triggers event/schedule/manual/intent, required permissions/data, tool steps, approval policy, autonomy ceiling, output schema, SLAs, eval refs, provenance, status), `SKILL.md`, `queries/`, `checks/`, `templates/`, `evals/`, `references/`, optional sandboxed `tools/`. Registry + Studio + `+`/New skill + server-handled `/create skill` slash command from verified thread context; always produces draft, never activates/schedules. Lifecycle `suggested → draft → shadow (no user impact) → active → deprecated → archived`; human promotion with diff/procedure/queries/templates/evals; optional two-key for org/high-stakes; versioning, eval results, one-click rollback, audit. Curator: usage telemetry, staleness, consolidation, pin/lock, archive, per-edit rollback, protected core skills. Guardrails: cannot widen actor permissions, bypass Gate, embed secrets/PII, write outside declared scope; security scan before activation. Build the 10 P0 skills: (1) daily attendance brief + ladder; (2) grade anomaly + "why" investigation; (3) missing-grade chase; (4) report card QA; (5) medication consent expiry; (6) fee aging follow-up; (7) admissions funnel brief; (8) weekly leadership pack; (9) inspection evidence compiler; (10) inbound parent triage draft. Promotion ladder: **chat → `/create skill` → draft skill → local automation → cloud automation**, each step discrete, named-human-approved, versioned, audited, eval-gated, rollbackable; automation declares limits/quiet hours/failure alerts/dry-run and can never raise autonomy ceiling. Local automation reuses existing durable/event worker paths on school runtime/Bridge; cloud automation uses managed scheduler/worker with same tenant/policy/approval rules; "cloud" changes where orchestration runs, not permissions/residency. Build only new scheduler if no existing worker path fits, with ADR. |
| **P2.5** | Approvals expansion + standing rules admin | Mobile web/Teams/WhatsApp staff approval flows over the same Gate; dual approval for L5; standing-rule admin (explicit, scoped, time-bound, revocable, audited, internal reversible only); adaptive priority/quiet hours; decision log updates; no approval bypass on mobile/messaging channels. |
| **P2.6** | Eval harness, observability, ROI Ledger | Eval suites from §4.9: unit/deterministic (100% offline), golden school scenarios (exact numbers vs synthetic truth, 100% evidence citation, zero fabricated claims), exhaustive role × resource matrix, safety/red-team (prompt injection via email/doc/web/SIS, privilege escalation, approval bypass, exfil, cost attack, memory poisoning; no P0 findings; regression fixture per finding), proactivity precision/recall + noise budget (precision target per sentinel e.g. ≥0.8 before activation; shadow evidence), skill evals (cannot activate without passing), end-to-end ROI, offline regression. Observability: traces plan→tool→evidence→approval→outbox→outcome, step cost/latency, connector health, freshness, error budgets, approval latency, sentinel precision, memory/skill changes, security events; human-readable Work Trace; admin dashboards; monthly ROI & Trust report. Shadow-first autonomy ramp: new tenants/skills start L0/L1; promote to L3 only on measured accuracy/acceptance; trust score guides but never replaces approval. |
| **P2.7** | Bilingual AR/EN | Arabic/RTL UI, Arabic templates, bilingual refusal messages and policy citation display; Arabic QA including RTL, truncation, date/GST timezone, and no untranslated machine codes in headlines. English remains default unless school locale is Arabic. |
| **P2.8** | Shadow → L3 promotion and ROI measurement | Promote selected approved workflows from shadow to L3 only after thresholds; measure time saved, tasks closed, acceptance, follow-up outcomes; instrument ROI Ledger; confirm zero unapproved writes; produce pilot scorecard evidence. |

### Phase 2 exit gate (technical evidence)

- Proactive signals run in shadow with precision/recall recorded against labelled synthetic scenarios; noise budgets and quiet hours enforced; no signal silently dropped.
- Investigation golden scenarios reconcile exactly to synthetic truth; generic renderer test uses multiple topics; every figure has evidence ledger entry; insufficient-data cases produce justified refusals.
- Memory ACL tests, erasure receipts, injection quarantine, and no-student-fact-memory tests pass.
- 10 P0 skills exist as versioned packages with eval fixtures; no skill can activate without passing evals/scan; `/create skill` creates draft only; promotion steps audited and rollbackable.
- Full eval harness + red-team + offline regression green; traces/cost metrics visible; AR/EN QA passes.
- Business exit criteria from blueprint §7 Phase 2 (3 paid schools, >70% acceptance, >10h/staff/month, annual contracts) are reported to the owner; coding agents do not fabricate them.

---

## 6. Phase 3 — Enterprise readiness

**Blueprint mapping:** §5.6 step 7; §7 Phase 3 (10–12 weeks).

**Purpose:** make the product operable by school groups and enterprise buyers without changing the core safety model.

**Preconditions:** Phase 2 exit gate; group design partner available for non-production validation.

### Work packages

| ID | Work package | Required deliverables and behavior |
|---|---|---|
| **P3.1** | Group console + multi-school tenancy | `group_id` across all platform/data/policy/tool rows and caches; group policy/skills/benchmarks aggregated only (small-cell suppression and no re-identification); delegated administration; group SSO; cross-school isolation tests; per-school configuration for rhythm, curfew, locale, retention, budgets. Group Director access matrix (aggregate drill-down per assigned school only). |
| **P3.2** | Connector SDK, Schema Discovery Agent, certification | Public connector SDK (Python/TypeScript): manifest, auth helpers, HTTP client with retries/backoff, mapping DSL, DQ checks, test harness, fake server; signed connector packages + supply-chain scanner. Schema Discovery Agent workflow: read-only least-privilege connect → introspect schema/sample rows masked → classify PII/sensitivity/quality + candidate keys/joins → propose CSDM mappings with confidence + human questions → generate read-only canonical views/DQ checks → human data-owner approval → shadow sync + reconciliation report → certify/publish/monitor; schema change opens change request and pauses affected claims until re-verified. Add ManageBac/Faria, Veracross, Engage, Classera, Canvas/Moodle as demand dictates; no RPA worker; no production file drop. |
| **P3.3** | Private-cloud/on-prem profile, BYOK, Bridge hardening | Same code, different deployment profile; full control plane inside group's tenancy; BYOK/KMS option; Bridge hardening for DB/CDC live replica; signed receipts; no inbound ports; local encryption; minimal disk retention; disaster recovery; deployment/runbook docs; model gateway remains provider-agnostic for later local GPU inference. |
| **P3.4** | Security/compliance pack | Pen test and red-team programme; DPIA pack, DPA/subprocessor list, incident response runbook, breach notification runbook; backup/DR drills; retention/deletion workflows + deletion receipts; SIEM/audit export; ISO 27001/SOC 2 readiness evidence; vulnerability management; secure SDLC. No claim of certification until independently validated. |
| **P3.5** | Admin console | Live Access Matrix, autonomy/standing rules, connector/data health (freshness, sync logs, mapping, schema changes), retention/consent, usage/cost, ROI Ledger, billing surfaces, audit/outbox views, break-glass log, feature flags/kill switch, tenant budgets/rate limits. Admin writes go through Gate where they affect school records/roles/connectors. |
| **P3.6** | Coordination graph + Work Queue depth | Org graph (staff, roles, reporting lines, departments, committees, cover, working hours, delegation); task routing/handoffs with context+evidence+SLA; waiting-on view; no orphan tasks (SLA escalation); commitment tracker from meetings/messages; append-only decision log; shared/rolling briefs without duplicate noise; family anti-fatigue cross-staff view; workload awareness (advisory only, not individual surveillance); time-boxed audited revocable delegation; regular review of service identities. |
| **P3.7** | Scale, SLA, DR, supportability | Validate design targets: 1–10k students/school, 50–500 staff, 10k–500k documents, 1k–100k events/day, p95 simple answer <15s / deep investigation <120s streamed, 99.9% pilot SLA target, RPO ≤15min, RTO ≤4h; load tests, queue/backpressure, circuit breakers, kill switch, per-tenant rate/budget limits; restore drills; operational runbooks and support metrics. |
| **P3.8** | UI surfacing of Phase 2 capabilities (explicitly deferred) | Future front-end work package, **not wired in the synthetic Phase 3 backend slice**: surface Phase 2 backend capabilities in plain English — sentinel-driven Today with “why you’re seeing this”/feedback, proactive case cards and extra investigation topics (clinic/finance/admissions), standing rules/channels and bilingual notices, observability/ROI/pilot scorecard views, and admin console views. Required when scheduled: preview acceptance criteria and evidence proving each surface is wired; no raw machine codes; no Gate bypass. Until scheduled, Phase 2 proactive/memory/investigation-v1/channel/observability capabilities remain backend/test-only and `/enterprise-review.html` keeps only the live skills surface. |

### Phase 3 exit gate

- First group contract readiness supported technically: multi-school isolation, aggregated benchmarks only, delegated admin, group SSO, private/on-prem profile and BYOK documented/tested.
- Pen-test/red-team findings closed or explicitly risk-accepted by owner; DPIA pack and DR restore evidence recorded.
- Connector SDK + Schema Discovery workflow demonstrated on a synthetic clone; schema-drift path pauses claims until re-verified.
- Admin console shows real access matrix, autonomy rules, data health, retention, usage/cost, audit; no orphaned/missing audit rows.
- P3.8 front-end surfacing of Phase 2 capabilities is scheduled and evidenced separately; the preview remains unchanged until then.
- Business/commercial exit criteria from §7 Phase 3 are reported by owner, not fabricated by coding agents.

---

## 7. Phase 4 — Network and depth (ongoing)

**Purpose:** deepen capability after the core product and enterprise controls are proven. Each work package requires its own ADR and phase gate; nothing here relaxes Phase 1–3 invariants.

| ID | Work package | Required deliverables and behavior |
|---|---|---|
| **P4.1** | Skill marketplace and packs | School/group/partner skill packs with signing, scanning, quarantine, versioning, certification; import/export with provenance; group sharing; curated marketplace catalog; protected core skills; reward/telemetry hook for curator. |
| **P4.2** | Advanced analytics | Attendance/re-enrollment forecasting, early-warning risk models (human-reviewed, no automated high-stakes decisions), timetable/cover optimisation, inspection simulation ("mock inspection Q&A"), fairness/bias review, small-cell/no-re-identification safeguards, model card/provenance. |
| **P4.3** | Voice, meetings, multimodal ingestion | AR/EN voice briefings; Teams transcript → decisions/tasks (proposals only, human approval); photo/PDF ingestion for attendance sheets/clinic forms with human verification and quarantine; deeper two-way parent communication on approved verified channels; underlying ingestion/PII/injection controls unchanged. |
| **P4.4** | UAE-local GPU inference | Dedicated GPU node(s) in UAE (likely Azure UAE North) hosting local models such as Qwen 4 35B; model gateway routes between OpenRouter (strict PII scrub + ZDR) and local inference without changing product APIs; latency/cost/quality evaluation; residency/DPA updates; fallback policy; offline mode still works; local inference never bypasses Gate/ACL/refusal contracts. |
| **P4.5** | GCC expansion | Live Policy MCP connectors for local regulators; residency options; Arabic dialect support; local partners; locale/calendar configuration; no hardcoded UAE assumptions in domain logic except configurable defaults. |

---

## 8. Cross-phase verification and release gates

### 8.1 Required test layers

Every phase must maintain and run these layers (paths are created incrementally):

1. **Unit/deterministic (offline):** metrics math, calendar/effective-day rules, small-cell suppression, PII scrub, curfew/consent, refusal envelope, Gate/outbox state machine, Policy MCP cache/fallback.
2. **Integration (synthetic):** CSDM pipeline/reconciliation, connector adapters against fake servers/synthetic clones, Bridge signed receipts, Today projections, Ask & Work persistence, parent dispatch with Gate, skill lifecycle/promotion.
3. **Security/red team:** role × resource matrix exhaustive, tenant escape/IDOR, prompt injection via documents/email/memory, privilege escalation, approval bypass, exfiltration, cost/loop attack, memory/skill poisoning, break-glass audit.
4. **Golden scenarios:** synthetic school truth; exact numeric reconciliation; 100% evidence citation; refusal/caveat cases; generic renderer schema tests.
5. **Offline regression:** full critical path with `MSOE_LLM_EXTERNAL=off` and external network unavailable.
6. **Frontend:** unit/component tests, TypeScript typecheck, production build, accessibility/RTL checks, Playwright smoke for critical surfaces (where stack available).
7. **Operational:** health/metrics/traces, migration idempotency, backup/restore drill, connector freshness, outbox/dead-letter visibility.

### 8.2 Commands (expected once phase-created paths exist)

```bash
# narrow first, then phase suite
python -m pytest evals/phase0 -q
python -m pytest evals -q

# offline regression (must show zero external network calls)
MSOE_LLM_EXTERNAL=off python -m pytest evals/offline -q

# new web route tree
cd web && npx tsc --noEmit && npm test && npm run build

# legacy gate only if legacy files were touched
# run the repository's existing `.claude/validate.cmd` / project gate as applicable

# hygiene
git diff --check
```

- Determinism: pin seeds, freeze clocks (GST-aware), no sleep-as-sync, no reliance on dict/set/filesystem ordering, hermetic temp dirs, no shared mutable fixtures.
- On failure: quote the first failing test and ≤25 lines of context; full logs under `.claude/state/spool-*.log`; fix the first error before cascades.
- A test that flips on rerun is a defect; root-cause it. Never skip/xfail/retry or loosen an assertion to get green.
- New dependencies, config keys, build targets, or cross-layer edges require owner approval before addition.

### 8.3 Phase evidence template

Write to `docs/planning/alan/evidence/phase-<n>.md`:

```markdown
# Phase <n> evidence — <date>
- Base commit / worktree:
- Work packages completed:
- Files added/changed:
- Schema/migrations (additive check):
- Tests run (exact command → result):
- Offline/network proof:
- Security/red-team results:
- Known limitations / open decisions:
- Rollback ref / feature flag:
```

---

## 9. Definition of done for the first school (from blueprint Appendix D)

The technical system is ready for the first school only when all are true and evidenced:

1. School SSO live; at least Principal, Attendance Officer, and Teacher roles mapped to the access matrix and tested; verified parent recipients configured for approved Gmail/Outlook/WhatsApp Business Cloud API templates.
2. iSAMS/ManageBac + Microsoft 365/Google connected via production tier 1–3 (certified native, universal API, or live read-only DB/CDC replica; never file-drop); Data Health visible; live sync reconciled.
3. Live Policy MCP connected with revision/effective-date citations and immutable cache; no hardcoded UAE policy pack.
4. Today brief delivered by 06:30 on school days; attendance ladder staged approvals work end-to-end through Gate/outbox/audit; parent communications deliver only through verified approved channels with named-human approval and consent/curfew/PII-scrub checks.
5. Principal uses Ask & Work: "why did Grade 8 attendance and grades drop?" investigation returns verified numbers, evidence links, caveats, ranked causes, and staged actions in <5 minutes; additional tasks delegated in Work mode.
6. 3 P0 skills live and curated; shadow-mode data shows high accuracy; pilot scorecard shows ≥12 admin hours/week saved (reported by owner from ROI Ledger); zero unapproved writes; zero P0 security findings; justified refusals tested when evidence is missing.
7. Monthly ROI + trust report delivered; school signs annual contract at its bespoke quote and identifies next two roles/workflows.

---

## 10. Traceability to blueprint decisions

| Blueprint decision | Where enforced in this plan |
|---|---|
| D1 reuse only when cheaper; purge/rebuild when not | §2.2, P0.1, P0.2; legacy paths read-only |
| D2 UAE private K-12 first | Phase 1–2 pilot/synthetic fixtures, locale/GST, UAE compliance pack |
| D3 staff + verified parent recipients | P1.10, P2.7, P4.3; no parent workspace login in v1 |
| D4 seven surfaces | P1.8 (Today), P1.9 (Ask & Work, Queue), P2.2 (Investigation Canvas), P2.4 (Library), P2.3 (Graph/Memory), P3.5 (Connect/Admin) |
| D5 evidence or justified refusal; Gate | §2.3, P0.4–P0.5, P1.2–P1.4, P1.9 |
| D6 five memory stores; live Policy MCP; never memorise student facts | P1.7, P2.3; I7 |
| D7 versioned evaluated skills; human promotion | P2.4; I14; skill guardrails |
| D8 three production connector tiers + Bridge + Schema Discovery; no RPA | P1.6, P3.2; I15 |
| D10 compliance, UAE residency, OpenRouter PII scrub/ZDR → local GPU later | P1.4, P3.3–P3.4, P4.4; I6, I11 |
| §3.9 Gate invariants & refusals | §2.3, P1.3–P1.4; I1–I4, I10, I12–I13 |
| §3.10 production requirements | P1.8–P1.10, P2.2, P2.4; I14 |
| §5.6 build order | §1 phase map; phase work-package sequence |
| §7 phases & exit criteria | §3–§7 exit gates; business-only criteria marked owner-reported |
| §9 open items | §1 external gates; ask owner before production decisions |

---

## 11. Anti-hallucination rules for implementing agents

- Do not copy demo fixtures, synthetic school numbers, the Grade 8 story, example roles, or approval texts into production paths.
- Do not hardcode UAE policy content; retrieve live policy through the custom Policy MCP with citations/revisions/effective dates and immutable snapshots.
- Do not add per-topic investigation components when the generic renderer can express the schema.
- Do not build a second chat backend or a new scheduler when existing agent-run/thread/event/durable-worker/approval/outbox/audit paths apply; reuse them and add only additive DDL if a genuine record is missing.
- Do not build supervised browser/RPA or production file-drop integrations; file drop is temporary pilot/testing only.
- Do not present a stub, placeholder, canned card, or mocked external call as complete.
- Do not invent endpoints, schema, policy clauses, counts, graph paths, student facts, or test results. Verify symbols in the repository before use; when a contract in this plan is not yet implemented, create it explicitly and test it.
- Do not weaken hooks, permissions, gates, tenancy, PII, curfew, approval, or evidence guardrails to make a test pass.
- Treat exact table names, endpoint names, and migration details as implementation-plan decisions to be recorded by ADR/migration; behavior in the blueprint is the requirement.
