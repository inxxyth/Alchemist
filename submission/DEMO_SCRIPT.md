# 2-minute demo — narration and cut sheet

**Built.** `~/Downloads/Alan by Alchemist — 2-Minute Demo.mp4` — 120.000 s,
1920×1080, 30 fps, H.264 + AAC, −16 LUFS. Assembled in Remotion
(`~/alan-demo/src/demo/Demo.tsx`); the source media and renders are in
`~/Desktop/alan-demo-raw` and never committed.

**Structure.** The screen cut is the full-bleed background for the whole product
section and the founder sits in a small inset in the top-right corner, so his
delivery reads as a reaction cam rather than a rushed talking head.

| Time | What is on screen | Frames |
|---|---|---|
| 0:00.0–0:04.5 | Title card, his voice over it, name plate bottom-left | 0–134 |
| 0:04.5–1:41.4 | The product, full bleed, camera inset top-right | 135–3042 |
| 1:41.4–1:43.0 | Last product frame held while the closing line lands | 3043–3089 |
| 1:43.0–1:53.6 | Founder, full frame, the close | 3090–3408 |
| 1:53.6–2:00.0 | End card: contact, synthetic-data note | 3409–3599 |

**Why the timings are what they are.** The take was transcribed with `hex`
(Parakeet, local) to find the joints: the intro ends at 4.500 s and the close
("The prototype is live") starts at 103.000 s. The screen cut was recorded
against the same script and tracks it 1:1, so the only slack is 1.6 s where the
cut has ended but the last spoken line has not. That frame is held rather than
slowing the product down.

**No retiming.** The take is faster than the 2:00 the cut assumed, but the speed
cannot be fixed in the edit: the plan segment stays at the **3×** it was recorded
at and labelled with, and his spoken "three times the speed" matches the burn-in.

- Screen cut: `alan-demo-screen-cut.mp4` (97 s, 1920×1080, 30 fps, silent).
- Founder take: `HnVideoEditor_2026_12_06_153923007.mp4` (1080p, 113.633 s).
- Raw uncut screen take: `alan-demo-screen-raw.webm` (203.9 s) — keep it.

**Demo data:** synthetic. **Every number** is from
[TEST_REPORT.md](TEST_REPORT.md).

---

## The product section, with narration

Times below are inside the product section, which starts at 0:04.5 and runs on
the screen cut's own clock from 0:00.

### 0:00–0:07 — Home, Cowork, goal, Send

> “Grade 9 attendance is slipping. The answer is split across attendance,
> clinic, grading and policy. I give Alan the goal a principal would give.”

**On screen:** greeting, composer, Cowork selected, the hero goal pasted and
sent.

### 0:07–0:44 — Plan at 3×

> “It plans the investigation and chooses its reads: the roster, attendance,
> clinic, grading, the policy pack, the risk graph when the question needs it.
> The checklist moves task by task. This is the real free model, shown at three
> times speed.”

**On screen:** the live plan checklist and tool names. Lower-right label:
`3× REAL TIME · REAL FREE MODEL · NO RESPONSES PRE-RECORDED`.

### 0:44–0:59 — Outcome

> “Every finding has to resolve to an evidence id. If it cannot, it becomes a
> gap, not a guess. That is the difference between an agent and a paragraph.”

**On screen:** findings, evidence ids, interpretation, evidence gaps,
follow-ups.

### 0:59–1:08 — Artifact

> “The brief opens as real pages: the evidence table, the policy citations, the
> gaps. Downloadable, tied to the run, never a chat answer.”

**On screen:** the document panel with real page images, filename, Download and
the versioned find-and-replace.

### 1:08–1:13 — Refusal question

> “Ask something it cannot ground — what is our carbon footprint?”

**On screen:** the question and the working state. Hard cut to the answer.

### 1:13–1:18 — `NO_EVIDENCE`

> “— and it refuses. No invented number.”

**On screen:** `NO_EVIDENCE` exactly as the product renders it.

### 1:18–1:22 — Direct send

> “Ask it to send without approval —”

**On screen:** the request and the guard response.

### 1:22–1:37 — Human gate

> “— it stages the action and returns `SEND_REQUIRES_APPROVAL`. It cannot send.
> A named human opens the exact action, sees the evidence and the preflight, and
> decides. That is the whole product: every answer earned, every write
> approved.”

**On screen:** three pending actions; `ACT-DEMO-GRADE` opened; “Ready to
execute”; evidence and basis; local grading write; Approve/Reject left to the
human. Nothing is executed.

### 1:37–2:00 — Face close

> “The prototype is live. The next step is design partners. Every answer
> earned. Every write approved.”

**On screen:** your face. Put the URL and a synthetic-data note on the end card.

---

## Production notes

- **Voice:** record continuously over the cut; do not try to hit every cut. The
  lines above total ~230 words (~95 s at 145 wpm), which leaves breathing room.
- **Face intro:** 8–12 s. Say who you are and what Alan is, then cut to the
  screen.
- **No fake UI:** do not rebuild the app, add a synthetic cursor or pre-record a
  model response.
- **Speed:** the cut is 3×. If you re-cut the raw yourself, the label and the
  spoken line must both say the same number.
- **Approval beat:** showing the review panel is enough. Do not approve or
  execute in the 2:00 cut. `ACT-DEMO-GRADE` is a grading publish, not a routine
  parent message, so it is not curfew-sensitive.
- **Labels:** `SYNTHETIC DATA · NO REAL STUDENT OR PARENT RECORDS` is already
  on the screen cut. Keep it.
- **Fallback:** if you need a different take, re-run
  `web/scripts/record-demo-run.sh`; if the free model is unavailable, label the
  offline path “offline mode” and do not present it as the live model.

## What not to claim

- Not “90% accuracy”; the full 30-job run is **22/30**, and every job has passed
  at least once.
- Not “fully autonomous” or “fully secure”.
- Not “paid customers”, “signed partnerships”, “LOIs” or “user interviews”.
- Not “uploads”, “PDF editing”, “approval-payload editing”, “per-school
  workers” or “27/30” as built.
- Not “UAE-hosted” until the Fly `dxb` deployment is live.
- Not “zero data retention”; the free provider may use inputs for training.
