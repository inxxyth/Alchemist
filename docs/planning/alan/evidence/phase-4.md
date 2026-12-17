# Phase 4 evidence — Network and depth (synthetic scope complete)

Started 2026-12-17 on branch `phase-1-foundation` after Phase 3 closure.
Synthetic and sandbox data only; no real student/staff/parent PII, no secrets,
no destructive migrations, no new third-party dependency, no new config keys.
All Phase 4 backend contracts run offline with `MSOE_LLM_EXTERNAL=off`.

## Summary

| Package | Deliverable | Commit |
|---|---|---|
| P4.1 | Skill marketplace and packs: signed portable packs with provenance, import quarantine, deterministic scan (validation/PII/secret/injection), named-curator certification, draft-only install, protected-core refusal, explicit group sharing, curated catalog and audited curator telemetry/reward hook | `c591793` |
| P4.2 | Advanced analytics: deterministic OLS attendance/re-enrollment forecasts with caveats, weighted early-warning model card with mandatory human review and no automated decisions, small-cell-safe fairness review, deterministic constrained-first cover proposals, and mock inspection Q&A grounded in live Policy MCP plus evidence (or plain refusal) | `dc088f7` |
| P4.3 | Voice/meetings/multimodal/two-way: offline-safe AR/EN scrubbed voice briefing scripts with optional TTS, transcript proposals only through Gate with injection quarantine, quarantined photo/PDF document ingestion with scrubbed extraction, dual-control human verification and Gate-staged import, and two-way parent conversations using the existing inbound triage + Gate/disclosure/outbox path | `c976cb4` |
| P4.4 | UAE-local GPU inference: local inference transport/gateway with PII scrub, budgets, audit and offline zero-call mode; product-compatible residency router preferring local UAE inference, fail-closed restricted classes, external fallback only with PII scrub + ZDR attestation, ACL hook before calls, synthetic route evaluation and honest `not-provisioned` residency profile | `293d2b5` |
| P4.5 | GCC expansion: configurable country profiles (AE/SA/QA/KW/BH/OM) for timezone, school week/weekend, locale/dialect, curfew, currency, residency and regulators; tenant-scoped regional config; dialect resolution with MSA fallback; residency options; env-name-only regulator Policy MCP connectors with cache/refusal behavior; tenant-scoped partner directory rejecting secret literals; i18n GCC Arabic locale resolution | `1bd1e00` |

Contracts recorded in
`docs/planning/alan/adr/0015-phase4-network-depth-contracts.md`.

## Files added/changed

- `domain_engines/skills/marketplace.py` (P4.1)
- `alan_platform/analytics.py` (P4.2)
- `domain_engines/comms/voice_ingestion.py` (P4.3)
- `agent_core/inference_router.py` (P4.4)
- `alan_platform/gcc.py`, `alan_platform/i18n.py` (P4.5; additive GCC locale tags)
- `evals/phase4/test_skill_marketplace.py`,
  `test_advanced_analytics.py`, `test_voice_ingestion.py`,
  `test_local_inference.py`, `test_gcc_expansion.py` (17 tests)
- `docs/planning/alan/adr/0015-phase4-network-depth-contracts.md`,
  `docs/planning/alan/evidence/phase-4.md`, `docs/planning/alan/README.md`

## Schema/migrations

- None. No new tables, columns, migrations or config keys.

## Tests run (exact command → result)

- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 evals/phase4 -q`
  → `208 passed`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 evals/phase3 evals/phase4 -q`
  → `208 passed`.
- `cd web && npx tsc --noEmit && npm test -- --run && npm run build`
  → tsc exit 0; 10 test files / 26 tests passed; build green (web unchanged
  by Phase 4).

## Offline/network proof

- Phase 4 suites pass with `MSOE_LLM_EXTERNAL=off`: local and external model
  routes make zero transport calls and return the deterministic offline
  template; voice briefings produce deterministic scripts without TTS calls;
  regulator Policy MCP tests use injected fake request functions; no network
  calls occur in any Phase 4 test.

## Security/red-team results

- Marketplace: tampered packs rejected before import; PII-bearing packs stay
  quarantined and uncertifiable; protected core skills cannot be overwritten;
  group sharing/imports are group/target-school scoped; install is draft-only.
- Analytics: small cells suppressed; early warning is advisory with no
  automated decisions; mock inspection refuses missing evidence and unavailable
  policy with plain-language messages; cover optimizer only proposes.
- Ingestion: PII scrubbed in briefings/replies/extraction; transcript and OCR
  injection quarantined with zero proposals/writes; uploader cannot verify own
  document; imports only staged through Gate; parent drafts pass the existing
  disclosure/consent/Gate path with zero transport calls before approval.
- Local inference: PII scrubbed before both local and external calls; restricted
  classes never sent externally; external route fails closed without ZDR;
  ACL hook runs before transport; offline makes zero calls; tokens absent from
  repr/errors; no tool/Gate path added.
- GCC: env-name-only regulator credentials (secret literals rejected);
  tenant/school isolation on regional config and partners; residency options
  labelled synthetic/not-provisioned; hygiene scan clean (no hardcoded policy
  or demo story in production modules).

## Known limitations / open decisions

- Real managed KMS/signing keys, marketplace curation program, production
  marketplace UI and monetisation/rewards settlement are external/owner gates.
- Forecasts and early-warning models are deterministic synthetic contracts, not
  validated predictive models or production benchmarks; human review remains
  mandatory.
- Production TTS, Teams/meeting transcription and OCR extractors are provider
  integrations not wired here; all adapters are injected ports.
- Local UAE GPU provisioning, real ZDR/DPA updates and production latency/cost
  benchmarks remain procurement/legal/external gates; the residency profile is
  explicitly `synthetic-not-provisioned`.
- Live regulator Policy MCP credentials/endpoints, local partner validation,
  native Arabic dialect content review and production cloud residency regions
  remain external owner gates.
- The preview front end remains unchanged; no Phase 2–4 capability surfacing
  was added in this slice.

## Rollback

- Branch: `phase-1-foundation`
- Phase 4 commits: `c591793` → `dc088f7` → `c976cb4` → `293d2b5` → `1bd1e00`
  → docs commit (this file).
- Rollback before release: revert the Phase 4 commits; Phase 0–3 state at
  `5d1aaaf` remains intact.
