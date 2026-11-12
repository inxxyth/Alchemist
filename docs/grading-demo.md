# Grading demo (10 beats, ~90 seconds)

1. `make demo-fast`; open `/app/grading`.
2. Select **IGCSE Physics — Forces** (5 questions, 11 marks). Show the
   boundaries and the mark scheme.
3. Show the normalised rubric: criteria, marks and cognitive dimensions. The
   assessment declares the track; nothing is inferred silently.
4. Show five synthetic submissions: exact objective answers, a numeric
   tolerance case, a partial structured answer, a low-confidence essay and a
   scan with no transcript.
5. Grade the exact submission in the UI. Show the MCQ/numeric/short-answer
   evidence and `100% confidence`.
6. Open the low-confidence essay. Show rubric evidence, confidence below 0.80,
   `LOW_CONFIDENCE` and `DETERMINISTIC_FALLBACK` (offline path).
7. Open the scan. Show `SCAN_TRIAGE_MANUAL` / `NO_TRANSCRIPT`; the score is
   `—`, never an invented mark.
8. Moderate the essay answers (accept/override with a reason). The total and
   confidence recalculate; the review is audited.
9. Stage publish. The button is disabled while any answer is unresolved;
   staging creates `PENDING_APPROVAL`. Approve in Approvals →
   `PUBLISHED` and one `grade_submissions` row with
   `source_system='alchemist_grading'`.
10. Show analytics: score distribution, question difficulty, review rate and
    rubric gaps. Then ask the agent:
    `“Which grading submissions need moderation?”` → queue with evidence and no
    writes.

```bash
make demo-fast
make grading-seed
make e2e-grading
```

Evidence: `evidence/grading/grading-result.json`, `grading-exact-evidence.png`,
`grading-queue.png`, `grading-essay-review.png`, `grading-scan-queue.png`,
`grading-publish-staged.png`, `grading-analytics.png`.

**“Alef is optional. The grading engine is ours.”**
