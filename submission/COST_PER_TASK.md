# Cost per task — measured vs assumed

The honest headline: **the recorded 30-job evaluation ran at $0 on the free
tier; the hosted judge demo runs a paid model at $0.028 per brief; hosting and
human-review time are still not measured.** Do not blend those into one number.

## 1. Measured

| Item | Value | Source |
|---|---:|---|
| Model inference — recorded evaluation | **$0** | Free OpenRouter variant on the 30-job corpus |
| Model inference — hosted demo | **$0.028 per brief** | Measured OpenRouter delta for one 32-step Grade 9 brief on `qwen/qwen4-35b-a3b` ($0.06/M in, $0.36/M out) |
| Tool/API calls | **$0 marginal** | Local PostgreSQL and Neo4j; no paid third-party API in the judge path |
| Retry inference — recorded evaluation | **$0 marginal** | Free tier; retries added wall-clock, not spend |
| Retry inference — hosted demo | **~$0.03 per retry** | The same 32-step brief re-run on qwen4; failures still spend tokens |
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

For the recorded evaluation, one investigation was:

- **$0** in model inference on the free tier;
- **$0** in paid tools (local data stores);
- some electricity/hardware on the demo host;
- one human approval only if the goal asks for a send/write/publish (the demo
  workflow is read + render, so it does **not** require an approval to finish).

For the **hosted judge demo**, the same investigation measured **$0.028** on
qwen4. That keeps the pitch line **“$0 measured inference on the free tier”**
honest for the evaluation, while the live link is labelled as a paid model.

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
