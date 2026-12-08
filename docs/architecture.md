# Architecture

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

## Deployment shape

```text
Browser
  └─ Gibbon page (or any host page) iframe / same-origin proxy
       └─ Alchemist SPA (web/)
            ├─ GET  /api/v1/host        (public, safe host + theme)
            ├─ POST /api/v1/auth/launch (host assertion -> session)
            └─ GET/POST /api/v1/*       (session cookie or bearer/API key)
                 └─ main.py
                      ├─ integrations.host.HostAdapter
                      │    ├─ integrations/gibbon/adapter.py
                      │    └─ integrations/synthetic.py
                      ├─ PostgreSQL (roster, approvals, outbox, audit)
                      └─ Neo4j (policy/risk graph)
```

The API is the only component that talks to the host. The SPA is a single
build; it reads `/api/v1/host` at boot and uses the returned launch parameter,
exchange path, and theme.

## Layers

| Layer | Files | Rule |
| --- | --- | --- |
| API | `main.py` | HTTP, middleware, wiring; no host SQL |
| App | `sis_adapter.py`, `gibbon_bridge.py`, `roi_model.py`, `audit_log.py`, `agent/` | orchestration and canonical mapping |
| Domain | `policy_pack.py` | no framework, IO, or ORM imports |
| Infrastructure | `connectors/`, `integrations/`, graph/LLM clients | implements ports |

`.claude/boundaries.json` enforces the forbidden edges that are checked in
this repository. New cross-layer edges need an explicit interface review.

## Host adapter contract

`HostAdapter` (`integrations/host.py`) is a runtime-checkable protocol:
`launch_token`, `verify_launch_token`, `read_roster`, `write_leave`,
`write_coverage`, `write_message`, and `theme`. Two internal methods,
`signing_secret` and `target`, keep secret resolution and outbox target names
out of `main.py`.

`create_adapter()` resolves the manifest's `host.adapter` through a registry.
The reference `gibbon` adapter delegates SSO to `auth_gibbon`, roster reads to
`GibbonConnector`, and approved writes to `integrations/gibbon/write.py`.
The `synthetic` adapter reads `fixtures/gibbon/synthetic_dataset.json`, keeps
writes in memory with idempotency keys, and exposes a different theme.

### Launch sequence

1. The host signs `{person_id, role, school_id, ts, nonce}` and puts the token
   in its iframe URL fragment, e.g. `#gibbon=<token>`.
2. The SPA reads `/api/v1/host`, removes the fragment from history, and POSTs
   the token to the manifest-declared exchange path.
3. `HOST_ADAPTER.verify_launch_token()` verifies the HMAC, TTL, nonce, and role
   map. `_session_payload()` issues an HttpOnly, SameSite=lax session plus a
   CSRF token derived from that session.
4. `/api/v1/me` returns the user, permissions, and CSRF token.

`/api/v1/auth/gibbon` remains as a compatibility alias for
`/api/v1/auth/launch`.

## Manifest

`client.manifest.yml` is the source of truth for:

- connector dialect, school ID map, sync mode/schedule, policy pack;
- branding (product name, logo, colors, locales);
- `host.adapter`, display name, base URL;
- `host.launch.param`, `host.launch.secret_env` (a **name**), exchange path;
- `host.role_map` and `host.theme`.

The loader validates the manifest before startup. Secret-shaped literals are
rejected; only environment-variable names are allowed.

## Writes and failure handling

Every mutating action is staged as `PENDING_HUMAN_APPROVAL`. Approval calls
`_dispatch_side_effect()`, which:

1. asks `HOST_ADAPTER.target(action)` for the external table (or returns
   `simulated` if none);
2. records an `action_outbox` row keyed by `action_id`;
3. replays a `SUCCEEDED` stored result instead of writing twice;
4. calls the adapter inside a transaction;
5. marks `FAILED` with a typed error, retry time, and eventual dead letter.

The sync loop and outbox retries use the same durable state. Seed-only demo
students without a host person fail with a visible error rather than crashing
the request.

## Agent loop (M3)

The `agent/` package adds an auditable multi-step planner without changing any
existing route. `POST /api/v1/agent/run` runs one bounded, request-scoped loop:
**plan → act → observe → verify → revise → propose**. It terminates in
`AWAITING_HUMAN`, `REFUSED`, `SUCCEEDED`, `BUDGET_EXCEEDED` or `FAILED`, and
persists every phase in `agent_runs` / `agent_steps`.

| Module | Responsibility |
| --- | --- |
| `agent/runtime.py` | the loop, budgets, deadline, terminal states |
| `agent/planner.py` | `DeterministicPlanner` (shipping) + `LLMPlanner` (optional, degrades on timeout) |
| `agent/tools.py` | ten `read`/`propose` tools and typed evidence |
| `agent/policy.py` | admissibility, intent→evidence typing, numeric grounding |
| `agent/trace.py` | PostgreSQL persistence, success assertion, one audit row |

**The invariant:** a tool's effect is `read`, `propose` or `write`. No `write`
tool ships, and validation raises `AgentGuardrailError` before a `write` handler
can run. `notification.draft` and `portal.sink` only insert a
`PENDING_HUMAN_APPROVAL` `approval_actions` row; they never start
`action_outbox` execution or click a portal Save.

**Evidence:** every step carries typed evidence (`student_risk`,
`policy_clause`, `roster_count`, `attendance_stage`, `substitute_candidate`, …).
`succeed()` refuses unless the evidence kind matches the classified intent and
every number in the answer is traceable to an admissible step. An empty graph,
policy, roster or attendance result is `NO_EVIDENCE`, never a plausible
paragraph.

`DeterministicPlanner` is the default (`MSOE_LLM_EXTERNAL=off` or no API key).
`LLMPlanner` is an optimisation: a timeout or transport failure switches the
run to the deterministic planner and records that fact in the trace.

## Graph backend (M4)

Neo4j is the primary graph. `graph_fallback.py` rebuilds the **same four-hop
shape** (`Student → RiskFlag → Standard → Policy`, with node ids) from
`policy_pack` + `pg_risk_students` when Neo4j is unavailable. The public
`neo4j_policy_for_risk` / `neo4j_student_risk_paths` /
`neo4j_query_paths_for_exec` functions try Neo4j first and fall back on a
driver error; `/health` reports `graph.backend` (`neo4j` or `python`) and
`graph.neo4j`. `MSOE_GRAPH_BACKEND=neo4j|python` forces a path for tests and
the M7 offline profile. Node ids are Neo4j `elementId()` values, or
deterministic `sql:<label>:<school>:<key>` strings from the fallback. A risk
that no student carries yields no path, and a clause keyword that matches
nothing yields no clause — the fallback never invents evidence.

## Frontend hosting

`web/dist` is served both by FastAPI at `/app/` and by the Gibbon Apache
reverse proxy at `/alchemist/app/`. Asset and API paths are relative or derived
at runtime (`apiRoot()`/`appBase()`), so one build serves both mounts. No host
name appears in `web/src`; host-specific copy comes from the manifest/branding
or the host config response.

`web/src/pages/Agent.tsx` renders the AgentRun trace: the plan with its
`plan_version`, every ACT/OBSERVE/VERIFY/REVISE row, the PROPOSE step, a
visible `REFUSED / <code>` banner, the verified evidence path, and the
invariant gate. Its approval link is `/approvals#ACT-xxxxx`; the approvals page
scrolls to and expands that row. The default demo manifest is synthetic;
`fixtures/host/gibbon.manifest.yml` selects the full Gibbon profile.


## Clinic episodes (CLINIC-1)

`clinic_service.py` closes the clinic loop without a new service: a coded
episode record, a medical profile, observations/actions/medications/follow-ups,
and a hash-stamped evidence pack. Attendance effects and medication
administration are approval-gated local side effects (`APPLY_CLINIC_ATTENDANCE_EFFECT`,
`CLINIC_ADMINISTER_MEDICATION`) applied through `action_outbox` for replay
safety. Parent messages reuse `SEND_PARENT_NOTIFICATION` and the existing
curfew/preflight path; approved clinic messages are mirrored into the family
inbox as `source_app="clinic"`.

Medication safety is a hard gate: `check_medication_safety` requires a signed,
unexpired `consent_tokens` row (`consent_given=TRUE`) and no allergy conflict.
`execute_approval` re-checks at approval time and refuses even when
`force=true`. `agent/` exposes five clinic read/propose tools; no clinic tool
has `effect="write"`.

## Family digest outbound staging

`POST /api/v1/families/{family_id}/stage-digest` turns the sibling-consolidated
digest into a `SEND_FAMILY_DIGEST` approval row instead of a direct dispatch.
The payload carries the rendered message, the resolved parent contact, the
source `notification_ids`, the language and the curfew decision. Approval
preflight blocks an empty body, a missing recipient, an empty event set, an
unconfigured channel, and a routine digest inside the 20:00–07:00 GST window.

Channels are explicit, not implied:

| Channel | Transport | Refusal |
|---|---|---|
| `email` | `mail_transport.deliver` → host adapter `write_message` (Gibbon messenger draft + SMTP, or synthetic host) **or** Composio MCP → Gmail | `CHANNEL_NOT_CONFIGURED` / `EMAIL_TRANSPORT_CONFIGURED` |
| `whatsapp` | `messaging.deliver_whatsapp` → Meta WhatsApp Cloud API (`MSOE_WHATSAPP_TOKEN`, `MSOE_WHATSAPP_PHONE_NUMBER_ID`) | `CHANNEL_NOT_CONFIGURED` at staging and as a preflight blocker |

`mail_transport.py` is the single outbound email path for the platform and
requires an approval id (`UnapprovedSend` otherwise). `MSOE_EMAIL_TRANSPORT`
selects `host` or `composio`; there is no silent fallback between them. See
`docs/email-transport.md`.

Execution runs through `_dispatch_family_digest`, writes a replay-safe
`action_outbox` row under the channel target (`whatsappCloud`, `composioGmail`
or the host message target), and only after a successful send marks the source
notifications dispatched. `POST .../dispatch-digest` remains for backwards
compatibility but bypasses the approval gate.


## AI grading (GRADING-1)

`grading_engine.py` adds an assessment/submission/evidence layer above the
existing `rubric_engine` primitive. It does not fork the mark-scheme
normaliser: `structured`, `essay` and `math_working` questions are normalised
through `rubric_engine.normalize_mark_scheme`, then graded with the
deterministic matcher or the optional FAST_JSON model.

Six additive tables hold the record: `grading_assessments`,
`grading_questions`, `grading_submissions`, `grading_answers`,
`grading_reviews` and `grading_runs`. Objective answers are deterministic
(`confidence=1.0`); rubric answers always require review. Scan answers are
triaged by `scan_triage` before any grading; no transcript means no invented
mark. `MSOE_LLM_EXTERNAL=off` is a complete path, not an error path.

Publication is a two-key operation: the teacher moderates every unresolved
answer, then `PUBLISH_GRADING_RESULT` is staged in `approval_actions`; the human
approval path applies an idempotent local write to `grade_submissions` with
`source_system='alchemist_grading'`. There is no direct grade write route and no
external SIS write in v1. `agent/` exposes four read-only grading tools; none
has `effect="write"`.

## Agentic Alan v3 (2026-12-04)

The live Alan path is an iterative agent loop:

```text
chat goal or committed event
  → ModelGateway decision
  → validated ToolSpec call
  → observation + evidence
  → AgenticPlanner continues / revises / asks / finishes
  → durable goal + run events
  → answer, artifact or PENDING_HUMAN_APPROVAL
```

- `agent/agentic_loop.py` plugs the iterative planner into the existing
  `AgentRuntime`, preserving budget, cancellation, tenant, permission, evidence
  and proposal state handling.
- `agent/model_gateway.py` owns the strict JSON decision protocol. It currently
  uses JSON actions; provider-native tool-call frames are not yet wired.
- `alan/goals.py` adds durable `agent_goals` and safe `agent_run_events`.
- `alan/durable_worker.py` claims due goals with a lease, revalidates the role,
  runs one bounded wake and records the terminal state.
- `agent/school_query.py` provides declarative reads over allowlisted views;
  domain tools remain authoritative for regulated calculations.
- `agent/grounding.py` verifies every finding, number, date, clause and named
  domain against executed evidence; a wrong citation is rebound only when the
  claim itself is supported, and a rejected synthesis gets one repair turn.
- `alan/events.py` records deduplicated proactive events and converts them to
  durable Cowork goals. Clinic, family, grading, attendance sync, approvals,
  connector sync and policy-pack changes are instrumented; sync events coalesce
  and dispatch honours quiet hours.
- `/plugin` and `/chat` render the agent-first shell with live goal events,
  a goal rail, threadline, work panel, Pulse drawer and structured outcomes;
  the prior card Overview remains as the read-only `/operations` Workbench page.

No model-facing write tool exists. Model actions are validated by the same
`validate_step_proposal` path; approval execution and outbound transports remain
outside Alan.
