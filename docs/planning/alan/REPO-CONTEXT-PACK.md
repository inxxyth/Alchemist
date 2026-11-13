> **Historical (2026-11-13):** the repository snapshot below predates the 25-day
> plan and the per-person Composio connectors. `PLAN.md` §12 governs.

# Repository context pack — Alchemist / Alan

**Upload this file together with `PLAN.md` (the Alan final feature plan).**
**Written for a model that cannot see the repository.** Everything below is
ground truth as of commit `4837b15`, 13 November 2026. Where something is not
built, it says so.

Read this pack first, then the plan. Treat the plan as a proposal, not as
reality; treat this pack as the reality.

---

## 0. How to use this document

- Section 1–6 describe what exists and how it is wired.
- Section 7 is the honest gap list.
- Section 8 is the hard constraint set any recommendation must obey.
- Section 9 is the evaluation context (who judges this and what they reward).
- Section 10 is the file map, if you need to reason about where work lands.

If a recommendation requires something not in this pack, mark it
`ASSUMPTION` and state what must be verified. Do not invent a module, route,
table, vendor integration or data source.

---

## 1. What the product is

**Alchemist** is a school-operations layer that sits *beside* an existing school
system rather than replacing it. **Alan** is the agent persona and plugin that
fronts it.

The one-line product sentence:

> The Agent who handles your school's most repetitive tasks, backed by your
> database so it doesn't hallucinate, and grounded in real Ministry of Education
> policies.

The one-line engineering rule:

> Read → explain → propose → human approves → replay-safe outbox → audit.

**Category:** Best Youth AI Agent, Dubai AI Agent Championship. Qualification
submission freezes 7 January 2027; Grand Final is the first week of May 2027.
The founder is a Year 9 student, solo. That matters: proposals must be
buildable by one person assisted by coding agents, not by a team of twenty.

**The wedge:** UAE schools are trapped between rigid systems of record
(ADEK eSIS, GEMS Phoenix RISE, Taaleem ERP, MoE/SPEA portals) and fragmented
classroom tools (Alef, Lunero, SchoolVoice, WhatsApp groups, the SIS). Nobody
owns the seam. Alchemist lives in the seam: it reads what exists, reasons
against the real rule, and stages every write for a human.

---

## 2. What exists today — measured

| Item | Reality |
|---|---|
| API | FastAPI, single `main.py` (5,649 lines), **87 routes** (45 POST, 41 GET, 1 PUT) |
| Database | PostgreSQL, `schema.sql` (861 lines), **33 tables**, additive DDL only |
| Graph | Neo4j `Student → RiskFlag → Standard → Policy` + Python/SQL fallback with the same shape |
| Frontend | React 19 + TypeScript + Vite, `web/`; 12 pages, ~11.5k lines TS/TSX |
| Connectors | **8**: Gibbon, iSAMS, PowerSchool, OneRoster, OpenEduCat, Canvas, Microsoft Graph Education, `csv_drop` |
| Agent tools | **19**, all `read` or `propose`; there is no `write` tool |
| Tests | 35 Python test files; **362 collected**; baseline 179 pytest + 14 live API + 45 web |
| Python | ~51k lines excluding the vendored `gibbon/` GPL monolith |
| Docs | 20 operational/planning docs under `docs/` |
| Runtime | podman-compose; synthetic demo host by default; `make demo-fast` |
| Offline | `MSOE_LLM_EXTERNAL=off` is a first-class mode; deterministic fallbacks |

Baseline recorded in `docs/planning/alan/BASELINE.md`:

- `make test`: exit 0 — 7 host suites OK, pytest 37 + 104 + 38 = **179 passed**, live API **14/14**.
- `make test-full`: exit 0 — plus **10** Gibbon writeback and **5** sync tests.
- `npm --prefix web test`: **45 passed**; production build passes.
- `/health` reports Postgres + Neo4j connected, residency `uae-north`, offline active.

---

## 3. The services that exist

Each is a working flow, not a mock. All external effects are approval-gated.

| Service | What it does | Entry point |
|---|---|---|
| Regulatory compliance & safeguarding | Scans roster + attendance + fees + SEN, links findings to policy clauses, stages parent letters | `POST /api/v1/audit/compliance` |
| Curriculum harmoniser | Maps a topic across MoE / British / IB / CBSE | `POST /api/v1/curriculum/harmonize` |
| Substitute dispatch | Ranks internal staff before agency, with reasons | `POST /api/v1/operations/substitute-dispatch` |
| Executive co-pilot | Answers only from roster/graph evidence; refuses otherwise | `POST /api/v1/executive/query` |
| Approvals + outbox | Human gate, replay-safe side effects, retries, dead letters | `/api/v1/approvals/*`, `/api/v1/outbox/*` |
| SIS integration | Read roster, write approved leave/coverage/message through one adapter | `/api/v1/sis/*` |
| SEN / inclusion | Profiles, interventions, inspector report, staged PASS sync | `/api/v1/inclusion/*` |
| WhatsApp bridge | Signed inbound webhook, classification, excuse validation, consent tokens, 20:00–07:00 curfew | `/api/v1/comms/whatsapp/*`, `/api/v1/consent/*` |
| Family inbox + digest | Deduplicates the same alert from 5 sources, ranks by urgency, renders one multilingual digest, stages it | `/api/v1/families/*` |
| Attendance outreach | Day 1→3→6→10→15 ladder, Friday/holiday double-count, SEN exemption, late pattern, sibling consolidation, delivery receipts | `/api/v1/attendance/*` |
| Clinic | Closed episode: triage, medication consent gate, attendance effect, pattern scan, evidence pack | `/api/v1/clinic/*` |
| Grading | Deterministic objective marking, rubric moderation, grade-anomaly detection, publish gate | `/api/v1/grading/*` |
| Portal sinker | Field-by-field verification against versioned HTML snapshots; refuses on mismatch; never submits | `/api/v1/sinker/*` |
| Agent runtime | Plan → act → observe → verify → revise → `AWAITING_HUMAN` or `REFUSED` | `/api/v1/agent/*` |

Transport layer:

- **Email:** `mail_transport.py` — one path, `deliver(..., approval_id=...)`,
  provider `host` (SIS adapter + SMTP) or `composio` (MCP → Gmail). No silent
  fallback; refuses when unconfigured.
- **WhatsApp:** `messaging.py` — Meta Cloud API, text or template, requires an
  approval id, refuses without credentials.

---

## 4. The trust architecture (this is the product)

### 4.1 The only write path

```
feature handler
  → approval_store.stage(action, category, reason, payload)      # PENDING_HUMAN_APPROVAL
  → human POST /api/v1/approvals/{id}/execute
  → approval_preflight.build_readiness(...)                       # blockers, curfew, provider
  → _dispatch_side_effect(record, action_id)
  → action_outbox.start(action_id, target, payload)               # replay-safe
  → host adapter / local domain write / transport
  → action_outbox.succeed(...) or .fail(...)
  → audit_log.record(EVENT_APPROVAL / EVENT_SIDE_EFFECT)
```

- Approval states: `PENDING_HUMAN_APPROVAL → APPROVED/REJECTED → EXECUTED`.
- Outbox states: `RUNNING → SUCCEEDED | FAILED → retry → SUCCEEDED | dead_letter`.
- `force=true` is a single-action human override; it cannot bypass clinic
  medication safety, and batch approval rejects `force` entirely.
- Provider payloads are never written to `audit_log`; only whitelisted
  identifiers and outcomes.

### 4.2 Invariants

1. **No unapproved write.** Ever.
2. **No direct send.** Email only through `mail_transport.deliver`; WhatsApp only
   through the approved dispatch with an `approval_id`.
3. **No write tool in `agent/`.** Tool effects are `read` or `propose`.
4. **Evidence or refusal.** Missing data → `NO_EVIDENCE`, never a plausible guess.
5. **Tenant isolation.** `school_id` from the authenticated caller, never the body.
6. **PII discipline.** Scrub before broadcast; never log phones, EIDs, emails,
   or other students' names.
7. **Curfew.** Routine parent messages held 20:00–07:00 GST; only
   `URGENT_COMPLIANCE` bypasses, audited.
8. **Additive migrations only.** No `DROP`, no destructive rewrite.
9. **Offline is first-class.** `MSOE_LLM_EXTERNAL=off` must work everywhere.
10. **Audit everything** — decisions, side effects, refusals, auth failures, redactions.

### 4.3 Roles and permissions today

`auth_gibbon.ALL_PERMISSIONS` = `dashboard, compliance, curriculum, substitutes,
executive, approvals, audit, graph, clinic`.

Roles: `admin`, `principal`, `compliance`, `nurse`, `teacher`, `service`.
`DEFAULT_ROLE = teacher`. Host role comes from a signed launch assertion, never
from the client. Alan's plan adds `chat`, `front_office`, `timetable.generate`,
`timetable.self`, `sports` and new roles — none of that exists yet.

---

## 5. Data model (33 tables)

Core: `students`, `attendance_logs`, `fee_ledgers`, `staff`, `leave_requests`,
`roi_events`, `school_calendar`.

Gate: `approval_actions`, `action_outbox`, `audit_log`.

SEN: `sen_profiles`, `sen_interventions`, `consent_tokens`.

Comms: `family_notifications`, `attendance_outreach`.

Clinic: `clinic_student_profiles`, `clinic_episodes`, `clinic_observations`,
`clinic_actions`, `clinic_medications`, `clinic_followups`.

Grading: `grade_submissions`, `assessment_rubrics`, `grading_assessments`,
`grading_questions`, `grading_submissions`, `grading_answers`, `grading_reviews`,
`grading_runs`.

Agent: `agent_runs`, `agent_steps` (shells; the multi-step runtime exists but the
Alan chat/thread/memory/artifact tables do not).

Everything is scoped by `school_id`. `students` carries `family_id`,
`preferred_language`, `parent_email`, `parent_phone`, `is_active`.

---

## 6. What Alan is supposed to add (from the plan, not built)

- Plugin shell (`/plugin`, `/chat`) embedded in a host SIS with a signed launch.
- Overview dashboard, proactive briefs, work-done infographics.
- Persistent threads, messages, artifacts, memory, schedules.
- Artifact generation: DOCX, XLSX, PPTX, PDF from persistent templates.
- Native tool registry across every service.
- Gmail / Microsoft 365 / WhatsApp / Calendar / Drive connectors.
- Push-to-talk voice (stage only, never approve).
- Timetable generation (leadership only) and sports team sheets.
- Front-office role and route.

**`alan/` does not exist yet.** Day 1 creates it. Do not reason as if it does.

---

## 7. Honest gaps and known limits

1. **No chat product.** There is an agent trace UI (`Agent.tsx`) and an
   executive Q&A page, but no persistent conversation, threads, memory, or
   proactive briefs.
2. **No artifact generation.** No DOCX/XLSX/PPTX/PDF pipeline and no template
   system. This is a Day 1 spike in the plan.
3. **Portal sinker does not drive live portals.** It verifies against versioned
   synthetic HTML fixtures and refuses on mismatch. Snapshot refresh is a
   staff-run, human-reviewed script; live automation is a deliberate non-goal.
4. **Tool coverage is 19 tools, not every service.** The plan's tool manifest is
   the Day 1 source of truth; parity does not exist yet.
5. **WhatsApp outbound requires Meta-approved templates.** Code sends the staged
   template name; template creation is a business step.
6. **Email via Composio requires the school's Gmail account connected** in
   Composio. Alchemist never sees the Google token.
7. **No voice, no connectors, no Drive/Calendar, no timetable, no sports.**
8. **One demo tenant**, synthetic data, no paying school. The competition rules
   allow a prototype; do not claim traction.
9. **`main.py` is large.** New cross-cutting logic should become a service module,
   not more endpoint-local code.
10. **Arabic** is supported in message rendering and RTL, but the product UI is
    English-first; Arabic-first staff experience is not designed yet.

---

## 8. Hard constraints for any recommendation

- **10 working days** to the production slice; **20 December cut line**;
  **7 January hard freeze** for qualification. Anything after that is an
  amendment and needs a ledger entry.
- **One founder + coding agents.** No team, no ops staff, no design agency.
- **No new microservice or container** in the slice.
- **No new tables outside additive DDL.** No destructive migration.
- **Alan never writes.** It reads, explains, renders and proposes. Human approval
  is the only write gate.
- **No direct email/WhatsApp/portal send** from any new code.
- **Offline mode must keep working.**
- **No real student data, parent contacts, EIDs, clinic detail or secrets** in
  code, tests, fixtures, screenshots, logs or prompts.
- **Do not break** `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals`, `/attendance`.
- **Do not reopen locked decisions** in `PLAN.md` §1 (plugin shape, name,
  artifact formats, timetable roles, sports scope, write rule, connectors,
  voice scope, timeline).

---

## 9. Evaluation context — what "best" actually means here

Three audiences, three different tests:

**A. The competition judge** (Best Youth AI Agent, Dubai):
- Does it demonstrably *plan multiple steps, connect systems, learn from
  results, and keep working toward an outcome*?
- Is it a real agent, or a wrapper around a chat completion?
- Is the demo live and reproducible, or slides?
- Is the founder credible about what is and is not built?
- Is the category fit real (youth-built, not a repackaged vendor product)?

**B. A UAE school principal / headmaster:**
- Will this reduce a specific recurring pain this term?
- Can staff use it without training? Is Arabic/RTL handled?
- Is it safe in front of an inspector? Who approved what, when?
- Does it replace our systems? (If yes, reject.)
- Does it work with what we already pay for?

**C. School IT / compliance:**
- Where does data live? Who can read it?
- What can it do without approval? (Answer must be: nothing.)
- How do we revoke access?
- What happens when a provider is down or misconfigured? (Fail closed, visibly.)
- Is there an audit trail that survives a dispute?

**What wins:** a narrow, provable, trust-heavy agent that does three school jobs
end-to-end and refuses correctly, over a broad shallow assistant.

**What loses:** "we will do everything", invented metrics, a chatbot with no
evidence path, or a demo that depends on live third-party credentials.

---

## 10. File map

```
main.py                     API, routes, wiring, approval execution
schema.sql                  33 tables, additive DDL
agent/                      19 read/propose tools, policy, trace, runtime
attendance_comms.py         attendance scan/stage/batch/ledger/receipts
clinic_service.py           clinic episodes, safety, patterns, evidence
grading_engine.py           grading, moderation, publish gate
family_inbox.py             family dedup + multilingual digest + staging
mail_transport.py           one approved email path (host | composio)
messaging.py                WhatsApp Cloud API transport
composio_mcp.py             Composio MCP client (Gmail)
approval_preflight.py       readiness checks before execution
action_outbox.py            replay-safe side effects
audit_log.py                append-only audit
pii_guard.py                scrubbing and redaction
curfew_guard.py             20:00–07:00 GST gate
attendance_policy.py        UAE attendance rules
policy_pack.py              policy loading and clause matching
graph_fallback.py           Python/SQL graph with Neo4j parity
auth_gibbon.py              signed launch, sessions, permissions
connectors/                 8 SIS/LMS adapters
integrations/host.py        HostAdapter boundary
integrations/dom_sinker/    portal verification
web/src/pages/              12 pages (Dashboard, Agent, Approvals, ...)
docs/                       architecture, security, clinic, grading, attendance, email
docs/planning/alan/         this plan, kickoff, baseline, review prompt
```

---

## 11. Questions the plan does not answer (useful territory)

- What does Alan do in the **first 60 seconds** after a headmaster opens it?
- What does it do **proactively** without being asked, that is still safe?
- How does a teacher with poor English or an Arabic-first headmaster use it?
- What is the **one number** a principal can watch weekly that proves value?
- How does Alan survive a **bad data day** (missing attendance, stale roster)?
- What makes a student's family trust it rather than mute it?
- What is the smallest **end-to-end loop** that is undeniably agentic?
- Where is the moat after the demo — data, evidence history, or workflow?
