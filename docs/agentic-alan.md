# Agentic Alan — operator and developer guide

**Status:** implemented in the `alan-v1` working tree; not yet release-gated.
**Date:** 2026-12-04.
**Normative plan:** [`planning/alan/AGENTIC-ALAN-FINAL-PLAN.md`](planning/alan/AGENTIC-ALAN-FINAL-PLAN.md).

## What changed

The live Alan path is no longer a keyword router or a plan-once workflow
manager. It is an iterative agent:

```text
goal or event
  → model decision
  → validated typed tool call
  → real observation + evidence
  → model continues / revises / asks / prepares a proposal
  → grounded answer or named-human approval
```

Code still owns tenant scope, permissions, PII, curfew, budgets, cancellation,
evidence verification, approvals, outbox and audit.

## Core modules

| Module | Responsibility |
|---|---|
| `agent/model_gateway.py` | Strict JSON decision protocol, tool/ask/refuse/finish actions, one repair retry, public summaries only |
| `agent/agentic_loop.py` | Iterative `AgenticPlanner` over the existing `AgentRuntime`; default `agentic` mode, deterministic offline fallback |
| `agent/result.py` | Structured findings, interpretations, recommendations, assumptions and gaps |
| `agent/grounding.py` | Evidence/date/number/clause/domain verification, citation rebinding and gap handling |
| `agent/school_query.py` | Declarative reads over allowlisted views; tenant injection, bound values, row cap, timeout, no raw SQL |
| `alan/goals.py` | Durable goals, safe run events, leases, permissions snapshot and status machine |
| `alan/agent_api.py` | `/api/v1/agent/home`, goals, goal events, pause/resume/cancel, pulse and status |
| `alan/durable_worker.py` | Lease claim, heartbeat, one bounded wake through the agent loop, restart recovery |
| `alan/events.py` | PII-safe proactive inbox, dedup, leases and event-to-goal dispatch |
| `web/src/components/agent/` | Agent-first home, composer, threadline, goal rail, work panel and Pulse |

## Runtime modes

| Environment | Behavior |
|---|---|
| default / `MSOE_ALAN_EXECUTION_MODE=agentic` with a provider | Iterative model loop |
| `MSOE_LLM_EXTERNAL=off` | Complete deterministic offline path |
| `MSOE_ALAN_EXECUTION_MODE=legacy` | Migration compatibility path |
| `MSOE_ALAN_EXECUTION_MODE=deterministic` | Deterministic path only |
| `MSOE_ALAN_DURABLE_WORKER=on` | Start the durable goal worker at API boot |
| `MSOE_ALAN_EVENT_WORKER=on` | Start the proactive event worker at API boot |

Budgets are owned by the deployment, never the request body. Chat defaults to
12 tools, 12 model calls and 120 s; Cowork defaults to 24 tools, 18 model calls
and 300 s. `MSOE_ALAN_CHAT_*` / `MSOE_ALAN_COWORK_*` tune each surface and the
legacy `MSOE_ALAN_MAX_MODEL_CALLS` overrides both. "Deep" effort does not widen
the envelope.

Workers can also run as modules:

```bash
python -m alan.durable_worker
```

The event worker is started through `alan.events.EventWorker`; it has no
separate CLI yet.

## Durable execution

- Chat runs keep the existing one-active-run-per-thread guarantee.
- Durable goals have `ACTIVE`, waiting, scheduled, paused and terminal states.
- The worker claims due `ACTIVE` goals with `FOR UPDATE SKIP LOCKED`, renews a
  lease, rechecks the role's current permissions and runs the same agent loop.
- Expired leases are recovered; the old run is cancelled before a new one is
  started.
- Pausing, resuming and cancelling a goal changes only Alan workspace state;
  they never stage an approval, send or write a school record.

## Governed school reads

`school.query` accepts a declarative view/fields/filters/aggregates object, not
SQL. The server:

- filters the view catalogue by the authenticated role;
- injects `school_id`;
- binds every filter value;
- allows only declared fields, operators and aggregates;
- rejects `contains` on non-searchable fields;
- clamps row limits and applies a statement timeout;
- returns the same error for unknown and forbidden views;
- records a query hash, source, as-of and row count as evidence.

Domain tools remain authoritative for effective absence days, medication,
grading publication and other regulated calculations.

## Grounded synthesis

Every executed tool returns a citable evidence contract, not only prose:

- `policy.lookup` carries the clause text, risk type, standard code and policy
  reference;
- `attendance.classify` carries raw and effective days, the escalation stage
  and the Friday/holiday double-counted dates;
- `clinic.visits.summary` carries the distinct student count, visit count and
  dated per-day rows;
- every tool carries an exact evidence id and the domains it covers.

The final result is verified against the run's persisted evidence before it can
be shown:

- each finding must cite real ids from this run;
- every number, date and policy clause in a finding must resolve inside its
  cited evidence, and the answer is checked against the whole run;
- naming a domain requires evidence from that domain in a finding, and the
  answer itself may not introduce a domain the run never touched; only the
  answer's own action or gap sentences are exempt, so a factual claim hidden in
  recommendations cannot widen what the answer may assert. A missing-source
  statement is allowed only when the domain truly has no evidence;
- a real claim bound to the wrong id is rebound to the evidence that supports it;
  rebinding changes the citation only, never the finding text;
- an artifact or proposal id the run did not produce is refused, including when
  the run produced none;
- the provenance date may appear in the answer, never as an invented school fact
  inside a finding.

A rejected synthesis gets one repair turn with the concrete violations. The
same verifier runs again; a second failure is a typed refusal. The planner
receives date/weekday orientation only, so pre-run snapshot counts cannot leak
into an answer the run cannot cite.

When the goal asks for a brief, report, pack or deck, the runtime gives the
model one reminder to render a matching `artifact.*` document from the run's
evidence. Rendering is a read effect: no approval, no send, no school-record
write. If the reminder does not produce a file, the outcome carries an explicit
gap instead of implying one exists.

## Proactive events

Committed school changes are written to `agent_events` after their transaction.
Events are deduplicated by `(school_id, source, dedup_key)`, claimed with a
lease and converted by `EventWorker` into a durable Cowork goal. The same agent
loop investigates that goal.

Current instrumentation: clinic episode opened/closed, family notification
received, grading submission received, attendance sync completed, approval
decided (approved/rejected), connector sync completed and policy pack updated.
Attendance/connector syncs coalesce inside a debounce window. Quiet hours are
honoured by event dispatch; per-school concurrency is still open.

## The proactive rail ("Things I've caught on to")

The Alan home has a right-hand Pulse rail. It is a notification surface, not a
dashboard:

- `GET /api/v1/agent/pulse` now also returns a plain-English `headline`,
  `detail`, `domain` and `tone`. The raw event payload still never leaves the
  server; `alan/plain_language.py` derives the sentence from the event type and
  a small allowlist of already-scrubbed payload fields.
- `POST /api/v1/agent/pulse/{event_id}/thread` creates (or reopens) the one
  conversation for that item. The thread is titled **Things I've caught on to**,
  carries `chat_threads.source_event_id` and starts with a deterministic
  assistant message: what changed, what is still open, what Alan has not done,
  and two or three grounded next steps. No model call is needed to open a card.
- Every later turn is an ordinary chat run. The card description is sent as run
  context, not written into the transcript, so the principal still sees only
  their own words. The run keeps the normal read/propose boundary and approval
  gate.
- The rail polls only while the tab is visible and no caught conversation is
  open. A new event raises a "Just caught" banner inside the rail and an unread
  dot. With no events the rail reads **Alan's on the lookout** and shows the
  three watched areas (absences, clinic, grading).
- The card's status is about the next human step ("Waiting for you", "Waiting
  for your approval", "I looked into it"), never an internal run state. The
  header Pulse badge counts unignored events from the last seven days.

The one-event-one-thread guarantee is a partial unique index on
`(school_id, created_by, source_event_id)`; the column is additive and exists in
both `schema.sql` and `alan/ddl.py`. Opening a card writes only workspace state
(a thread and a message) and is audited as `chat.caught.open`; it never stages
an approval or sends anything.

## Refusal contract

A refusal is a product answer, not an error screen. Every refusal must say:

1. what Alan could not do;
2. what is missing or gated;
3. what the person can try next, or how to unblock it.

`agent/refusal_text.py` is the single translator. It maps the closed code
(`NO_EVIDENCE`, `NO_CONSENT`, `SEND_REQUIRES_APPROVAL`, `BUDGET_*`, ...) to a
`title`, a plain `reason` and a short `try_next` list. The model prompt also
tells the planner to refuse in plain English, so the stored reason improves
even before the presentation layer translates it. The chat answer
(`_answer_text`), the evidence pill (`title`/`reason`/`try_next`/`detail`) and
the proactive rail all use it. The machine code stays in
`agent_runs.refusal_code`, the audit row and `data-refusal-code`; the UI never
leads with it and never renders a bare `NO_EVIDENCE` rectangle. Old persisted
messages that still carry the pre-fix tool sentence fall back to the same plain
copy in `RefusalNotice`.

The offline route is deliberately conservative: the person's own words are
routed first. A caught-chat follow-up may borrow the event context only when it
clearly refers back to the item ("Summarise the visit", "What should I do
next?"). An unrelated question ("who won the world cup") stays unknown and
refuses honestly instead of being answered from the event's clinic context.

## Verification

```bash
python -m pytest test_agentic_loop.py test_agent_goals.py test_agent_api.py \
  test_agent_worker.py test_agent_events.py test_school_query.py \
  test_alan_schema.py test_alan_chat.py test_alan_tool_manifest.py -q

cd web
npx tsc --noEmit
npm test
npm run build
```

Recorded state before the final release gate:

- targeted agentic Python matrix: **309 passed**;
- attendance/security gate: **93 passed**;
- offline/security slice: **35 passed**;
- refusal slice: `test_alan_evidence.py + test_alan_arabic.py` **32 passed**;
- `tsc`: clean;
- Vitest: **293 passed**;
- production build: **160.13 kB gzip** (JS);
- proactive rail slice: `test_agent_api.py` **15 passed**; `web/e2e/{agent-home,chat}.spec.ts` **6 passed**.

The held-out job corpus is `scripts/alan_job_evals.py` (30 jobs). Its latest
evidence is `evidence/alan/agentic-jobs.json`; the evaluator scores terminal
status, executed tool families, source diversity, grounded findings,
artifacts/proposals and ungrounded answer numbers, and proves the outbox did not
grow. Playwright's legacy tabbed-shell specs are still being migrated; the new
`web/e2e/agent-home.spec.ts` covers the agent shell.

## Known limitations

- `ModelGateway` currently uses strict JSON actions; provider-native tool-call
  frames are a future adapter, not a claim of this slice.
- `wait` is represented as clarification in the compatibility runtime; real
  durable waiting is implemented by goals and the worker.
- Artifacts and proposals use existing domain paths; `OutcomeView` renders the
  structured outcome, evidence ids, files and staged proposals.
- Event instrumentation covers seven committed-change sources; per-school event
  concurrency is not implemented yet.
- In offline mode (`MSOE_LLM_EXTERNAL=off`) an event goal goes through the
  deterministic keyword vocabulary. Because the generic event prompt names the
  policy pack, family/approval/connector events can run a policy-oriented read
  instead of their own domain. The signal is still recorded and visible in
  Pulse, and the run never writes or sends.
- Attachments in the new composer are honestly unsupported: the button explains
  that no upload endpoint exists instead of pretending a file was attached.
- The default execution mode is agentic, but the full 921-test suite has not
  been re-run under that default.
- The command center uses the final “graph paper, one accent” identity: a white
  canvas with a hairline grid, near-black ink, electric pink for fills and rings,
  yellow only on the brand/agent marks and neutral dots, and a preserved OS dark
  variant. Headings and taglines use Charis SIL; body text and Alan's output use
  Encode Sans Semi Expanded. The work rail is a set of read-only progress boards.
- Generated artifacts open in the side panel as rendered page images (LibreOffice
  → PDF → PNG) with a school-safe, title-derived filename, download, and a
  versioned find-and-replace edit for DOCX, PPTX and XLSX; PDFs are
  preview/download only. The plan checklist projects live task states from
  `plan.*` goal events and updates `agent_goals.current_plan` on every plan turn.
  There is still no full document editor or upload path. These remaining items
  are recorded, with the rest of the production backlog, in
  [`POST-PROTOTYPE-WEAKNESSES.md`](planning/alan/POST-PROTOTYPE-WEAKNESSES.md).
- The best single 30-job held-out run is 22/30; targeted reruns recovered the
  regressions, but a clean 27/30 run is still future work. `data-02` and
  `long-03` remain open.

## Release rule

No write tool, no direct send, no approval execution, no raw SQL, no invented
school fact. A named human remains the only approval path. Do not commit or
push until reviewer and QA have passed the full diff.
