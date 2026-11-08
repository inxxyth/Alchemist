# AgentRun / AgentStep — planner trace specification

**Status:** design, ready to implement (est. 1.5 days)
**Motivation:** the Championship (Best Youth AI Agent) defines an AI Agent as something that *"can plan
multiple steps, connect with other systems, learn from results and keep working
towards an outcome."* Alchemist today has tools, decisions, an action gate and a
full audit trail — but no persisted record of *planning*. This adds the plan and
its revision history as a first-class, auditable object.

**Constraint:** no existing route changes. This is additive. All 43 current
endpoints keep working, and the SPA keeps working without the new page.

---

## 1. The one design rule

> **The agent can read. The agent can propose. The agent cannot write.**

`ToolSpec.effect` has exactly three values, and `"write"` is unreachable from the
loop — an attempt raises `AgentGuardrailError` and records a `REJECTED` step.
Every external mutation is reached only by a human pressing Approve, which is the
existing `approval_actions` → `action_outbox` path.

That single rule is the pitch: *an agent you can put in front of an inspector.*

---

## 2. State machine

```
                    ┌──────────────────────────────┐
   POST /agent/run  │                              │
        │           │                              ▼
        ▼           │                        BUDGET_EXCEEDED
    PLANNING ───────┴──► RUNNING ──► OBSERVE ──► VERIFY ──► REVISE ──┐
        │                  │                                        │
        │                  ├─ propose ──► AWAITING_HUMAN (terminal)  │
        │                  └─ no evidence ─► REFUSED (terminal)      │
        │                                                            │
        └────────────────────────────────────────────────────────────┘
                                    │
                                    └──► SUCCEEDED (terminal)
                                          FAILED (terminal)
```

| Status | Meaning |
| --- | --- |
| `PLANNING` | First plan being produced |
| `RUNNING` | Executing step *n* |
| `AWAITING_HUMAN` | A proposal was staged; run ends here by design |
| `REFUSED` | Terminal. `refusal_code` explains why. **A good outcome.** |
| `SUCCEEDED` | Goal answered from evidence, nothing staged |
| `BUDGET_EXCEEDED` | Steps / LLM calls / wall clock exhausted |
| `FAILED` | Unrecoverable internal error |

Refusal codes (closed set, so the SPA and tests can enumerate them):

```
NO_EVIDENCE            graph/DB returned nothing for the claim
TOOL_UNKNOWN           planner named a tool not in the catalogue
TOOL_NOT_PERMITTED     tool exists, caller's role lacks its permission
ARGS_INVALID           args failed the tool's JSON schema
LOOP_DETECTED          same (tool, args_digest) twice consecutively
TOOL_FAILURE_BUDGET    2 consecutive tool failures
CROSS_SCHOOL_DENIED    goal references another school_id
EVIDENCE_CONTRADICTED  observation contradicts a prior verified step
```

---

## 3. Schema (append to `schema.sql`)

Same idempotent idiom as the rest of the file — `CREATE TABLE IF NOT EXISTS`,
`ADD COLUMN IF NOT EXISTS`, no `DROP`.

```sql
-- ---------------------------------------------------------------------------
-- agent_runs  (AgentRun — one goal, one plan, one auditable outcome)
-- Retention: same horizon as audit_log via retention_sweep.py.
-- Never stores secret values. PII in `goal` is scrubbed by pii_guard before
-- insert when MSOE_AGENT_SCRUB_GOAL=on (default).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id         VARCHAR(24)  PRIMARY KEY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    actor          VARCHAR(128) NOT NULL,
    session_role   VARCHAR(32)  NOT NULL DEFAULT 'service',
    goal           TEXT         NOT NULL,
    goal_digest    VARCHAR(64)  NOT NULL,
    intent         VARCHAR(48),
    status         VARCHAR(24)  NOT NULL DEFAULT 'PLANNING'
                   CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                                     'SUCCEEDED','REFUSED','BUDGET_EXCEEDED','FAILED')),
    plan           JSONB        NOT NULL DEFAULT '[]',
    plan_version   SMALLINT     NOT NULL DEFAULT 1,
    outcome        JSONB,
    refusal_code   VARCHAR(48),
    refusal_reason TEXT,
    steps_used     SMALLINT     NOT NULL DEFAULT 0,
    max_steps      SMALLINT     NOT NULL DEFAULT 8,
    llm_calls      SMALLINT     NOT NULL DEFAULT 0,
    max_llm_calls  SMALLINT     NOT NULL DEFAULT 6,
    deadline_at    TIMESTAMPTZ,
    started_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_school  ON agent_runs (school_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status  ON agent_runs (status);
CREATE INDEX IF NOT EXISTS idx_agent_runs_digest  ON agent_runs (school_id, goal_digest);

-- ---------------------------------------------------------------------------
-- agent_steps  (one row per plan step, tool call, revision or refusal)
-- `evidence` is the machine-checkable provenance the proof book already
-- produces: graph node ids, SIS row ids, policy file + clause number.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_steps (
    step_id      BIGSERIAL    PRIMARY KEY,
    run_id       VARCHAR(24)  NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
    school_id    VARCHAR(64)  NOT NULL DEFAULT 'default',
    step_no      SMALLINT     NOT NULL,
    phase        VARCHAR(16)  NOT NULL DEFAULT 'ACT'
                 CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE')),
    tool         VARCHAR(64),
    args         JSONB        NOT NULL DEFAULT '{}',
    args_digest  VARCHAR(64),
    status       VARCHAR(24)  NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','EXECUTED','REJECTED','REFUSED',
                                   'PROPOSED','ERROR','SKIPPED')),
    observation  JSONB,
    evidence     JSONB        NOT NULL DEFAULT '[]',
    error_code   VARCHAR(48),
    error_detail TEXT,
    approval_id  VARCHAR(16),
    outbox_id    BIGINT,
    duration_ms  INTEGER,
    started_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_steps_run_step_uidx ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_run    ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_school ON agent_steps (school_id, started_at DESC);
```

`args_digest` = `sha256(canonical_json(args))[:16]`. It is what loop detection
compares, and it keeps raw argument blobs (which may contain a student name) out
of the loop detector's comparison path.

---

## 4. Module layout

```
agent/
├── __init__.py       # public surface: run_agent, TOOLS, AgentResult
├── runtime.py        # AgentRuntime — the loop, budgets, terminal states
├── planner.py        # Planner protocol, LLMPlanner, DeterministicPlanner
├── tools.py          # ToolSpec, ToolContext, ToolResult, TOOLS registry
├── trace.py          # AgentTraceStore — DDL + persistence + read API
└── policy.py         # admissibility: permissions, redaction, cross-school
```

Mirrors the existing layering in `docs/architecture.md`: `runtime` is app,
`tools` is infrastructure, `policy` is domain (no framework or IO imports).

---

## 5. Tool contract

```python
# agent/tools.py
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

Effect = Literal["read", "propose", "write"]

@dataclass(frozen=True)
class ToolSpec:
    name: str                       # "attendance.classify"
    summary: str                    # model-facing, <= 200 chars
    params: dict[str, Any]          # JSON Schema subset: type/properties/required/enum
    permission: str                 # must be in auth_gibbon.ALL_PERMISSIONS
    effect: Effect
    idempotent: bool
    handler: Callable[["ToolContext", dict[str, Any]], "ToolResult"]
    redact_args: tuple[str, ...] = ()   # keys scrubbed before persisting args

@dataclass
class ToolContext:
    school_id: str
    actor: str
    role: str
    permissions: frozenset[str]
    run_id: str
    deadline_at: float              # time.monotonic() deadline
    conn: Any                       # psycopg2 cursor from get_pg_cursor()
    llm: Any

@dataclass
class ToolResult:
    ok: bool
    observation: dict[str, Any]     # PII-scrubbed, model-visible, size-capped
    evidence: list[dict[str, Any]] = field(default_factory=list)
    refusal_code: Optional[str] = None
    approval_id: Optional[str] = None
    outbox_id: Optional[int] = None
```

`observation` is capped at 4 KB canonical JSON before it reaches the planner or
the database, so a runaway query cannot blow the context or the table.

### Tool catalogue v1 — wrappers over code that already exists

| Tool | Effect | Permission | Wraps |
| --- | --- | --- | --- |
| `roster.query` | read | `dashboard` | `pg_risk_students()`, scoped `students` count |
| `risk.scan` | read | `compliance` | `POST /api/v1/audit/compliance` body |
| `policy.lookup` | read | `compliance` | `policy_pack` + `policy_vault/` |
| `graph.evidence_path` | read | `graph` | `GET /api/v1/graph/paths` query |
| `attendance.classify` | read | `compliance` | `attendance_policy.py` |
| `rubric.evaluate` | read | `curriculum` | `rubric_engine.py` |
| `substitute.rank` | read | `substitutes` | `operations/substitute-dispatch` ranking |
| `roi.estimate` | read | `dashboard` | `roi_model.py` |
| `notification.draft` | **propose** | `approvals` | inserts `approval_actions` (`category='WRITE'`) |
| `portal.sink` | **propose** | `approvals` | `integrations/dom_sinker` — staged, never auto-submitted |

No `write` tool ships in v1. That is deliberate and should be stated on stage.

---

## 6. Planner contract

Frozen prefix + JSON-only output, using the existing
`llm.chat_json(..., required_keys=..., fallback_fn=..., task_tier=TASK_POLICY_SYNTHESIS)`
contract so transport failure already degrades safely.

**Input** (compact, no raw PII):

```
GOAL: <goal text, pii_guard-scrubbed>
ROLE: <role>   PERMISSIONS: <comma list>
BUDGET: step <n>/<max>, llm <n>/<max>, deadline in <s>s
TOOLS:
  - name: summary | params: {..} | effect: read|propose
HISTORY:
  step 1 | attendance.classify | ok | evidence: 4 rows | obs: {...}
  step 2 | policy.lookup       | ok | evidence: 2 clauses | obs: {...}
```

**Output** — exactly this shape, `required_keys=("done","next")`:

```json
{
  "thought": "one sentence, no PII",
  "next": {"tool": "policy.lookup", "args": {"grades": [7]}},
  "done": false,
  "answer": null
}
```

Terminal plan:

```json
{"thought": "...", "next": null, "done": true,
 "answer": "Grade 7 attendance fell 4.1pp...", "refusal_code": null}
```

**Validation before execution** (`agent/policy.py`), in this order — each failure
records a `REJECTED` step and hands the planner **one** revision attempt:

1. `next.tool` in `TOOLS` → else `TOOL_UNKNOWN`
2. `TOOLS[tool].permission in ctx.permissions` → else `TOOL_NOT_PERMITTED`
3. args validate against `params` (required keys, types, enum) → else `ARGS_INVALID`
4. `args_digest` != previous step's → else `LOOP_DETECTED`
5. `TOOLS[tool].effect != "write"` → else `AgentGuardrailError`
6. remaining budget > 0 and `time.monotonic() < deadline_at`

`DeterministicPlanner` answers the same contract with a fixed per-intent plan
(`attendance`, `fees`, `inclusion`, `coverage`, `compliance`, `unknown`), so the
whole feature demos with **no API key and no network** — same philosophy as
`DeterministicLLM`.

---

## 7. Loop

```python
def run(goal, ctx, *, idempotency_key=None) -> AgentResult:
    run_id = idempotency_key_resolved_or_new()      # 12-byte hex, 24 chars
    if (existing := trace.find_by_key(ctx.school_id, idempotency_key)):
        return existing                              # replay, no second run

    run = trace.start(run_id, goal, ctx, max_steps=8, max_llm=6, deadline_s=45)
    plan = planner.first_plan(goal, catalogue_for(ctx))
    trace.record_plan(run, plan)

    for step_no in range(1, run.max_steps + 1):
        decision = planner.next_step(plan, history, remaining_budget)
        trace.record_decision(run, step_no, decision)        # phase=PLAN
        if decision.done:
            return trace.succeed(run, answer=decision.answer)   # evidence required
        result = execute_tool(decision.tool, decision.args, ctx)  # guardrails above
        trace.record_step(run, step_no, decision, result)
        if result.refusal_code:
            return trace.refuse(run, result.refusal_code, result.refusal_reason)
        if decision.tool_effect == "propose":
            return trace.awaiting_human(run, result.approval_id, result.outbox_id)
    return trace.budget_exceeded(run, "STEPS")
```

`trace.succeed()` **asserts** that at least one step produced non-empty
`evidence`, and that the answer's numbers appear in a step observation. If not,
it downgrades the run to `REFUSED / NO_EVIDENCE`. A confident paragraph with
nothing under it is not a valid terminal state — that is the existing proof-book
thesis, now enforced in code.

---

## 8. Audit integration

One-line change to `audit_log.py`:

```python
EVENT_AGENT = "agent_run"
EVENT_TYPES = frozenset({EVENT_APPROVAL, EVENT_SIDE_EFFECT, EVENT_SYNC,
                         EVENT_AUTH, EVENT_AGENT})
```

Then exactly one `audit_log.record()` per run at terminal state:

```python
audit_log.record(
    audit_log.EVENT_AGENT,
    action="agent.run",
    outcome=run.status,                      # SUCCEEDED / REFUSED / ...
    actor=run.actor,
    school_id=run.school_id,
    detail={
        "run_id": run.run_id,
        "intent": run.intent,
        "steps_used": run.steps_used,
        "llm_calls": run.llm_calls,
        "refusal_code": run.refusal_code,
        "approval_ids": [...],
        "tools_used": [...],
    },
)
```

No change to the existing 30 `audit_log.record()` call sites. A proposal that a
human later approves also emits the existing `EVENT_SIDE_EFFECT`, so the
inspector view already joins them through `approval_id`.

---

## 9. API surface

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/api/v1/agent/run` | `{goal, school_id?}`, honours `Idempotency-Key` header, returns run + steps. Synchronous, 45s budget. |
| `GET` | `/api/v1/agent/runs` | `?status=&limit=` for the SPA list |
| `GET` | `/api/v1/agent/runs/{run_id}` | run + ordered steps |
| `GET` | `/api/v1/agent/tools` | catalogue, safe fields only (`name`, `summary`, `params`, `permission`, `effect`) |

Wiring, all of it additive:

```python
_PERMISSION_RULES = (
    ...
    ("/api/v1/agent/run",  "executive"),     # a human initiating a goal
    ("/api/v1/agent/runs", "audit"),         # replaying it
    ("/api/v1/agent/tools","dashboard"),     # catalogue
)
```

`school_id` resolution goes through the existing
`_reject_cross_school(request, body.school_id, "POST /api/v1/agent/run")`, which
already audits denials.

---

## 10. SPA

`web/src/pages/Agent.tsx` + one nav entry, reusing `Ui.tsx`, `useAsync`, and the
existing `ApprovalList` component:

```
┌─────────────────────────────────────────────────────────────┐
│  Goal  [ Why did Grade 7 attendance drop this term?      ]  │
│        [ Run ]                                              │
├─────────────────────────────────────────────────────────────┤
│  1  PLAN     intent=attendance           2 steps planned    │
│  2  ACT      attendance.classify         ok   41 ms        │
│  3  OBSERVE  evidence: 4 rows, grade 7   ✅                 │
│  4  ACT      policy.lookup               ok   12 ms        │
│  5  OBSERVE  clause 4.2 attendance_escalation  ✅           │
│  6  ACT      graph.evidence_path          ok   31 ms        │
│  7  VERIFY   path: Student→RiskFlag→Standard→Policy  ✅     │
│  8  PROPOSE  notification.draft  → approval #a3f2c1d9      │
├─────────────────────────────────────────────────────────────┤
│  AWAITING_HUMAN · nothing sent · [ Review approval → ]      │
└─────────────────────────────────────────────────────────────┘
```

Refusals render as an amber banner with the code and the step that caused it —
that screen is the demo's money shot.

---

## 11. Tests — `test_agent_run.py` (12 cases)

| # | Asserts |
| --- | --- |
| 1 | Planner naming an unknown tool → step `REJECTED` `TOOL_UNKNOWN`, no handler call |
| 2 | `teacher` role calling `risk.scan` → `TOOL_NOT_PERMITTED`, execution never reached |
| 3 | Bad args (`grades: "seven"`) → `ARGS_INVALID` |
| 4 | Identical `(tool, args)` twice → `LOOP_DETECTED` |
| 5 | `max_steps` exhausted → `BUDGET_EXCEEDED`, status persisted |
| 6 | Deadline exceeded mid-run → `BUDGET_EXCEEDED` with `step_no` recorded |
| 7 | Empty evidence + `done:true` → `REFUSED / NO_EVIDENCE` (the honesty assertion) |
| 8 | `notification.draft` → `approval_actions` row exists, status `PENDING_HUMAN_APPROVAL`, run `AWAITING_HUMAN`, **zero** outbox writes |
| 9 | An `effect="write"` tool → `AgentGuardrailError`, no DB mutation |
| 10 | Replay with the same `Idempotency-Key` → same `run_id`, one run row |
| 11 | Cross-school goal → `403`, `EVENT_AUTH` audited, no `agent_runs` row |
| 12 | `OPENROUTER_API_KEY` unset → `DeterministicPlanner` completes the attendance scenario |

Plus one Playwright case in `evidence/g6` style: goal → trace renders → refuse
banner → approve → `EVENT_SIDE_EFFECT` in the audit view.

---

## 12. Acceptance criteria

1. `POST /api/v1/agent/run` with `{"goal": "..."}` returns a run whose steps are
   persisted and re-readable at `GET /api/v1/agent/runs/{run_id}`.
2. Every step has `tool`, `args_digest`, `status`, `evidence` and `duration_ms`.
3. No `agent_runs` row exists with `status='SUCCEEDED'` and empty evidence across
   all steps — enforced by an assertion in `trace.succeed()`.
4. A run whose plan calls a mutating tool terminates `AWAITING_HUMAN`; the only
   mutation is an `approval_actions` row.
5. Exactly one `audit_log` row per run, `event_type='agent_run'`,
   `outcome=status`.
6. The full attendance scenario runs to completion with no network and no API
   key (`MSOE_LLM_EXTERNAL=off`).
7. `make test` stays green: 160 → 172 tests.
8. All 43 pre-existing routes unchanged; `test_api.py` and the G6 E2E pass
   unmodified.
9. Retention: `retention_sweep.py` deletes `agent_runs` older than
   `MSOE_RETENTION_DAYS`, cascading to `agent_steps`.
10. `docs/architecture.md` gains an "Agent loop" section and the layer table
    gains `agent/` under App.

---

## 13. The 90-second demo this unlocks

> **Narration:** "Grade 7 attendance fell this term. I don't tell the agent what
> to look at — I tell it what I want to know."
>
> `POST /api/v1/agent/run {"goal": "Why did Grade 7 attendance drop this term, and what should we do?"}`
>
> Watch the trace fill: it picks `attendance.classify` (not the others), observes
> 41 rows, decides it needs the rule, picks `policy.lookup`, gets clause 4.2 of
> the UAE attendance policy, then `graph.evidence_path` to prove the link, then
> `substitute.rank` because the pattern is a Thursday staffing gap — then it
> **stops** and proposes a parent notification as approval `a3f2c1d9`.
>
> **"Eight steps. Two policies. One human decision. Nothing sent."**
>
> Then ask it something it cannot answer — *"what's our carbon footprint?"* —
> and it refuses with `NO_EVIDENCE` instead of writing a paragraph.

---

## 14. Explicit non-goals

- **No free-form SQL from the model.** Tools expose parameterised, reviewed
  queries only. This preserves the `docs/nl-analytics-layer.md` guarantee.
- **No URL or selector invention.** `portal.sink` takes a named `portal_target`
  from a closed enum, not a selector string.
- **No PII in traces.** `args` are scrubbed via `pii_guard` for keys listed in
  `redact_args`; `observation` is scrubbed wholesale before persist.
- **No background autonomy.** Runs are request-scoped and bounded. A scheduler
  is a later, separate decision with its own approval story.
- **No self-modifying plan storage.** Plans are evidence, not configuration.

---

## 15. Rollout

| Step | Work | Time |
| --- | --- | --- |
| 1 | `schema.sql` + `agent/trace.py` (`AgentTraceStore`) + `audit_log` event | 2 h |
| 2 | `agent/tools.py` — 10 `ToolSpec`s wrapping existing call sites | 4 h |
| 3 | `agent/planner.py` — `DeterministicPlanner` first, `LLMPlanner` second | 3 h |
| 4 | `agent/runtime.py` + `agent/policy.py` + 4 routes | 3 h |
| 5 | `test_agent_run.py` (12 cases) | 3 h |
| 6 | `Agent.tsx` + nav + evidence screenshot | 3 h |
| 7 | Docs: `docs/architecture.md`, `README.md`, `SUBMISSION.md` | 1 h |
| **Total** | | **~19 h** |

Ship step 3's `DeterministicPlanner` first. If the LLM planner is not ready,
the feature still demos and the tests still pass — the model becomes an
optimisation, not a dependency.
