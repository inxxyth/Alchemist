# Alan — planning home

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

**Phase status (2026-12-17), synthetic/sandbox scope only:**
- **Phase 0 — Contract freeze & synthetic vertical spike: CLOSED.** Evidence and
  exit-gate checklist: [`evidence/phase-0.md`](evidence/phase-0.md).
- **Phase 1 — Foundation: SYNTHETIC SCOPE COMPLETE.** P1.1–P1.11 delivered;
  evidence: [`evidence/phase-1.md`](evidence/phase-1.md). Live OIDC/SAML,
  persistent Postgres/RLS application, certified SIS connectors/Bridge
  deployment, real Policy MCP credentials, production API wiring and live
  parent transports remain external gates listed in the evidence file.
- **Phase 2 — Intelligence compounding: SYNTHETIC SCOPE COMPLETE.** P2.1–P2.8
  delivered: proactive engine + 5 sentinels, investigation v1 + persistence,
  memory/KG v1, skills engine + 10 P0 skills + promotion ladder, approval
  channels + standing rules, eval harness/observability/ROI, AR/EN RTL QA,
  shadow→L3 promotion + pilot scorecard. Evidence:
  [`evidence/phase-2.md`](evidence/phase-2.md) (168 Phase 0+1+2 tests pass
  normal and offline; commercial exit criteria remain owner-reported).
- **Phase 3 — Enterprise readiness: SYNTHETIC SCOPE COMPLETE.** P3.1–P3.7
  delivered: group console/multi-school tenancy + aggregate benchmarks, connector
  SDK/Schema Discovery/signed certification, deployment profiles/BYOK/Bridge
  hardening, security/compliance pack + DR/retention/audit export, admin
  console + tenant controls, coordination graph/task routing/commitments,
  scale/resilience/SLA/runbooks. Evidence:
  [`evidence/phase-3.md`](evidence/phase-3.md) (191 Phase 0–3 tests pass normal
  and offline). Live connectors/cloud KMS/independent certification remain
  external gates.
- **Phase 4 — Network & depth: SYNTHETIC SCOPE COMPLETE.** P4.1–P4.5
  delivered: signed quarantined skill marketplace/packs with curation telemetry,
  advanced analytics (forecasts, human-reviewed early warning, fairness,
  cover optimisation, mock inspection), voice briefings/meeting transcripts/
  quarantined document ingestion/two-way parent conversations, UAE-local
  inference residency routing with ZDR-gated fallback, and GCC regional
  configuration/dialects/residency/partner and regulator Policy MCP contracts.
  Evidence: [`evidence/phase-4.md`](evidence/phase-4.md) (208 Phase 0–4 tests
  pass normal and offline). Real marketplace/curator program, live regulator
  credentials, local GPU/DPA, production TTS/OCR/transcription and native
  Arabic dialect review remain external gates.
- **Phase 5 — Production completion: IN PROGRESS.** P5.1–P5.19 delivered:
  FastAPI/config/auth/SCIM/security/observability, first-slice Postgres
  schema/RLS, repositories, worker queue/scheduler, encrypted backup/SIEM
  exports, production SPA shell, all P5.6 surface routes mounted behind
  auth/CSRF, remaining sentinels, live UI surfaces for Today, Ask & Work,
  Investigation Canvas, Work Queue & Approvals, Library/Skills/Marketplace,
  Graph & Memory, Connect & Admin/Group/Compliance, and advanced
  analytics/ingestion/parent-inbox/GCC/local-inference views, plus P5.18 QA
  guards and Playwright smoke. ADRs 0016–0024; evidence
  [`evidence/phase-5.md`](evidence/phase-5.md) (`365` Python tests
  normal/offline; web 25 files / 186 tests, `tsc` 0, both entries built,
  Playwright 4 passed). Next: P5.20–P5.26 adapters/capabilities, P5.27–P5.30
  deployment/docs/acceptance.
- **Skill slash commands (Ask / Work / Investigate):** `/skills` opens a
  keyboard/mouse skill picker that turns a draft on (local checks, no model
  call) and fills `/skill <id> ` for the person's request; manual
  `/skill info <id>`, `/skill activate <id>`, `/skill <id> [request]`,
  `/<id> [request]` and `/create skill <name>` also work. Skill Library shows
  live skills in plain English with summary tiles, check badges and use
  actions.
- **Future channel wiring:** Teams / Google Classroom / WhatsApp staff-channel
  inbound commands are deferred; see the execution-plan note.

**Sovereign plan:**
[`ENTERPRISE-K12-AGENT-BLUEPRINT.md`](ENTERPRISE-K12-AGENT-BLUEPRINT.md) —
Claude Duet + Hermes Agent research, UAE SIS/LMS market analysis, product and
platform architecture (CSDM, connector fabric, memory/skills, proactive and
investigation engines, RBAC matrix, Gate), commercial model and roadmap
(founder review 2026-12-15; PLAN ONLY).

**Execution plan:**
[`ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`](ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md) —
Phase 0–4 work packages, global invariants, contracts, exit gates, verification
layers and anti-hallucination rules.

**Completion plan:**
[`PHASE-5-COMPLETION-PLAN.md`](PHASE-5-COMPLETION-PLAN.md) — Phase 5+
production, persistence/API/workers, full seven-surface frontend, remaining
blueprint functionality/integrations, enterprise/docs/acceptance and external
gate checklist to close the remaining blueprint gaps. **Fresh sessions: start
with the “Fresh-session bootstrap — READ THIS FIRST” section at the top of the
plan.**

**Implementation contracts:**
- [`ANSWER-PRESENTATION.md`](ANSWER-PRESENTATION.md) — shared answer-first
  response style (`web/src/enterprise/answer/AnswerView.tsx` + test); every new
  answer surface must reuse it.
- [`AI-INVESTIGATION-PLANNER.md`](AI-INVESTIGATION-PLANNER.md) — OpenRouter
  agentic investigation planner (tool loop, scope validation, guardrails,
  preview API).
- [`adr/`](adr/) — ADR 0001–0024 for package layout, API namespace, additive
  schema, refusal envelope, evidence item, Gate token/outbox, Policy MCP,
  model gateway config, feature flags, Phase 1–4 contracts, P5.1 stack/config,
  P5.2 schema/RLS, P5.3 auth, P5.4 repositories, P5.5 workers, P5.19 sentinels,
  P5.7 observability, P5.8 security and P5.6 route wiring.
- [`evidence/`](evidence/) — Phase 0–5 closure/execution evidence and
  verification commands.

**Commercialization blueprint demo:**
[`../../../Alan V1 commercialization blueprint/`](../../../Alan%20V1%20commercialization%20blueprint/README.md)
— static self-contained synthetic front-end demo of the blueprint (no backend,
no network calls).

**Research input:**
[`../uae-edtech-claims-verification-2026-12-14.md`](../uae-edtech-claims-verification-2026-12-14.md).

**Synthetic-only gate:** No real school data, pilot shadow deployment or live
provider/DB/connector use until the adult/entity/DPA/security gate is signed.
The default product path is agentic AI through the model gateway (OpenRouter);
`MSOE_LLM_EXTERNAL=off` is the deterministic offline fallback/CI mode.

**Owner:** founder.
