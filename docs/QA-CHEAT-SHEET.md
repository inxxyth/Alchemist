# Judge Q&A cheat sheet

Short answers, and the artefact that proves each one. If a judge asks for
something not on this page, say "I don't have that measurement" — the same
rule the agent follows.

**The product in one sentence:** Alchemist sits beside a school's existing
systems, grounds every regulatory answer in a specific record and rule, and
stages every outbound write for a named human to approve.

**The invariant in one sentence:** every number maps to a row or node ID —
or the agent refuses; and no write happens without an approved
`approval_actions` row.

---

## "How do you stop it making things up?"

Three layers, all testable:

1. **Unknown intent refuses before any tool runs** — `NO_EVIDENCE`, no
   `[ACT]` step. *Proof:* `test_agent_run.py::test_2_ungrounded_goal_refused_before_tools`
   ("What is our carbon footprint?" → `REFUSED / NO_EVIDENCE`).
2. **Numbers in an answer are checked against the evidence pack** after
   normalisation ("84.5" == "84.50%"); a number with no source is rejected
   and the deterministic answer is used. *Proof:* `_validate_grounded_answer`
   + its numeric-guard tests.
3. **Unmatched policy keywords produce zero graph edges** — it does not
   attach a risk to "the closest clause". *Proof:*
   `policy_pack.link_risk_to_clause` + `test_policy_pack.py`.

And the visible one: the Agent page shows a red **`REFUSED / NO_EVIDENCE`**
banner for the carbon-footprint goal, with the refusal code on screen.

## "Is this actually an agent, or a workflow with a nicer UI?"

It runs a loop, not a pipeline: **plan → act → observe → verify → revise**,
with a persisted `agent_runs` / `agent_steps` trace per run. It plans
(`plan_version` increments when the plan changes), calls typed tools with
declared effects, validates each observation against the intent, and stops
in exactly one of `AWAITING_HUMAN`, `REFUSED` or `SUCCEEDED`.

The **deterministic planner is the shipping planner** and runs with
`MSOE_LLM_EXTERNAL=off`; the LLM planner is optional. So the demo is the
real loop, not a recording. *Proof:* `agent/runtime.py`, `agent/planner.py`,
`GET /api/v1/agent/runs/{run_id}`, and the step timeline on the Agent page.

## "Why a graph?"

Because the thing you have to prove is a **path**, not a row:

```
(:Student {id, Grade}) -[:HAS_RISK]-> (:RiskFlag {…})
   -[:ADDRESSED_BY]-> (:Standard {Clause …}) -[:PART_OF]-> (:Policy {…})
```

That four-hop path is the answer to "why is this student flagged, under which
rule?". A graph makes the path the query and lets the UI show it verbatim;
every number on screen maps to a node. Neo4j is the primary backend; a
Python/SQL fallback produces the **same result shape** when Neo4j is down.
*Proof:* `GET /api/v1/graph/paths`, the Graph page, `test_graph_fallback.py`,
`/health.graph.backend`.

## "What if someone feeds it another school's data?"

`school_id` comes from the authenticated caller (API key or session), never
from the request body. A body that names another school is rejected with
`403 cross_school_denied` and an `EVENT_AUTH` audit entry; every tenant query
filters by `school_id`. *Proof:* `_reject_cross_school`, `test_security.py`,
`test_query_scope.py`, and the cross-school agent test.

## "What if the government portal changes its form?"

The sinker verifies against **versioned reviewed HTML snapshots**, not a live
portal. Every value is read back field by field; a missing or changed field
stops the write with `409 DOM_PARITY_MISMATCH` and `save_clicked: false`.
Staff refresh the snapshot with a capture script and a human review
(no student data, selector profile still resolves, fixture committed).
*Proof:* `fixtures/portals/*.html`, `test_dom_sinker.py`, the drift beat on
the Portal sinker page, `scripts/capture-portal-snapshot.sh`.

## "Does it need the internet?"

No. The demo runs with `MSOE_LLM_EXTERNAL=off`, the synthetic host and a
local graph backend. `/health` **derives** an `offline` block from that live
state (it does not hardcode it), and the UI shows the chip
`100% offline (MSOE_LLM_EXTERNAL=off)`. *Proof:* `test_offline_mode.py`
runs an agent goal and a portal preview with `urllib` and the LLM client's
network methods trapped — zero calls; `GET /health` → `offline.active`.

## "Where is the data stored? Data residency?"

The deployment states its region (`MSOE_DATA_REGION`, allowed values are the
Azure UAE geographies: UAE North / UAE Central) and `/health` reports the
claim; if it is unset or unknown, `/health` reports **degraded** rather than
pretending. It is a configuration claim, not an infrastructure attestation —
we say that plainly in `docs/compliance/DATA-RESIDENCY.md`. *Proof:*
`residency_check.py`, `/health.residency`, `docs/compliance/`.

## "Does it ever send something without permission?"

No. Every outbound action — parent message, leave request, cover assignment,
grade write, portal fill — is staged as `PENDING_HUMAN_APPROVAL` in
`approval_actions`; execution requires an `APPROVED`/`EXECUTED` row. The
direct sinker route is itself gated behind that row; inside an agent run a
`write`-effect tool raises `AgentGuardrailError`. *Proof:* the three-effect
algebra (`agent/policy.py`), `test_agent_run.py` #3/#9, the sinker
`APPROVAL_REQUIRED` tests, `action_outbox`.

## "What does the clinic actually do that a messaging tool doesn't?"

It closes a **clinic episode**, not a trigger. The episode records the coded
complaint, triage, observations, actions, medication, consent, attendance
effect, outcome and follow-up. A 40-minute clinic visit is reconciled into
`attendance_logs` through the approval gate instead of being double-entered as
“absent”; medication is checked against the student's allergy profile and a
signed, unexpired consent token; the parent message is built from coded episode
facts; and the closed episode feeds repeat-visit, outbreak, safeguarding,
absence-correlation and incomplete-episode patterns. *Proof:*
`clinic_service.py`, `test_clinic.py`, `web/e2e/clinic-demo.spec.ts`,
`docs/clinic.md`.

## "What stops a medication being given without consent?"

A hard gate, not a warning. `check_medication_safety` refuses when there is no
signed consent (`NO_CONSENT`), the consent expired (`CONSENT_EXPIRED`), a
declined token exists, or an allergy conflicts (`ALLERGY_CONFLICT`). The check
runs before staging and again inside `execute_approval`; `force=true` cannot
bypass it, and a refused attempt creates no `approval_actions` or
`action_outbox` row. *Proof:* `test_clinic.py::test_medication_without_consent_refused`,
`test_force_cannot_bypass_expired_consent`, `test_alias_allergy_conflict_refused`;
the refusal capture is `evidence/clinic/clinic-refusal.png`.

## "Is the clinic demo real, or a UI mock?"

It is the real `clinic_service` + approval + outbox path on the synthetic stage.
`make e2e-clinic` seeds synthetic `CLINIC-DEMO-*` students, refuses medication
for one, signs consent and approves medication for another, reconciles
attendance, sends the parent message through the real approval path, closes the
episode with a SHA-256 hash, builds the evidence pack, and shows the pattern
panel. *Proof:* `evidence/clinic/clinic-result.json` records the refusal
`REFUSED / NO_CONSENT`, approvals `ACT-10312`/`ACT-10313`/`ACT-10314`, episode
hash `9946eb41222a…`, pack hash `3c433dc8634e…`, MAR count 1 and the pattern
counts.

## "What about messaging parents late at night?"

The UAE quiet-hours gate is enforced: routine parent messages inside
**20:00–07:00 GST** are held until 07:00 with a recorded reason, and an
urgent compliance message may bypass it only by naming why. On stage this is
visible: Approve returns `409 APPROVAL_BLOCKED` ("held until 07:00 GST") and
the approval stays pending. *Proof:* `curfew_guard.py`,
`test_agent_tools.py` (curfew gate), approval readiness `CURFEW_ACTIVE`.

## "What about PII in logs and traces?"

Traces store an `args_digest` (hash) and a capped, scrubbed observation
(4 KB); EIDs, phone numbers and emails are not written to the trace.
Fixtures are synthetic and a test asserts it. *Proof:* `pii_guard.py`,
`test_agent_run.py::test_15_pii_is_not_written_to_the_trace`,
`test_synthetic_dataset.py`.

## "Why can't an incumbent (SIS vendor / ERP) just add this?"

They can add features to **their** system. The work is in the seam between
systems the school already owns — the SIS, the timetable, the assessment
tool, the parent channel, and the government portal. An incumbent's
incentive is to keep the data in its own silo, and its product does not
stage a refusal to its own customer. Alchemist is deliberately
host-neutral: a manifest selects the host adapter (synthetic / Gibbon), and
the SPA never contains host-specific copy. *Proof:* `integrations/host.py`,
`client.manifest.yml`, `test_host_adapter.py`.

## "Has a real school used it? Is there a pilot?"

Honest answer: **no paying customers, no live pilot.** One demo tenant,
synthetic data, an early MVP — which is exactly what the competition's
qualification stage accepts. The Grand Final requirement is a working agent
live on stage, and that is what this is. We do not claim pilot numbers we
cannot produce. *Proof:* `SUBMISSION.md` §"Stage", and the fact that every
number in the deck is sourced to a repo file.

## "How much of this is tested, and how do I check?"

- `make test` — **225 tests green on the default offline/synthetic stack**
  (96 host unittest + 115 pytest + 14 live API), 2026-11-12.
- `python3 -m pytest --collect-only -q` — **264 collected** across the suite.
- `npm --prefix web test` — **38 vitest** cases.
- Playwright: `make e2e-agent` (trace → refusal → approval/curfew hold),
  `make e2e-sinker` (staged portal → 6/6 fields → drift 409 → recovery) and
  `make e2e-clinic` (refusal → consent → approval → attendance → evidence →
  patterns).
- `bash scripts/coldstart_bench.sh` — 20 measured runs; min 52.9 ms, median
  56.7 ms, max 81.7 ms, 0 LLM calls (`evidence/g7/coldstart.json`).
- Evidence bundle: `evidence/g6/` (M4 agent proof) and `evidence/g7/`
  (split-screen, drift/recovery, offline health, cold start).

## "What happens if the LLM is unavailable or a model times out?"

The agent degrades to the deterministic planner and keeps going to a human
gate or a refusal; the per-call timeout is bounded by the run deadline, and
the agent path does not retry a second time. *Proof:* `agent/planner.py`
(`PlannerTimeout`), the LLM-timeout test in `test_agent_run.py`, and
`/health.llm.provider = deterministic` in the demo.

## "Who is allowed to approve?"

A named person with the right permission; the audit actor is the
authenticated principal, not a name typed into the request body. Approval
decisions and the side effects they authorise are recorded as **two separate
audit facts** joined by the action ID. *Proof:* `execute_approval`, the
Audit page, `test_security.py` approval-scope tests.

---

*If a number is not in this file or in `evidence/`, it is not a claim we can
defend on stage. Do not improvise one.*


## "How is AI grading different from a vendor's grading tool?"

It is the school's own record, with evidence and a human gate. Objective
answers are deterministic; structured/essay answers use the curriculum
normaliser with per-criterion evidence, confidence and review reasons. A blank
answer, a low-confidence answer or a scan with no transcript enters the
moderation queue instead of receiving an invented mark. Publishing requires a
`PUBLISH_GRADING_RESULT` approval and writes exactly one local
`grade_submissions` row with source `alchemist_grading`. Alef is optional; the
engine does not depend on it. *Proof:* `grading_engine.py`,
`test_grading_engine.py` (26 cases), `web/e2e/grading-demo.spec.ts`,
`docs/grading.md`.

## "Can a teacher just accept the AI mark?"

They can, but they must record it. `ACCEPT`, `OVERRIDE` and `REJECT` are stored
in `grading_reviews`; `OVERRIDE` requires a new score and a reason. While any
answer remains unresolved the publish button is disabled and the API returns
`GRADING_NOT_READY`. The approval row is a second, independent gate. *Proof:*
`test_publish_blocks_unresolved_review`,
`test_override_recalculates_totals_and_audits`,
`test_rejected_publish_returns_to_ready_without_row`.

## "Does student data go to the model?"

Only the question, rubric/key, a redacted response and a pseudonymous
`candidate_ref`. E-mails, Emirates IDs, phones and known student names are
scrubbed before egress; `MSOE_LLM_EXTERNAL=off` makes no external call.
*Proof:* `test_model_payload_has_no_student_identity`,
`pii_guard.redact_for_model`, `docs/compliance/GRADING-DATA-NOTE.md`.
