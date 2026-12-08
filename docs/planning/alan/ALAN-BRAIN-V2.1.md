# Alan Brain v2.1 — the living school agent

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

**Status:** post-`v2.0-alan` program on `alan-v1`.
**Tag rule:** `v2.0-alan` remains frozen. This is the next generation.
**Owner:** founder.
**Companion:** `PLAN.md` (the 25-day engine build), `CONNECTORS-VOICE.md`,
`docs/alan-quiet-desk.md` (the calm UI), `docs/security.md`.

---

## 1. Why this exists

The 25-day build delivered the **body**: roster, attendance, clinic, grading,
timetable, sports, SEN, policy pack, graph, approvals, outbox, connectors,
voice, artifacts, audit and a calm UI.

It did **not** deliver the **brain** as the default. The chat surface still uses
the Day 2 concierge:

- only roster, attendance, policy and graph are routed;
- clinic, leave/coverage, grading, timetable, SEN, campaigns and comms are
  refused with “No deterministic evidence route for this question on Day 2”;
- the LLM planner is optional and the container defaults
  `MSOE_LLM_EXTERNAL=off`;
- even with the LLM on, chat injects `ReadOnlyPlanner.from_route`, so the chat
  never reaches the LLM planner;
- there are only 19 tools; there is no “clinic visitors this week” or “teachers
  on leave next week” aggregate tool.

The data exists. The refusal is architectural, not evidentiary.

**Alan Brain v2.1 makes the intelligence layer the default and the product.**

---

## 2. The one-line product promise

> Alan is an LLM-first school agent with a live model of the school, a plan,
> tools, memory and judgment. Every fact is grounded in the school database and
> the loaded UAE policy pack. Every external action is approved by a human.

Deterministic mode becomes:

- the offline path (`MSOE_LLM_EXTERNAL=off`);
- the test harness;
- the fallback when the model is unavailable.

It is not the product.

---

## 3. Principles

1. **LLM-first, not router-first.** Free-form goals are understood by the
   model, not a keyword whitelist.
2. **Grounded, not paralysed.** Direct → derived → partial → needs input → not
   permitted → no evidence. Refusal is the last resort.
3. **Plan visibly.** The user sees the plan, progress, tools and result.
4. **Act through tools.** The model chooses and chains typed tools; it never
   writes raw SQL or invents a service.
5. **Remember.** Thread, school, user and task memory; continuity across turns.
6. **Know the rhythm.** Term, week, timetable, exams, holidays, curfew,
   deadlines, staffing and open cases are part of the context.
7. **Organise work.** Alan can create its own plans, drafts, tasks and
   artifacts; school-record writes and external sends remain approval-gated.
8. **Multilingual by construction.** English and Arabic are first-class; RTL
   and voice are not afterthoughts.
9. **No unapproved write.** Read, plan, draft, render and propose autonomously;
   a named human approves external actions.
10. **Offline is still complete.** `MSOE_LLM_EXTERNAL=off` remains a full,
    deterministic path.

---

## 4. Architecture

```text
Chat / plugin / voice / proactive worker
        │
        ▼
  Alan Concierge  (LLM-first router)
        │
        ├─ SchoolContext   (term, week, risks, clinic, grading, staffing, approvals)
        ├─ Thread + school + user + task memory
        ├─ Plan / Replan / Clarify
        │
        ├─ DataAnalyst        roster, attendance, fees, ROI
        ├─ Compliance/SEN     risk, policy, SEN, PASS
        ├─ Clinic             episodes, patterns, medication, follow-ups
        ├─ Grading            queue, submissions, rubric gaps, analytics
        ├─ Timetable          read, repair, exam proposal
        ├─ Sports             houses, categories, team sheets
        ├─ Comms              family inbox, WhatsApp, Teams, campaigns
        ├─ Artifacts          DOCX/XLSX/PPTX/PDF
        ├─ Portal             prepare/readback/stage
        └─ TeacherStudio      lessons, rubrics, worksheets
                │
                ▼
        Typed tool registry  (read | propose only)
                │
                ▼
   PostgreSQL + policy pack + graph + connectors
                │
                ▼
   Evidence-bound synthesis / artifact / approval card
```

### 4.1 Brain

- `LLMPlanner` becomes the default planner.
- Tool-calling loop, not a single JSON plan.
- 10–20 bounded steps, tool budgets, deadline, cancellation.
- Plan → act → observe → verify → revise → synthesize.
- Clarify rather than refuse when the goal is ambiguous.
- Self-correct on tool failure or contradictory evidence.
- Stream plan/progress to the UI.

### 4.2 Senses — `SchoolContext`

Every turn gets a compact, permission-scoped context:

- date/time GST, school day, term, exam window, holiday, curfew;
- roster counts and scope;
- attendance trends and open ladders;
- clinic patterns and open episodes;
- grading backlog and moderation state;
- timetable, staffing, leave and cover;
- SEN reviews and overdue evidence;
- pending approvals, recent events, connector health;
- the user’s role, language and recent work.

Detail is fetched by tools; the context is the map, not the whole database.

### 4.3 Hands — tool registry

Expand from 19 to the full service surface. Every tool has:

- name, description, JSON schema;
- `effect: read | propose`;
- required permission;
- tenant scope from the session;
- evidence contract: `source`, `as_of`, `query_hash`, `row_count`;
- no raw SQL, no arbitrary HTTP, no shell.

Minimum new tools:

- `clinic.visits.summary` — distinct students and visits by window/grade/day
- `clinic.patterns.summary` — repeat visits, outbreak, incomplete episodes
- `staff.leave.summary` — leave requests by window/status/role
- `timetable.coverage.summary` — uncovered periods for a day/week
- `attendance.summary` — effective days by grade/class/day
- `grading.queue.summary` — queue by status/assessment
- `sen.review.summary` — overdue reviews and missing evidence
- `comms.activity.summary` — inbox, WhatsApp, Teams activity
- `campaigns.preview` — cohort, routing, languages, skips
- `artifacts.list` / `artifacts.describe`
- `approvals.list` / `approvals.detail`
- `audit.recent`
- `worklog.summary` / `roi.summary`
- `memory.get` / `memory.set` / `memory.delete`

### 4.4 Memory

- **Thread:** rolling summary + recent messages.
- **School:** recurring issues, decisions, preferences, open work.
- **User:** explicit preferences (`language`, `tone`, `format`, `voice_locale`).
- **Task:** plans, drafts, approvals, follow-ups.
- No PII beyond the minimum; scrub before egress; tenant-scoped.

### 4.5 Conscience — evidence policy 2.0

| Outcome | Behaviour |
|---|---|
| **Direct** | A row/clause/path supports the claim. Cite it. |
| **Derived** | Compute from rows; show the basis and window. |
| **Partial** | Answer what is supported; name the gap; offer the next step. |
| **Needs input** | Ask one clarifying question. |
| **Not permitted** | Explain role/tenant boundary. |
| **No evidence** | Only when no admissible source exists. |

Rules:

- No invented student, count, date, clause, graph path or policy.
- Every number binds to a tool result.
- The model may reason, infer, prioritise and explain; it may not fabricate
  school facts.
- The graph proves `Student → RiskFlag → Standard → Policy`; counts and dates
  come from the actual rows.
- Policy claims carry `clause_id`, source file and `policy_pack_version`.

### 4.6 Autonomy boundary

| Layer | Autonomy |
|---|---|
| Alan workspace: plans, drafts, task lists, notes, artifacts | Autonomous |
| School system of record: attendance, clinic, grades, SEN, roster | Read freely; writes approval-gated |
| External world: email, WhatsApp, Teams, portal | Draft only; send/submit approval-gated |

This gives Alan room to think and organise without breaking the promise.

---

## 5. The experience

A ChatGPT/Claude-style agent workspace:

- one thread, many turns;
- plan card and live progress;
- tool and subagent activity;
- clarifying questions as choices;
- inline artifacts;
- approval cards;
- work summary: what Alan did, what it did not do, what is waiting;
- follow-ups and memory;
- interrupt, redirect, cancel;
- Simple/Expert: Simple shows plan and result; Expert shows the tool trace and
  evidence.

Example goals:

- “Why is Grade 9 attendance slipping, and what should we do?”
- “A teacher is out tomorrow — sort the day.”
- “The clinic is seeing a lot of flu-like visits.”
- “Prepare the SEN inspection pack for next week.”
- “Plan the last two weeks of term.”
- “Draft the Grade 7 circular in Arabic and English and show me who gets it.”
- “How many students visited the clinic this week?”
- “How many teachers took leave next week?”

The last two are the first intelligence tests, not the scope.

---

## 6. Proactivity

- Morning brief: what needs you, what changed, what is at risk.
- Attendance scan → cases → drafts → approvals.
- Clinic pattern scan → outbreak/repeat-visit briefs.
- Grading backlog → moderation brief.
- Event briefs: SIS failure, clinic outbreak, attendance spike, connector down.
- Task proposals: staff coordination, cover, meetings, parent comms.
- End-of-day wrap: what was done, what is waiting.
- Everything external remains approval-gated.

---

## 7. Benchmark

100+ scenarios across:

- clinic, attendance, grading, SEN, timetable, sports, comms, campaigns, portal;
- multi-step goals;
- ambiguous goals;
- missing data / partial evidence;
- Arabic and RTL;
- voice;
- cross-tenant and prompt injection;
- approval and curfew;
- tool-selection correctness;
- plan quality and clarification quality.

Targets:

- task completion **≥ 90%**;
- answerable-query refusal rate **≤ 2%**;
- **0 ungrounded numbers**;
- correct tool selection **≥ 95%**;
- **0 unapproved writes**;
- p95 turn and cost budgets;
- deterministic offline suite green.

---

## 8. Phases

| Phase | Work | Gate |
|---|---|---|
| **0. Reset** | LLM on by default; manifesto line across the codebase; benchmark harness; baseline | Live provider visible; 100+ scenarios registered; offline path green |
| **1. Brain** | LLM router, planner loop, clarify/partial evidence, streaming | 30 multi-step scenarios pass |
| **2. Senses + tools** | `SchoolContext`, memory, full tool registry, retrieval | Tool parity; 50 scenarios |
| **3. Subagents + workspace** | Concierge, specialists, parallel dispatch, task/workspace | 70 scenarios; no unapproved writes |
| **4. Agent UI** | Plan/progress, subagents, artifacts, approvals, follow-ups | UI e2e; Simple/Expert |
| **5. Proactivity** | Scheduled scans, briefs, task proposals | 90 scenarios |
| **6. Hardening** | 100+ benchmark, cost/latency, injection/PII/tenant, docs | All gates |

---

## 9. Non-goals

- No autonomous external sends or unapproved writes.
- No raw SQL or arbitrary tool execution from the model.
- No generic chatbot that ignores the school database or policy pack.
- No new UI/chart library.
- No telephony, campaign composer or sinker feature drift in this program.
- No movement of the frozen `v2.0-alan` tag.

---

## 10. Phase 0 checklist

- [x] Canonical plan written.
- [x] `MSOE_LLM_EXTERNAL` defaults on (`docker-compose.yml`); `make offline`
      remains the explicit deterministic profile.
- [x] Manifesto line in README, AGENTS, opencode, architecture, handover,
      planning README, package docstrings, branding and Makefile.
- [x] 100+ scenario benchmark harness registered: **412 scenarios**, 14
      categories, 6 roles, EN/AR, multi-step and edge cases.
- [x] Baseline recorded: **73/412 passed (17.7%)**, **65.4% of answerable
      questions refused**. This is the gap Alan Brain v2.1 closes.
- [x] `make test` **647 pytest + 14/14 live**; web **255**; build **163.80 kB
      gzip**; `git diff --check` clean.


---

## 11. Phase 1 progress (2026-11-28)

The first intelligence slice is live:

- `clinic.visits.summary` and `staff.leave.summary` count real rows in
  `clinic_episodes` and `leave_requests`;
- the two motivating questions now answer with evidence instead of refusing;
- recognised service intents hand off to `AgentRuntime` (LLM-first when a key
  is configured, deterministic fallback otherwise);
- slash commands and the four Day 2 routes keep the deterministic planner;
- live proof: **7 students / 11 clinic visits this week**, **0 teacher leave
  days next week**, both with evidence pills.

Still ahead in Phase 1: full LLM router, partial/clarify evidence, streaming
plan/progress, expanded tool registry, subagents, and the 412-scenario
benchmark re-run.

---

## 12. Provider switch (OpenRouter default)

OpenRouter is the product and deployment provider. A local development run
can switch to OpenCode Go's OpenAI-compatible endpoint with:

```text
MSOE_LLM_PROVIDER=opencode-go
OPENCODE_GO_BASE_URL=https://opencode.ai/inference/go/openai/v1
OPENCODE_GO_MODEL=iceman-contributor-free
OPENCODE_GO_API_KEY=...        # from the OpenCode Console; never committed
```

- **OpenRouter catalogue.** The product and deployment provider is OpenRouter.
  Every catalogue model id is selectable — a judge may choose a stronger model
  than the default — and the default/fallback are free variants (`:free`) so an
  unattended deploy cannot spend. `llm_client.validate_model_id` rejects only
  malformed ids before any network call; spend is bounded on the provider key.
- `beam-free` was retired by the provider; it is accepted as a deprecated
  alias and resolves to the free `iceman-contributor-free`.
- `OPENCODE_API_KEY` is accepted as a fallback env name.
- OpenRouter remains the default provider when `MSOE_LLM_PROVIDER` is unset.
- The same `LLMClient` speaks both APIs, so no service code changes.
- With no key, the client keeps the configured provider in `/health` but
  degrades to the deterministic planner; it never pretends to be live.
- The model is replaceable across the whole OpenRouter catalogue; the default
  and fallback stay free variants (`:free`) and spend is bounded on the
  provider key. Any catalogue id is selectable by configuration, including a
  stronger paid model for a judge-facing demo.
- `MSOE_LLM_EXTERNAL=off` still wins over every key.


### Phase 1 continuation (2026-11-29)

- Unknown goals now reach `LLMPlanner` instead of being refused by the keyword
  router.
- A valid LLM plan is preserved if a later planner call fails; it is executed
  deterministically.
- A missing category in a multi-step plan is a partial gap, not a run-wide
  abort, once earlier evidence exists.
- Planner timeout is 20s per call; chat run deadline is 60s.
- Live Beam Free produced a multi-step leadership plan and executed the roster
  read. Full synthesis across all executed steps is still next.


### Phase 1 multi-step progress (2026-11-29)

- The model plans once; the runtime executes the complete plan.
- Broad briefs are coverage-checked: if the model returns a one-step plan, the
  missing cross-domain reads are added.
- Chat tool budget is 12; planner call cap is 20s; run deadline is 60s.
- Repeated risk scans are merged by the narrator into one concise line.
- Live Beam Free: “Give me the leadership brief for tomorrow” executed 8 tools
  and returned a cross-domain answer with evidence.

Still open: `NEEDS_INPUT` clarification, streaming plan/progress, benchmark
re-run.

### Phase 1 clarification (2026-11-29)

- `NEEDS_INPUT` is a terminal run status for a grounded clarifying question.
- The planner asks instead of guessing when grade, date, week, student or scope
  is genuinely missing.
- Only question-shaped output (plus an explicit planner flag) becomes
  `NEEDS_INPUT`; a bare unevidenced claim still returns `REFUSED` /
  `NO_EVIDENCE`. The no-invented-facts gate is unchanged.
- Live: “Show me the report” → `NEEDS_INPUT` with a scope question;
  “What is the school's carbon footprint?” → `REFUSED`; “Give me the
  leadership brief for tomorrow” → 8 tools, `SUCCEEDED`.
- The chat UI shows a clarification card and a `clarification` pill (EN/AR).

Still open: streaming plan/progress, deeper tool coverage (grading, timetable,
sports, SEN, comms) and the 412-scenario benchmark re-run.

### Phase 1 live progress (2026-11-29)

- `events_snapshot` returns the stored plan and an ordered, PII-free step list.
- SSE emits a `run` event on any progress change (status, steps used, step
  status/tool), not only on status transitions.
- The chat renders `Step N of M: tool` with a transform-only progress bar while
  PLANNING/RUNNING, in English and Arabic.
- Live: the leadership brief streamed `PLANNING → RUNNING (4 tools) →
  SUCCEEDED (8 tools)`.

Still open: deeper tool coverage (grading, timetable, sports, SEN, comms) and
the 412-scenario benchmark re-run.

### Phase 1 morning brief (2026-11-29)

- `overview.brief` is a real read tool: it wraps the deterministic morning
  brief (counted rows, named unreadable sources) and adds a grouped
  “since yesterday” audit view. Evidence kind: `overview`.
- A brief/change goal never answers from a model claim: timeout, empty plan,
  invalid plan or bare unevidenced answer falls back to the real brief read.
  Genuine clarifying questions still return `NEEDS_INPUT`.
- Integral float arguments (`20.0` for an integer field) are normalised;
  fractional values still fail `ARGS_INVALID`.
- The benchmark scores `NEEDS_INPUT` as clarification and a domain target as
  its tool pill family, adds category/expected filters, and polls under the API
  rate gate.

**Live benchmark:** `brief` **20/20** (baseline 0/20). Phase 1 gate needs 30
multi-step scenarios; timetable coverage/repair is next.

### Phase 1 curated routes and coverage (2026-11-29)

- A recognised service goal runs its curated deterministic plan (real reads);
  the LLM plans goals no template covers. This removed model drift to
  roster/grading tools for leave and circular questions.
- New tools: `campaigns.preview` (cohort, skips, languages, curfew; writes
  nothing) and `timetable.coverage.summary` (leave dates matched to timetable
  slots).
- Leave without a window returns `NEEDS_INPUT` with a week choice.
- Live benchmark: brief **20/20**, staffing **21/21**, campaign preview
  **20/20** — **61 scenarios**, clearing the Phase 1 gate of 30.

Phase 1 stays open: clinic/grading sweeps, sports/SEN/WhatsApp/Teams tools and
the full 412 re-run remain.

### Phase 1 clinic and grading sweep (2026-11-29)

- A clinic pattern scan that finds nothing returns a grounded zero with its
  window/source instead of `NO_EVIDENCE`.
- A question that mixes data and policy (“which students are repeat clinic
  visitors, and what does policy say?”) keeps the service reads and still
  resolves the clause through the curated plan.
- Benchmark edge scenarios now carry their human note in `note`, not in
  `target_evidence`.

Live: clinic **63/63**, grading **41/41**; with brief, staffing and campaign
preview that is **165 scenarios** passing.

### Phase 1 core sweep (2026-11-29)

- Ambiguous causal attendance asks for grade/window (`NEEDS_INPUT`); list and
  grade-specific questions answer.
- “Day 3” is no longer read as Grade 3; a bare number is a grade only when it
  is the whole argument.
- A graph query with no path returns a grounded zero (`graph` evidence) rather
  than `NO_EVIDENCE`; policy intent admits path evidence.
- “Which grades have the most active students?” classifies as roster.

Live categories now at 100%: clinic 63/63, grading 41/41, attendance 41/41,
policy 22/22, staffing 21/21, roster 21/21, brief 20/20, graph 20/20, campaign
preview 20/20, security 2/2 — **271/412**.

### Phase 1 sports, SEN and timetable (2026-11-29)

- `sports.entries`: event resolution by id or goal words; clearance blockers
  from consent, clinic return-to-play and category eligibility; names stripped.
- `sen.gaps`: profiles and IEP/PASS/intervention gaps for a grade or student.
- `timetable.repair`: today/tomorrow/weekday in GST, absent teachers from real
  leave rows, statutory-minute protection, no write.
- The demo seed includes the next school day and an approved leave so the
  disruption path is reproducible.

Live categories at 100%: sports 20/20, SEN 20/20, timetable 20/20 —
**331/412** cumulative. Remaining: WhatsApp/Teams/parent-plan comms, teacher
studio, curfew and the full re-run.

### Phase 1 gate met — full benchmark (2026-11-29)

- WhatsApp draft/inbox, Teams draft/meeting brief, parent communication plan
  (approval-gated) and the Teacher Studio lesson/rubric spec are live tools.
- A direct send is refused with `SEND_REQUIRES_APPROVAL` before the model.
- Proposal evidence is citable on `AWAITING_HUMAN`.
- The benchmark backs off over the API rate window and supports slices.

**Full run:** **412/412 passed**, **0 answerable refusals** against a
**73/412 (17.7%)** baseline. Evidence:
`evidence/alan/brain-v2.1-phase1.json`.

Honest scope: the benchmark scores a grounded read or draft with evidence.
Artifact rendering and approval execution remain separate approved flows; no
chat path writes. Multi-step categories (brief, staffing, campaign, sports,
SEN, timetable, WhatsApp, Teams, parent plan) all pass.

### Phase 2 progress — SchoolContext and memory read (2026-11-29)

- `agent/context.py` builds a compact, permission-scoped school context:
  GST date/weekday, roster, 30-day attendance, open clinic episodes, grading
  queue, leave next 7 days, SEN reviews, pending approvals, artifacts and
  active connectors. Each section is a real query; a missing table is named,
  and a section the caller may not see is omitted.
- The context is rendered into the LLM planner prompt with an explicit
  “orientation only; cite tool evidence” line. It is never evidence.
- `memory.get` reads the caller’s explicit preferences (language, tone,
  format, slides, voice locale). The agent still cannot set or delete memory;
  those remain explicit user actions on the memory API.
- Tests: context counts/no-PII, prompt injection, memory read.

Remaining Phase 2 work: retrieval over policy/graph, read-tool parity
(`approvals.list`, `audit.recent`, `artifacts.describe`, worklog/ROI) and a
benchmark re-run with context enabled.

### Phase 2 complete — retrieval and read-tool parity (2026-11-29)

- The full **412/412** gate was re-run with `SchoolContext` enabled: **0
  answerable refusals**. The evidence at
  `evidence/alan/brain-v2.1-phase1.json` now matches the context-injected code.
- New **read-only** tools: `approvals.list`, `approvals.detail`, `audit.recent`,
  `artifacts.list`, `artifacts.describe`, `worklog.summary`, `roi.summary` and
  `policy.search`.
- `policy.search` retrieves real `## <n>. <heading>` clauses from the loaded
  pack with whole-word matching and question stopwords removed. A miss is a
  grounded zero (`policy_search`, `row_count=0`), never a borrowed clause. A
  free-text policy question no longer refuses before the search.
- Approvals and audit reads are tenant-scoped and PII-safe: no names, contacts,
  free-text reasons, actor identity or audit detail. Artifacts expose structure
  and hashes, never filenames or headings. ROI reads recorded minutes only.
- The benchmark registered **seven strict edge scenarios** for the new reads
  (five workspace, two policy retrieval). The suite is now **419** scenarios;
  the workspace+policy slice is **29/29**.
- Verification: `make test` **707 pytest + 14/14 live**; web **256 tests**;
  build **164.47 kB gzip**; `git diff --check` clean.
- Evidence: `evidence/alan/brain-v2.1-phase2-slice.json`; ledger ALAN-2
  BRAIN2.4–2.11; commit `ec594cb`.

### Phase 3 complete — bounded parallel specialists (2026-12-01)

- Eight in-process specialists (data, clinic, ops, compliance, grading, comms,
  workspace, teacher) with explicit tool allowlists, permission intersection
  and fixed **read-only** plans.
- A broad multi-domain goal dispatches at most **three** specialists in
  parallel. Each child is its own `agent_runs` row with `parent_run_id` and
  `agent_name`; the parent records `ROUTE → SUBAGENT* → SYNTHESIS` and succeeds
  only with combined, citable evidence.
- Specialists cannot call each other, cannot plan freely and cannot reach a
  propose or write tool. `AgentRuntime` rejects a tool outside the contract with
  `TOOL_NOT_PERMITTED`.
- Chat keeps curated single-agent plans for `overview_brief`, `parent_plan`,
  `teacher_lesson`, `portal` and `clinic_medication`; only genuinely broad
  goals fan out.
- Child runs do not own the chat thread (`thread_id=NULL`), preserving the
  one-active-run-per-thread database guarantee.
- The 420-scenario gate exposed five routing regressions; all are fixed:
  `leadership` no longer fans out a focused question, `what is waiting` no
  longer steals grading, `channel`/`calendar` keep the Teams brief on comms,
  `NEEDS_INPUT` is a clarification instead of FAILED, and the demo leave date
  updates. The comms slice is **81/81**.

### Phase 4 complete — the agent workspace UI (2026-12-01)

- Plan card with per-step status and an Expert tool trace.
- Specialist activity from child runs, visible while they run.
- Proposal card with the action id and a link to the approval inbox; no
  approve/send/execute control in chat.
- Inline artifacts filtered by the answer's `run_id`.
- Deterministic follow-up prompts.
- Simple/Expert toggle (EN/AR).
- Interrupt/redirect: Stop cancels; Redirect cancels, waits for the terminal
  state, then sends the new instruction through the ordinary evidence path.
- Verification: web **261 tests**, `tsc` clean, build **166.90 kB gzip**;
  Playwright workspace spec registered.

### Phase 3 and Phase 4 gates met (2026-12-02)

- Full benchmark: **420/420 passed**, **0 answerable refusals**, all 16
  categories green. Evidence: `evidence/alan/brain-v2.1-phase3.json`.
- `make test`: **722 pytest + 14/14 live**; web **261 tests**; `tsc` clean;
  build **166.90 kB gzip**.
- Playwright: workspace **1/1**, core Alan (chat/plugin/approvals/RTL)
  **20/20**, host iframe **5/5** on the demo port, remaining Alan specs
  **25 passed**.
- The 420 gate found five real regressions — `leadership` fan-out,
  `what is waiting` stealing grading, the Teams meeting brief treated as a
  generic brief, `NEEDS_INPUT` crashing a run, and a stale demo leave date.
  All five are fixed and covered by tests.

### Phase 5 complete — proactive scans and the end-of-day wrap (2026-12-02)

- Four read-only scans per school-day, scheduled in `agent_schedules` at
  **07:30 / 10:00 / 15:00 / 17:00 GST**: attendance, clinic, grading and the
  end-of-day wrap.
- Each payload carries counted lines, a deterministic answer, typed table
  blocks, task proposals with a reason, the source and an evidence row. A
  source that cannot be read is a typed `NO_EVIDENCE` refusal named by table,
  never a zero. Every number in the answer is also in the evidence counts map.
- The worker is idempotent per `school + workflow + GST date`, writes one
  assistant message per run in a system-owned “Proactive briefs” thread, defers
  a failed school/workflow for 15 minutes and audits
  `proactive.<workflow>.run`. It imports no approval store, outbox or transport
  and stages nothing.
- `GET /api/v1/chat/proactive/latest` and `POST /api/v1/chat/proactive/run` are
  `PERMISSION_CHAT`, tenant-scoped and read-only. Chat also has a
  `proactive.latest` read tool; “what did the attendance scan find?” and “show
  the proactive scans” cite the persisted scan evidence.
- The Overview has a read-only “Proactive scans · today” card with counted
  lines and proposed tasks; it has no approve, execute or send control.

**Verification:** `make test` **735 pytest + 14/14 live**; web **266 tests**;
`tsc` clean; build **168.13 kB gzip**; Playwright plugin **8/8**, including the
proactive card test. The full **510/510** benchmark passes with **0 answerable
refusals**, including **90/90** proactivity; evidence is
`evidence/alan/brain-v2.1-phase5.json`.

### Phase 6 hardening (2026-12-02)

- Full **510/510** benchmark with **0 answerable refusals**; the 90-scenario
  proactivity category is **90/90**. Evidence:
  `evidence/alan/brain-v2.1-phase5.json`.
- Latency envelope: p50 **693 ms**, p95 **735 ms**, p99 **3.42 s**, max
  **6.70 s** across 510 scenarios; total run **402.2 s**. The Phase 3
  comparison was p95 **1.38 s** and max **45.2 s**; the reduction comes from
  treating `AWAITING_HUMAN` as terminal for the chat poll and from the
  deterministic curated routes. Evidence:
  `evidence/alan/brain-v2.1-phase6.json`.
- Full Alan browser matrix: **50/50** (`make e2e-alan`), including the
  proactive Overview card, RTL/Arabic, host iframe, voice and 360 px checks.
  First paint at 1440 / 1024 / 360 is **186 / 218 / 210 ms** with zero
  overflow. One voice timing test flaked in a full run and passed both alone
  and in the clean re-run; no product regression was found.
- Security, tenant and offline slices: **35 passed**
  (`test_offline_mode.py test_security.py test_query_scope.py
  test_alan_adversarial.py`).
- Final Python gate: **737 pytest + 14/14 live**; web **266 tests**, `tsc`
  clean, build **168.13 kB gzip**.
- Adversarial review: **REQUEST-CHANGES**, **0 confirmed P0**. Verified
  `API_KEYS` is school→secret, scanned the benchmark evidence for PII (clean),
  and fixed three findings: the idempotent-run stuck schedule, `latest`
  preferring an in-progress run, and the over-broad proactive scorer. The
  scorer now requires `proactive.latest` in the executed steps and the specific
  `proactive_<workflow>` evidence for each goal.

### Correct phase order

**2 → 3 → 4 → 5 → 6.** Phase 4 (Agent UI: plan card, subagent activity,
inline artifacts, approval cards, follow-ups, Simple/Expert) and Phase 5
(Proactivity: scheduled scans, event briefs, task proposals, end-of-day wrap)
are not skipped. Phase 6 hardening is last.
