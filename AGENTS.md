# Alchemist — AI Operating System for K-12 Schools

Alchemist is evolving from a school-operations engine into a complete
**AI operating system for K-12 schools**: one platform that runs a school's
repetitive operations — attendance, clinic, grading, family comms,
compliance, connectors — with AI doing the work and humans approving every
external action.

**Product promise:** proactive AI that handles a school's most repetitive
tasks, grounded in the school's own data and MoE/emirate policy, never acting
unknown or unattended.

**Engineering rule:** Read → explain → propose → human approves →
replay-safe outbox → audit.

## Non-negotiables (carried over from the previous harness, unchanged)

1. No unapproved write. Every mutation is `PENDING_HUMAN_APPROVAL` and executes
   only via `POST /api/v1/approvals/{action_id}/execute` (or batch equivalent).
2. No direct email/WhatsApp/portal send. Approved dispatch path only.
3. No `write` tool in product `agent/`; agent tools are `read` or `propose`.
4. No invented policy clause, count, graph path or student fact. Missing data
   is `NO_EVIDENCE`.
5. Tenant isolation (`school_id` from the authenticated caller) on every
   read/write.
6. PII scrub and curfew (20:00–07:00 GST) on every outbound message.
7. Additive DDL only (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`).
8. `MSOE_LLM_EXTERNAL=off` must keep working (deterministic offline path).
9. Audit approvals, side effects, refusals and auth failures.
10. No bare refusal: a refusal still answers in plain English — what could not
    be done, what is missing/gated, what to try next (`agent/refusal_text.py`).
11. OpenRouter catalogue, free-variant defaults, bounded spend on the key.
    Never commit a key.

Do not weaken these to make a task pass. If a task cannot be done within
them, stop and say so with the missing input.

## Working model

One orchestrator agent (`aios-lead`, `.opencode/agents/aios-lead.md`)
architects → plans → prioritizes → eliminates unnecessary work → delegates
to subagents it spawns with bounded briefs → reviews → verifies. There is no
fixed specialist roster; the lead creates the delegation shape per task.

## Layout

| Path | Role |
|---|---|
| `main.py` | FastAPI app (large; prefer service modules for new logic) |
| `agent/`, `alan/` | Product agent runtime (chat, tools, durable goals, workers) |
| `web/` | React 19 + TypeScript SPA |
| `.opencode/agents/` | The one orchestrator agent (canonical, edit directly) |
| `.opencode/commands/` | Lean slash commands |
| `.opencode/check-harness.sh` | `make harness-check` — validates this harness |
| `docs/`, `IMPLEMENTATION-LEDGER.md` | Operator docs; update when contracts change |

Never commit `.env*`, secrets, real student PII, `my-video/`, `web/node_modules/`,
`web/dist/`, or `scratch/`.

## Verify before calling anything done

```bash
make harness-check
python -m pytest test_agent_policy.py -q   # smoke; widen per task (some suites need the live DB)
git diff --check
```

Widen the suite to the touched area (attendance/security gate, agentic suites,
`cd web && npx tsc --noEmit && npm test && npm run build`). If the local stack
(Neo4j, MailHog, containers) is down, record it as an environment failure —
do not "fix" unrelated tests.
