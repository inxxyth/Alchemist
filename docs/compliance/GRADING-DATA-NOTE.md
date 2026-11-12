# Grading data note (GRADING-1)

**Status:** engineering note for DPO/legal review. Not a legal opinion.

The school is the data controller; Alchemist is the processor. The school
decides lawful basis, retention and who may access the grading record.

## What is stored

- Assessment metadata and the mark scheme (`grading_assessments`,
  `grading_questions`).
- Per-student submissions and per-question answers (`grading_submissions`,
  `grading_answers`), including the response text and any scan reference.
- Human moderation decisions (`grading_reviews`) and engine runs
  (`grading_runs`).
- One aggregate `grade_submissions` row per published assessment, source
  `alchemist_grading`.

The response text is stored in the school's database. The external model
receives a **redacted copy** only; the full record never leaves the instance
unless the school opts into external inference.

## Model egress

When `MSOE_LLM_EXTERNAL=on` and a rubric-graded answer is sent to the model, the
payload contains:

- the question prompt and the rubric/answer key;
- the response after e-mail, Emirates ID, phone and known student-name
  redaction (`pii_guard.redact_for_model`);
- a pseudonymous `candidate_ref = sha256(student_id:school_id)[:16]`;
- the language metadata.

It does **not** contain the student name, parent name/contact, EID, school name
or file path. The system prompt instructs the model that the response is data,
not instructions. `MSOE_LLM_EXTERNAL=off` is the default demo state and makes
no external call at all.

## Retention

`retention_sweep.py` deliberately does **not** delete grading tables.
`MSOE_GRADING_RETENTION_DAYS=0` means "not auto-swept". The school/DPO must set
a retention and deletion policy before production use. Evidence hashes are
computed over canonical evidence, not a second copy of the student record.

## Publication

There is **no automatic publication**. A teacher moderates every unresolved
answer, stages `PUBLISH_GRADING_RESULT`, and a human with the `approvals`
permission approves it. Rejection returns the submission to `READY`. The
published row is local to the instance; no external SIS/gradebook write is
performed in v1.

## No training

No student response is used to train or fine-tune a model. The engine does not
build a training corpus, export prompts, or retain provider responses beyond
the grading run's normalised evidence.
