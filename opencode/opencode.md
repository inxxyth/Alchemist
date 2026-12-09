# Alchemist / Alan — project context and operating instructions

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

> **Read this file in full before any task.** It is the canonical context for
> humans and agents working in this repository. `AGENTS.md`, `opencode/agent/*.md`
> and `opencode/commands/*.md` all assume it has been read.

---

## 1. North Star

**Alan** is a proactive AI agent that does a school's most repetitive operational
work **without replacing the school's existing ecosystem**.

Alan:

- integrates with the school's existing SIS/LMS, email, WhatsApp, calendar and
  portal instead of asking the school to migrate;
- always answers from **accurate school data**, not model memory;
- grounds every fact in the **school knowledge graph** and **MoE / emirate
  policy**;
- never performs an unknown or unattended write;
- reads, explains, renders and **proposes**; a named human approves every
  external action.

Alchemist is the engine behind Alan: the API, the canonical roster, the policy
pack, the knowledge graph, the evidence contracts, the approval gate and the
replay-safe outbox.

**One-line product sentence:**
> The Agent who handles your school's most repetitive tasks, backed by your
> database so it doesn't hallucinate, and grounded in real Ministry of Education
> policies.

**One-line engineering rule:**
> Read → explain → propose → human approves → replay-safe outbox → audit.

---

## 2. Current state (as of 2026-12-03)

| Item | State |
|---|---|
| Working branch | `alan-v1` — Agentic Alan v3 is in the working tree, not yet a release commit |
| API | FastAPI in `main.py` (large; ~6.5k lines) |
| Database | PostgreSQL (`schema.sql`), Neo4j for the policy/risk graph |
| Frontend | React 19 + TypeScript + Vite in `web/`; agent-first `/plugin` and `/chat` |
| Attendance | Phase 3 complete: scan, stage, batch approve, calendar, lateness, templates, receipts, sibling consolidation |
| Email | One approval-gated path: `mail_transport.py` (`host` SMTP or Composio → Gmail) |
| WhatsApp | `messaging.py` (Meta Cloud API, templates + deliveries) |
| Family digest | Implemented and staging-gated (`family_inbox.py`) |
| Clinic | CLINIC-1 closed episodes (`clinic_service.py`) |
| Grading | GRADING-1 evidence-backed moderation + publish (`grading_engine.py`) |
| Agent runtime | `agent/` — 52 read/propose tools, no write tool; iterative AgenticPlanner |
| Alan package | `alan/` exists: chat, durable goals, API, workers, connectors, artifacts, proactive events |
| Alan plans | `AGENTIC-ALAN-FINAL-PLAN.md` is normative for v3; older plans remain historical |

**Current execution modes:**

- Agentic is the default when an inference provider is available.
- `MSOE_LLM_EXTERNAL=off` selects the deterministic offline path.
- `MSOE_ALAN_EXECUTION_MODE=legacy|deterministic|agentic` overrides the mode.
- Durable goal worker: `MSOE_ALAN_DURABLE_WORKER=on`.
- Proactive event worker: `MSOE_ALAN_EVENT_WORKER=on`.

The working tree is not a release baseline. Run the targeted agentic suites in
`AGENTS.md` before treating a change as green.

---

## 3. Non-negotiable invariants

1. **No unapproved write.** Every mutation is staged as
   `approval_actions.status = 'PENDING_HUMAN_APPROVAL'`. The only execution path
   is `POST /api/v1/approvals/{action_id}/execute` or the batch equivalent.
2. **No direct send.** Email goes through `mail_transport.deliver(...,
   approval_id=...)`; WhatsApp goes through the approved attendance/family
   dispatch path. A handler must never send directly.
3. **No write tool in `agent/`.** Tool effects are only `read` or `propose`.
   `AgentGuardrailError` must fire before a `write` handler can run.
4. **Evidence or refusal.** Missing graph/policy/roster/attendance data yields
   `NO_EVIDENCE` or a typed refusal — never a plausible paragraph, invented
   clause, or guessed number.
5. **Tenant isolation.** Every read/write is scoped by `school_id` from the
   authenticated caller. `_reject_cross_school` and `_enforce_tenant_school`
   are not optional.
6. **PII discipline.** Use `pii_guard.strip_pii_for_broadcast` for outbound
   text; never log raw parent phones, EIDs, emails or third-party student names.
   No real student data in tests, fixtures, screenshots, logs or model prompts.
7. **Curfew.** Routine parent messages are held 20:00–07:00 GST by
   `curfew_guard`. Only explicit `URGENT_COMPLIANCE` bypasses it, and that is
   audited.
8. **No destructive migrations.** Only `CREATE TABLE IF NOT EXISTS` and
   `ADD COLUMN IF NOT EXISTS`. Never `DROP`, truncate or rewrite existing data.
9. **Offline path is first-class.** `MSOE_LLM_EXTERNAL=off` must work for every
   service. Deterministic fallbacks are not error paths.
10. **Audit everything.** Approval decisions, side effects, refusals, auth
    failures and PII redactions land in `audit_log`.
11. **OpenRouter, whole catalogue, bounded spend.** The product and deployment
    provider is OpenRouter. Every catalogue model id is selectable, so a judge
    can choose a stronger model; the default and fallback stay free variants
    (`:free`) so an unattended deploy cannot spend. Budget is bounded on the
    OpenRouter key, not by a code allowlist. `llm_client.validate_model_id`
    rejects only malformed ids and `LLMConfigError` fires before any network
    call. Never commit a key.
12. **No bare refusal.** A refusal is still an answer: plain English, what
    Alan could not do, what is missing or gated, and what the person can try
    next. The machine code stays in the trace, the audit row and
    `data-refusal-code`; it is never the user-facing headline.
    `agent/refusal_text.py` is the single translator. Never render a bare
    `NO_EVIDENCE` rectangle.

---

## 4. Architecture map

```text
Browser / host SIS iframe
  └─ Alchemist SPA (web/)
       ├─ GET  /api/v1/host          safe host + theme
       ├─ POST /api/v1/auth/launch   signed host assertion → session
       └─ GET/POST /api/v1/*         session cookie / API key
            └─ main.py
                 ├─ integrations.host.HostAdapter
                 │    ├─ integrations/gibbon/adapter.py
                 │    └─ integrations/synthetic.py
                 ├─ PostgreSQL  roster, approvals, outbox, audit, clinic, grading
                 ├─ Neo4j       Student → RiskFlag → Standard → Policy
                 └─ transports  mail_transport, messaging, composio_mcp
```

### Layer rules

| Layer | Files | Rule |
|---|---|---|
| API | `main.py` | HTTP, middleware, wiring; no host SQL |
| Application | `sis_adapter.py`, `roi_model.py`, `audit_log.py`, `agent/`, `attendance_comms.py`, `family_inbox.py` | orchestration and canonical mapping |
| Domain | `policy_pack.py`, `attendance_policy.py`, `approval_preflight.py`, `curfew_guard.py`, `pii_guard.py` | deterministic rules; no framework/IO where avoidable |
| Infrastructure | `connectors/`, `integrations/`, `graph_fallback.py`, `llm_client.py`, `mail_transport.py`, `messaging.py` | ports and adapters |

New cross-layer edges need explicit review. Do not put host-specific SQL in
`main.py`; use a connector or adapter.

---

## 5. Service map (what exists today)

### Core services in `main.py`

| Service | Entry point | Key modules |
|---|---|---|
| Regulatory compliance & safeguarding | `POST /api/v1/audit/compliance` | `pii_guard`, `policy_pack`, `llm_client` |
| Multi-curriculum harmoniser | `POST /api/v1/curriculum/harmonize` | `llm_client`, `policy_pack` |
| Substitute dispatch | `POST /api/v1/operations/substitute-dispatch` | `substitute_ranking` |
| Executive decision co-pilot | `POST /api/v1/executive/query` | graph + roster |
| Human approval workflow | `/api/v1/approvals/*` | `ApprovalStore`, `approval_preflight` |
| Action outbox / retries | `/api/v1/outbox/*` | `action_outbox.py` |
| SIS integration | `/api/v1/sis/*` | `connectors/`, `integrations/host.py` |
| SEN / inclusion | `/api/v1/inclusion/*` | `sis_adapter.py` |
| WhatsApp bridge + consent | `/api/v1/comms/whatsapp/*`, `/api/v1/consent/*` | `pii_guard`, `security`, `attendance_policy` |
| Family inbox + digest | `/api/v1/families/*` | `family_inbox.py` |
| Attendance outreach | `/api/v1/attendance/*` | `attendance_comms.py`, `attendance_policy.py` |
| Clinic | `/api/v1/clinic/*` | `clinic_service.py` |
| Grading | `/api/v1/grading/*` | `grading_engine.py`, `rubric_engine.py` |
| Portal sinker | `/api/v1/sinker/*` | `integrations/dom_sinker/` |
| Email transport status | `GET /api/v1/comms/email/status` | `mail_transport.py` |
| Audit | `/api/v1/audit/log` | `audit_log.py` |
| Graph evidence | `/api/v1/graph/paths` | `graph_fallback.py` |
| Agent runtime | `/api/v1/agent/*` | `agent/` |

### Agent tools today

`agent/tools.py` contains **52 read/propose tools**. The agentic additions are
`school.context`, `school.catalog`, `school.query`, `capability.list`,
`capability.describe` and `policy.get`; the existing domain tools remain
available. `school.query` accepts only a declarative AST over allowlisted views.
There is no `write` tool, no raw SQL tool and no direct-send tool.

### Planned Alan service areas (19)

Roster/SIS, Compliance, Curriculum, Substitutes, Executive, Clinic, Grading,
SEN/Inclusion, Portal, Comms, Approvals/Audit, Timetable, Sports, Connectors,
Voice, Artifacts, Memory, Worklog/ROI, Dashboard. Attendance outreach is now a
20th area if counted separately.

---

## 6. Data and state

### PostgreSQL tables that matter most

- `students` — canonical roster, parent contacts, `family_id`,
  `preferred_language`, `is_active`.
- `attendance_logs` — per student/date `present|absent|late|excused`.
- `sen_profiles` — `attendance_exempt`, tier, PASS sync status.
- `approval_actions` — the human gate.
- `action_outbox` — replay-safe side effects, retries, dead letters.
- `audit_log` — every decision and side effect.
- `attendance_outreach` — attendance ledger, `outreach_key`, provider receipts.
- `school_calendar` — holiday dates used for effective-day math.
- `family_notifications` — deduplicated family inbox.
- `clinic_*`, `grading_*` — domain records and evidence.

### State machines

**Approval:**
`PENDING_HUMAN_APPROVAL → APPROVED/REJECTED → EXECUTED`

**Outbox:**
`RUNNING → SUCCEEDED | FAILED → retry → SUCCEEDED | dead_letter`

**Attendance outreach:**
`STAGED → SENT → DELIVERED → READ`, plus `REJECTED` and `FAILED`.

**Agent run:**
`PLANNING → ACTING → OBSERVING → VERIFYING → REVISING → AWAITING_HUMAN`
or `REFUSED / SUCCEEDED / BUDGET_EXCEEDED / FAILED`.

---

## 7. The write path (never bypass it)

```text
feature handler
  → approval_store.stage(action, category, reason, payload)
  → human POST /api/v1/approvals/{id}/execute
  → approval_preflight.build_readiness(record, HOST_ADAPTER, action_outbox_store)
  → _dispatch_side_effect(record, action_id)
  → action_outbox.start(action_id, target, payload)   # replay-safe
  → host adapter / local domain write / transport
  → action_outbox.succeed(...) or .fail(...)
  → audit_log.record(EVENT_APPROVAL / EVENT_SIDE_EFFECT)
```

Rules:

- `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST`, `UPDATE_ATTENDANCE_EXCUSED`,
  `PUBLISH_GRADING_RESULT`, clinic local writes and portal sinker actions are
  all approval-gated.
- Do not call `HOST_ADAPTER.write_*`, `mail_transport.deliver`, or
  `messaging.deliver_whatsapp` from a read handler.
- A failed outbox row is visible and retried explicitly via
  `POST /api/v1/outbox/{id}/retry`; do not silently swallow it.
- `force=true` is an explicit human override. It cannot bypass clinic
  medication safety and it is audited.

---

## 8. Domain rules to preserve

### Attendance (`attendance_policy.py`, `attendance_comms.py`)

- Effective absence days double-count a Friday and the school day adjacent to a
  declared public holiday.
- Ladder: Day 1 → Day 3 → Day 6 → Day 10 → Day 15.
- SEN `attendance_exempt` routes to `STAGE_SEN_SUPPORT_REVIEW`, not punishment.
- Excuse window: 3 days; documents: PDF/JPEG/PNG/HEIC only.
- Lateness is a separate `LATE_PATTERN_NOTICE` at
  `MSOE_ATTENDANCE_LATE_THRESHOLD` (default 3).
- Escalation is monotonic; duplicates/cooldowns are enforced by the
  `attendance_outreach` ledger.
- Attendance notices never imply an excuse has been approved; only the
  `UPDATE_ATTENDANCE_EXCUSED` approval does that.

### Clinic (`clinic_service.py`)

- Closed episode, not a message trigger.
- Medication requires signed, unexpired consent plus no allergy conflict; this
  is a hard gate that `force` cannot bypass.
- Attendance effects and medication administration are approval-gated local
  side effects through the outbox.
- Parent messages are grounded in coded episode facts; never a diagnosis.

### Grading (`grading_engine.py`)

- Objective questions are deterministic; rubric answers always require review.
- No transcript/scan legibility → no invented mark.
- Publish is two-key: teacher moderation then
  `PUBLISH_GRADING_RESULT` approval.
- No external grade write in v1.

### Comms (`family_inbox.py`, `messaging.py`, `mail_transport.py`)

- Deduplicate family events by content hash.
- Channel is explicit: `email` or `whatsapp`. No silent fallback between
  transports.
- Email: `mail_transport` (`host` or `composio`).
- WhatsApp: `messaging.deliver_whatsapp` with Meta templates.
- All outbound text is PII-scrubbed and curfew-aware.

### Policy & graph (`policy_pack.py`, `graph_fallback.py`)

- Graph shape: `Student → RiskFlag → Standard → Policy`.
- Neo4j first; Python/SQL fallback must produce the same shape.
- No clause match → no clause. Never invent a policy reference.
- `/health` reports the active graph backend and LLM mode.

---

## 9. Connectors, transports and manifests

- `client.manifest.yml` is the source of truth for host adapter, launch param,
  secret **env name**, branding, policy pack and school ID map.
- Never put secrets in the manifest or source. Env names only.
- `HostAdapter` is the boundary: `read_roster`, `write_leave`, `write_coverage`,
  `write_message`, `theme`, launch/session signing.
- Connectors live in `connectors/`: Gibbon, OpenEduCat, Canvas, OneRoster,
  Graph Education, iSAMS, PowerSchool, CSV drop.
- Email: `mail_transport.py`; `MSOE_EMAIL_TRANSPORT=host|composio`.
- WhatsApp: `messaging.py`; `MSOE_WHATSAPP_TEMPLATE_MODE=auto|text|template`.
- Portal: `integrations/dom_sinker/`; prepare/readback/stage, never submit
  without approval.
- Inference: `MSOE_LLM_PROVIDER=openrouter` (the default) reads
  `OPENROUTER_MODEL` / `OPENROUTER_FALLBACK_MODEL`; the whole OpenRouter
  catalogue is selectable and the defaults are free variants (`:free`).
  `llm_client.validate_model_id` rejects only malformed ids. Spend is bounded
  on the OpenRouter key. OpenCode Go remains a local development switch
  (`MSOE_LLM_PROVIDER=opencode-go`, `OPENCODE_GO_MODEL`); `beam-free` is a
  deprecated alias for `iceman-contributor-free`.

---

## 10. Alan — current v3 build

Read these before working on Agentic Alan:

1. `docs/planning/alan/AGENTIC-ALAN-FINAL-PLAN.md` — normative v3 plan
2. `docs/agentic-alan.md` — operator/developer guide
3. `docs/planning/alan/README.md` — programme index and history
4. `docs/planning/alan/PLAN.md` and `CONNECTORS-VOICE.md` — shipped v2.0 context
5. `docs/planning/alan/BASELINE.md` — historical baseline

The Day 1–25 build is complete; do not re-run `/alan-kickoff`. Local
`scratch/ALAN-*.md` copies are not normative.

Current v3 guardrails:

- Alan reads, explains, renders and proposes. **No writes.**
- No direct email/WhatsApp/portal send, no approval execution.
- No real student data, parent contacts, EIDs, clinic detail or secrets.
- No new microservice/container on Day 1.
- Do not break `/agent`, `/executive`, `/clinic`, `/grading`, `/sinker`,
  `/approvals`, `/attendance` or existing tests.
- Ignore `my-video/`. Never commit it.
- If a baseline test fails, stop and report; do not “fix” unrelated tests.

---

## 11. Agent operating model

The roster and handoff protocol live in `opencode/agent/README.md`.

**9 agents: 1 primary + 8 subagents.**

| Agent | Mode | Use when |
|---|---|---|
| `alan-lead` | primary | Every session; owns plan, delegation, integration, release gate |
| `alan-explorer` | subagent | Unknown codebase area or before planning |
| `alan-domain` | subagent | Attendance, clinic, grading, family, messaging, approvals |
| `alan-connectors` | subagent | SIS/LMS, host adapter, manifest, SSO, sync, transports |
| `alan-knowledge` | subagent | Graph, policy pack, evidence contracts, grounding |
| `alan-ui` | subagent | React/TypeScript SPA, plugin shell, accessibility |
| `alan-reviewer` | subagent | Adversarial read-only review before QA/commit |
| `alan-qa` | subagent | Verification matrix and release verdict |
| `alan-docs` | subagent | Operator docs, architecture notes, ledger, handoff |

Routing rule: **the lead decides**. Do not launch a specialist just to read a
file the lead can read. Use `alan-explorer` when the map is unknown, and
`alan-reviewer` + `alan-qa` before any release commit.

---

## 12. How to execute any task

### Step 1 — Discover

- `git status`, `git log --oneline -6`, current branch.
- Read the relevant docs and code; do not assume a feature exists.
- For unknown areas, delegate to `alan-explorer`.
- Identify the approval/outbox/audit path if the task touches a write.

### Step 2 — Plan

Produce a short plan with:

- goal and non-goals;
- files to change;
- data/migration impact;
- approval/permission impact;
- test plan;
- rollback/verification.

Use the `alan-plan` command or `opencode/templates/task-brief.md`.

### Step 3 — Implement

- Small, focused changes.
- Idempotent, additive DDL only.
- Preserve tenant isolation and PII rules.
- Keep `MSOE_LLM_EXTERNAL=off` working.
- Add or update tests in the same change.

### Step 4 — Verify

Run the smallest relevant suite first, then the release matrix in §13. Record
exact commands and results. A green unit test is not a substitute for an
integration test when the change crosses the approval or DB boundary.

### Step 5 — Review

Use `alan-reviewer` for:

- approval bypass / direct send;
- tenant/PII leaks;
- destructive migration;
- offline regression;
- missing tests.

### Step 6 — Release gate

Use `alan-qa` and the `alan-verify` command. Do not commit or push on a red gate.

### Step 7 — Handoff

Update `docs/` and `IMPLEMENTATION-LEDGER.md` when behavior, contracts, env vars
or operations change. Use `opencode/templates/handoff.md`.

---

## 13. Verification matrix

### Fast, no external stack

```bash
# Agentic Alan targeted suites
python -m pytest test_agentic_loop.py test_agent_goals.py test_agent_api.py \
  test_agent_worker.py test_agent_events.py test_school_query.py \
  test_alan_schema.py test_alan_chat.py test_alan_tool_manifest.py \
  test_agent_run.py test_agent_tools.py test_agent_grounding.py \
  test_agent_policy.py test_agent_model_gateway.py test_agent_context.py \
  test_agent_result.py test_agent_production_path.py \
  test_agent_job_evals.py test_alan_brain_phase1.py \
  test_alan_policy_pack.py test_llm_provider.py -q

# Attendance/security gate
python -m pytest test_attendance_comms.py test_attendance_api.py \
  test_whatsapp_bridge.py test_family_digest_stage.py \
  test_family_inbox.py test_approval_preflight.py test_security.py -q
cd web && npx tsc --noEmit && npm test && npm run build
```

### Attendance-specific

```bash
make test-attendance
```

### Full local matrix (requires stack)

```bash
make demo-fast          # or make demo-gibbon
make test               # core Python suites + live API tests
make test-full          # default + Gibbon integration; always restores demo
npm --prefix web test
npm --prefix web run build
```

### Health/API smoke

```bash
curl -s http://127.0.0.1:8000/health | python -m json.tool
curl -s http://127.0.0.1:8000/api/v1/sis/status \
  -H "X-API-Key: $MSOE_API_KEY" | python -m json.tool
```

### Known environment caveats

- The full `make test` can fail if Neo4j, MailHog, the API container, or the
  Gibbon profile is not running. Those are environment failures, not product
  failures — record them explicitly.
- `test_sync_operational.py` and parts of `test_gibbon_writeback.py` need the
  live API/Gibbon/MailHog stack.
- Never “fix” an unrelated environment failure to make the suite green.

---

## 14. Coding conventions

- Python: standard library first; type hints; `from __future__ import
  annotations`; small functions; explicit return shapes.
- Prefer the existing module pattern: pure policy/domain functions, a service
  module, and a thin endpoint in `main.py`.
- New tables: `CREATE TABLE IF NOT EXISTS` + `ALTER TABLE ... ADD COLUMN IF NOT
  EXISTS` in both `schema.sql` and the owning module's `ensure_*_schema()`.
- New outbound actions: payload must carry `school_id`, recipient, evidence,
  idempotency key and `basis`.
- New read endpoint: `guardrail.assert_no_write(...)` where appropriate;
  tenant scope via `_reject_cross_school` / `_enforce_tenant_school`.
- React: reuse `web/src/components/Ui.tsx`; no new UI library; keep AR/RTL and
  accessibility; run `tsc`.
- Tests: deterministic, no real PII, no network unless explicitly mocked; use
  fixtures and `unittest.mock.patch`.
- Comments: explain *why*, not *what*. Keep the guardrail rationale visible.

---

## 15. Git, branches and release protocol

### Before Alan (done in ALAN-0)

The `grading-v1` work is committed and the tree is clean. `alan-v1` was created
from it:

```bash
git status --porcelain      # empty
git branch --show-current   # alan-v1
```

If `alan-v1` already exists, verify you are on it and that the tree is clean;
never recreate or force-reset it.

### Commit small

One logical change per commit. Suggested prefixes:

- `feat(attendance): ...`
- `fix(preflight): ...`
- `docs(alan): ...`
- `test(attendance): ...`
- `chore(opencode): ...`

### Never

- `git push --force` to shared branches;
- `git reset --hard` on shared work;
- committing `.env`, secrets, real student data, `my-video/`, `web/node_modules/`,
  `web/dist/`, or `scratch/`;
- mixing unrelated fixes in one commit.

### Release gate

A release commit requires:

1. targeted tests green;
2. web `tsc` + tests + build green;
3. `git diff --check` clean;
4. no secret/PII in the diff;
5. review findings addressed;
6. ledger/docs updated.

---

## 16. Security and privacy

- Secrets are env names only, never literals. `.env*` is gitignored.
- Never print tokens, API keys, MCP headers, parent phones, EIDs or emails in
  logs, test output, screenshots or model prompts.
- PII redaction is a product feature, not a test-only helper.
- Tenant isolation is checked at the endpoint, not only in the UI.
- The agent must not be able to reach a write tool. If you add a tool, its
  `effect` must be `read` or `propose`; `write` is refused at validation.
- Portal credentials: 1Password service account or manual login; no secrets in
  API/DB.

---

## 17. Common pitfalls

1. **Rendering a message and marking it “sent” without an approval row.**
   The family digest had this bug once; `stage_*` is the only correct path.
2. **Trusting the client for `school_id` or role.** Always derive from the
   authenticated session/API key.
3. **Adding a write tool to `agent/`.** It will be refused; do not try.
4. **Inventing a policy clause or student count when data is missing.**
   Return `NO_EVIDENCE` instead.
5. **Forgetting the curfew at approval time.** Staging and preflight both check.
6. **Treating a provider acceptance as delivery.** WhatsApp receipts update the
   ledger separately (`SENT → DELIVERED → READ`).
7. **Adding `DROP` or destructive migration.** Forbidden.
8. **Changing `main.py` without preserving existing routes.** Run the route
   smoke/test suite.
9. **Using `scratch/` as durable documentation.** It is gitignored. Move
   normative content into `docs/`.
10. **Starting Alan before `grading-v1` is clean.** Do not branch a moving tree.

---

## 18. Where to look

| Topic | File |
|---|---|
| Architecture | `docs/architecture.md` |
| Attendance | `docs/attendance-comms.md` |
| Email transport | `docs/email-transport.md` |
| Clinic | `docs/clinic.md`, `docs/clinic-demo.md` |
| Grading | `docs/grading.md`, `docs/grading-demo.md` |
| Security | `docs/security.md` |
| Gibbon | `docs/gibbon-operations.md`, `docs/gibbon-sso.md`, `docs/gibbon-writeback.md` |
| UAT / QA | `docs/real-world-uat.md`, `docs/QA-CHEAT-SHEET.md` |
| First run | `docs/first-run.md`, `docs/STAGE-RUNBOOK.md` |
| Agent trace | `docs/planning/agent-run-trace-spec.md` |
| Attendance plan (local) | `scratch/ATTENDANCE-COMMS-STAGING-PLAN.md` |
| Alan plan | `docs/planning/alan/README.md` |

---

## 19. Definition of done

A task is done only when:

- the behavior matches the request and the North Star;
- the approval/outbox/audit path is preserved;
- tenant, PII, curfew and offline rules are preserved;
- new behavior has tests (unit + integration where it crosses DB/approval);
- the relevant verification matrix is green;
- docs/ledger updated if contracts or operations changed;
- no secrets, real PII or generated artifacts are staged;
- the handoff states exact commands, results and any remaining blockers.

If any of those is false, the task is **not done**.

---

## 20. Quick commands

```bash
# State
git status --short
git log --oneline -8

# Python
python -m pytest <files> -q
make test-attendance

# Web
cd web && npx tsc --noEmit && npm test && npm run build

# Stack
make demo-fast
make demo-gibbon
make test
make test-full

# OpenCode setup
make opencode-sync
make opencode-check

# Health
curl -s http://127.0.0.1:8000/health | python -m json.tool
```

---

## 21. Open questions / known debt

- `main.py` is large; prefer extracting a service module over adding more
  endpoint-local logic.
- `scratch/` is local-only; the Alan plan is already normative in
  `docs/planning/alan/`.
- The full test suite depends on the local stack; document environment
  failures separately from product failures.
- WhatsApp template names must exist in Meta Business Manager before production
  delivery; the code only sends the staged template name/variables.
- Email via Composio requires the school's Gmail account to be connected to
  Composio; Alchemist never sees the Google token.
- `alan/` is not created yet. Do not pretend it exists.

---

## 22. The one-paragraph brief

Alchemist is a school-operations layer beside an existing SIS. Alan is its
proactive agent persona and plugin. Alan reads the canonical roster, reasons over
a policy-grounded knowledge graph, renders evidence-backed artifacts, and stages
every external action for named human approval. The system is built around one
promise: **accurate information, grounded in the school's data and MoE policy,
with no unknown writes.** Every change in this repository must preserve that
promise.
