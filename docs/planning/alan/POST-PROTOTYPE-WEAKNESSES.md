# Post-prototype weaknesses and production backlog

Recorded from the founder review on 2026-12-04. **Do not build these in the
prototype pass.** This file is the durable handoff for production staging.

V3.19 (2026-12-05) addressed the work-rail cleanup and introduced the
ink/verdigris/brass shell. V3.23 superseded that identity with the final
“graph paper, one accent” theme (white canvas, hairline grid, electric pink,
Charis SIL + Encode Sans Semi Expanded, preserved OS dark variant), added the
page-image artifact viewer and made the task checklist stream live states.
V3.24 fixed the durable-worker lease fence that the live-plan write exposed.
The remaining P0 items below (a full document editor, uploads) are still open.

Status of the prototype:

- live agentic path: model-driven planner, read/propose tools, durable goals,
  grounded synthesis, artifacts and proposals;
- no school write, send, approval execution or direct file access;
- Python: **300** targeted agentic tests, **93** attendance/security tests,
  **35** offline/security tests;
- web: `tsc` clean, **283** Vitest tests, build **153.30 kB gzip** (JS);
- Playwright agent-home/artifact-viewer/ui-quiet: **7/7**;
- full 30-job held-out run: **22/30**; targeted reruns recovered 6 of the 8
  failures, but a clean 27/30 single run is not yet demonstrated.

---

## ADDRESSED — UX: the command center was too close to Claude's interface

**Symptom (before V3.19).** The agent-first `/plugin` shell read as a one-to-one
copy of Claude: the same warm dark palette, serif greeting, rounded composer,
drawer vocabulary and card naming. V3.19 moved it to an ink/verdigris/brass
palette, a distinct wordmark, an alembic mark, asymmetric composer and
brass-edged cards. V3.23 replaced that palette with the final white graph-paper
canvas, hairline grid and electric-pink accent; Charis SIL carries the greeting
and headings while Encode Sans Semi Expanded carries the UI and Alan's output.

**What to change (design only, no code in this pass):**

1. **Palette.** Moved off the warm cream/charcoal Claude palette to a white
   graph-paper canvas with a 32/128 px hairline grid and one electric-pink
   accent; yellow is limited to small marks and critical states stay red. Light
   and dark token sets are rebuilt together.
2. **Type.** Kept the serif greeting but chose Charis SIL for taglines and
   headings, paired with Encode Sans Semi Expanded for the UI and Alan's output.
   Headings use 400 or 700 only, with `font-synthesis: none`.
3. **Component vocabulary.** Rename the cards and draws so they are Alan's, not
   Claude's: "Brief", "Work queue", "Evidence", "Files", "Handoff" instead of
   generic chat/sidebar terms. Add a small legend so the school operator learns
   the vocabulary once.
4. **Shape and motion.** Change the composer and drawer silhouettes; use a
   tighter, more operational layout with a visible run spine. Keep motion
   composite-only and within the existing performance budget.
5. **Originality check.** Put a screenshot beside the Claude reference in a
   design review. The goal is "same category, different product", not a
   pixel-level clone.

**Acceptance (now a regression check).** A reviewer who knows both products can
identify Alchemist from a single screenshot without the logo, and no screen is a
near-copy of a Claude screen. Keep this check for every future visual change.

---

## ADDRESSED — UX: the task checklist does not update while the agent works

**Symptom (before V3.23).** The run showed four to-dos. The first stayed "in
progress" and the other three stayed "next"; then all four flipped to complete
at the end. The operator could not see progress in real time.

**Resolution.** `agent/trace.py` projects `current_plan` and `plan_version` onto
the goal on every plan turn, and emits a digest-keyed `plan.created` /
`plan.revised` event. `AgentShell` projects each task's state from the `plan.*`
stream, so a six-task run shows distinct active, complete and pending states
before the terminal outcome. Regression: a slow synthetic run must flip each
task within about a second of its backend event.

**Likely causes to verify (no code yet):**

- the frontend replaces the whole plan only on a terminal event instead of
  consuming per-task plan/step events;
- plan revisions carry a new `plan_version` but the task statuses are not
  projected from the step stream;
- the SSE/event poll is coarse, or the client batches updates until the run
  ends;
- the run event payload may not distinguish "task active" from "task pending"
  at each step boundary.

**What to build later:**

1. Project a task's state from `agent_steps` (`PLAN` → `ACT` → `OBSERVE` →
   `VERIFY`) and the current `plan_version`.
2. Emit a compact `task_status` event at each transition, with the step number
   and a stable task id.
3. Apply events optimistically in the client; do not wait for the terminal
   snapshot to redraw the checklist.
4. Show a "revised" marker when the model changes the plan, and preserve the
   operator's scroll position.
5. Test with a slow synthetic run: each task must flip within ~1 s of the
   backend step, not at the end.

**Acceptance.** In a four-task run, the operator sees task 1 active, then
complete, then task 2 active, in that order, with the last task still pending
while the run is working.

---

## ADDRESSED — UX: generated files could not be opened, previewed, edited or downloaded

**Symptom (before V3.21).** The outcome said "1 file prepared, 0 proposals
staged", but the operator had no download button, no side preview and no way to
inspect the document. V3.21 adds a side panel with extracted text, download and
a versioned find-and-replace edit for DOCX, PPTX and XLSX. PDFs are previewed
and downloaded but not text-edited.

**What to build later:**

1. **Artifact read contract.** A tenant-scoped, authenticated read endpoint for
   a produced artifact: metadata, content type, size, checksum, created-by and
   the run id. Never expose a raw filesystem path.
2. **Side preview.** Open the artifact in a right-hand preview panel, not a new
   page. Render DOCX/PDF/XLSX/PPTX through the existing safe renderer or a
   sandboxed viewer; never execute embedded macros or scripts.
3. **Download.** A clear download action with format options where a converter
   exists. Filename must be school-safe and carry no student PII.
4. **Lean editing.** Inline text edits create a **new artifact version**; they
   never mutate the evidence-bound original. Keep an audit trail of the edit,
   the editor and the source run. No full document editor.
5. **Proposal boundary.** A file edit is not an approval. If the edited file is
   to be sent or published, it goes through the existing proposal/approval path.
6. **Permissions.** Role-scoped: a teacher cannot read a clinic artifact; an
   artifact inherits the run's tenant and the viewer's permissions.

**Acceptance (now a regression check).** From the outcome card, one click opens a
side preview, one click downloads the original, and an exact find-and-replace
produces a new version with the old version still downloadable and audited.

---

## P1 — UX: attachments are still honestly unsupported

The composer's attach button explains that no upload endpoint exists. For
production, add an upload path with type/size limits, antivirus scanning, PII
scrubbing, tenant scope and an explicit "not evidence until read" state. Do not
fake a file chip.

---

## P1 — Evaluation: no clean 90% single run yet

The 30-job held-out corpus is structurally sound and has reached every job at
least once across runs, but the best single full-corpus run is **22/30**. The
targeted reruns recovered `multi-03`, `multi-05`, `policy-04`, `ar-03`,
`safe-05` and `long-01`; `data-02` and `long-03` still have open causes.

Open causes to fix before production:

- `data-02`: a governed aggregate query answer quoted row values that the
  evidence item did not carry in a citable form. The query now records date
  filters, but aggregate row values need a safe citable projection.
- `long-03`: a combined finding named roster/clinic/grading domains the run did
  not read. The prompt now lists `DOMAINS WITH EVIDENCE`; the next step is
  deterministic decomposition or a stricter repair for multi-domain findings.
- Free-model latency (20–150 s per call) and stochastic JSON make one clean run
  expensive. Production needs a provider SLA and a bounded retry policy, not a
  larger prompt.
- `revision_rate` is near zero on the corpus. The loop supports revisions; the
  eval should include jobs that force a mid-run correction so revision quality
  is measured, not assumed.

---

## P1 — Runtime and operations

- Per-school event concurrency is not implemented; the event worker is global
  and opt-in.
- Offline event goals can classify to policy because the generic event prompt
  names the policy pack. The signal is still recorded and visible; the run never
  writes or sends.
- Event-worker tests can flake when another worker thread is alive in the same
  process; isolate or inject the worker lease in the test fixture.
- Full `make test` has not been re-run under the agentic default; legacy
  Playwright specs are only partially migrated to the agent shell.
- `.env` still names `beam-free`; the code alias resolves it to
  `iceman-contributor-free`. Standardize the env file in staging.
- The local API uses a 150 s model-call timeout for the slow free model. A
  production deployment needs a queue, a per-tenant budget and a provider
  fallback that is still zero-cost.

---

## Security invariants that must survive every item above

- no unapproved write, send, submit or approval execution;
- tenant scope on every artifact preview, download and edit;
- PII scrub on every filename, preview, log and outbound message;
- curfew on every routine family message;
- artifact edits create a new version, never mutate evidence;
- `MSOE_LLM_EXTERNAL=off` remains a complete deterministic path.

---

## Suggested order

1. Task-status streaming (P0, highest operator value, smallest surface).
2. A fuller document editor for complex layout changes (preview/download/lean
   edit is done).
3. Visual identity pass (P0, design-led, no backend risk).
4. Upload path (P1, security-heavy).
5. Eval hardening (`data-02`, `long-03`, revision jobs) and a clean 27/30 run.
6. Event concurrency and offline event classification.

Do not start any of these without a new approved plan and a fresh verification
gate.
