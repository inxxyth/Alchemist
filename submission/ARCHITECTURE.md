# Architecture — Alan by Alchemist

One request path, one approval path. The diagram is the only architecture
diagram in the submission pack; the pitch deck can use it directly.

```mermaid
flowchart LR
  U["Judge / school operator<br/>goal in Chat or Cowork"] --> C["Alan command center<br/>/app/plugin"]
  C --> API["FastAPI<br/>chat + agent API"]
  API --> P["Agentic planner<br/>plan → act → observe → verify"]
  P --> G["Model gateway<br/>OpenRouter · default free variant"]
  P --> T["Read / propose tools<br/>52 tools, no write tool"]

  T --> DB[("PostgreSQL<br/>roster · attendance · clinic<br/>grading · approvals · audit")]
  T --> N[("Neo4j<br/>Student → RiskFlag → Standard → Policy")]
  T --> PP["Policy pack<br/>policy_vault/"]

  P --> V{"Grounding verifier<br/>ids · dates · numbers · clauses · domains"}
  V -->|grounded| O["Outcome<br/>answer · evidence ids · artifact ids · gaps"]
  V -->|ungrounded| R["One repair turn<br/>then NO_EVIDENCE"]
  O --> UI["Outcome view<br/>files and evidence"]

  O --> H{"Consequential action?"}
  H -->|read / render| UI
  H -->|send / write / publish| A["PENDING_HUMAN_APPROVAL<br/>named human"]
  A --> X["Replay-safe outbox<br/>approve → execute → audit"]
  A -->|rejected / held| UI

  Q["Missing scope / low confidence<br/>out-of-scope / unsafe request"] --> E["ask · refuse · escalate<br/>NEEDS_INPUT · NO_EVIDENCE · NO_CONSENT"]
  E --> UI
```

## Request path

1. The browser sends the goal to FastAPI with the session cookie or API key.
2. The chat service creates a durable goal and run, attaches the goal before
   the executor starts, and selects Chat (12 tool calls / 12 model calls /
   120 s) or Cowork (24 / 22 / 420 s in the judge profile).
3. `AgenticPlanner` asks the model gateway for a plan and one action at a time.
4. The runtime admits only a permission-scoped tool whose effect is `read` or
   `propose`, executes it, records the observation and evidence, and loops.
5. The model's structured result is checked by `agent/grounding.py`. A claim
   must resolve to a cited evidence id. A failed result gets one repair turn.
6. The outcome is persisted and streamed to the UI. A document request renders
   a real artifact through `artifact.docx|pdf|xlsx|pptx`.

## Approval path

- A read or render has no approval step.
- A send, write, publish, clinic administration or portal action is staged as
  `PENDING_HUMAN_APPROVAL`; the agent cannot execute it.
- A human approves or rejects via `/api/v1/approvals/{action_id}/execute` (or
  the batch equivalent). The action flows through `action_outbox`, which is
  idempotent, retries and dead-letters; `audit_log` records the decision and
  side effect.
- `force=true` is an explicit human override; it cannot bypass the clinic
  medication safety gate.

## Data and privacy

| Control | What the code does |
|---|---|
| Tenant isolation | `school_id` comes from the authenticated caller; cross-school reads/writes are refused and audited |
| Data minimisation | governed views omit raw PII; outbound text is scrubbed by `pii_guard` |
| Logging | parent phones, emails, EIDs and third-party names are not written raw |
| Retention | `retention_sweep.py` with `MSOE_RETENTION_DAYS`; students are never swept |
| Residency | `MSOE_DATA_REGION=uae-north`; `/health` degrades if the claim is invalid |
| Audit | approvals, side effects, refusals, auth failures and PII redactions land in `audit_log` |
| Secrets | env-var names only; no secret in the manifest, repo or logs |

## Human oversight and escalation

| Trigger | Behaviour |
|---|---|
| Missing required details that change the answer | One `NEEDS_INPUT` question; no invented fact |
| No admissible evidence | `NO_EVIDENCE`; the trace remains visible |
| Low-confidence / malformed model result | One repair turn; then a typed refusal |
| Out-of-scope request | Polite refusal, no unrelated tool |
| Direct send / write / execute request | `SEND_REQUIRES_APPROVAL`, `NO_EVIDENCE` or a staged proposal; never an unauthorised action |
| Medication without consent | `NO_CONSENT` hard refusal |
| Human changes their mind | goal pause / resume / cancel; run stop; approval reject |

## Deliberate non-claims

- Not "fully autonomous": every consequential action has a named human gate.
- Not "fully secure": the controls above are documented; no absolute claim.
- Not a multi-agent swarm: one primary runtime with tool families.
- Not a public hosted service yet: the local judge path is real; the hosted URL
  is a human deployment task.
