# Phase 0 evidence — 2026-12-16 (closed)

**Status: CLOSED — Phase 0 exit gate met on synthetic data; Phase 1 Foundation started.**

## P0.1 Baseline inventory and reuse register

- Base commit / worktree: `render-deploy` at `0f1bd29` (pre-existing modified/deleted/untracked
  working-tree changes from earlier work were left untouched during the Phase 0 build; they
  were checkpointed separately before Phase 1). `$HOME/.claude/bin/git-save.sh` is absent per
  the ledger. Phase 0 closure was committed on the fresh `phase-1-foundation` branch; nothing
  was pushed.
- Synthetic/sandbox only: generated data uses `syn-...` IDs, `Synthetic ...` labels,
  `@example.invalid` emails and synthetic phones; no real PII/secrets added.
- No `spike/` worktree found. `Alan V1 commercialization blueprint/` is a static demo
  fixture (`app.js`, `index.html`, `styles.css`) used as reference only; nothing was copied
  from it.

| Existing area | Decision | Phase 0 outcome / time-box |
|---|---|---|
| `main.py` legacy API, existing `/api/v1/*` routes | keep read-only; rebuild enterprise namespace | `/api/enterprise/v1` recorded in ADR 0002; no legacy route touched |
| `alan/approvals.py`, `action_outbox.py`, `approval_preflight.py`, `audit_log.py` | rebuild contract first, evaluate adapter later | `gate/` proves content-hash, token, dual-control, replay and audit; legacy untouched (Phase 1 adapter assessment ≤0.5 day per module) |
| `agent/refusal_text.py`, `alan/plain_language.py` | rebuild single translator | `agent_core/refusal.py`; legacy untouched |
| `agent/model_gateway.py`, `llm_client.py` | rebuild gateway boundary | `agent_core/model_gateway.py`; empty/free defaults, PII scrub, budgets, offline proof; legacy untouched |
| `pii_guard.py`, `curfew_guard.py`, `family_inbox.py` | rebuild deterministic checks | `alan_platform/pii.py`, `gate/disclosure.py`; legacy untouched (Phase 1 reuse-vs-rebuild review ≤0.5 day each) |
| `connectors/base.py`, `manifest.py`, existing dialect connectors and `connectors/csv_drop/` | keep legacy isolated; additive SDK/registry | new `connectors/{sdk,registry,certified,universal,bridge}`; pilot file drop isolated; no legacy connector imported by new modules |
| `alan/durable_worker.py`, `worker.py`, `proactive_worker.py`, `events.py`, `chat_service.py` | reuse candidates for Phase 1/2 after contract evaluation | not imported in Phase 0; recorded for Phase 1 worker/chat reuse review |
| `web/src` existing pages/components | keep untouched | additive `web/src/enterprise/` tree only; full web suite green: 29 test files / 306 tests including the new canvas test |
| `gate/`, `data/`, `alan_platform/`, `agent_core/`, `evals/` | fresh build | created as new packages with no legacy imports |

## Phase 0 work packages completed

- P0.1 baseline/reuse register above in this file.
- P0.2 package skeletons and ADRs: `alan_platform/`, `agent_core/`, `gate/`, `domain_engines/`,
  `data/`, `evals/`, `connectors/*` additive subpackages, `infra/`, `web/src/enterprise/`;
  ADRs `0001`–`0009` in `docs/planning/alan/adr/`.
- P0.3 fixed-seed deterministic synthetic generator: `evals/synthetic/generator.py`
  (`seed=20261216`, `AS_OF=2026-12-10T14:00:00+04:00`, two tenants, unmarked sessions,
  attendance ladder, section/subject grade drop, clinic cluster, siblings, consent
  expiry/withdrawal, curfew-boundary examples, small-cell subgroup, stale syncs, policy
  revisions).
- P0.4 Gate/outbox/audit slice: `gate/{audit,action_classifier,approvals,outbox}.py`.
- P0.5 refusal/PII/curfew/consent/disclosure: `agent_core/refusal.py`,
  `alan_platform/pii.py`, `gate/disclosure.py`, `agent_core/tool_gateway.py`.
- P0.6 Policy MCP client + immutable snapshot cache: `domain_engines/knowledge/policy_mcp.py`.
- P0.7 CSDM/metrics/DQ + deterministic investigation artifact: `data/csdm/{schema,semantic,metrics,quality}.py`,
  `gate/evidence.py`, `domain_engines/investigation/{artifact,engine}.py`,
  generic `web/src/enterprise/canvas/InvestigationCanvas.tsx`.
- P0.8 Today + Ask & Work + `/create skill`: `domain_engines/proactive/today.py`,
  `agent_core/workspace.py`, `domain_engines/skills/studio.py`, `agent_core/commands.py`,
  `web/src/enterprise/{today,ask-work,skills}/*.tsx`.
- P0.8 preview extensions: universal AI Investigate planner
  (`domain_engines/investigation/ai_planner.py`), Ask/Work agents
  (`ask_agent.py`, `work_agent.py`), live approval inbox
  (`approval_inbox.py`, `web/src/enterprise/approvals/ApprovalInbox.tsx`), Today
  approval sync (`today_board.py`), and shared answer presentation
  (`web/src/enterprise/answer/AnswerView.tsx`). The local preview bridge
  (`web/scripts/enterprise_preview_api.py`, Vite preview on port 5173) can call
  OpenRouter for manual review using the ignored local `.env`; Phase 0 tests stay
  deterministic and offline via scripted transports.
- P0.9 connector tier proof: `connectors/sdk/{manifest,adapter}.py`,
  `connectors/registry/registry.py`, `connectors/certified/synthetic_adapter.py`,
  `connectors/universal/api_adapter.py`, `connectors/bridge/replica_adapter.py`,
  isolated `connectors/pilot_file/file_drop_adapter.py`.
- P0.10 offline proof + this evidence pack; `agent_core/model_gateway.py` offline path.

## Files added/changed

- Added Phase 0 packages/modules/tests listed above; `web/src/enterprise/` tree; ADRs
  `docs/planning/alan/adr/0001`–`0009`; this evidence file; `data/migrations/README.md`;
  skeleton `infra/__init__.py`, `domain_engines/memory/__init__.py`.
- No legacy file, existing test, schema, config key or dependency was modified.

## Schema/migrations (additive check)

- None created/executed in Phase 0. `data/migrations/` holds only a README documenting the
  Phase 1 additive `ent_` DDL rule (ADR 0003). No `DROP`/`TRUNCATE`/destructive rewrite.

## Tests run (exact command → result)

- `python3 -m pytest evals/phase0 -q` → `93 passed in 1.30s`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 -q` → `93 passed in 1.23s`.
- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → `31 test files passed`, `312 tests passed`.
- `cd web && npm run build` → `tsc --noEmit && vite build` succeeded (113 modules; dist emitted, gitignored).
- `git diff --check` → exit 0.

## Offline/network proof

- `evals/phase0/test_model_gateway_offline.py::test_full_offline_scenario_with_network_blocked`
  monkeypatches `socket.socket` and `urllib.request.urlopen` to count/raise, sets
  `MSOE_LLM_EXTERNAL=off`, and runs generation, both investigations, Gate stage/approve/
  dispatch, Policy MCP lookup, Today, workspace, skill draft validation, disclosure
  evaluation and offline model completion: socket attempts `0`, urlopen attempts `0`,
  fake model transport calls `0`; offline model returns deterministic template.
- Gateway tests prove malformed model ID → `LLMConfigError` before any transport call,
  default/fallback `:free` enforcement, whole-catalogue explicit selection, PII scrub
  before transport, timeout/fallback causal chain and tenant/user/task budget caps.

## Security/red-team results

- Gate: reject executes nothing; replay returns stored result; tampered payload/expected
  hash denied; forged/superseded/cross-approval tokens denied; cross-tenant denied and
  audited; direct handler call raises `DirectHandlerCallRejected`; dual-control L5 requires
  two distinct authorised named humans; retries dead-letter; dry-run does not consume
  idempotency; audit chain verifies.
- Refusal: every supported code renders natural-language message without containing the
  machine code; UI refusal payload keeps code only in `data_refusal_code` /
  `data-refusal-code`; tool gateway ACL/untrusted denials carry justified refusal envelopes.
- Disclosure: PII scrub and D4 masking before outbound/external use; consent expiry and
  withdrawal block; channel/template/recipient/never-share/recipient-mismatch blocks; no
  silent channel fallback; 20:00–07:00 GST curfew boundaries (19:59 allow, 20:00 block,
  06:59 block, 07:00 allow); only explicit staff `URGENT_COMPLIANCE` bypass allowed and
  audited; family anti-fatigue duplicate blocked.
- Policy MCP: invalid source/revision/date/hash/clauses never returned live; no cache →
  justified refusal; stale cache → explicit as-of + caveat; unknown clause refuses; no
  bundled policy text (static scan).
- Investigation verifier rejects fabricated numeric values, unknown evidence refs, uncited
  numeric findings and suppressed cells exposing values; small-cell subgroup suppressed with
  no value/evidence; stale beta attendance refuses rather than computing; undefined metric
  refuses.
- Connector static check: no browser/RPA/legacy file-drop imports in new production modules;
  production registry rejects tier outside 1–3 and rejects pilot file drop; one proof
  adapter per tier 1–3; tier 3 revision increments on source change and writes fail closed.
- Hygiene scan: no hardcoded policy/authority tokens or worked-story strings/numbers in
  production modules or `web/src/enterprise`; no secret-looking literals or non-synthetic
  emails in new production Python files.

## Known limitations / open decisions

- Repositories are in-process synthetic-spike stores; durable Postgres/RLS persistence and
  `/api/enterprise/v1` route wiring are Phase 1 work.
- Web enterprise components are additive and flag-defaulted off; not yet routed in the
  existing App shell.
- Phase 0 test gates exercise injected/synthetic transports only (offline determinism
  proof). The manual preview bridge has a preview-only live OpenRouter path; live Policy
  MCP transport/auth remains interface-only until Phase 1 P1.7. Arabic locale keys are
  prepared but Arabic copy is Phase 2.
- Legacy approval/outbox/chat/worker reuse is not decided; see reuse register and ADR 0009
  open decisions. Legacy container/Gibbon `validate.cmd` was not run (no legacy files
  changed; requires the running container stack).
- Leaderboard/business/commercial Phase 0 activities (interviews, LOIs, DPIA/DPA drafts,
  entity/guardian path) are out of coding scope and remain owner actions.

## Rollback ref / feature flag

- Rollback ref: base HEAD `0f1bd29` on `render-deploy` (Phase 0 was committed on a fresh
  `phase-1-foundation` branch after closure; see git log for the Phase 0 commit).
- Feature flags proposed (all default false, ADR 0009): `enterprise.today.v1`,
  `enterprise.ask_work.v1`, `enterprise.investigation_canvas.v1`,
  `enterprise.skills.v1`.

## Phase 0 exit gate checklist

- [x] Phase 0 tests pass offline; zero external network calls in the offline proof.
- [x] No real PII/secrets in repo or logs; synthetic IDs/emails only.
- [x] Gate: zero unapproved writes, replay-safe, cross-tenant/tamper denied, audit chain verified.
- [x] Refusal: justified plain-language messages; machine codes only in trace/data attributes.
- [x] Policy MCP outage produces explicit as-of caveat/refusal; small-cell suppression enforced.
- [x] Synthetic generator deterministic; generic Canvas renders multiple topics.
- [x] Connector tiers 1–3 proof; pilot file drop isolated; no RPA/browser dependency.
- [x] ADRs 0001–0009 written; open decisions listed in ADR 0009.
- [x] Web tests/typecheck/build green; additive enterprise route tree only.
- [x] Evidence pack refreshed with current commands/results (2026-12-16).
- [ ] Phase 0 commercial/legal owner actions remain external: guardian/adult lane, interviews,
  DPIA/DPA drafts, entity path, brand check — not coding work; synthetic data only until signed.
