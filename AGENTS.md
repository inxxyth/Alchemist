# AGENTS.md — Alchemist / Alan

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

This repository builds **Alchemist**, the school-operations engine, and **Alan**,
its proactive agent/plugin. The canonical context is
[`opencode/opencode.md`](opencode/opencode.md). **Read it in full before any
task.** The agent roster and handoff protocol are in
[`opencode/agent/README.md`](opencode/agent/README.md).

## Product in one line

A proactive AI agent that does a school's most repetitive tasks without
replacing its ecosystem, integrates with multiple connectors, stays accurate
through the school knowledge graph, and never does something unknown because it
is grounded in MoE policy.

## Engineering in one line

Read → explain → propose → human approves → replay-safe outbox → audit.

## Non-negotiables

1. No unapproved write. Every mutation is `PENDING_HUMAN_APPROVAL`.
2. No direct email/WhatsApp/portal send. Use the approved dispatch path.
3. No `write` tool in `agent/`; tools are `read` or `propose`.
4. No invented policy clause, count, graph path or student fact. Missing data is
   `NO_EVIDENCE`.
5. Tenant isolation on every read/write.
6. PII scrub and curfew on every outbound message.
7. Additive DDL only. No `DROP`, no destructive rewrite.
8. `MSOE_LLM_EXTERNAL=off` must work.
9. Audit approval decisions and side effects.
10. Do not break existing routes or tests.
11. **OpenRouter, whole catalogue, bounded spend.** The product and deployment
    provider is OpenRouter. Any catalogue model id is selectable so a judge can
    choose a stronger model; the default and fallback stay free variants
    (`:free`) so an unattended deploy cannot spend. Budget is bounded on the
    OpenRouter key, not by a code allowlist. `llm_client.validate_model_id`
    rejects only malformed ids, and `LLMConfigError` fires before any network
    call. Never commit a key.
12. **No bare refusal.** A refusal is still an answer: say in plain English
    what Alan could not do, what is missing or gated, and what the person can
    try next (or how to unblock it). The machine code stays in the trace, the
    audit row and `data-refusal-code`; it is never the user-facing headline.
    `agent/refusal_text.py` is the single translator. Never render a bare
    `NO_EVIDENCE` rectangle.

## Current state

- Branch: `alan-v1`. The Agentic Alan v3 work is in the working tree and is not
  yet a release commit.
- Alan Day 1–25 shipped. The Brain v2.1 surface and the v3 agentic slice now
  coexist: `agent/agentic_loop.py`, `agent/model_gateway.py`, durable goals,
  governed school queries, a durable worker and the proactive event inbox.
- `alan/` exists. It contains the chat spine, durable goals/API, workers,
  connectors, artifacts, proactive surfaces and the tool manifest.
- The default product path is agentic when an inference provider is available;
  `MSOE_LLM_EXTERNAL=off` remains the deterministic offline path. Durable and
  event workers are opt-in through `MSOE_ALAN_DURABLE_WORKER=on` and
  `MSOE_ALAN_EVENT_WORKER=on`.
- The final implementation plan is
  `docs/planning/alan/AGENTIC-ALAN-FINAL-PLAN.md`. The older
  `AGENTIC-V3-PLAN.md` is retained as a historical draft.
- Attendance Phase 3 is complete: scan, stage, batch approve, calendar,
  lateness, WhatsApp templates, delivery receipts, sibling consolidation.
- The founder's `scratch/ALAN-*.md` copies are local and non-normative.

## Agent routing

| Agent | Mode | Use |
|---|---|---|
| `alan-lead` | primary | Default; plan, delegate, integrate, release gate |
| `alan-explorer` | subagent | Read-only map of an unknown area |
| `alan-domain` | subagent | Attendance, clinic, grading, family, messaging, approvals |
| `alan-connectors` | subagent | SIS/LMS, host adapter, manifest, SSO, sync, transports |
| `alan-knowledge` | subagent | Graph, policy pack, evidence, grounding |
| `alan-ui` | subagent | React/TypeScript SPA and plugin shell |
| `alan-reviewer` | subagent | Adversarial read-only review |
| `alan-qa` | subagent | Verification matrix and release verdict |
| `alan-docs` | subagent | Docs, ledger, handoff |

Use `/alan-plan`, `/alan-status`, `/alan-review`, `/alan-verify`,
`/alan-handoff`.

## Verification before commit

```bash
# Agentic Alan targeted suites
python -m pytest test_agentic_loop.py test_agent_goals.py test_agent_api.py \
  test_agent_worker.py test_agent_events.py test_school_query.py \
  test_alan_schema.py test_alan_chat.py test_alan_tool_manifest.py \
  test_agent_run.py test_agent_tools.py test_agent_grounding.py \
  test_agent_policy.py test_agent_model_gateway.py test_agent_context.py \
  test_agent_result.py test_agent_production_path.py \
  test_agent_job_evals.py test_alan_brain_phase1.py \
  test_alan_policy_pack.py test_llm_provider.py -q

# Existing attendance/security gate
python -m pytest test_attendance_comms.py test_attendance_api.py \
  test_whatsapp_bridge.py test_family_digest_stage.py \
  test_family_inbox.py test_approval_preflight.py test_security.py -q

# Web
cd web && npx tsc --noEmit && npm test && npm run build

# Full stack (when available)
make demo-fast
make test
```

If Neo4j, MailHog, the API container or the Gibbon profile is down, record that
as an environment failure. Do not “fix” unrelated tests.

## Do not touch

- `.env`, `.env.*`, secrets, tokens, MCP headers.
- Real student/parent PII in code, tests, fixtures, screenshots or logs.
- `my-video/` (ignore it; never add it).
- `web/node_modules/`, `web/dist/`, `scratch/` in commits.
- Approval, tenancy, PII, curfew or evidence guardrails to make a test pass.

## Release protocol

- One logical change per commit.
- Run `alan-reviewer` then `alan-qa` before the release commit.
- `git diff --check` clean; no secret/PII in the diff.
- Update docs/`IMPLEMENTATION-LEDGER.md` when contracts or operations change.
- Never force-push, never `git reset --hard` shared work.

## OpenCode setup

Canonical files live in `opencode/`. OpenCode discovers synced copies in
`.opencode/`.

```bash
make opencode-sync     # refresh .opencode/agents and .opencode/commands
make opencode-check    # frontmatter, JSON and drift checks
```

Edit `opencode/`, not `.opencode/`.
