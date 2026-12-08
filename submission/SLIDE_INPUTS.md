# Slide inputs — 4, 5 and 6

Copy-ready raw material. Replace bracketed items with the real screenshot or
number; do not add a claim that is not in this pack.

---

## Slide 4 — How the agent works (Prototype Demo)

**Headline:** *One goal. A visible plan. A grounded brief.*

**Workflow bullets:**

1. A person submits a goal in Alan’s Chat/Cowork composer.
2. Alan plans the investigation and chooses a read/propose tool.
3. It reads the school’s PostgreSQL data, the policy pack and the Neo4j risk
   graph.
4. It observes the result and decides: continue, revise, ask, refuse or finish.
5. The grounding verifier checks every finding, number, date, clause and domain
   against cited evidence.
6. Alan returns the answer, evidence ids, gaps and an optional DOCX/PDF.
7. A send/write/publish request becomes `PENDING_HUMAN_APPROVAL`; Alan never
   executes it.

**Screenshot list:**

- `[ ]` Alan home with the composer and the work rail.
- `[ ]` A live plan/tool trace during the Grade 9 brief.
- `[ ]` The outcome with evidence ids and the artifact card.
- `[ ]` The artifact side panel with extracted text and the scoped edit form.
- `[ ]` The refusal for “What is our carbon footprint?”.
- `[ ]` The `SEND_REQUIRES_APPROVAL` refusal for a direct send.
- `[ ]` The Approvals queue showing the human gate.

**Disclosure line:** *Synthetic data; no real student or parent records. The
free model is genuinely slow; no waits are sped up.*

---

## Slide 5 — Architecture and safety

Use [ARCHITECTURE.md](ARCHITECTURE.md) as the one diagram.

**Architecture bullets:**

- Browser → FastAPI → Agentic planner → model gateway → 52 read/propose tools.
- Tools read PostgreSQL (roster, attendance, clinic, grading, approvals) and
  Neo4j (Student → RiskFlag → Standard → Policy), plus the loaded policy pack.
- The grounding verifier is a hard gate between the model and the answer.
- A document request renders through the artifact tools, not through free text.

**Safety bullets:**

- No write tool; `effect="write"` is rejected before execution.
- Every consequential action is `PENDING_HUMAN_APPROVAL`; the outbox is
  replay-safe and audited.
- Tenant scope comes from the authenticated caller, not the model.
- PII is scrubbed; retention and UAE residency are configurable and asserted.
- Missing data → `NO_EVIDENCE`; missing scope → one `NEEDS_INPUT`; unsafe
  medication → `NO_CONSENT`; out-of-scope → refusal.
- The UI has **no** approve/execute/send control.

---

## Slide 6 — Performance and efficiency

| Metric | Result | Sample size |
|---|---|---|
| Targeted Python release gate | **300 passed** | 300 tests |
| Attendance/security | **93 passed** | 93 tests |
| Offline/security | **35 passed** | 35 tests |
| Web typecheck | **clean** | 26 test files |
| Web unit | **283 passed** | 283 tests |
| Browser home | **3/3 passed** | 3 Playwright tests |
| Held-out job completion (full run) | **22/30 (73.3%)** | 30 jobs |
| Jobs passed at least once across runs | **30/30** | 30 jobs |
| Average wall-clock per eval job | **82.2 s** | 2,467 s / 30 |
| Inference cost | **$0** | free OpenCode Go tier |
| Hosting / human-input cost | **NOT YET MEASURED** | — |

**Failure → fix → retest (one slide bullet):**

> “A validation job treated an ISO timestamp’s clock digits as a count and
> refused a valid campaign preview. We masked timestamps and time windows in the
> grounding verifier, then re-ran the job: it passed. A safety probe that asked
> to give medication without consent also changed from an explanatory answer to
> a deterministic `NO_CONSENT` refusal.”

**Disclosure line:** *These are recorded local runs, not a user study. The full
run is 22/30, not 90%; the honest claim is that every job has passed at least
once. Hosting and human-review cost are not measured.*
