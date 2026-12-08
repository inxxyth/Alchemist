# Alchemist — submission inventory

**Create AI Agents Championship · Best Youth AI Agent**

This file exists so a reviewer can separate our work from the repository's
dependencies in under two minutes. For the third-party inventory, read
[`VENDORED.md`](VENDORED.md).

> **Current submission pack:** see [`submission/`](submission/) for the
> readiness matrix, Agent Card, architecture, test report, judge guide, demo
> script, limitations and human TODO. The module counts below are the V1
> inventory; the v3 agent code adds `agent/` + `alan/` (19,076 lines) and the
> agent-first web surface (22,370 lines).

---

## One paragraph

Alchemist is an agentic operations layer for K-12 schools. It reads the school's
own roster and the regulator's own policy text, builds a knowledge graph from
student → risk → clause → policy, decides which cases need action, and stages
every external write behind a named human approval. Every answer it produces
carries the graph path that produced it, and when the path does not exist it
refuses instead of answering. It also closes the school clinic loop: a coded
episode, consent/allergy gate, attendance reconciliation, grounded parent
message, outcome, evidence pack and pattern detection — with the same
approval gate. It also grades assessments itself: deterministic objective
marks, rubric evidence for structured/essay answers, a moderation queue and a
`PUBLISH_GRADING_RESULT` approval that writes the school's own gradebook row.
It is built for the UAE regulatory surface — KHDA, ADEK, SPEA,
MoE — and is host-agnostic: the same agent runs against Gibbon, PowerSchool,
iSAMS, OneRoster or a CSV drop.

---

## What is ours

| Module | Lines | Responsibility |
| --- | ---: | --- |
| `main.py` | 6,510 | FastAPI app, 111 routes, auth/CSRF/rate-limit middleware, guardrail enforcement |
| `connectors/` | 6,122 | 8 SIS dialects: Gibbon, PowerSchool, iSAMS, OneRoster, OpenEduCat, Graph Education, Canvas, CSV drop |
| `sis_adapter.py` | 1,559 | Canonical mapping engine — normalises every dialect into one roster shape |
| `llm_client.py` | 1,000 | OpenRouter client, 3 workload tiers, deterministic offline fallback, number-guarded grounding |
| `build_knowledge_graph.py` | 945 | Policy → Standard → RiskFlag graph builder (Neo4j) |
| `integrations/` | 1,108 | `HostAdapter` protocol, Gibbon + synthetic adapters, DOM sinker, split-screen preview + drift |
| `rubric_engine.py` | 574 | IGCSE / IB / CBSE / MoE rubric evaluation (deterministic + optional FAST_JSON) |
| `grading_engine.py` | 2,473 | Assessments, submissions, per-question evidence, moderation, publish gate, analytics |
| `family_inbox.py` | 560 | Deduplicated family inbox, priority classes, quiet-hours release |
| `clinic_service.py` | 2,830 | Clinic episodes: coded record, consent/allergy gate, attendance reconciliation, medication MAR, patterns, evidence pack |
| `grade_integrity.py` | 493 | Grade anomaly detection, adjudication SLA |
| `scan_triage.py` | 156 | Arabic handwritten-scan legibility / CER triage |
| `attendance_policy.py` | 242 | UAE staged attendance escalation |
| `roi_model.py` | 400 | ROI instrumentation (counts removed coordination time, not "cost avoided") |
| `policy_pack.py` | 406 | Policy-pack loader — a client supplies its own rule pack without touching engine code |
| `pii_guard.py` | 309 | PDPL scrubber for parent broadcasts; zero network, counts-only audit |
| `action_outbox.py` | 252 | Idempotent outbox for approved side effects; dead-letter + retry |
| `audit_log.py` | 185 | 4-class audit trail: approval / side-effect / sync / auth rejection |
| `retention_sweep.py` | 221 | PDPL retention horizon enforcement |
| `curfew_guard.py` | 85 | Parent-communication quiet hours |
| `residency_check.py` | 79 | Data-residency assertion |
| `security.py` | 72 | CSP / frame-ancestors / headers |
| `auth_gibbon.py` | 242 | HMAC SSO assertion verify, nonce + TTL, role map |
| `approval_preflight.py` | 134 | Pre-approval readiness check |
| `integrations/gibbon/` | 781 | Reference host adapter (our code, not upstream) |
| `agent/` + `alan/` | 19,076 | Agentic loop, model gateway, durable goals/workers, 52 read/propose tools, governed reads, artifacts, proactive events |
| `policy_vault/` | 7 docs | UAE regulatory corpus + pack config |
| `schema.sql` | 809 | 31 tables, idempotent migrations only (never DROP) |
| `web/src/` | 22,370 | React SPA — Alan command center, progress boards, approvals, audit, graph, chat and plugin shell |
| `test_*.py` | 33,353 | 87 test files; targeted agentic release gate is **300 passed** (see `submission/TEST_REPORT.md`) |
| **Total** | **~95,000+** | Module line counts are approximate and overlap with tests |

## What is not ours

| Path | What it is |
| --- | --- |
| `gibbon/` | Upstream `GibbonEdu/core` v31, GPLv3, submodule, unmodified |
| `fixtures/gibbon/gibbon.sql` | Upstream Gibbon schema dump |
| `fixtures/gibbon/gibbon_demo.sql` | Our generated demo seed (synthetic data only) |

See [`VENDORED.md`](VENDORED.md).

---

## Why this is an agent, not a workflow

Three properties, each with a file that proves it:

1. **It uses tools that reach outside itself.** `integrations/dom_sinker/` drives
   API-less government portals (ADEK ESIS, ADEK PASS, MoE SPEA) by resolving
   form fields against a live DOM snapshot, filling them, and **refusing to
   submit when the DOM does not match the expected selector profile**
   (`DOMParityMismatchError` → HTTP 409, `save_clicked: false`). That is a tool
   call with a safety check, not a template.
2. **It decides, and it can decline.** `POST /api/v1/executive/query` resolves a
   question against the knowledge graph and returns answers **only from paths
   the graph actually returns**; missing evidence produces an explicit refusal.
   `llm_client` is designed so an unparseable or ungrounded model response
   degrades to a deterministic formatter rather than guessing.
3. **It takes action, under a gate.** Every mutating decision lands as
   `PENDING_HUMAN_APPROVAL`, then flows through `action_outbox` with an
   idempotency key, exponential backoff, a dead letter, and a real audit row
   naming the approver and the resulting row id.

> The `AgentRun` / `AgentStep` planner trace is implemented in `agent/`:
> `POST /api/v1/agent/run` emits a persisted plan and ACT/OBSERVE/VERIFY/
> REVISE/PROPOSE steps, refuses ungrounded goals, and can only stage
> `PENDING_HUMAN_APPROVAL` actions. See
> [`docs/planning/agent-run-trace-spec.md`](docs/planning/agent-run-trace-spec.md)
> and `test_agent_run.py`.

---

## Verify it in 60 seconds

```bash
git clone --recurse-submodules https://github.com/inxxyth/Alchemist.git
cd Alchemist

make judge-demo    # one command: API + web + synthetic data + printed judge key
make clinic-seed   # synthetic CLINIC-DEMO-* students, episodes and patterns
make e2e-clinic    # refusal -> consent -> approval -> attendance -> evidence
make grading-seed  # synthetic GRADING-DEMO-* assessment and submissions
make e2e-grading   # evidence -> moderation -> publish approval -> analytics

# Current measured gate: 300 targeted Python + 93 attendance/security +
# 35 offline/security + 283 web + 7/7 browser checks. See
# submission/TEST_REPORT.md for commands and sample sizes.
```

```bash
# 1. The agent finds risk cases under real UAE policy text
curl -s -X POST localhost:8000/api/v1/audit/compliance \
  -H 'X-API-Key: ...' -d '{"school_id":"default"}' | jq '.cases[:3]'

# 2. Every case carries a governing clause
curl -s localhost:8000/api/v1/graph/paths | jq '.edges[:3]'

# 3. Nothing was sent without a human
curl -s localhost:8000/api/v1/approvals/pending | jq 'length'
curl -s localhost:8000/api/v1/outbox | jq '.[] | {target,status,attempts}'

# 4. An ungrounded question is refused, not answered
curl -s -X POST localhost:8000/api/v1/executive/query \
  -H 'X-API-Key: ...' -d '{"query":"what is our carbon footprint?"}' | jq '.status'
```

Proof run with figures, screenshots and logs:
`ALCHEMIST-PROOF-BOOK-v2.html`, `evidence/g6/`, `evidence/g7/`,
`evidence/clinic/`, `evidence/grading/`.

---

## Competition positioning

| Criterion | Where it is answered |
| --- | --- |
| **Identify** — a real challenge and the people affected | UAE school compliance: an inspector asks "on what basis?", and nobody can produce a traceable path from a student's case to the regulation that governs it. Affected: principals, compliance officers, 50–5,000 students per campus, and their families. |
| **Build** — reasoning, tools, action | Policy graph as the reasoning substrate; 8 SIS connectors + DOM portal driver as tools; approval-gated outbox as action. Clinic episodes add consent/allergy safety and attendance reconciliation without a new service. The grading engine adds deterministic + rubric grading with per-question evidence and an approval-gated publish. |
| **Validate** — need, business potential, measurable impact | `roi_model.py` measures removed coordination time against published, editable assumptions — the module deliberately refuses to inflate "cost avoided". `Roi` is surfaced in the SPA and exposed at `/api/v1/roi/report`. |
| **Final** — a fully functional agent, live | Synthetic host mode (`integrations/synthetic.py`) runs the full agent with no PHP and no MySQL. Neo4j is the primary graph backend; the M4 Python/SQL four-hop fallback keeps the evidence path (and `/health`'s reported backend) alive when Neo4j is unavailable. |

**Stage:** early MVP. One demo tenant, synthetic data, no paying customers.
**Entry:** Best Youth AI Agent — student-built under-21 entry for the Dubai
AI Agent Championship; school operations with measurable ROI is the evidence
of impact.
**Language:** all code, docs, tests and demo material are English.

---

## Compliance posture (Championship rule: protect personal data)

| Control | Implementation |
| --- | --- |
| PII minimisation before egress | `pii_guard.py` — regex + school-scoped name lookup, zero network, counts-only audit records |
| Retention | `retention_sweep.py`, horizon from `MSOE_RETENTION_DAYS` |
| Residency | `residency_check.py`, documented in `docs/compliance/DATA-RESIDENCY.md` |
| Auditability | `audit_log.py` — every approval, side effect, sync and auth rejection |
| Least privilege | Per-school DB roles, `docs/security.md`; cross-school queries refused and audited |
| DPIA / DPA | `docs/compliance/DPIA-TEMPLATE.md`, `DPA-TEMPLATE.md`, `SUBPROCESSORS.md`; clinic health-data note in `docs/compliance/CLINIC-DATA-NOTE.md` |
| Secret hygiene | Secrets are env-var *names* in `client.manifest.yml`; manifest loader rejects secret-shaped literals; API keys logged only as `sha256:` prefixes |
| No real PII in the repo | Every fixture is synthetic; `test_synthetic_dataset.py` asserts it |

---

## Provenance

Public repository: https://github.com/inxxyth/Alchemist

```
88b733a  Update Gibbon submodule pointer
adec0a6  Alchemist V1 release
9c2778a  Add connector framework, policy packs, compliance controls, and retention tooling
07469e6  Initial commit
c4449b1  first commit
```

The commit history is unrewritten and public so authorship is verifiable
without taking our word for it.
