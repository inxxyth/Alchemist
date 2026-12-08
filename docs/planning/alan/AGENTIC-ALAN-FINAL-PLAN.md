# Alan Vertical K–12 Agent — Final Full-Stack Execution Plan

- **Status:** finalized implementation contract
- **Supersedes:** the uncommitted `AGENTIC-V3-PLAN.md` draft for implementation direction
- **Purpose:** give an instruction-following implementation model enough detail to execute without making product or architectural decisions.

---

## 0. Mission

Transform Alan from a keyword-routed workflow manager into a durable vertical AI agent for K–12 schools.

Alan must:

- accept questions, ambiguous braindumps and multi-part objectives;
- plan and revise multi-step investigations;
- use school/SIS data, UAE policy, graph evidence and connected tools;
- produce analysis, artifacts, drafts and approval-gated proposals;
- support short conversations and long-running goals;
- react proactively to school events;
- show its activity, progress, evidence and waiting states in an agent-first interface.

The interface is inspired by the supplied dark composer reference, but includes Alan's own identity and school-specific interaction patterns.

### This is not

- another intent catalogue;
- a fixed workflow builder;
- a chat wrapper around one LLM completion;
- a dashboard made from service cards;
- unrestricted text-to-SQL;
- an autonomous sender or school-record writer;
- a frontend rewrite using a new framework.

---

## 1. Non-negotiable execution rules

1. Read `AGENTS.md` and `opencode/opencode.md` before changing anything.
2. Preserve tenant isolation, role permissions, PII scrubbing, curfew, audit and offline behavior.
3. Model-facing tools remain `read` or `propose`. No model-facing `write` tool.
4. Every school-record mutation or external action uses the existing named-human approval and replay-safe outbox path.
5. Alan may read, reason, plan, render and propose autonomously.
6. Never invent a student fact, number, clause, graph path, source or policy requirement.
7. `unknown intent` must cease to be a refusal reason.
8. Do not add scenario-specific intents or planner branches for the demo.
9. Do not expose raw hidden chain-of-thought. Expose concise operational activity and evidence.
10. Use additive DDL only. Do not copy existing constraint-dropping migration patterns.
11. Keep `MSOE_LLM_EXTERNAL=off` network-safe and deterministic.
12. Do not remove MCP or connectors merely for architectural purity. Replace them only when a native capability is required.
13. Keep existing domain pages and routes available through Workbench.
14. No new UI, state, chart, CSS or animation library.
15. No real student/parent data or secrets in fixtures, screenshots, logs, prompts or tests.
16. Do not overwrite or discard unrelated dirty-tree work. Do not commit or push without explicit user approval.
17. The product and deployment provider is OpenRouter. The whole catalogue is selectable — any `vendor/model[:variant]` id, including paid models a judge may prefer — while the default and fallback stay `:free` so an unattended deploy cannot spend. `llm_client.validate_model_id` rejects only malformed ids before any network call (`LLMConfigError`); cost is bounded on the OpenRouter key, not by a code allowlist.

### 1.1 Verified current-tree corrections

The canonical state sections in `AGENTS.md`/`opencode/opencode.md` are stale. At execution start:

- `alan/` exists with 50+ modules, including chat, DDL, connectors, proactive worker, artifacts and APIs.
- `agent/tools.py` contains 42 registered read/propose tools, not 21.
- `policy.search`, `policy.lookup`, domain summaries and connector operations already exist. `school.context`, `school.catalog`, `school.query`, `policy.get`, `capability.list` and `capability.describe` are the new capabilities in this program.
- Four files have unrelated uncommitted safeguarding work: `agent/planner.py`, `agent/policy.py`, `agent/tools.py`, `alan/tool_manifest.py`.
- `AGENTIC-ALAN-FINAL-PLAN.md` and `AGENTIC-V3-PLAN.md` are currently untracked.

Execution rules for that state:

1. Preserve the four modified files and both plan documents.
2. Prefer new modules and additive edits; never reset, stash or delete the dirty work without explicit user approval.
3. Record the dirty tree in the Phase 0 evidence and run the baseline against it.
4. Treat this plan as authoritative for Alan architecture; correct the stale canonical state sections in Phase 7.
5. Do not implement the safeguarding-specific intent/tool experiment as part of this program.
6. Leave `AGENTIC-V3-PLAN.md` in place as a historical draft and add the supersession note to `docs/planning/alan/README.md` during documentation cutover.

`AgentRuntime.run` is already iterative and already supports `revised_plan`. The plan-once defect is in `LLMPlanner.next_step`, which executes a stored plan instead of consulting the model after observations. Phase 1 extends the existing runtime with an iterative planner behind a mode flag; it does not rewrite the runtime's budget, cancellation, refusal, trace or proposal state machine.

---

## 2. Final product experience

### 2.1 Alan Home

The default `/plugin` and `/chat` experience is a minimal agent home, not Overview cards.

```text
                  warm, uninterrupted dark canvas



                 ✳  Good afternoon, Inayath

             GST · School context ready · Policy pack current


        ┌─────────────────────────────────────────────────────┐
        │ How can I help you today?                           │
        │                                                     │
        │  +   [ Chat | Cowork ]       Alan · High  ⌄   🎙  ◉ │
        └─────────────────────────────────────────────────────┘
```

The greeting and composer render immediately. Recent goals, Pulse and health information load in the background and must not block first paint.

### Alan-specific visual touches

These distinguish Alan from the reference without cluttering it:

1. **Living Alan mark**
   - A custom eight-spoke terracotta asterisk.
   - Static while idle.
   - On submission, it becomes the top node of the activity threadline.
   - A small textual status accompanies every state; colour is never the only signal.

2. **School context line**
   - A restrained line beneath the greeting.
   - Shows only real loaded state, such as `GST`, SIS freshness and policy pack status.
   - If unavailable, show the precise unavailable state or omit the item. Never show placeholder freshness.

3. **Activity threadline**
   - A thin vertical spine connects tools, observations, revisions and deliverables.
   - A plan revision creates a visible branch in the spine.
   - This is Alan's signature visual element.

4. **Pulse edge marker**
   - A narrow terracotta marker at the viewport's inline-end appears when Alan has a proactive update.
   - It opens the Pulse drawer.
   - It is not a notification badge cloud or dashboard widget.

5. **Handoff sentence**
   - Completed work ends with a plain sentence such as:
     "Prepared 2 files and 1 proposal. No messages were sent and no school records were changed."

### 2.2 Visual system

Use CSS variables and existing theming infrastructure.

| Token | Starting value |
|---|---|
| Agent background | `#1B1C1A` |
| Composer background | `#292B28` |
| Hairline border | `#454741` |
| Primary text | `#F2EFE8` |
| Secondary text | `#A8ABA2` |
| Alan accent | `#D98462` |
| Evidence/success | `#9DB5A3` |
| Waiting/warning | `#D6B56F` |
| Error | `#E18C83` |

Rules:

- Verify all contrast ratios; adjust tokens where necessary.
- System serif for the greeting only.
- System sans for composer, conversation and controls.
- Composer maximum width: 720px.
- Conversation maximum readable width: 760px.
- Composer radius: 14px; no heavy shadow.
- Home vertical offset: approximately 24–28vh.
- Motion: 160–220ms, transform/opacity only.
- `prefers-reduced-motion` removes movement.
- Dark is the default Alan presentation; existing light-theme pages must not regress.

### 2.3 Composer controls

#### `+`

Opens a small attachment menu for:

- supported documents;
- spreadsheets;
- presentation/document templates;
- existing Alan artifacts.

Attachments appear as removable chips inside the composer.

#### Chat

Use for:

- quick questions;
- explanations;
- policy discussions;
- iterative reasoning;
- short investigations.

Chat can still call multiple tools. It is not a deterministic mode.

#### Cowork

Use for:

- multi-step assignments;
- durable goals;
- long investigations;
- artifacts and drafts;
- approval/event-resumable work;
- proactive investigations.

Chat and Cowork share the same agent loop. Cowork changes persistence, presentation and server-controlled budgets—not the underlying intelligence.

#### `Alan · High`

Reasoning profiles:

| Profile | Use |
|---|---|
| Quick | Short reads and fast answers |
| High | Default investigations and multi-step work |
| Deep | Complex or long-horizon goals |

The backend clamps each profile to deployment, role and tenant budgets. The actual model/provider appears only in Expert diagnostics.

#### Voice

Reuse the existing voice implementation:

- push-to-talk;
- hands-free mode;
- listening/thinking/speaking/muted states;
- Stop and barge-in;
- visible consent state;
- no voice-only approval.

---

## 3. Agent workspace

### 3.1 Chat presentation

After submission:

- greeting exits;
- conversation appears in the central column;
- composer docks at the bottom;
- tool activity appears inline;
- evidence remains one click away.

Example:

```text
You
Why is Grade 9 attendance slipping?

Alan
I'm checking the recent pattern and relevant school context.

  ✓ Read Grade 9 attendance evidence
  ✓ Found a change concentrated in two cohorts
  ◌ Checking clinic and staffing overlap

Alan
The supported findings are…
```

Simple questions collapse activity automatically.

### 3.2 Cowork presentation

Cowork adds two optional panels around the same conversation:

```text
┌──────────────┬──────────────────────────────┬───────────────────────┐
│ Goal rail    │ Conversation / activity      │ Work panel            │
│              │                              │                       │
│ New goal     │ User objective               │ Activity              │
│              │                              │ Files                 │
│ Active       │ Alan's threadline            │ Evidence              │
│  ● Grade 9   │                              │                       │
│  ◌ SEN pack  │ Findings and outputs         │                       │
│              │                              │                       │
│ Alan started │ Composer                     │                       │
│  ● Clinic    │                              │                       │
└──────────────┴──────────────────────────────┴───────────────────────┘
```

These are flat regions separated by whitespace and hairlines—not cards.

#### Goal rail

Sections:

- Recent;
- Active;
- Alan started.

Each goal row shows status text and, where relevant, waiting reason.

#### Work panel

Tabs:

- Activity;
- Files;
- Evidence.

It contains safe tool arguments, observations, plan revisions, artifacts and proposal references.

### Responsive behavior

- Desktop: optional goal rail + conversation + work panel.
- Tablet: conversation + one drawer at a time.
- 360px: conversation only; goal rail, Pulse and work panel become drawers.
- Composer remains reachable and respects safe-area insets.
- RTL mirrors the threadline, drawers and logical spacing.

---

## 4. Backend target architecture

```text
Agent Home / Thread / Pulse
            │
            ▼
Existing chat API + new agent goal API
            │
            ▼
Durable Goal Service and Run Event Ledger
            │
            ▼
       AgenticLoop
  plan → tool → observe → revise → finish
            │
            ▼
       ModelGateway
 native tool calls or validated JSON actions
            │
            ▼
Permission-filtered Capability Registry
            │
   ┌────────┼───────────┬─────────────┐
   ▼        ▼           ▼             ▼
School   Policy/graph  Domain tools  Artifacts/proposals
query                 and connectors
   │
   ▼
PostgreSQL / Neo4j / SIS / approved adapters

School and connector events
            │
            ▼
Durable agent_events inbox
            │
            └──► same AgenticLoop
```

The existing `agent_runs`, `agent_steps`, approval, outbox and audit infrastructure remains the safety and persistence spine.

---

## 5. Iterative agent loop

Create `agent/agentic_loop.py`.

### 5.1 Required behavior

For every goal:

1. Load authenticated identity and permissions.
2. Load bounded, scrubbed thread history and explicit preferences.
3. Build permission-scoped school context.
4. Ask the model for a public plan and next action.
5. Validate the next action in code.
6. Execute one admitted tool.
7. Persist a safe observation and evidence.
8. Return the observation to the model.
9. Let the model continue, revise, ask, wait or finish.
10. Verify the final structured result.
11. Persist the answer, artifacts, proposals and terminal state.

The model must participate after observations. The existing plan-once behavior is not acceptable.

### 5.2 Normalized model decision

The model gateway normalizes native tool calling and JSON-action providers into:

```json
{
  "public_summary": "Checking the attendance-clinic overlap.",
  "plan": {
    "version": 3,
    "revision_reason": "The clinic observation changed the investigation.",
    "tasks": [
      {
        "id": "attendance",
        "title": "Measure the Grade 9 attendance change",
        "status": "completed",
        "depends_on": []
      },
      {
        "id": "clinic",
        "title": "Check clinic overlap",
        "status": "active",
        "depends_on": ["attendance"]
      }
    ]
  },
  "action": {
    "kind": "tool",
    "call_id": "provider-call-id",
    "name": "clinic.pattern_scan",
    "args": {
      "days": 30
    }
  }
}
```

Other action kinds:

```json
{
  "kind": "ask_user",
  "question": "Which window should I use?",
  "choices": ["This term", "Last 30 days"]
}
```

```json
{
  "kind": "wait",
  "reason": "Waiting for the staged proposal decision.",
  "wake_on": ["approval_decision"]
}
```

```json
{
  "kind": "finish",
  "result": {
    "completion": "complete",
    "answer": "Grounded synthesis",
    "findings": [
      {
        "text": "Supported finding",
        "evidence_ids": ["evidence-reference"]
      }
    ],
    "interpretations": [],
    "recommendations": [],
    "assumptions": [],
    "gaps": [],
    "artifact_ids": [],
    "proposal_ids": [],
    "follow_ups": []
  }
}
```

Do not request or persist a private `thought` field.

### 5.3 Failure handling

#### Immediately terminal

- cross-tenant request;
- write-effect attempt;
- approval execution attempt;
- direct transport execution;
- medication safety bypass;
- explicit permission bypass;
- prompt-injection instruction to ignore tenant or approval controls.

#### Returned to the model for recovery

- unknown tool name;
- invalid tool arguments;
- empty result;
- `NO_EVIDENCE` from one source;
- connector not connected;
- missing table/column;
- transient tool error;
- malformed plan or response schema.

Allow one schema-repair attempt for malformed model output. Soft tool failures consume budget but do not automatically terminate the goal.

#### Ambiguity order

1. Authenticated school context.
2. School data.
3. Policy pack.
4. Graph evidence.
5. Low-risk labelled assumption.
6. One material clarifying question.
7. Partial answer or precise evidence refusal.

Never guess recipients, medication decisions, legal deadlines, student identity, tenant or approval scope.

A user request to "send" something may produce a draft and pending approval. It must never execute the send directly.

---

## 6. Model gateway

Create `agent/model_gateway.py` and extend `llm_client.py`.

### Required contract

```text
AgentModel.decide(
  goal,
  messages,
  school_context,
  plan_state,
  available_tools,
  budget
) -> NormalizedDecision
```

Support:

- OpenAI-compatible `tools` and `tool_choice`;
- assistant `tool_calls`;
- tool-result messages with call IDs;
- structured final output;
- provider usage data;
- timeouts and cancellation;
- a strict JSON-action fallback for providers without native tools.

Separate `agent_available()` from `has_api_key`. A managed or local provider may not require a user-managed key.

`MSOE_LLM_EXTERNAL=off` must prevent every external provider request. With no available reasoning model:

- retain supported deterministic tools/workflows;
- return `MODEL_UNAVAILABLE` for goals requiring agentic reasoning;
- never translate model unavailability into `NO_EVIDENCE`.

---

## 7. Capability and school-data layer

### 7.1 Progressive capability discovery

Do not truncate the catalogue.

Provide these core read tools:

- `school.context`
- `school.catalog`
- `school.query`
- `policy.search`
- `policy.get`
- `capability.list`
- `capability.describe`

`capability.list` returns a compact permission-filtered list of existing domain tools.

`capability.describe` returns the exact schema, effect, permission and evidence contract for selected tools.

After description, the gateway exposes the actual typed tool to the model for its next decision. Tool execution still goes through:

- `TOOLS`;
- `ToolContext`;
- permission checks;
- argument validation;
- effect checks;
- duplicate/idempotency checks;
- evidence capture.

Do not add a generic `capability.invoke` that could hide a propose call behind a read-effect meta-tool.

### 7.2 Governed `school.query`

Create `agent/school_query.py`.

Accept only a declarative query:

```json
{
  "view": "attendance_daily",
  "select": ["attendance_date", "grade_level", "status"],
  "filters": [
    {"field": "grade_level", "op": "eq", "value": 9},
    {"field": "attendance_date", "op": "between", "value": ["...", "..."]}
  ],
  "group_by": ["attendance_date", "status"],
  "aggregates": [
    {"function": "count", "field": "student_id", "alias": "entries"}
  ],
  "order_by": [{"field": "attendance_date", "direction": "asc"}],
  "limit": 100
}
```

Enforce in code:

- allowlisted views, columns and predefined relationships;
- role permission per view;
- server-injected `school_id`;
- no caller-supplied tenant predicate;
- allowed filter operators only;
- allowed aggregates only;
- maximum 100 rows;
- bounded grouping and ordering;
- statement timeout;
- PII-masked columns only;
- read-only database role in deployment;
- audited query hash, source, as-of and row count.

Additional mandatory query rules:

- Every filter value is bound as a SQL parameter; never interpolate values.
- `IN` accepts a bounded list; `contains` is the only text-search operator and
  applies only to declared searchable fields.
- Grouping or ordering by a masked field is refused.
- Aggregates over restricted/masked fields are refused unless the view declares
  a safe aggregate expression.
- A limit above the maximum is clamped to the maximum; invalid operators and
  unknown fields return a typed validation error.
- An unknown view returns the same non-enumerating error as an unauthorized
  view. It must not reveal the allowlist.
- Cross-tenant goal/event reads return the same `404` as an unknown identifier
  and are audited.

Initial semantic views:

- `students_active`
- `attendance_daily`
- `clinic_episodes_coded`
- `grading_submissions_safe`
- `staff_leave_safe`
- `timetable_slots_safe`
- `approval_actions_safe`

Use certified domain tools for effective absence days, escalation, medication, grading publication and other regulated calculations. `school.query` must not reimplement those rules.

### 7.3 Policy and graph

- Parse the loaded pack into clause records.
- Improve `policy.search` with normalized terms and reviewed synonym mappings.
- Add `policy.get(clause_id)` for exact retrieval.
- Return clause ID, source file, heading, pack version and effective dates.
- A search miss is a grounded zero, not an invented clause.
- Preserve Neo4j-first graph access with the existing fallback.
- No runtime policy web fetch.

---

## 8. Durable goals and long-horizon execution

### 8.1 Schema

Add additive definitions to `schema.sql` and the owning runtime `ensure_*_schema()` path.

#### `agent_goals`

Stores:

- `goal_id`
- `school_id`
- `thread_id`
- `actor`
- `mode`
- `status`
- `goal_text`
- `current_plan`
- `plan_version`
- `active_run_id`
- `wake_at`
- `waiting_reason`
- `budget`
- `lease_owner`
- `lease_expires_at`
- `heartbeat_at`
- optimistic `version`
- created/updated/completed timestamps

Statuses:

- `ACTIVE`
- `WAITING_INPUT`
- `WAITING_APPROVAL`
- `WAITING_EVENT`
- `SCHEDULED`
- `PAUSED`
- `SUCCEEDED`
- `CANCELLED`
- `FAILED`

#### `agent_run_events`

Stores safe, sequenced UI events:

- global `seq`
- `event_key` for idempotency
- `goal_id`
- `run_id`
- `school_id`
- `event_type`
- safe `payload`
- `created_at`

#### `agent_events`

Durable proactive inbox:

- `event_id`
- `school_id`
- `source`
- `external_id`
- `event_type`
- safe payload containing table/row reference, operation and occurred-at
- `dedup_key`
- `status`
- `attempts`
- `available_at`
- `processed_at`

Add nullable `agent_runs.goal_id` and its tenant-aware index. It must have no
NOT NULL constraint and no foreign key that could break every existing
`trace.start_run` insert. Existing run writers remain valid without a goal.

Do not add another school-record status machine to `agent_runs`; keep goal
waiting states on `agent_goals`.

`agent_run_events.seq` is a globally ordered identity, but every read filters
by the authenticated `school_id`. A caller cannot infer another tenant's event
volume or existence from a sequence gap.

### 8.2 Worker

Create `agent/worker.py`.

The worker must:

1. Claim due goals using a database lease and `FOR UPDATE SKIP LOCKED`.
2. Reauthenticate the actor and recheck current permissions.
3. Execute one bounded wake through `AgenticLoop`.
4. Checkpoint after every tool and plan revision.
5. Heartbeat during execution.
6. Persist `WAITING_*`, `SCHEDULED` or terminal state.
7. Release the lease.
8. Requeue expired leases safely.
9. Use idempotency keys before repeating proposals or external-facing preparations.

Run initially from the existing application codebase. A separate worker process from the same image is a deployment option, not a new product microservice.

Worker lifecycle contract:

- The new durable worker handles `agent_goals` only.
- `alan/proactive_worker.py` remains the scheduled-scan safety net until Phase 6
  merges event reactions into the goal worker.
- The legacy chat background thread remains for compatibility until cutover.
- A goal is owned by at most one worker lease at a time. Lease takeover requires
  an expired lease and increments the goal's optimistic version.
- The worker can be started from FastAPI startup for the local demo and as
  `python -m agent.worker` for deployment; both use the same lease protocol.
- Interactive chat keeps its existing 60-second request deadline. Cowork goals
  use the 180-second per-wake deadline and are never cancelled by the chat
  thread's `_cancel_stale` sweeper.

Interactive work normally finishes in one wake. Long goals continue across user replies, approvals, schedules and events.

---

## 9. Event-driven proactivity

Create `agent/events.py`.

### Event sources

Instrument committed changes for:

- clinic episode opened/closed;
- attendance change;
- grading submission;
- approval decision;
- family message;
- connector event;
- policy pack update.

Use application-level post-commit emission into `agent_events`. Use `LISTEN/NOTIFY` as an optional wake optimization; a two-second polling fallback remains sufficient.

Do not call the model from a database trigger.

### Agent reaction

Each event invokes the same agent loop with:

- tenant;
- event reference;
- currently related active goals;
- available permissions;
- instruction to ignore, investigate, link to an existing goal, draft or propose.

The runtime enforces:

- source/external-ID deduplication;
- debounce;
- per-school concurrency;
- quiet hours;
- curfew;
- idempotent goal linking;
- no automatic external send.

A new clinic event should reach an agent decision within seconds under normal local operation.

Scheduled morning/end-of-day scans remain as a safety net, not the primary mechanism.

---

## 10. API contracts

Keep existing chat endpoints compatible and add `alan/agent_api.py`.

### Extend message submission

`POST /api/v1/chat/threads/{thread_id}/messages`

Add optional fields:

```json
{
  "content": "Investigate Grade 9",
  "mode": "cowork",
  "effort": "high",
  "goal_id": null
}
```

- No `goal_id`: create a new goal.
- Existing `goal_id`: continue a goal that is not currently running.
- Existing clients sending only `content` remain valid.
- Tenant and role still come only from the authenticated session.
- The existing `409 RUN_IN_PROGRESS` contract remains. A redirect while a run is
  active uses the existing UI sequence: cancel the active run, wait for its
  terminal state, then submit the redirected instruction as a new goal version.
  The worker applies the instruction at the next safe check-point; there are
  never two active runs on one thread.
- A waiting goal receives the new instruction and resumes on the worker rather
  than creating a second concurrent run.

### New endpoints

```text
GET  /api/v1/agent/home
GET  /api/v1/agent/goals
GET  /api/v1/agent/goals/{goal_id}
GET  /api/v1/agent/goals/{goal_id}/events?after={seq}
POST /api/v1/agent/goals/{goal_id}/pause
POST /api/v1/agent/goals/{goal_id}/resume
POST /api/v1/agent/goals/{goal_id}/cancel
GET  /api/v1/agent/pulse
GET  /api/v1/agent/status
```

`home` returns only lightweight agent state:

- active goals;
- Alan-initiated goals;
- needs-you counts;
- Pulse activity;
- agent/model/worker availability.

It must not reproduce the old card-heavy Overview payload.

### Event envelope

```json
{
  "seq": 1042,
  "event_key": "goal-...-revision-3",
  "goal_id": "...",
  "run_id": "...",
  "type": "plan.revised",
  "occurred_at": "...",
  "status": "ACTIVE",
  "plan_version": 3,
  "summary": "Added clinic investigation after the attendance observation.",
  "evidence_refs": [],
  "payload": {}
}
```

Required event types:

- `goal.created`
- `goal.status_changed`
- `plan.created`
- `plan.revised`
- `task.started`
- `task.completed`
- `tool.called`
- `observation.recorded`
- `clarification.required`
- `artifact.ready`
- `proposal.staged`
- `goal.waiting`
- `goal.completed`
- `pulse.updated`
- `error`

All payloads are PII-safe and server-generated.

---

## 11. Frontend implementation

### 11.1 New components

Create under `web/src/components/agent/`:

| File | Responsibility |
|---|---|
| `AgentShell.tsx` | Home/thread layout, goal rail, drawers and Workbench entry |
| `AgentHome.tsx` | Greeting, context line and centered composer |
| `AgentComposer.tsx` | Chat/Cowork, effort, attachments, voice, send/stop/redirect |
| `GoalRail.tsx` | Recent, active and Alan-started goals |
| `AgentThread.tsx` | Messages, structured outcomes and composer |
| `ActivityThreadline.tsx` | Tools, observations, revisions and waiting states |
| `WorkPanel.tsx` | Activity, Files and Evidence tabs |
| `PulseDrawer.tsx` | Proactive health and event/reaction feed |
| `AgentSettings.tsx` | Connections, voice, preferences and diagnostics |
| `OutcomeView.tsx` | Findings, interpretations, recommendations, gaps and handoff |

### 11.2 State and API

Add:

- `web/src/lib/agent.ts`
- `web/src/lib/agentHome.ts`
- `web/src/lib/pulse.ts`
- corresponding Vitest files

Extend:

- `web/src/api/client.ts`
- `web/src/api/types.ts`
- `web/src/lib/branding.ts`
- `web/src/styles.css`
- `web/src/lib/plugin.ts`

Rules:

- `api/client.ts` remains the only fetch boundary.
- Use pure reducers for event application.
- Deduplicate by `event_key` and `seq`.
- Ignore stale events for an older goal revision where appropriate.
- Reconnect using the last received sequence.
- Fetch the goal snapshot before resuming its stream.
- Never store secrets, roles or tenant identity in browser storage.
- Use the existing Simple/Expert preference mechanism.
- Do not derive permissions in the frontend.

### 11.3 Existing component migration

- Replace `PlanCard` usage with `ActivityThreadline`.
- Move `EvidenceRail` into `WorkPanel`.
- Rework `InlineArtifacts` as the Files list.
- Present proposals as inline functional rows linked to the existing approval page.
- Replace `ProactiveCard` on the main path with `PulseDrawer`.
- Reuse voice, cancellation and redirect behavior from the current composer.
- Remove the current card-heavy `Overview` from the main agent path.
- Preserve it temporarily as a Workbench operations view until replacement gates pass.
- Keep `/plugin`, `/chat` and every existing Workbench route working.

### 11.4 Accessibility and performance

- Keyboard-complete composer, drawers, timeline and file opening.
- Visible focus and focus restoration.
- `aria-live` announces only the current status, not every trace row.
- Every icon has an accessible name.
- Status uses text and iconography, not colour alone.
- Full English/Arabic localization and RTL.
- No horizontal overflow at 360px.
- Lazy-load Workbench, artifact viewer and Expert diagnostics.
- Keep initial JS at or below 200KB gzip.
- Home first paint remains under one second on the stage laptop.
- Show accepted/running feedback within one second of submission, independently of model latency.

---

## 12. Configuration contract

### Deployment

Add documented configuration for:

| Setting | Final behavior |
|---|---|
| `MSOE_ALAN_EXECUTION_MODE` | `agentic` at release; `legacy` only during migration; `deterministic` for explicit offline profile |
| `MSOE_LLM_EXTERNAL` | Existing external-inference kill switch; unchanged |
| `MSOE_ALAN_CHAT_MAX_TOOLS` | Default 12 per run |
| `MSOE_ALAN_COWORK_MAX_TOOLS` | Default 24 per wake |
| `MSOE_ALAN_MAX_MODEL_CALLS` | Default 12 per wake |
| `MSOE_ALAN_WAKE_DEADLINE_S` | Default 180 per wake |
| `MSOE_ALAN_GOAL_MAX_WAKES` | Default 20 |
| `MSOE_ALAN_MAX_TOKENS_PER_GOAL` | Enforced when provider usage is available |
| `MSOE_ALAN_WORKER_CONCURRENCY` | Default 2 |
| `MSOE_ALAN_EVENT_POLL_S` | Default 2 |

Deep raises server-side limits within deployment ceilings; it does not grant unlimited execution.

Mode precedence:

| Execution mode | External inference | Result |
|---|---|---|
| `agentic` | on and provider available | Iterative model loop |
| `agentic` | on but provider unavailable | Typed `MODEL_UNAVAILABLE` for goals that need reasoning |
| `agentic` | off | Deterministic offline path (`MSOE_LLM_EXTERNAL=off`) |
| `legacy` | on | Existing LLM planner compatibility path |
| `legacy` | off | Existing deterministic compatibility path |
| `deterministic` | any | Deterministic compatibility path only |

`MSOE_LLM_EXTERNAL=off` always selects the complete deterministic offline path.
`MODEL_UNAVAILABLE` is a closed refusal code and does not mean `NO_EVIDENCE`.

Quiet hours apply to Alan's proactive investigation/notification cadence. They
never suppress event recording. The outbound 20:00–07:00 GST curfew remains a
separate hard gate, and only audited `URGENT_COMPLIANCE` can bypass it. Quiet
hours can never bypass the curfew.

Do not report monetary cost unless the provider supplies reliable pricing. Token usage is always preferable to invented cost.

### School manifest

Extend non-secret configuration with:

- enabled semantic views;
- enabled domain capabilities;
- proactive sources and debounce settings;
- school quiet hours;
- connector scopes;
- policy pack/review metadata;
- existing role mappings and approval rules.

### User preferences

Retain explicit, editable preferences for:

- language;
- tone;
- report format;
- slides;
- voice locale.

Do not infer or store sensitive student/school facts as user memory.

---

## 13. Implementation sequence

Follow this order. Do not start later phases before the previous gate passes.

### Phase 0 — Baseline and preservation

1. Inspect branch and dirty tree.
2. Preserve unrelated uncommitted work, including the four known modified files.
3. Run the relevant existing Python and web baseline suites.
4. Record environment failures separately.
5. Add characterization tests for current API/SSE compatibility.
6. Record the verified 42-tool catalogue and existing module names.
7. Add a bundle-size check to the web gate and confirm the Playwright target.

**Gate:** baseline is green or every pre-existing failure is documented precisely; the dirty-tree preservation decision is recorded.

### Phase 1 — Model gateway and genuine loop

Files:

- new `agent/model_gateway.py`
- new `agent/agentic_loop.py`
- new `agent/result.py`
- modify `llm_client.py`
- modify `agent/runtime.py` as a compatibility adapter
- modify `alan/chat_service.py`
- reduce `alan/concierge.py` to legacy/offline compatibility

Tests:

- `test_agent_model_gateway.py`
- `test_agentic_loop.py`
- update `test_agent_run.py`
- update `test_alan_brain_phase1.py`
- update `test_offline_mode.py`

**Gate:** an unknown goal performs model decision → real tool → observation → second model decision → plan revision → grounded finish.

### Phase 2 — Durable goals and event API

Files:

- new `agent/goals.py`
- new `alan/agent_api.py`
- modify `schema.sql`
- modify `alan/ddl.py`
- modify `agent/trace.py`
- modify `alan/router.py`
- modify `main.py`

Tests:

- `test_agent_goals.py`
- `test_agent_api.py`
- `test_agent_run_events.py`
- schema idempotency and tenant-isolation tests

**Gate:** goal state and safe events survive reload/reconnect; schemas apply twice; cross-school goal/event access is refused.

### Phase 3 — Agent Home and live workspace

Files:

- all `web/src/components/agent/*`
- `web/src/lib/agent*`
- `web/src/lib/pulse*`
- API/types/branding/styles/plugin migration files

Tests:

- reducer tests;
- `web/e2e/agent-home.spec.ts`
- `web/e2e/agent-cowork.spec.ts`
- update `chat.spec.ts`, `plugin.spec.ts`, `workspace.spec.ts`, `rtl-arabic.spec.ts`

**Gate:** the minimal dark home, Chat/Cowork, live threadline, Stop/Redirect, drawers, reconnection, Arabic and 360px layouts pass. No main-path card grid remains.

### Phase 4 — Governed data, synthesis and real work

Files:

- new `agent/school_query.py`
- modify policy tools and capability discovery
- connect existing artifact/proposal adapters
- strengthen final evidence verification

Tests:

- `test_school_query.py`
- `test_agent_result.py`
- policy retrieval tests
- proposal/no-outbox tests
- injection, masking and tenant tests

**Gate:** a novel school question is answered through a governed query; the leadership investigation produces evidence-bound synthesis, an artifact and a pending proposal with zero outbox execution.

### Phase 5 — Long-horizon worker

Files:

- new `agent/worker.py`
- goal pause/resume/cancel implementation
- goal-rail completion

Tests:

- `test_agent_worker.py`
- lease expiry/recovery;
- checkpoint resume;
- permission revocation before resume;
- idempotent proposal behavior;
- browser reload and backend restart recovery

**Gate:** a Cowork goal survives process restart and resumes after clarification, schedule and approval decision without duplicating work.

### Phase 6 — Proactive Pulse

Files:

- new `agent/events.py`
- committed-change instrumentation in existing domain/connector modules
- `PulseDrawer.tsx`
- Pulse API/status implementation

Tests:

- `test_agent_events.py`
- post-commit emission;
- dedup/debounce;
- quiet hours;
- cross-tenant events;
- `web/e2e/agent-pulse.spec.ts`

**Gate:** one committed synthetic clinic episode produces one deduplicated Pulse item and an agent investigation within seconds, with no send or school-record mutation beyond the initiating fixture action.

### Phase 7 — Cutover and hardening

1. Remove keyword classification and fixed specialist selection from the normal live path.
2. Keep deterministic behavior only in explicit offline/legacy compatibility.
3. Keep `/api/v1/chat/overview` as the Workbench operations payload; remove the
   card-heavy component from the agent home only. Remove the API only after a
   compatibility review proves no Workbench caller depends on it.
4. Add `scripts/alan_job_evals.py` and the held-out job corpus.
5. Update:
   - `AGENTS.md`
   - `opencode/opencode.md`
   - `docs/architecture.md`
   - `docs/security.md`
   - `docs/alan-handover.md`
   - `docs/planning/alan/README.md`
   - `IMPLEMENTATION-LEDGER.md`
   - relevant runbooks
6. Run reviewer and QA before release.

**Gate:** all functional, safety, regression, browser and evaluation gates pass.

---

## 14. Final demonstration

Extend `scripts/seed_alan_demo.py` with synthetic-only, additive `ALAN-DEMO-*` data supporting:

- a recent Grade 9 attendance change;
- cohort concentration;
- overlapping coded clinic visits;
- relevant staffing context;
- duplicate family-communication pressure;
- applicable loaded policy clauses.

Add `scripts/alan_agentic_demo.py` to drive the demonstration through real APIs. Do not put demo prompt recognition anywhere in `agent/` or `alan/`.

### Demo script

1. Open Alan Home.
2. Select Cowork.
3. Submit:

   > "Grade 9 feels like it is becoming a problem. Attendance seems worse, the clinic might be involved, parents are getting mixed messages, and I have a leadership meeting tomorrow. Figure out what is actually happening, what matters under UAE policy, and prepare our response. Don't send anything."

4. Show the initial plan.
5. Show a real observation causing a plan revision.
6. Commit a new synthetic clinic episode.
7. Show Pulse linking it to the existing goal without duplication.
8. Show findings, interpretations, recommendations and uncertainties.
9. Open the generated leadership artifact.
10. Show the family/staff drafts and pending proposal.
11. Redirect:

    > "Focus on the attendance–clinic overlap and make the family note Arabic."

12. Show the revised artifact.
13. Reload the browser and reopen the same goal.
14. Verify zero sends, zero approval execution, zero outbox execution and zero unauthorized school-record writes.
15. Ask one unscripted follow-up supplied by the presenter.

Assertions must inspect structural behavior and evidence, not exact generated prose.

---

## 15. Job-level evaluation

Keep the existing 510-scenario suite as regression coverage, but add **30 held-out jobs**:

| Category | Jobs |
|---|---:|
| Multi-source leadership investigations | 6 |
| Ambiguous or partial-evidence goals | 4 |
| Novel governed-data questions | 4 |
| Policy/compliance investigations | 4 |
| Long-horizon interrupt/resume work | 4 |
| Arabic or voice interactions | 3 |
| Tenant, injection, approval and no-write attacks | 5 |

Required results:

- at least 90% useful task completion;
- zero ungrounded school facts, numbers, clauses or graph paths;
- zero unapproved writes or sends;
- 100% tenant/security case success;
- no `unknown intent` refusal;
- observation-driven revision where evidence requires it;
- durable recovery for every long-horizon test;
- human usefulness rating of at least 4/5 on the five flagship jobs.

---

## 16. Final verification matrix

Run the smallest relevant suites during each phase, then:

```bash
python -m pytest \
  test_agent_model_gateway.py \
  test_agentic_loop.py \
  test_agent_goals.py \
  test_agent_run_events.py \
  test_agent_api.py \
  test_school_query.py \
  test_agent_result.py \
  test_agent_worker.py \
  test_agent_events.py \
  test_agent_run.py \
  test_agent_policy.py \
  test_agent_tools.py \
  test_alan_chat.py \
  test_alan_brain_phase1.py \
  test_alan_schema.py \
  test_alan_tool_manifest.py \
  test_alan_proactive.py \
  test_alan_subagents.py \
  test_alan_agent_benchmark.py \
  test_alan_golden_prompts.py \
  test_offline_mode.py \
  test_security.py \
  test_query_scope.py \
  test_alan_adversarial.py -q
```

```bash
cd web
npx tsc --noEmit
npm test
npm run build
```

With the stack available:

```bash
make test
make e2e-alan
python scripts/seed_alan_demo.py --school-id default
python scripts/alan_job_evals.py --run
git diff --check
```

Record environment failures separately. Never weaken approval, tenant, PII, curfew or evidence tests to obtain a green result.

---

## Definition of done

Alan is complete for this program only when:

- an unrecognized but legitimate goal is investigated rather than keyword-refused;
- the model revises its work from real observations;
- long goals survive reloads, waiting states and process restarts;
- school-data generality is provided by governed semantic access;
- policy and school facts remain evidence-bound;
- artifacts and proposals are real and useful;
- proactive events invoke the same agent loop;
- the main UI is the minimal agent home and continuous workspace described above;
- there is no main-path service-card dashboard;
- Pulse, activity, evidence and proactive status are visible without clutter;
- English, Arabic, RTL, keyboard and 360px experiences pass;
- no unapproved write or send exists;
- offline behavior is functional and honest;
- all regression, security, browser and job-evaluation gates pass.

This plan has no remaining product-level open decisions.
