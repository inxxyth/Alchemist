# Cost per task — measured vs assumed

The honest headline: **model inference is $0 on the free tier; a full cost per
task is not yet measured because hosting and human-review time are not.** Do not
put a single “cost per task” number in the deck without the caveats below.

## 1. Measured

| Item | Value | Source |
|---|---:|---|
| Model inference | **$0** | OpenRouter free variant; default `nvidia/nemotron-3.5-lightning:free`; paid models are opt-in and bounded on the provider key |
| Tool/API calls | **$0 marginal** | Local PostgreSQL and Neo4j; no paid third-party API in the judge path |
| Retry inference | **$0 marginal** | Same free tier; retries add wall-clock, not spend |
| Average wall-clock per eval job | **82.2 s** | 2,467 s / 30 jobs, 30-job corpus, free model, includes tool time |
| Full 30-job run wall-clock | **2,467 s** | `evidence/alan/agentic-jobs.json` |
| Ungrounded-number flags in the retry/final subsets | **0** | Retry and final recheck artifacts |

## 2. Assumed / not measured

| Item | Status | Why it matters |
|---|---|---|
| Hosted API + PostgreSQL + Neo4j for ~5 months | **NOT YET MEASURED** | The judge link must stay alive until 6 May 2027 |
| Human review / approval time | **NOT YET MEASURED** | Every consequential action needs a named human |
| Token counts per task | **NOT YET MEASURED** | The current eval artifact records wall-clock, not provider token counts |
| Support and monitoring | **NOT YET MEASURED** | A production pilot needs on-call ownership |
| School integration / connector setup | **NOT YET MEASURED** | Gibbon/PowerSchool/iSAMS/OneRoster work is code-complete but not priced per school |

## 3. What one task actually costs today

For the judge demo, one investigation is:

- **$0** in model inference on the free tier;
- **$0** in paid tools (local data stores);
- some electricity/hardware on the demo host;
- one human approval only if the goal asks for a send/write/publish (the demo
  workflow is read + render, so it does **not** require an approval to finish).

This is why the pitch should say **“$0 measured inference on the free tier”**,
not “$0 total cost per task”.

## 4. Scaling note for the business slide

- The free model is suitable for a demo and early pilots, not an SLA.
- A production deployment needs a paid or self-hosted model budget, a queue,
  per-tenant rate/spend caps and monitoring.
- The code already enforces per-request rate limits and a no-write boundary;
  it does not yet have a per-tenant daily model-spend cap.
- Human approval is a feature, not a hidden cost: the value case is the
  coordination time removed, which must be measured with real users before it
  is presented as ROI.

**Deck rule:** label the model cost **measured ($0, free tier)** and the
hosting/human cost **estimate or not yet measured**. Never blend them into one
unqualified number.
