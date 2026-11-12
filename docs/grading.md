# AI Grading Engine (GRADING-1)

Alchemist grades the **school's own assessment record**. Alef is one optional
source, never a dependency: the engine's own source is `alchemist_grading`, and
manual entry / CSV / SIS / a scanned paper all reach the same place.

```text
assessment + mark scheme
        ↓
submission (typed / CSV / SIS / scan)
        ↓
per-question grading (deterministic first, AI where it helps)
        ↓
evidence + confidence + review reasons
        ↓
human moderation (accept / override / reject)
        ↓
PUBLISH_GRADING_RESULT approval
        ↓
grade_submissions (source = alchemist_grading)
        ↓
analytics + rubric gaps + anomalies
```

## Invariants

1. No raw AI score is published without an approval row.
2. Every mark has evidence: answer key, rubric criterion, matched span,
   engine and confidence.
3. Blank, low-confidence and untranscribed scan answers refuse to guess and
   enter the moderation queue.
4. No student name, parent contact, EID or file path is sent to a model. The
   model receives the question, rubric/key and a redacted response under
   `candidate_ref = sha256(student_id:school_id)[:16]`.
5. `MSOE_LLM_EXTERNAL=off` still produces a complete draft; the deterministic
   path is the shipping path.

## Question types

`mcq`, `multi_select`, `numeric`, `short_answer`, `structured`, `essay`,
`math_working`, `file_upload`.

Validation is deterministic. `mcq` needs options + correct; `multi_select` a
correct list; `numeric` a value and optional tolerance/units; `short_answer`
accepted alternatives; `structured`/`essay`/`math_working` a rubric whose
criteria sum to `max_marks`; `file_upload` a rubric or an explicit manual
transcription policy. Duplicate question numbers and an unknown curriculum
track are refused.

Rubrics are normalised by the existing `rubric_engine.normalize_mark_scheme`
(IGCSE/British, IB, CBSE, MoE) and stored on the question. The normaliser is
reused, not forked.

## Grading and evidence

| Type | Rule | Confidence |
|---|---|---|
| MCQ | exact option → full, else 0 | 1.0 |
| Multi-select | exact set → full; otherwise `max × max(0, hits − false positives) / len(correct)` | 0.95; partial → review |
| Numeric | parse + tolerance; unparseable → review | 1.0 / 0.5 |
| Short answer | normalised exact accepted alternative → full | 1.0 |
| Structured / essay | rubric engine; deterministic keyword fallback offline | model ≤0.95; fallback 0.45–0.75 |
| Math working | exact final value → full; otherwise method rubric + review | 1.0 / rubric |
| Scan / file upload | `scan_triage` first; no transcript → `NEEDS_MANUAL_TRANSCRIPTION`, no score | OCR confidence |

Every answer stores `evidence` (criterion, awarded/max, matched evidence and
rationale), `review_reasons`, `engine` and `confidence`. The submission stores
a SHA-256 `evidence_hash` over canonical answer evidence (no PII), a
mark-weighted confidence (capped 0.95), provisional `final_grade`, anomalies
and the `grading_run_id`.

## Review policy

Environment:

```text
MSOE_GRADING_REVIEW_CONFIDENCE=0.80
MSOE_GRADING_BOUNDARY_PCT=0.05
MSOE_GRADING_MAX_LLM_CALLS=20
MSOE_GRADING_MAX_ANSWERS=500
MSOE_GRADING_RETENTION_DAYS=0        # 0 = not auto-swept
```

Reasons: `LOW_CONFIDENCE`, `BOUNDARY_SCORE`, `BLANK_RESPONSE`,
`SCAN_TRIAGE_MANUAL`, `NO_TRANSCRIPT`, `DETERMINISTIC_FALLBACK`,
`ARABIC_LOW_CONFIDENCE`, `PARTIAL_CREDIT_MANUAL`, `ANOMALY_FLAGGED`,
`TEACHER_REQUESTED`.

Anomalies: `BLANK_SUBMISSION_SUSPECT`, `SYSTEMIC_SCORING_CAP_SUSPECT`
(the same non-100 percentage on three submissions), `SCORE_OUTLIER` (>2σ from
the assessment mean) and `ARABIC_CER_HIGH_RISK` (OCR confidence <0.80).

`MSOE_GRADING_MAX_LLM_CALLS` bounds rubric-model calls per run; once exhausted,
the deterministic fallback is used and flagged.

## Moderation and publish gate

`review_answer` records `ACCEPT`, `OVERRIDE` or `REJECT` in `grading_reviews`.
`OVERRIDE` requires a new score and a non-empty reason; `REJECT` leaves the
answer unresolved for re-marking. `recompute_submission` recalculates totals,
confidence, review reasons and `NEEDS_REVIEW`/`READY`.

Publishing is never direct:

1. `publish_submission` refuses while any answer is unresolved.
2. It stages `PUBLISH_GRADING_RESULT` in `approval_actions` and sets the
   submission `PENDING_APPROVAL`.
3. A human approves in `/approvals`; `execute_approval` re-checks that the
   submission exists, belongs to the approval school and is still pending.
4. `apply_publish` inserts exactly one `grade_submissions` row with
   `source_system='alchemist_grading'` and `grading_submission_id`, then marks
   the submission `PUBLISHED`.
5. The unique partial index `(school_id, grading_submission_id)` plus
   `action_outbox` make replay idempotent. Rejection returns the submission to
   `READY`; no aggregate row is written.

There is no external SIS/gradebook write in v1.

## API

All routes require the existing `curriculum` permission; approval uses the
existing `approvals` permission.

| Method | Path |
|---|---|
| POST | `/api/v1/grading/assessments` |
| GET | `/api/v1/grading/assessments` |
| GET | `/api/v1/grading/assessments/{id}` |
| POST | `/api/v1/grading/assessments/{id}/submissions` |
| POST | `/api/v1/grading/assessments/{id}/import/csv` |
| GET | `/api/v1/grading/assessments/{id}/submissions` |
| GET | `/api/v1/grading/submissions/{id}` |
| POST | `/api/v1/grading/submissions/{id}/grade` (`force=true` regrades) |
| POST | `/api/v1/grading/submissions/{id}/review` |
| POST | `/api/v1/grading/submissions/{id}/publish` |
| GET | `/api/v1/grading/queue` |
| GET | `/api/v1/grading/analytics` |

`analytics` returns submission counts, score buckets, per-question average /
review / blank rates, review-reason counts, rubric gaps and anomaly counts. It
contains **no student identifiers**.

## Agent tools (read-only)

`grading.queue_scan`, `grading.submission_summary`, `grading.rubric_gap_scan`,
`grading.analytics` — all permission `curriculum`, effect `read`. The grading
intent is classified before `curriculum`, so a "which submissions need
moderation?" goal resolves to the queue tool. No grading tool writes a mark or
stages an approval.

## Data and retention

The six tables are `grading_assessments`, `grading_questions`,
`grading_submissions`, `grading_answers`, `grading_reviews`, `grading_runs`.
Grading tables are deliberately **not** in `retention_sweep.py`; retention is a
school/DPO decision (see `docs/compliance/GRADING-DATA-NOTE.md`).

## Tests

```bash
python3 -m pytest -q test_grading_engine.py
make test                    # includes the grading suite
make e2e-grading             # real UI + approval path
```

The suite covers schema idempotency, every question type, rubric normalisation,
ingest/idempotency, CSV grouping, scans, Arabic confidence, boundaries,
anomalies, forced regrade, overrides, publish/replay/rejection, tenant
isolation, analytics privacy, the agent queue, and the model payload scrub.
