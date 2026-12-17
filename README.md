# Alan — Enterprise K-12 Proactive School Agent

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

This repository contains the **Phase 0–3 enterprise Alan build** on synthetic
data: the platform foundation, the Gate and outbox, governed data and metrics,
the investigation/Ask/Work engines, proactive engine, memory, skills, approval
expansion, evals/observability/ROI, bilingual refusals, enterprise-readiness
contracts (group tenancy, connector SDK/schema discovery, deployment/BYOK,
compliance/DR, admin console, coordination and resilience), and the enterprise
review SPA with its preview API. Superseded prototype code and docs were
removed; the planning source of truth and phase evidence are kept under
[`docs/planning/alan/`](docs/planning/alan/).

**Sovereign plan:**
[`ENTERPRISE-K12-AGENT-BLUEPRINT.md`](docs/planning/alan/ENTERPRISE-K12-AGENT-BLUEPRINT.md)
· **Execution plan:**
[`ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`](docs/planning/alan/ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md)
· **Planning index:** [`docs/planning/alan/README.md`](docs/planning/alan/README.md)

## Synthetic-only boundary

All schools, people, counts, messages and records are synthetic. No real
student, parent, staff or school data is present. Real school data and a pilot
shadow deployment require the signed adult/entity/DPA/security gate first.

## What is here

| Path | Purpose |
|---|---|
| `alan_platform/` | Tenancy, identity/SCIM contracts, policy matrix, PII, settings, i18n, evaluation, observability, ROI, promotion, group console, deployment/BYOK, compliance, tenant controls, admin console, resilience |
| `agent_core/` | Model gateway, tool gateway, work queue, workspace threads, refusal envelope, slash-command service |
| `domain_engines/coordination/` | Coordination graph, task routing/handoffs/Waiting-on, commitments, decision log, briefs, anti-fatigue, service-identity review |
| `gate/` | Human approval Gate, action classifier, audit, outbox, evidence, disclosure/curfew, approval channels, standing rules |
| `domain_engines/` | Investigation/Ask/Work agents, proactive engine, memory/KG, skills engine/runtime/P0 catalog, parent messaging, Policy MCP |
| `data/` | CSDM entities, governed views, metrics registry, data-quality checks, ETL pipeline and additive migrations |
| `connectors/` | Connector SDK/manifest/mapping/HTTP client/signing, Schema Discovery Agent, production-tier registry, certified/universal/Bridge adapters, Bridge hardening and isolated pilot file-drop proof |
| `infra/` | Infrastructure package seam |
| `evals/` | Deterministic synthetic fixture and Phase 0–3 pytest suites |
| `web/` | Enterprise review SPA (`web/src/enterprise/`), preview API (`web/scripts/enterprise_preview_api.py`) and `web/enterprise-review.html` |
| `Alan V1 commercialization blueprint/` | Static commercial demo/preview of the blueprint |
| `docs/planning/alan/` | Blueprint, execution plan, ADRs, implementation contracts and Phase 0–3 evidence |

## Verify

```bash
# Phase 0–3 Python suites (normal and offline fallback)
python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 -q
MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 -q

# Web typecheck, tests and build
cd web && npx tsc --noEmit && npm test -- --run && npm run build
```

## Preview locally

```bash
# Terminal 1 — preview API (reads OPENROUTER_API_KEY from environment or ignored .env)
python3 web/scripts/enterprise_preview_api.py

# Terminal 2 — enterprise review SPA
cd web && npm run dev
# open http://127.0.0.1:5173/enterprise-review.html
```

The preview uses synthetic data and an in-memory Gate/registry. Restart the
preview API to reset seeded approvals and the 10 draft P0 skills.

## Core invariants

- No unapproved write: every mutation is staged as `PENDING_HUMAN_APPROVAL` and
  released only by a named human through the Gate, replay-safe outbox and audit.
- No direct send: email/WhatsApp/portal/Teams actions use the approved dispatch
  path only; no write tool exists in agent code.
- Evidence or refusal: missing data yields a typed refusal translated to plain
  English; machine codes never headline a user-facing response.
- Tenant isolation on every read and write.
- PII scrubbing, consent and 20:00–07:00 GST curfew on outbound messages.
- Additive DDL only; no `DROP` or destructive rewrite.
- Offline mode (`MSOE_LLM_EXTERNAL=off`) works for every service; OpenRouter is
  the product provider with `:free` defaults/fallback and bounded key spend.
- One logical change per commit; never push or force-rewrite shared history.

## Skills slash commands

Ask, Work and Investigate accept simple slash commands before any model call:

- `/skills` (or the `/skills` button) — opens a dropdown of skills; use the
  arrow keys or mouse, then type what you want and press Enter. Selecting a
  draft runs its safety checks and turns it on first.
- `/skill info <skill_id>` — show security scan, evals and next step.
- `/skill activate <skill_id>` — run security scan + evals and promote
  `draft → shadow → active` for an authorised role.
- `/skill <skill_id> [request]`, `/skill use <skill_id> [request]`,
  `/<skill_id> [request]` — run an active skill.
- `/create skill <name>` — create a draft-only skill from verified thread
  context.

The Skill Library loads the live registry, shows scan/eval checks, and lets a
named person activate a draft or open an active skill in Ask/Work. Ask, Work
and Investigate all use the same server-side command handler. See
[`docs/planning/alan/evidence/phase-2.md`](docs/planning/alan/evidence/phase-2.md)
for the addenda and proof.
