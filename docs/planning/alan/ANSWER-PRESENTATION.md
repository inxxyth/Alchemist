# Alan answer presentation contract

Every Alan answer surface — Ask & Work, the AI-planned Investigate view, and any future
topic or plugin — uses the same answer-first presentation. The shared renderer is
`web/src/enterprise/answer/AnswerView.tsx`; do not build a one-off answer layout for a new
screen or topic.

## Required structure

1. **Answer first** — one plain-English lead finding, then one short line naming the main
   driver or change if it adds context.
2. **Key numbers** — KPI tiles from the artifact's `kpi_tiles` decomposition.
3. **Where the change happened** — driver bars, with small groups hidden for privacy and
   the largest movement highlighted.
4. **What supports this** — the remaining findings in plain language, never raw evidence IDs.
5. **What might explain it** — ranked explanations with plain evidence strength and
   confidence labels.
6. **Check these records first** — data-quality checks with a plain "To fix" line.
7. **What you can do next** — proposed actions with owner role, effort, destination,
   autonomy in plain words and the approval note ("Nothing is sent or changed until a
   named staff member approves it.").
8. **Waiting for approval** — when approval cards exist, show what is waiting and who
   reviews it first.
9. **Policy basis** — plain citation chips when the thread supplies citations.
10. **How Alan worked** — a collapsed trace with the plan steps, AI model attribution when
    applicable, and how many school records back the answer.
11. **Follow-ups** — clickable suggested questions where the surface supports starting a
    new investigation.

`AnswerView` exports `AnswerActions` and `AnswerApprovalList` so Work mode and other
surfaces reuse the same cards.

## Language rules

- All visible copy is plain English a principal would understand.
- Never show raw evidence IDs, hashes, enum values, machine codes, JSON or technical field
  names. Keep IDs and machine codes in `data-*` attributes/titles only.
- Never render a bare refusal: `RefusalNotice` / `plainRefusalText` provide what could not
  be done, what is missing and what to try next.
- Never show an unverified number. Figures come only from `InvestigationArtifact`/
  `EvidenceItem`; an AI planner may choose scope and wording but may not supply data.
- Use the shared `plain.ts` helpers for dates, roles, units, grades, statuses, DQ titles and
  action wording instead of formatting inline.

## Consistency guard

`web/src/enterprise/answer/AnswerView.test.ts` asserts the required sections, AI
attribution, follow-up buttons and the absence of raw machine codes/evidence IDs. Any new
answer surface should reuse `AnswerView` and keep this test green:

```bash
cd web && npx tsc --noEmit && npm test -- --run
```

The full artifact (decompositions, hypotheses, evidence ledger, metric definitions,
follow-up, actions) remains available through `InvestigationCanvas`; rich answers link to
it with **Open everything Alan checked**.
