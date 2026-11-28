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

## Current state

- Branch: `alan-v1`, clean, cut from the closed `grading-v1` tree.
- Alan Day 1 has **not** started. Entry point: `/alan-kickoff`.
- Attendance Phase 3 is complete: scan, stage, batch approve, calendar,
  lateness, WhatsApp templates, delivery receipts, sibling consolidation.
- `alan/` does not exist yet. Day 1 creates it.
- Alan plans are normative in `docs/planning/alan/` (committed). The
  founder's `scratch/ALAN-*.md` copies are local and non-normative.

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
# Targeted (no external stack)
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
