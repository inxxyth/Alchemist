# AI Agent Card — Alan by Alchemist

Written from the current code, not the pitch. Every `Built` item is present in
the repository; every `Planned` item is absent and is not claimed in the demo.

## 1. Defined task

Alan completes a school-operations investigation end to end: it receives a
goal, decides which school data and policy sources to read, executes read-only
tools, verifies every claim against the returned evidence, and returns a
structured answer, evidence ids and an optional rendered document. It can also
stage a proposal for a consequential action, but it never executes that action
without a named human approval.

**Primary demonstrated task:** *Investigate Grade 9 across attendance, clinic
and grading over the last month; prepare a written leadership brief.*

## 2. Trigger

- A person submits a goal in the Alan command center (`/app/plugin` or
  `/app/chat`), or calls
  `POST /api/v1/chat/threads/{thread_id}/messages` with `mode=chat|cowork`.
- A durable goal can also be created from a committed-change event (Pulse) when
  the optional event worker is on.
- On the home, the **Things I've caught on to** rail shows those events in plain
  English. Opening one calls
  `POST /api/v1/agent/pulse/{event_id}/thread` and starts a normal read/propose
  conversation; it never stages an approval or sends anything.
- No schedule or CLI is required for the judge path.

## 3. Workflow

1. Receive the goal and the caller's permissions.
2. Classify the intent; unknown goals are refused before an unrelated tool runs
   in the offline path. In agentic mode the model plans.
3. Ask the model for a plan and one tool action.
4. Execute one read/propose tool against the tenant-scoped school data, policy
   pack or graph.
5. Observe the result, then decide: continue, revise the plan, ask one material
   question, refuse, or finish.
6. Synthesise a structured result with findings, interpretations,
   recommendations, assumptions, gaps, evidence ids and artifact ids.
7. Run the grounding verifier. A failed synthesis gets one repair turn; a
   second failure is `NO_EVIDENCE`, not a guess.
8. Return the answer and render a document if the goal asked for one.
9. If the goal asks for a write/send/publish, stage a proposal and stop at
   `PENDING_HUMAN_APPROVAL`.

## 4. Tools and integrations

**Built tools (read/propose only):**

- `school.context`, `school.catalog`, `school.query` — governed, allowlisted
  views; no raw SQL.
- `policy.search`, `policy.get` — exact clauses from the loaded policy pack.
- `roster.query`, `attendance.*`, `clinic.*`, `grading.*`, `sen.*`,
  `timetable.*`, `staff.*`, `approvals.list`, `proactive.latest`,
  `artifacts.list`, `artifact.docx|pdf|xlsx|pptx`, `comms.parent_plan`,
  `campaigns.preview`, `capability.*` and the remaining read/propose tools.
- Total: 52 tools in the manifest; every effect is `read` or `propose`.

**AI model:** OpenRouter, whole catalogue selectable. The hosted demo runs
`qwen/qwen4-35b-a3b` with `meta/muse-ember` as fallback; the recorded evaluation
ran on the free tier. `llm_client.validate_model_id` rejects only malformed ids
before any network call. Offline path: `MSOE_LLM_EXTERNAL=off` uses the
deterministic planner.

**Data stores:** PostgreSQL for roster, attendance, clinic, grading, approvals,
outbox, audit and goals; Neo4j for the policy/risk graph, with a Python/SQL
fallback that preserves the same shape.

**Simulated / synthetic:** the demo host is `integrations/synthetic.py`; the
demo data is synthetic (`@example.test`, `+971500000xxx`); the Gibbon adapter is
real but not required for the judge path.

## 5. Data sources

- `students`, `attendance_logs`, `sen_profiles`, `school_calendar`
- `clinic_episodes`, `clinic_observations`, `clinic_actions`,
  `clinic_medications`, `clinic_followups`
- `grading_assessments`, `grading_submissions`, `grading_rubric_*`
- `staff`, `leave_requests`, `timetable_slots`
- `approval_actions`, `action_outbox`, `audit_log`
- `agent_goals`, `agent_runs`, `agent_steps`, `agent_events`
- `policy_vault/` documents through `policy_pack.py`
- Neo4j `Student → RiskFlag → Standard → Policy`

No real student or parent data is used in the repository, tests, screenshots or
demo seeds.

## 6. Shape — how many agents?

**One primary runtime.** Alan is a single agent loop with permission-scoped tool
families. It is not a multi-agent swarm and does not hand work to an
unaccountable second agent. The repository also contains a developer roster of
OpenCode subagents for building the project; that roster is not part of the
product runtime.

## 7. Human approval points

Every consequential action is human-gated:

- sending a parent, family or WhatsApp message;
- sending a family digest or campaign;
- updating attendance to excused;
- publishing a grading result;
- clinic local writes, medication administration, attendance effects and
  parent notifications;
- portal sinker prepare/submit actions;
- any `effect="write"` tool (the runtime rejects it before execution).

The agent may **render** a document and **stage** a proposal. It cannot approve,
execute, send or mutate a school record. Approval is per action, named and
audited; the outbox is replay-safe with retries and dead letters.

## 8. When unsure or it fails

- Missing graph/policy/roster/attendance data → `NO_EVIDENCE` or a typed gap.
- A requested write/send without approval → `SEND_REQUIRES_APPROVAL` or a
  staged proposal; never a direct action.
- A missing scope that makes the answer unsafe → one `NEEDS_INPUT` question.
- A failed tool → the error is an observation; the agent tries another source
  or explains the gap. Identical repeated calls are rejected as a loop.
- A malformed model response → one schema repair, then a typed
  `MODEL_PROTOCOL` / `MODEL_UNAVAILABLE` refusal.
- Unsafe medication request → deterministic `NO_CONSENT` refusal.

## 9. Data handling

- Tenant scope is derived from the authenticated caller, never from the model
  payload; cross-school requests are refused and audited.
- Outbound text is PII-scrubbed and curfew-aware; logs contain fingerprints,
  not raw parent phones, emails or EIDs.
- Retention is configurable (`MSOE_RETENTION_DAYS`); students are never swept.
- Data residency is asserted (`MSOE_DATA_REGION=uae-north`); `/health` reports
  a degraded claim if it is unset or invalid.
- Every approval, side effect, refusal and auth rejection is written to
  `audit_log`.
- The system does not claim to be "fully secure". Controls and limits are in
  `docs/security.md` and [LIMITATIONS_AND_DISCLOSURES.md](LIMITATIONS_AND_DISCLOSURES.md).

## 10. Cost per task

| Item | Status | Value |
|---|---|---|
| Model inference | Measured | **$0** on the free tier for the recorded 30-job evaluation; the hosted demo uses qwen4 at **$0.028 per brief** (measured) |
| Tools | Measured | **$0** marginal (local Postgres/Neo4j; no paid API) |
| Hosting | **NOT YET MEASURED** | Human must price the 5-month judge host |
| Retries | Measured | No marginal inference cost on the free tier |
| Human approval time | **NOT YET MEASURED** | Every consequential action needs a named human |
| Average eval wall-clock | Measured | **82.2 s/job** (2,467 s / 30 jobs), synthetic corpus, free model |

See [COST_PER_TASK.md](COST_PER_TASK.md) for the measured/assumed split.

## 11. Built and planned

**Built:**

- agentic Chat and Cowork loop with durable goals and a worker;
- 52 read/propose tools; governed `school.query`; policy and graph grounding;
- structured outcome with evidence ids, artifacts and proposals;
- artifact side preview, download and versioned find-and-replace edits;
- approval gate, replay-safe outbox, audit trail and curfew;
- Alan command center with progress boards for the school desks;
- 300 targeted Python tests, 93 attendance/security, 35 offline/security,
  283 web tests, 7/7 browser checks;
- 30-job held-out evaluation, 22/30 in the full run, every job passed at least
  once across runs.

**Planned / not built:**

- file uploads;
- a full document editor; PDF text editing;
- per-school event concurrency;
- a clean 27/30 single run and the `data-02` / `long-03` fixes;
- real user validation, pricing, TAM/SAM/SOM and the team story.

## 12. Limitations

- The free model is slow (20–150 s per call) and stochastic; a handful of jobs
  can still refuse after a repair.
- The full 30-job corpus is **22/30** in one run, not 90%; the claim is
  "every job passed at least once", not "90% in a single run".
- No direct write/send by design; the demo shows proposals and artifacts, not
  an executed external action.
- PDF text editing is not supported. DOCX/PPTX/XLSX support a lean
  find-and-replace that creates a new version; there is no full document editor
  and no upload endpoint yet.
- Per-school event concurrency and offline event classification are open.
- The full historical test suite has not been re-run under the current
  agentic default; the targeted release matrix is green.
- Synthetic data only; no real school deployment, no paying customers and no
  independent user study yet.

## 13. Links

- Local prototype: `http://127.0.0.1:8000/app/plugin` (synthetic key
  `demo-api-key-2026`)
- Hosted prototype: `https://alan-by-alchemist.onrender.com/app/plugin`
  (judge key `alan-judge-9737bcad10506c144da616be4251ae5f`; Render Frankfurt,
  synthetic data only)
- Repository: `https://github.com/inxxyth/Alchemist`
- Judge guide: [JUDGE_GUIDE.md](JUDGE_GUIDE.md)
- Architecture: [ARCHITECTURE.md](ARCHITECTURE.md)
- Test report: [TEST_REPORT.md](TEST_REPORT.md)
- Limitations: [LIMITATIONS_AND_DISCLOSURES.md](LIMITATIONS_AND_DISCLOSURES.md)
- Operator guide: `docs/agentic-alan.md`
