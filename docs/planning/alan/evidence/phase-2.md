# Phase 2 evidence — Intelligence compounding (synthetic scope complete)

Started 2026-12-17 on branch `phase-1-foundation` after Phase 1 closure.
Synthetic and sandbox data only; no real student/staff PII, no secrets, no
legacy route changes, no destructive migrations, no new third-party dependency,
no new config keys. The platform is agentic AI; `MSOE_LLM_EXTERNAL=off`
remains a deterministic safety-fallback/CI path only.

## Summary

| Package | Deliverable | Commit |
|---|---|---|
| P2.1 | Proactive engine: tenant calendar rhythm/windows, trigger framework, 5 read-only sentinels (Attendance, Academic, Clinic, Admissions, Finance), priority formula, push budget/digest/quiet hours/family anti-fatigue/feedback/telemetry, closed-loop case state machine with Gate+outbox proof and SLA escalation | `a01b9bd` |
| P2.2 | Investigation engine v1: reusable patterns, clinic/finance/admissions topics, deterministic statistical checks/CI/forecast/change-point, DQ-first refusals, persisted replayable records, Gate-only action staging | `ae5583b` |
| P2.3 | Five memory stores, no-student-facts guard, ACL retrieval + ACL-tagged vector filter, injection/Unicode quarantine, provenance/conflicts/precedence, TTL/staff reset/erasure receipts, temporal source-linked knowledge graph with strict clinic/safeguarding ACLs, policy snapshot ingestion, verified-outcome learning loop with snapshots/rollback | `fd889b8` |
| P2.4 | Skill package format (`skill.yaml`, `SKILL.md`, queries/checks/templates/evals/references), registry lifecycle, diff/version/rollback, two-key group promotion, curator (usage/staleness/pin/lock/protected core/archive), `/create skill` draft only, 10 P0 skills with eval fixtures, chat→cloud promotion ladder with declared limits and no Gate bypass | `cefee58` |
| P2.5 | Staff approval channels (mobile web, Teams, WhatsApp) over the same Gate with content-hash binding, signed replay-protected callbacks, L5 dual control, decision log, adaptive quiet-hours notification with explicit audited urgent bypass; standing-rule admin limited to internal reversible actions, scoped, time-bound, revocable, audited | `6112363` |
| P2.6 | Eval harness (golden exactness, 100% citation, zero fabricated claims, exhaustive role×resource matrix, 9-vector red-team with regression fixtures), observability Work Traces/cost/latency/connector health/error budget/approval latency/sentinel precision/dashboard, ROI Ledger + monthly ROI & Trust report | `607a3d2` |
| P2.7 | Bilingual AR/EN refusals for all supported codes, Arabic parent templates, bilingual policy citation display, GST date formatting, RTL-safe truncation, React RTL notice component + Vitest QA | `6d07a04` |
| P2.8 | Shadow-to-L3 promotion gate: measured shadow precision/recall/accuracy/noise/citation + ROI acceptance/follow-up thresholds, zero-unapproved-writes invariants, named-human Gate approval, advisory trust score, audited rollback, monthly pilot scorecard that does not fabricate commercial criteria | `7f4f8f3` |

Contracts recorded in
`docs/planning/alan/adr/0013-phase2-intelligence-compounding-contracts.md`.

## Per-package notes

### P2.1 — Proactive engine
- `domain_engines/proactive/engine.py`:
  - `SchoolCalendarConfig` supports academic year, terms, week pattern, exam
    windows, report cycles, parent evenings, fee deadlines, re-enrollment,
    admissions cycle, inspection windows, Ramadan/short days, holidays and
    policy review dates; validates timezone/dates and converts to `SchoolRhythm`.
  - `TriggerFramework` emits deduped, audited schedule and event triggers.
  - 5 read-only sentinels emit `SentinelSignal` with `why_seeing_this`,
    source id, bounded factors and no raw D4/clinical detail; clinic/finance/
    admissions apply the default small-cell threshold 5; dataset is unchanged.
  - `PriorityEngine` uses `(Impact × Urgency × RoleRelevance × Confidence ×
    Actionability) ÷ (Effort + NoiseRisk)` into DECIDE_NOW / REVIEW_TODAY / FYI /
    WATCHING buckets.
  - `SignalPushService`: per-role/day push budget, digest bundling, quiet hours
    (20:00–07:00 school timezone), explicit audited urgent bypass, family daily
    anti-fatigue, snooze/accept/dismiss/correct feedback, sentinel precision/
    recall telemetry with automatic shadow-only throttling below threshold; every
    signal has a recorded disposition (never silently dropped).
  - `CaseLoopService`: `SIGNAL → INVESTIGATE → RECOMMEND → OWNER_TASK|APPROVAL →
    EXECUTE → VERIFY → FOLLOW_UP → CLOSED → LEARNED`; approval path requires
    APPROVED Gate approval + SUCCEEDED outbox proof; owner task requires owner;
    verify requires verified outcome; follow-up requires due date; learning emits
    a proposal; SLA sweep auto-escalates with audit; cross-tenant denied.
- Tests: `evals/phase2/test_proactive_engine.py` (4).

### P2.2 — Investigation engine v1 + generic Canvas
- `domain_engines/investigation/v1.py`: adds clinic, finance and admissions
  topics alongside existing attendance/assessment artifacts; patterns
  `trend_change_point`, `driver_decomposition`, `cohort_control`,
  `exception_list`, `forecast`, `funnel`, `root_cause_case_file`.
- Deterministic statistics: Wilson interval, mean CI, max-mean-split change
  point, OLS linear forecast; every figure reconciles to synthetic truth and
  references evidence; small cells suppressed/no chart for insufficient data;
  DQ preflight first with `STALE_DATA`/`INSUFFICIENT_DATA` plain refusals;
  banned stigmatising labels fail closed.
- `InvestigationRepository`: tenant-scoped persisted records, schema version,
  versions, replay hash verification, follow-up subscription due list, audit
  `investigation.created/persisted/replayed/actions_staged`; actions stage only
  through Gate (never auto-execute).
- Existing generic Canvas (`web/src/enterprise/canvas/InvestigationCanvas.tsx`,
  `InvestigationCanvas.test.ts`) renders multiple topics from one schema.
- Tests: `evals/phase2/test_investigation_v1.py` (4).

### P2.3 — Memory + knowledge graph v1
- `domain_engines/memory/service.py`: five stores (`working_episodic`,
  `staff_profile`, `organizational`, `procedural_skills`,
  `policy_evidence_cache`); student facts are rejected (`StudentFactMemoryError`)
  and derived metric views recompute on read with citation/as-of; low-risk staff
  preferences auto-save while organizational/sensitive writes require approved
  Gate `memory_write` approval matching subject/store; provenance/confidence/
  effective dates/source precedence/conflict flagging; injection and invisible
  Unicode quarantine; ACL retrieval and ACL-tagged vector search filter before
  scoring; memory is never evidence (`MEMORY_IS_EVIDENCE=False`); TTL purge,
  staff reset, snapshots/rollback, right-to-erasure propagation across stores,
  vector/session entries and graph with deletion receipts; learning loop only
  from verified outcomes with human promotion/rollback and timeline.
- `domain_engines/memory/graph.py`: temporal school graph ontology, source-ref
  required on nodes/edges, free-text/PII properties rejected, stricter clinic/
  safeguarding roles, policy snapshot ingestion (`PolicyDocument`,
  `PolicyClause`, `HAS_CLAUSE`), temporal filtering, tenant isolation and
  subject removal.
- Tests: `evals/phase2/test_memory_kg.py` (2).

### P2.4 — Skills engine, Studio, curator, 10 P0 skills
- `domain_engines/skills/engine.py`: deterministic YAML subset dump/parse,
  `SkillPackage` with full file layout (`skill.yaml`, `SKILL.md`, `queries/`,
  `checks/`, `templates/`, `evals/`, `references/`, optional sandboxed `tools/`),
  scan for secrets/PII/injection, deterministic evals, validation, version diff,
  registry lifecycle one step at a time, two-key group promotion, protected core
  and lock guards, audited rollback, curator usage/staleness/duplicates/pin/
  lock/archive, `/create skill` draft-only from verified thread context (no
  activation/scheduling), `PromotionLadder` chat→create_skill→draft_skill→local_
  automation→cloud_automation with declared limits/quiet hours/failure alert/
  dry-run and no autonomy-ceiling raise or Gate bypass.
- `domain_engines/skills/p0.py`: 10 versioned P0 skill packages with eval
  fixtures (attendance brief, grade anomaly, missing-grade chase, report card QA,
  medication consent expiry, fee aging, admissions funnel, weekly leadership
  pack, inspection evidence compiler, inbound parent triage draft).
- Tests: `evals/phase2/test_skills_engine.py` (5).

### P2.5 — Approvals expansion + standing rules admin
- `gate/channels.py`: mobile web/Teams/WhatsApp `StaffApprovalChannel` renders
  cards, binds approve/reject/request-changes to exact content hash, records
  channel decision audit and decision log; HMAC signed time-boxed replay-
  protected callbacks; same Gate for L5 dual control (distinct second approver);
  `ApprovalNotificationService` adaptive priority + quiet hours + explicit
  audited high-stakes/urgent bypass (notification never approves).
- `gate/standing_rules.py`: principal/IT-admin creation, internal reversible
  `DRAFT_INTERNAL`/`INTERNAL_WRITE` only, exact action/destination scope,
  max 90 days, max uses/day, optional second approver, explicit revoke, expiry,
  independent classifier alignment, audit create/revoke/apply/deny; external
  sends, record writes, high-stakes and admin actions always denied.
- Tests: `evals/phase2/test_approvals_expansion.py` (2).

### P2.6 — Eval harness, observability, ROI Ledger
- `alan_platform/evaluation.py`: deterministic eval harness with categories,
  golden scenario exact-number/100%-citation/zero-fabrication assertion,
  red-team recording with 9 required vectors and automatic regression fixture
  per open finding, `assert_green()`.
- `alan_platform/observability.py`: Work Trace spans plan→tool→evidence→approval
  →outbox→outcome (+reflection), step duration/cost totals, human-readable Work
  Trace, connector health/freshness, error budgets, approval latency avg/p95,
  sentinel precision, memory/skill/security event counts, tenant-isolated admin
  dashboard.
- `alan_platform/roi.py`: append-only ROI ledger rejecting any nonzero
  unapproved writes, monthly ROI totals and ROI & Trust report.
- Tests: `evals/phase2/test_eval_observability_roi.py` (3): work trace/dashboard,
  ROI/trust invariant, golden scenario + 15×12 role×domain matrix (180 cells) +
  9 red-team vectors all blocked/0 open P0 findings/0 regression fixtures.

### P2.7 — Bilingual AR/EN
- `agent_core/refusal.py`: Arabic translations for all supported refusal codes
  and Arabic missing/next-step labels; English default unchanged; unknown locale
  falls back to English; machine codes never appear in headlines.
- `alan_platform/i18n.py`: locale resolution (English default unless Arabic),
  RTL direction, bilingual text, Arabic/English parent templates
  (`attendance_notice`, `fee_reminder`, `clinic_consent_renewal`), bilingual
  policy citation display, GST/Asia-Dubai date formatting, RTL-safe truncation.
- `web/src/enterprise/i18n/`: TypeScript i18n helpers, refusal headlines,
  policy citation display, GST date formatting, RTL notice component,
  Vitest QA. Existing UI routes unchanged; additive component/library only.
- Tests: `evals/phase2/test_bilingual_ar_en.py` (3) and
  `web/src/enterprise/i18n/i18n.test.ts` (4).

### P2.8 — Shadow → L3 promotion and ROI measurement
- `alan_platform/promotion.py`: `ShadowEvidenceService` stores shadow decisions
  and computes precision/recall/accuracy/noise/citation rate, rejects nonzero
  unapproved writes, advisory trust score; `PromotionGate` thresholds for shadow
  evidence and ROI acceptance/follow-up, blocks with named blocker codes,
  requires approved `promotion_to_l3` Gate approval matching workflow/skill and
  human review note, audits `promotion.l3_granted` with zero unapproved writes,
  supports audited rollback to shadow, builds monthly pilot scorecard from
  measured ROI/trust/shadow/promotions and explicitly leaves commercial exit
  criteria to the owner (no fabricated paid-school counts).
- Tests: `evals/phase2/test_shadow_l3_promotion_roi.py` (2).

## Exit gate checklist

- [x] Proactive signals run in shadow with precision/recall recorded against
  labelled synthetic scenarios; noise budgets and quiet hours enforced; no
  signal silently dropped (P2.1 dispositions + telemetry/throttling; P2.8).
- [x] Investigation golden scenarios reconcile exactly to synthetic truth;
  generic renderer works across multiple topics; every figure has evidence
  ledger entry; insufficient data yields justified refusal/caveat (P2.2,
  P2.6; existing Canvas test).
- [x] Memory ACL tests, erasure receipts, injection quarantine and
  no-student-fact-memory tests pass (P2.3).
- [x] 10 P0 skills exist as versioned packages with eval fixtures; no skill
  activates without evals/scan; `/create skill` creates draft only; promotion
  steps audited and rollbackable (P2.4).
- [x] Full eval harness + red-team + offline regression green; traces/cost
  metrics visible; AR/EN QA passes (P2.6, P2.7, commands below).
- [x] Business exit criteria (paid schools, >70% acceptance, >10h/staff/month,
  annual contracts) are not fabricated by coding agents; the pilot scorecard
  records measured synthetic ROI/trust and marks commercial criteria
  owner-reported (P2.8). They remain to be reported by the owner.

## Tests run (exact commands → result)

- `python3 -m pytest evals/phase2 -q` → `25 passed`.
- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` →
  `164 passed in 3.04s`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q`
  → `164 passed in 3.13s`.
- `cd web && npx tsc --noEmit` → exit 0.
- `cd web && npm test -- --run` → 32 files / 316 tests passed.
- `cd web && npm run build` → succeeded.
- `git diff --check` → exit 0.

Note: `evals/phase1/test_disclosure_config.py` had one Phase 1 assertion that
Arabic locale was not wired yet and must fall back to English labels. Phase 2
(P2.7) deliberately wires Arabic, so that single test expectation was updated
to assert Arabic output (and unknown-locale English fallback) while keeping the
English default behavior intact. No assertion was weakened or skipped.

## Open items / external gates

- Real OIDC/SAML provider adapters, persistent Postgres/RLS application,
  production API route wiring under `/api/enterprise/v1/*` feature flags, and
  deployed connector/Bridge/Policy MCP credentials remain deferred external
  gates from Phase 1.
- Live parent provider transports/webhooks and real Teams/WhatsApp staff
  approval webhook endpoints remain external; channels and signed callbacks are
  synthetic-contract tested.
- Real school pilot shadow data and adult/guardian/legal/DPA/security gate must
  be signed before any real data; all Phase 2 evidence is synthetic.
- Arabic copy should receive native-speaker content review before production;
  the full SPA route tree has not been translated beyond the additive i18n
  library/component tests.
- Dedicated work-queue/comms UI screens and any production wiring of the
  proactive/approvals/observability dashboards remain UI/route follow-ups; the
  existing preview at `/enterprise-review.html` is unchanged.
- Commercial Phase 2 exit criteria (3 paid schools, >70% acceptance,
  >10h/staff/month, annual contracts) are owner-reported and not produced by
  coding agents.

## Rollback / branch

- Branch: `phase-1-foundation`
- Phase 1 closure commit: `e78810e`
- Phase 2 commits: `a01b9bd` → `ae5583b` → `fd889b8` → `cefee58` → `6112363` →
  `607a3d2` → `6d07a04` → `7f4f8f3`; this evidence/ADR/test-expectation update
  follows as the final Phase 2 docs commit.
- Nothing pushed to origin.

## Post-closure addendum — skill activation and slash commands in Ask & Work (2026-12-17)

The founder identified a product gap: after Phase 2, skills could be validated and
promoted in the backend registry but there was no user-facing way to approve a
skill draft, make it active, and invoke active skills from Ask or Work.

### Added
- `agent_core/skill_commands.py`: `SkillCommandService` handles slash commands
  in both Ask and Work:
  - `/skills` (or `/skills list`) — lists installed skills with status,
    validation/security summary and the exact activation/use command.
  - `/skill info <skill_id>` — shows security scan, eval results and next step.
  - `/skill activate <skill_id>` (or `/skills activate <skill_id>`) — requires
    principal/deputy/academic lead/IT admin authority; runs the security/PII/
    injection scan and eval suite, blocks with a plain-English refusal if
    anything fails, otherwise promotes through the Phase 2 registry
    (`draft → shadow → active`) with audit events `skill.promoted`,
    `skill.command.activated` and usage metadata. Invalid packages never
    activate and stay drafts.
  - `/skill <skill_id> [request]`, `/skill use <skill_id> [request]`,
    `/skill run <skill_id> [request]` and direct `/<skill_id> [request]` —
    runs an active skill in the current mode; refuses inactive skills with the
    activation command in the next steps.
  - `/create skill <name>` — creates a Phase 2 draft-only skill package from
    verified thread context; refuses unverified context; never activates or
    schedules.
- `domain_engines/skills/runtime.py` + Ask/Work agents: active skill context
  (procedure, checks, output schema, approval policy, autonomy ceiling) is
  injected into the model prompt; `planner.skill` records which skill ran;
  inactive/foreign skills are refused before any model call. Work mode enforces
  the skill autonomy ceiling on every staged action (e.g. an L2 skill cannot
  stage an L3 external send and still stages internal tasks through the Gate).
  `SkillRegistry.record_usage` now accepts `"used"` telemetry.
- Preview harness (`web/scripts/enterprise_preview_api.py`): seeds the 10 P0
  skills as drafts in an in-memory registry, serves `GET /api/enterprise/v1/skills`,
  routes `/ask` and `/work` slash commands before any AI call, and attaches
  `skill_command` metadata to responses. `/create skill` in preview uses the
  synthetic verified preview context; production uses real verified threads.
- Ask & Work UI (`web/src/enterprise/skills/SkillCommandPanel.tsx`, AskPanel,
  WorkPanel, types, CSS): `/skills` quick button in both composers, clickable
  skill cards showing draft/active status, security scan and eval pass/fail
  checks, and one-click “Run security tests & activate” / “Use in Ask/Work”
  actions. Refusals stay plain English with machine code only in attributes.
- Tests: `evals/phase2/test_skill_slash_commands.py` (3) covering list, role
  authorization, activation, invalid-skill blocking, repeat activation,
  direct/alias invocation, `/create skill` draft-only/unverified refusal, Ask
  and Work skill prompt context, Gate staging and autonomy-ceiling enforcement;
  `web/src/enterprise/skills/SkillCommandPanel.test.ts` (2).

### Proof after addendum
- `python3 -m pytest evals/phase2/test_skill_slash_commands.py -q` → `3 passed`.
- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `167 passed`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `167 passed`.
- `cd web && npx tsc --noEmit` → exit 0; `npm test -- --run` → 33 files / 318 tests passed; `npm run build` succeeded.
- Preview HTTP smoke: `POST /api/enterprise/v1/ask {"question":"/skill activate attendance.daily_brief"}` activated with security scan passed and 6/6 evals; `POST /api/enterprise/v1/ask {"question":"/attendance.daily_brief grade 8 attendance this week"}` returned a grounded answer with `planner.skill.skill_id=attendance.daily_brief` and an evidence artifact. Preview API was then restarted to reset the in-memory registry to 10 drafts for review.

## Addendum 2 — Investigate slash commands and live Skill Library (2026-12-17)

- `domain_engines/investigation/ai_planner.py`: `investigate_with_ai` now accepts
  an active skill package, refuses inactive/foreign skills before any model
  call, injects the approved skill procedure/checks/autonomy ceiling into the
  planner prompt and records `planner.skill`.
- Preview API (`web/scripts/enterprise_preview_api.py`): `POST /api/enterprise/v1/investigate`
  now dispatches slash commands through `SkillCommandService` before the AI
  planner; `/skills`, `/skill info`, `/skill activate`, `/skill use` and
  `/create skill` work from the Investigate box, and invoked skills run with
  the active skill context.
- Investigate UI (`web/src/enterprise/investigate/Investigate.tsx`): `/skills`
  quick button, slash-command-aware input and `SkillCommandPanel` rendering for
  command responses.
- Skill Library (`web/src/enterprise/skills/SkillLibrary.tsx`, `api/skills.ts`,
  `SkillCommandPanel.tsx`): now loads the live registry from
  `GET /api/enterprise/v1/skills`, refreshes after activation/refusal, shows
  security scan + eval checks and offers “Run security tests & activate”,
  “Use in Ask” and “Use in Work” actions. Removed the static “nothing can be
  activated from this screen” wording.
- Ask/Work handoff (`review/main.tsx`, `AskWork.tsx`, `AskPanel.tsx`): using an
  active skill in Ask or Work opens Ask & Work in the right mode with the
  slash command pre-filled; “+ New skill” pre-fills `/create skill `.
- Execution plan: added the deferred provider-channel note for future Teams /
  Google Classroom / WhatsApp staff-channel webhook wiring through the same
  `SkillCommandService` (Gate and autonomy ceilings unchanged).
- Tests: added `test_investigate_agent_uses_active_skill_context_and_refuses_inactive`
  (Phase 2 suite) and web tests `api/skills.test.ts`, `skills/SkillLibrary.test.ts`,
  `investigate/Investigate.test.ts`, plus the Skill Library action case in
  `SkillCommandPanel.test.ts`.

### Proof after Addendum 2
- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `168 passed`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `168 passed`.
- `cd web && npx tsc --noEmit` → exit 0; `npm test -- --run` → 8 files / 21 tests passed; `npm run build` succeeded.
- Preview HTTP smoke on `/api/enterprise/v1/investigate`: `/skills` returned 10 live tools; `/skill activate attendance.daily_brief` activated with security scan passed and 6/6 evals; `/attendance.daily_brief grade 8 attendance this week` returned an artifact with `planner.skill.skill_id=attendance.daily_brief` and `skill_command.kind=skill_invoked`. Preview API was restarted to reset the 10 draft skills.

## Addendum 3 — skill picker and plain-English skill surfaces (2026-12-17)

- Replaced the `/skills` list response/panel round-trip with an instant inline skill
  picker in Ask, Work and Investigate (`web/src/enterprise/skills/SkillPalette.tsx`):
  typing `/skills` (or clicking the `/skills` quick button) opens a dropdown of all
  skills; ↑/↓ or the mouse highlights a row, Enter or click selects it, Esc closes.
  Selecting an available skill runs it or, for a draft, runs the local safety checks
  and turns it on without any model call, then fills the composer with
  `/skill <id> ` so the person types their request and presses Enter.
- Removed the wall-of-text command response from the normal `/skills` flow; manual
  `/skill info` / `/skill activate` commands still render the compact skill cards.
- Plain-English skill UI (`plainSkills.ts`, `SkillCommandPanel.tsx`,
  `SkillLibrary.tsx`, `SkillPalette.tsx`): no raw statuses, skill ids, versions,
  ceilings, eval/scan labels or stray machine text in visible copy. Cards show
  human status (“On”, “Ready to turn on”, “Needs review”), a one-line description,
  what the skill may do on its own, safety/practice check badges, checks behind a
  “See what was checked” disclosure, and plain buttons (“Turn on”, “Use in Ask”,
  “Use in Work”). Skill Library adds compact available/on/waiting summary tiles.
- Slash commands remain available as the one intentional technical input; the
  composer shows `/skill <id> <request>` after selection and manual `/skills ...`
  forms keep working.
- The skill picker auto-scrolls the highlighted row into view as the person moves
  with ↑/↓, so the selected skill is always visible in the scrolled list.
- Tests: added `skillPaletteState.test.ts`, `SkillPalette.test.ts`; updated
  `SkillCommandPanel.test.ts`, `SkillLibrary.test.ts`, `Investigate.test.ts`.
  Playwright smoke on the running preview verified the picker in Investigate, Ask
  and Work (10 rows, ArrowDown selection, Enter/click insertion, Esc close, no page
  errors).

### Proof after Addendum 3
- `python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `168 passed`.
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals/phase0 evals/phase1 evals/phase2 -q` → `168 passed`.
- `cd web && npx tsc --noEmit` → exit 0; `npm test -- --run` → 10 files / 26 tests passed; `npm run build` succeeded.
