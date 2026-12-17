# AGENTS.md — Alan Enterprise K-12

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

Read these first, in full:

1. [`docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md`](docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md)
   — sovereign plan.
2. [`docs/planning/alan/ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`](docs/planning/alan/ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md)
   — normative Phase 0–4 work packages, invariants and gates.
3. [`docs/planning/alan/README.md`](docs/planning/alan/README.md) — phase status,
   contracts, ADRs and evidence index.

## Repository scope

This repository contains **only the Phase 0–2 enterprise Alan build** plus the
commercialization blueprint and planning docs. The old prototype/legacy
Alchemist and Alan v1–v3 code was purged; do not resurrect it, and do not
reintroduce `main.py`, `alan/`, `agent/`, legacy connectors, old docs/tests or
old web pages.

Synthetic/sandbox data only. No real student/parent/staff data, no secrets in
code/tests/logs/screenshots/prompts, never print or commit `.env`.

## Non-negotiables

1. No unapproved write. Every mutation is staged as `PENDING_HUMAN_APPROVAL`
   and executes only through the Gate token + replay-safe outbox + audit.
2. No direct send. Email/WhatsApp/portal/Teams actions use the approved
   dispatch path; agent code has no write tool.
3. Evidence or refusal. Missing data is a typed refusal; user-facing text is
   plain English via the refusal translator; no bare machine codes.
4. Tenant isolation on every read/write; never trust client-supplied school id
   or role.
5. PII scrub, consent and 20:00–07:00 GST curfew on outbound messages.
6. Additive DDL only (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`);
   never `DROP` or rewrite existing data.
7. `MSOE_LLM_EXTERNAL=off` must work for every service. OpenRouter is the
   product provider; defaults/fallback stay `:free`; budget is bounded on the
   key; never commit a key.
8. Audit approvals, side effects, refusals, auth failures and PII redactions.
9. Do not add a third-party dependency, config key, build target or public
   schema/wire change without owner approval.
10. One logical change per commit. Never push, force-rewrite history or touch
    `.env*`.

## Layout

- `alan_platform/`, `agent_core/`, `gate/`, `domain_engines/`, `data/`,
  `connectors/`, `infra/` — Python packages (use only the Phase 0–2 connector
  subset under `connectors/`).
- `evals/` — deterministic synthetic fixture plus `phase0/`, `phase1/`,
  `phase2/` test suites.
- `web/src/enterprise/` — enterprise review SPA; `web/scripts/enterprise_preview_api.py`
  is the local preview harness; `web/enterprise-review.html` is its entry page.
- `docs/planning/alan/` — blueprint, execution plan, ADRs, evidence.
- `Alan V1 commercialization blueprint/` — static commercial demo.

## Verify before commit

```bash
python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q
MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q
cd web && npx tsc --noEmit && npm test -- --run && npm run build
```

If the preview API is running and you mutated its in-memory state (approvals or
skills), restart it to restore the seeded preview state. Update the relevant
`docs/planning/alan/evidence/phase-*.md` and the planning index when contracts
or operations change.
