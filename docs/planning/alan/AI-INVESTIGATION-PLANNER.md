# AI investigation, Ask & Work agents (OpenRouter · Prime Intellect Intellect 4)

All three AI surfaces are agentic OpenRouter tool loops, not keyword routers or
ungrounded chat wrappers. Shared transport, PII scrub, scope validation, catalog, evidence
compaction and guardrails live in `domain_engines/investigation/`.

## 1. Investigate — universal AI investigation planner (`ai_planner.py`)

```text
question + explicit UI scope choices
  → AI planner (prime-intellect/intellect-4)
      tools: list_available_data · run_investigation · ask_clarification
             decline_request · finish_investigation
  → validated scope (tenant-scoped catalog)
  → InvestigationEngine (deterministic metrics, evidence ledger, DQ, hypotheses, actions)
  → verified artifact(s) → shared AnswerView / full InvestigationCanvas
```

- The model receives the question, explicit scope overrides and the tenant's connected
  data catalog (grades, sections, subjects, assessments, weeks, metric definitions).
- `run_investigation` arguments are validated server-side against the tenant's records;
  up to three investigations can run for compound questions.
- The model can ask a plain clarifying question when scope is missing, or decline
  unconnected topics with what is missing and what can be investigated instead.
- Every number shown comes from `InvestigationEngine`; the model may choose scope and
  explain, but cannot supply data. Scope overrides from the UI are authoritative.
- Engine scope supports section focus and custom attendance week windows (additive).

## 2. Ask / Research — conversational research agent (`ask_agent.py`)

`POST /api/enterprise/v1/ask` `{question, history, clarifications}`

- Conversational AI over school data and doubts: answers questions, explains measures
  and findings, compares records, follows up naturally with history/clarifications.
- Tools: `list_available_data`, `run_investigation`, `ask_clarification`,
  `decline_request`, `finish_research_answer`.
- Data/trend questions must be grounded in `run_investigation` artifacts (rendered as
  evidence cards under the conversational answer). Conceptual questions may be answered
  from the connected catalog and metric definitions; unconnected data is declined plainly.
- Ask is read-only. If asked to send/schedule/change something, it points to Work mode.

## 3. Work — agentic delegation and multi-step execution (`work_agent.py`)

`POST /api/enterprise/v1/work` `{goal, history}` · `GET /api/enterprise/v1/connectors`

- Work delegates a goal and runs multi-step tool work: inspect connected systems and data,
  run grounded investigations for evidence, draft communications/tasks, stage actions.
- Tools: `list_connected_systems`, `list_available_data`, `run_investigation`,
  `stage_work_action`, `ask_clarification`, `decline_request`, `finish_work_plan`.
- Preview connector catalogue: Gmail, Outlook, Microsoft Teams, Google Classroom,
  School SIS/ERP portal, WhatsApp Business, internal task list. Connectors are labelled
  preview-only and approval-gated; delivery is not connected in this preview.
- **No unapproved write / no direct send.** `stage_work_action` validates the draft,
  rejects raw PII, links investigation evidence, and stages the action in the real Phase 0
  Gate (`ApprovalService`) with status `PENDING_HUMAN_APPROVAL`; nothing is sent or
  executed by the model or preview server. A named staff member with authority approves
  execution in the live app through the replay-safe outbox.
- Drafts use plain audience descriptions/placeholders rather than student/guardian
  personal data. Unconnected data (e.g. specific fee balances) or bypass requests are
  declined plainly, never invented.

## Multi-choice clarifications (Investigate · Ask · Work)

- When the model calls `ask_clarification`, it lists all missing choices together.
- The UI collects selections for every question/need (topic, grade, subject, section,
  period, or Work question groups) before continuing; clicking one chip no longer sends a
  partial request, avoiding repeated model turns and unnecessary token spend.
- One Continue click merges all chosen answers into the request (scope overrides for
  Investigate, clarifications for Ask, combined reply for Work), resetting the clue chips
  and showing "N of N chosen".

## Approval inbox (`approval_inbox.py` + `ApprovalInbox.tsx`)

`GET /api/enterprise/v1/approvals` · `GET /api/enterprise/v1/approvals/{id}` ·
`POST /api/enterprise/v1/approvals/{id}/approve|reject|defer`

- The preview seeds the three Today review items into the real Gate
  (`apr_000001..3`) and every Work staged action lands in the same inbox.
- Each complete approval card shows: status (waiting/kept later/approved/rejected),
  action type, origin, title and rationale; why it came to the person; linked
  investigations ("where this came from"); draft preview (subject/body); who/where
  (prepared by, action class, channel, audience, autonomy, required authority roles,
  evidence count, expiry); safeguards/risk notes; the gate note; and decision controls.
- Actions: Approve, Reject (requires a short written reason recorded in the audit log),
  and Keep for later / Return to waiting (preview deferral flag; Gate status stays
  pending). Decided cards show the decision record and clearly state that the preview
  does not execute or deliver anything; in the live app approved actions move through
  the replay-safe outbox.
- Today's "Review approval" buttons deep-link into the focused approval card; Work
  action cards include "Open in approval inbox". Nav includes the Approval inbox view
  with waiting/kept/decided tabs and summary counts.

## Platform sync: approval decisions update Today (`today_board.py` + `/today`)

`GET /api/enterprise/v1/today` projects the current Today board from live approvals
(`project_today`), replacing any static approval fixture cards with the live inbox.
Decision responses (`approve|reject|defer`) also return the updated `today` view.

- Waiting approvals appear under **Waiting for approval** (`APPROVE`); "Keep for later"
  moves them to **Kept for later** (`KEPT_LATER`) and out of the waiting count.
- Approved and rejected items move to **Recently decided** (`SETTLED`), so the
  overview shows the decision was applied and never asks for the same approval again.
  Decided cards show "View decision" (not "Review approval") and **no longer render as
  waiting; they link to the decided inbox card**.
- The Approval inbox nav badge shows the live waiting count; Today and Work update
  immediately after a decision (or when Work stages a new action). Work action cards
  read the shared approval state, so a decided action shows Approved/Rejected instead
  of "Waiting for a named person to approve".
- **Rejected approvals close the action across the platform:** nothing is sent or
  changed, the reason stays in the audit log and the decided card, Today marks it
  Rejected with the reason and no further review prompt, and the inbox offers
  "Prepare a revised draft in Work". That opens Work mode with a fresh goal including
  the rejection reason; a revised draft stages a new approval (it never resubmits or
  reopens the rejected one).

## Shared model configuration and guardrails

- Default planner model: `prime-intellect/intellect-4` (OpenRouter).
- Override with `MSOE_INVESTIGATION_PLANNER_MODEL` or `OPENROUTER_PLANNER_MODEL`.
- Provider credentials: `OPENROUTER_API_KEY` env only; never commit, log or return it.
  Base URL: `OPENROUTER_BASE_URL` (https required).
- PII is scrubbed with `alan_platform.pii.scrub_text` before any external call; only
  aggregate catalog metadata and the question/goal are sent to the model. No student
  records leave the server.
- `MSOE_LLM_EXTERNAL=off`, a missing key or a model failure returns a plain
  `PLANNER_UNAVAILABLE` refusal with next steps — no crash, no fallback to guessing.

## Preview harness

- API bridge: `web/scripts/enterprise_preview_api.py` (preview only; loads `.env` via
  python-dotenv, never prints secrets):
  - `GET /api/enterprise/v1/catalog`, `GET /api/enterprise/v1/connectors`,
    `GET /api/enterprise/v1/today`, `GET /api/enterprise/v1/approvals`
  - `POST /api/enterprise/v1/investigate`, `POST /api/enterprise/v1/ask`,
    `POST /api/enterprise/v1/work`
  - `POST /api/enterprise/v1/approvals/{id}/approve|reject|defer`
- Vite proxies `/api` to `http://127.0.0.1:8000`. Start:
  ```bash
  python3 web/scripts/enterprise_preview_api.py
  ```
  then open `http://127.0.0.1:5173/enterprise-review.html`.

## Production wiring (Phase 1)

Phase 0 keeps route wiring out of the legacy app per ADR 0002. Phase 1 mounts the same
handler logic under the authenticated `/api/enterprise/v1/*` namespace behind the feature
flags, injecting the actor/tenant from the session, persisting threads/artifacts, and
connecting approved Work actions to connector transports through the replay-safe outbox.
The preview bridge is not a production server.

## Tests (offline, deterministic)

- `evals/phase0/test_ai_planner.py` — planner tool loop, compound investigations,
  clarification, decline, corrected tool errors, scope overrides, protected-field
  rejection, PII scrubbing, offline/failure refusals, catalog tenancy, section/week/unit
  scope validation.
- `evals/phase0/test_ask_work_agents.py` — Ask grounded/conceptual/clarify/decline/PII/
  history tests; Work multi-step staging, Gate PENDING_HUMAN_APPROVAL verification, PII
  and channel rejection, clarify/decline/offline, connector preview constraints, tenant
  scope. No test calls the network.
