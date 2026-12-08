# Human TODO — what the codebase cannot do

Deadline: **4 January 2027** (portal closes). Today: **5 December 2026**.
Semi-finalists end of January 2027; semi-final pitch days March 2027; Grand
Finale in Dubai **6 May 2027**. Judge access must stay alive through the
finale.

## P0 — before the portal submission

- [x] **Host the prototype publicly over HTTPS.** Live at
  `https://alan-by-alchemist.fly.dev/app/plugin` (Fly Frankfurt, `fra`,
  synthetic data only, `synthetic-demo` residency mode). Deployed with
  `scripts/deploy_fly.sh`; the app machine suspends when idle to stay inside the
  free allowance. Remaining human commit: keep it alive and monitored through
  **6 May 2027**.
- [ ] **Replace the expired OpenRouter key.** The hosted app is booted, but the
  key currently in `.env` returns HTTP 401, so model calls will fail until it is
  replaced. Create a new key and run
  `fly secrets set OPENROUTER_API_KEY=<new-key> -a alan-by-alchemist`.
- [x] **Create judge credentials.** Key `alan-judge-9737bcad10506c144da616be4251ae5f`
  is generated, stored in `~/.config/alan/judge-key`, and written into
  `JUDGE_GUIDE.md`, `AGENT_CARD.md` and the deck’s close slide. Put it in the
  portal with the URL.
- [x] **Record your face and voice for the 2-minute demo.** Done, and assembled.
  Final file: `~/Downloads/Alan by Alchemist — 2-Minute Demo.mp4` (120.000 s,
  1920×1080, 30 fps). The screen cut is the full-bleed background and the webcam
  sits in a 304×171 inset in the top-right, so the faster delivery reads as a
  reaction cam instead of a rushed talking head. Open ([DEMO_SCRIPT.md](DEMO_SCRIPT.md)).
- [ ] **Record the 4:00 deck take.** One continuous talking-head over
  `~/Downloads/Alan by Alchemist — Pitch Deck v3.pptx` (13 slides, re-themed to
  the product palette; `(1).pptx` and `v2.pptx` are untouched); same mic and
  lighting; ~512 words; face visible. Read [DECK_SCRIPT.md](DECK_SCRIPT.md).
- [ ] **Assemble, approve and upload the 6:00 pitch video.** 2:00 demo (built)
  + 4:00 deck (to record); face visible throughout; 1080p 16:9; unlisted
  YouTube/Vimeo/Canva. Open the link in a private window to confirm access.
  Put the URL in the portal, the deck and `JUDGE_GUIDE.md`. The runbook and
  edit notes are in [DEMO_PLAN.md](DEMO_PLAN.md).
- [x] Build the deck. Thirteen 16:9 native-text slides exist and are reviewed:
  cover, problem, solution, inside Alan, safety, the gate, evidence, market,
  differentiation, business model, go-to-market, team, close. v3 re-themes the
  deck to the product palette (white graph paper, electric pink, yellow marks,
  near-black dark slides) and adds two real product screenshots plus a founder
  slide. Contact details are filled. Still open: the close slide's
  `[Demo link]` once hosting is live.
- [ ] **Validate the business case.** Interviews, observation, pilot interest,
  willingness to pay. Fill `[HUMAN INPUT NEEDED]` in the Canvas; do not invent
  numbers.
- [ ] **Decide pricing and the cost model.** Use the measured $0 inference and
  mark hosting/human cost as estimates until measured. See
  [COST_PER_TASK.md](COST_PER_TASK.md).
- [ ] **Complete TAM/SAM/SOM** with sources; add the target segment and the
  first design partners.
- [ ] **Write the founders’ story and team slide**; if solo, state the role and
  the gaps to cover.
- [ ] **Upload the four components** to the official portal before 4 January
  2027.

## P1 — credibility

- [ ] Run 3–5 real user interviews and add one quote/change to Slide 7.
- [ ] Measure time-per-task with one operator on one real (or realistic
  synthetic) case; record it in [TEST_REPORT.md](TEST_REPORT.md).
- [ ] Price the 5-month hosting and add it to
  [COST_PER_TASK.md](COST_PER_TASK.md).
- [x] Capture clean screenshots of the home, live plan, outcome, refusal and
  approval queue for the deck. They are in `~/Desktop/alan-demo-raw/take-1-final/`
  (`shot-*.png`).
- [ ] Decide whether to show the artifact limitation honestly on Slide 4/5
  (recommended: yes, one line).

## P2 — after submission, before the finale

- [x] Artifact side preview, download and versioned find-and-replace editing
  (built in V3.21). Add a fuller editor for complex layouts.
- [ ] Add a safe file-upload path.
- [ ] Add approval-payload editing with audit and re-preflight (approve/reject/stop exist; edit does not).
- [ ] Close `data-02` and `long-03`; run a clean 27/30 corpus.
- [ ] Add per-school event workers and a queue.
- [ ] Run the full historical test suite under the agentic default.
- [ ] Refresh the readiness report and re-run the secret/PII scan.

## Do not

- [ ] Do not upload `.env`, keys, tokens or real student/parent data.
- [ ] Do not claim “90% accuracy”, “fully autonomous” or “fully secure”.
- [ ] Do not present PDF text editing, a full document editor or uploads as built.
- [ ] Do not put a real school’s data into the public demo.
- [ ] Do not leave the public judge link unmonitored for five months.

## Contacts / placeholders

- Portal: Create AI Agent Learning Platform (submission phase 4 Dec 2026 – 4 Jan
  2027).
- Championship questions: createaiagents@bncpublishing.net
- Judge contact for the demo: **[HUMAN INPUT NEEDED: name + email]**
- Public demo URL: **[HUMAN INPUT NEEDED: HTTPS URL]**
- Judge credential: **[HUMAN INPUT NEEDED: credential]**
