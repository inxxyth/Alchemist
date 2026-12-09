# Readiness report — Alan by Alchemist

**Audit date:** 5 December 2026
**Repository state:** `alan-v1` working tree (uncommitted submission-prep changes)
**Prototype type:** **Option B — executable workflow with a web interface**
**Single workflow:** Grade 9 cross-domain leadership brief (attendance + clinic
+ grading), with a rendered DOCX and evidence ids.

> The portal's final published instructions are authoritative. This report uses
> the requirement IDs from `SUBMISSION_GUIDE_FOR_AI_AGENT.md`.

---

## 1. Traceability matrix

Status values: **PASS** (demonstrable now), **PARTIAL** (works, but a
submission part is missing), **HUMAN-ONLY** (cannot be done from the codebase),
**FAIL** (not present).

| Req ID | Requirement | Status | Evidence |
|---|---|---|---|
| R-AGENT-1 | Receives a goal | PASS | `web/src/components/agent/AgentShell.tsx`; `POST /api/v1/chat/threads/{id}/messages`; durable `agent_goals` |
| R-AGENT-2 | Determines steps | PASS | `agent/model_gateway.py`, `agent/agentic_loop.py`, `AgenticPlanner`; plan revisions are tested by `test_agentic_planner_revises_after_observation` |
| R-AGENT-3 | Uses tools or data | PASS | 52 read/propose tools in `agent/tools.py`; governed `school.query`; Postgres, Neo4j and policy pack |
| R-AGENT-4 | Takes action | PASS (gated) | Agent renders artifacts and stages proposals; no direct write/send. `agent/runtime.py` and `agent/policy.py` reject `effect="write"`; `PENDING_HUMAN_APPROVAL` is the only execution path |
| R-AGENT-5 | Returns a result | PASS | Structured outcome with findings, interpretations, recommendations, gaps, evidence ids, artifact ids and proposal ids (`agent/result.py`; `OutcomeView.tsx`) |
| R-PROTO-1 | A real task can be triggered | PASS | `make judge-demo` → `/app/plugin`; Chat/Cowork composer; API |
| R-PROTO-2 | Meaningful decision | PASS | Model chooses each tool after each observation; plan version and revision reason are persisted |
| R-PROTO-3 | Uses tools and acts | PASS | `data-01` / `long-01` evaluation jobs call governed reads and render a file |
| R-PROTO-4 | Observable result | PASS | Browser outcome, evidence ids and DOCX/PDF/XLSX/PPTX artifacts in the artifact registry |
| R-PROTO-5 | Testing, limits, oversight | PASS | 309 targeted Python tests, 93 attendance/security, 35 offline/security, 293 web, 7/7 browser checks (home, artifact viewer, quiet UI); refusal and approval paths |
| R-ACCESS-1 | Judges can get access without installing | PASS | `https://alan-by-alchemist.onrender.com/app/plugin` is live; `/health` healthy, `/app/plugin`, `/api/v1/me` and a governed read return 200 with the judge key; synthetic data seeded |
| R-ACCESS-2 | Access alive until end of Championship | PARTIAL | Live on Render; the free Postgres expires after 30 days, so keeping it alive to 6 May 2027 needs a paid database or a move to Neon |
| R-ACCESS-3 | Simulated data and limits disclosed | PASS | `scripts/seed_alan_demo.py`, `clinic-seed`, `grading-seed`; [LIMITATIONS_AND_DISCLOSURES.md](LIMITATIONS_AND_DISCLOSURES.md); UI says synthetic |
| R-ACCESS-4 | Working workflow, not just UI | PASS | Playwright 7/7; 30-job evaluation; the agent executes reads and renders results |
| R-TYPE | Option A/B/C satisfied | PASS | Option B: web trigger, live plan/steps, outcome, execution logs in `agent_runs`/`agent_steps`, docs |
| R-SAFE-1 | Data accessed and protected | PASS | `docs/security.md`; tenant scope; PII scrub; retention; UAE residency is the production target, and the public synthetic demo declares `eu-central` in `synthetic-demo` mode |
| R-SAFE-2 | Approval; correct, stop, escalate | PARTIAL | Approve/reject APIs; goal pause/resume/cancel; stop; escalation and `NO_CONSENT`; **no approval-payload edit surface yet** |
| R-SAFE-3 | Uncertainty, failure, out-of-scope | PASS | `NO_EVIDENCE`, `NEEDS_INPUT`, typed refusals rendered as plain-English explanations with what is missing and what to try next (the machine code stays in the trace); one grounding repair; `test_alan_adversarial.py`, `test_security.py` |
| R-EVID-1 | Tests with failures, fixes, retests | PASS | [TEST_REPORT.md](TEST_REPORT.md): 300 + 93 + 35 + 283 + 7/7; 30-job eval with failure→fix→retest table |
| R-EVID-2 | Time/cost/human-input measured | PARTIAL | 2,467 s / 30 jobs = 82.2 s average wall-clock; recorded evaluation inference $0 on the free tier; hosted brief measured **$0.028** on qwen4; human-input rate and hosting cost still open |
| R-HYG-1 | No secrets or personal data | PASS | `.env` is gitignored; `env.example` contains names/placeholders only; repo scan found no real emails, non-synthetic phones or key shapes |
| R-SUB-1 | Working prototype | PASS | This repository + local judge demo |
| R-SUB-2 | Pitch deck | PASS | Thirteen native-text 16:9 slides as `~/Downloads/Alan by Alchemist — Pitch Deck v3.pptx`, re-themed to the product palette and carrying two real product screenshots and a founder slide. Claims, source note, numerals and layout verified; the close slide now carries the live demo link. |
| R-SUB-3 | 2-minute demo | PASS | `~/Downloads/Alan by Alchemist — 2-Minute Demo.mp4` — 120.000 s, 1920×1080, 30 fps, H.264 + AAC, −16 LUFS. Assembled in Remotion from the real screen cut and the 1080p take. Every boundary frame inspected in the encoded file; audio transcribed from the final mix to confirm the joints land at 4.5 s and 103.0 s. The plan segment stays at the 3× it was recorded at, matching the spoken line and the burn-in. |
| R-VID-DEMO | 2-minute real screen recording | PASS | Built and verified as `~/Downloads/Alan by Alchemist — 2-Minute Demo.mp4`: real product footage, no fake UI, no pre-recorded model responses, the 3× plan label honest and matching the narration. |
| R-VID-PITCH | 6-minute pitch, face visible | PARTIAL | The 2:00 half is finished. Remaining: record the 4:00 deck narration over the v3 deck, join the two halves, upload unlisted and verify the link in a private window. |
| R-CONSISTENCY | Portal, deck and videos tell one story | PARTIAL | Docs, `DEMO_SCRIPT.md`, `DECK_SCRIPT.md` and the screen cut are aligned; face/voice, deck recording and upload remain. |

---

## 2. What is demonstrably true

- The live path is model-driven: the planner chooses tools from a
  permission-filtered catalogue after each observation. The deterministic
  keyword path is the offline/no-provider fallback, not the live orchestrator.
- Every fact in a structured finding must resolve to a cited evidence id; a
  bare number, date, clause or domain without evidence is refused or repaired.
- A consequential action cannot execute from the agent loop. It can only be
  staged as `PENDING_HUMAN_APPROVAL`; the outbox is replay-safe and audited.
- The UI has no approve/execute/send control.
- The current command center is Alan-branded and the work rail is eight
  read-only progress boards; Agent, Executive and Portal sinker are removed.
- Generated files can be inspected in a side panel, downloaded, and edited with
  a versioned find-and-replace that never mutates the original.

## 3. Ranked gaps

### P0 — blocks an independent judge

1. **Public hosted URL and judge credentials (HUMAN-ONLY).** The local demo is
   real; a public, stable link through 6 May 2027 is not built. The human must
   host it and put the URL/credentials in the portal and judge guide.
2. **User validation / business evidence (HUMAN-ONLY).** No interviews,
   willingness-to-pay evidence, TAM/SAM/SOM or pricing decisions are in the
   repo. These are marked `[HUMAN INPUT NEEDED]` in the Canvas and Human TODO.

### P1 — credibility and score

3. **Artifact preview / download / lean editing (DONE in V3.21; page images in
   V3.23).** DOCX, PPTX, XLSX and PDF files open in a side panel as rendered
   page images. DOCX/PPTX/XLSX support exact find-and-replace that creates a new
   artifact version; PDFs are read-only in the panel. A full document editor is
   still planned.
4. **File uploads (PLANNED).** The composer honestly reports that no upload
   endpoint exists.
5. **A clean 27/30 held-out single run.** The full run was 22/30; targeted
   reruns recovered 6 of 8 failures, and every job has passed at least once.
   `data-02` and `long-03` remain open.
6. **Human-input rate and hosted cost per task** are not measured. Inference is
   $0 on the free tier; hosting and human review time are not.
7. **Live per-task checklist streaming (DONE in V3.23).** The checklist
   projects digest-keyed `plan.*` events and was observed with six distinct task
   states before the terminal outcome.

### P2 — polish and durability

8. Per-school event concurrency is not implemented; the event worker is global.
9. Offline event goals can classify to policy because the generic event prompt
   names the policy pack. The signal is recorded; no write or send occurs.
10. The full historical `pytest` suite has not been re-run under the current
    agentic default; the targeted release matrix and browser gate are green.
11. Legacy Playwright specs are only partially migrated to the agent shell.

## 4. Changes made for submission readiness

- Added this `submission/` pack and linked it from `README.md`.
- Added `make judge-demo` (durable worker on, synthetic data, URL/key printed).
- Added `env.example` with names and placeholders only; `.env` remains ignored.
- Raised the compose defaults for the slow free model: 150 s call timeout,
  16,384 max tokens, 420 s Cowork deadline, 22 model calls.
- Kept the prototype honest: no public host, no invented business metrics, no
  secrets, no direct-send control.

## 5. Human decision needed

- Choose the hosting provider and budget for ~5 months.
- Decide the public demo tenant name and judge credentials.
- Approve the final portal copy, deck and videos.
- Supply the validation, pricing and market numbers marked in the Canvas.

---

**Verdict:** the **agent prototype is submission-ready as a local, testable
workflow**. The submission is **not portal-ready** until the hosted URL,
credentials, videos and business validation are supplied by the human.
