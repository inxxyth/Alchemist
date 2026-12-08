# Alan v2.0 — freeze and handover

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

**Status:** FROZEN — `v2.0-alan`, branch `alan-v1`, 2026-11-28.
**Milestone:** ALAN-1, Day 25.
**Freeze rule:** no feature work after this tag. Only a security, data-loss or
release-blocking defect may be fixed, and only with a fresh `alan-reviewer`
plus `alan-qa` pass and a new patch tag.

---

## 1. What ships

Alan is the proactive school-operations agent and plugin. It reads the
canonical roster, reasons over the policy-grounded knowledge graph, renders
evidence-backed artifacts, and **proposes** every external action. A named
human approves; only the approval API executes, then the replay-safe outbox.

Included in `v2.0-alan`:

- Plugin shell (`/plugin`) and standalone chat (`/chat`) with Overview,
  evidence rail, approvals, artifacts and Workbench.
- Proactive morning brief, event briefs, weekly ROI and worklog.
- Roster/SIS, compliance, curriculum, substitutes, executive, clinic, grading,
  SEN/inclusion, portal co-sign, comms, approvals/audit, timetable, sports,
  connectors, voice, artifacts, memory, worklog/ROI and dashboard surfaces.
- Teacher Studio: lesson deck, rubric, worksheet; DOCX/XLSX/PPTX/PDF
  artifacts with template specs, validation and reopen proof.
- Versioned, effective-dated policy pack with EN/AR clause titles, a review
  cadence and `CHANGELOG.jsonl`.
- Attendance outreach, family inbox/digest, clinic episodes, grading
  moderation, timetable repair/exam proposal, sports team sheets with
  clearance, SEN binder, circular campaigns.
- Per-person Gmail/Calendar/Teams connectors through Composio; WhatsApp
  Business inbound summary, template draft and approved send path; Teams
  draft/meeting brief/notes from a shared transcript.
- Push-to-talk, hands-free and call-assist voice with fixture/browser-speech
  paths; live LiveKit/Pipecat remains blocked on the named env inputs.
- Role matrix, host iframe launch, extension fallback, memory drawer API,
  retention and policy-pack governance.

---

## 2. Invariants that must not be weakened

1. No unapproved write. Every mutation is `PENDING_HUMAN_APPROVAL`.
2. No direct email/WhatsApp/portal send. The approval API is the only path,
   then the replay-safe outbox.
3. No `write` tool in `agent/`; tools are `read` or `propose`.
4. Evidence or refusal. Missing data is `NO_EVIDENCE`; no invented clause,
   count, graph path or student fact.
5. Tenant and role come from the signed session, never a body, URL or storage.
6. PII scrub and the 20:00–07:00 GST curfew on every outbound message.
7. Additive DDL only. No destructive migration.
8. `MSOE_LLM_EXTERNAL=off` works end to end.
9. Audit approval decisions, side effects, refusals and auth failures.
10. Existing routes and tests stay green.

---

## 3. Run it

```bash
make demo-fast                 # synthetic host, offline, stack healthy
make alan-seed                 # deterministic synthetic Day 24 demo data
make alan-golden               # 20 prompts -> evidence/alan/day24-golden-prompts.json
cd web && npx playwright test e2e/day24-performance.spec.ts
make e2e-alan                  # full ALAN browser set
```

For the stage narrative, read `docs/alan-demo-runbook.md`. For the original
Agent/portal beats, read `docs/STAGE-RUNBOOK.md`.

Verification:

```bash
make test                      # core Python + 14/14 live
make test-full                 # + 10/10 Gibbon writeback + 5/5 sync
python3 -m pytest -q test_alan_*.py
npm --prefix web test
npm --prefix web run build
git diff --check
```

---

## 4. Freeze evidence

- `evidence/alan/day25-freeze.json` — the acceptance run for the tag.
- `evidence/alan/day24-gate.json` — Day 24 demo/golden/performance gate.
- `evidence/alan/day24-golden-prompts.json` — 20/20, 0 ungrounded.
- `evidence/alan/day24-performance.json` — plugin first paint.
- `evidence/alan/playwright-alan-day24.log` — 44 ALAN browser tests.

At freeze:

- `make test-full` **643 pytest + 14/14 live + 10/10 writeback + 5/5 sync**;
- `pytest --collect-only -q` **827**;
- `pytest test_alan_*.py` **463 passed**;
- web **253 passed**; build **162.91 kB gzip** (cap 200 kB);
- ALAN Playwright **44**; clinic **1**; grading **1**; sinker **1**;
- golden prompts **20/20**, **0 ungrounded**, **0 approval/outbox delta**;
  p95 turn **241.56 ms**, first chat event **22.78 ms**;
- connector status **FIXTURE** with the exact missing input.

---

## 5. Known blocked live inputs

These are configuration inputs, not code defects. The demo proves the fixture
or browser path; do not claim a live provider without the input.

| Capability | Missing input |
|---|---|
| Gmail / Calendar / Teams | `COMPOSIO_API_KEY` or `MSOE_COMPOSIO_MCP_URL` |
| WhatsApp send | `MSOE_WHATSAPP_TOKEN`, `MSOE_WHATSAPP_PHONE_NUMBER_ID` |
| Live voice | `MSOE_VOICE_LIVEKIT_URL`, `MSOE_VOICE_STT_MODEL`, `MSOE_VOICE_WAKE_MODEL`, `MSOE_VOICE_TTS_VOICE` |
| Live portal | a real school/portal test tenant and credentials; the sinker stays prepare/readback/stage |

---

## 6. Open issues at freeze

1. Memory has API/tests but **no visual settings drawer**. Use the API or an
   operator path; do not claim a UI drawer.
2. Policy import is the **operator Python path**
   (`policy_pack.import_circular(...)` + `CHANGELOG.jsonl`); there is no
   CLI/HTTP wrapper.
3. Front office has only the two `chat`-gated read cards
   (`/chat/attendance/outreach`, `/chat/families/digests`).
   `/api/v1/attendance` (`approvals`) and `/api/v1/families/` (`compliance`)
   stay refused. There is no clinic/fees visibility and no separate
   front-office UI.
4. Live Composio, WhatsApp send and LiveKit/Pipecat voice remain
   `BLOCKED`/`FIXTURE` with the env names above.
5. The live API smoke test accepts `APPROVAL_BLOCKED` or `CURFEW_ACTIVE` for a
   blocked routine parent notification. This is a test-only correction; the
   curfew is unchanged and neither code dispatches.

---

## 7. Where to look

| Topic | File |
|---|---|
| Canonical context | `opencode/opencode.md` |
| Day 24 demo | `docs/alan-demo-runbook.md` |
| Stage beats | `docs/STAGE-RUNBOOK.md` |
| Architecture | `docs/architecture.md` |
| Security/privacy | `docs/security.md`, `docs/compliance/DATA-RESIDENCY.md` |
| Attendance | `docs/attendance-comms.md` |
| Clinic | `docs/clinic.md` |
| Grading | `docs/grading.md` |
| Host integration | `docs/host-integration.md` |
| Voice | `docs/voice.md` |
| Ledger | `IMPLEMENTATION-LEDGER.md` |
| Plan | `docs/planning/alan/PLAN.md` |

---

## 8. Freeze checklist

- [x] Full regression green.
- [x] Golden prompts 20/20 with zero ungrounded numbers.
- [x] Seed synthetic, idempotent, tenant-scoped, zero outbox.
- [x] Evidence pack recorded and reproducible.
- [x] No real PII or secret in code, tests, logs, evidence or screenshots.
- [x] Tree clean.
- [x] Tag `v2.0-alan`.
- [x] Day 25 recorded in the ledger, README and PLAN.

## Agentic Alan v3 handover (2026-12-04)

### Working state

The v3 implementation is in the `alan-v1` working tree, not committed or
release-gated. `MSOE_ALAN_EXECUTION_MODE` defaults to `agentic` with a
deterministic fallback when `MSOE_LLM_EXTERNAL=off`.

### Enable the durable runtime

```bash
MSOE_ALAN_DURABLE_WORKER=on
MSOE_ALAN_EVENT_WORKER=on
```

Or run the goal worker directly with `python -m alan.durable_worker`.
The event worker is currently started through `alan.events.EventWorker`.

### Implemented

- iterative agent loop, plan revision and structured final result;
- evidence contracts, grounding verification, citation rebinding and one
  grounded repair turn;
- document-goal reminder that renders an artifact from the run's evidence;
- durable goals, safe run events and agent API;
- agent-first `/plugin` and `/chat` with live events, outcome, files and
  proposals;
- governed `school.query` plus capability discovery and exact `policy.get`;
- lease-based goal worker with recovery and permission intersection;
- proactive inbox for clinic, family, grading, attendance sync, approvals,
  connector sync and policy-pack changes, with dedup, coalescing and leases.

### Verified

Targeted agentic Python matrix: **300 passed**; attendance/security gate:
**93 passed**; offline/security slice: **35 passed**. Web: `tsc` clean, **283**
Vitest tests, build **153.30 kB gzip** (JS). Playwright home, artifact-viewer
and quiet-UI specs: **7/7**. These are recorded runs, not a full release gate.

### Pending / blocked

- Legacy Playwright specs are partially migrated to the agent shell; the full
  browser matrix has not been re-run for this release gate.
- Per-school event concurrency remains open.
- The composer has no upload endpoint; attachments are an honest unsupported
  state rather than a fake file chip.
- Full `make test`, a clean 27/30 held-out run, reviewer and QA must close
  before the release commit.
- The production UX backlog (a full artifact editor, uploads) is recorded in
  `docs/planning/alan/POST-PROTOTYPE-WEAKNESSES.md`. The visual identity,
  live task progress, and artifact page preview/download/lean editing are
  built.
- No commit or push.
