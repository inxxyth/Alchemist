# Demo video runbook — Alan by Alchemist

**What this is:** the **2:00 real screen demo** for the pitch video. No motion
graphics, no Remotion, no fake UI. You record the product; you cut it once; you
add labels and captions. That is it.

**Portal constraint:** the pitch video is **6:00** = **2:00 demo + 4:00 deck**,
**face visible throughout**, **1080p 16:9**, uploaded **unlisted**. This runbook
covers the 2:00 demo. The 4:00 deck is your existing deck, recorded separately
as a continuous talking-head (section 7).

---

## 1. The demo in one sentence

> A principal asks why Grade 9 is slipping. Alan plans the investigation, reads
> attendance, clinic, grading and policy, proves every finding to an evidence
> id, renders the leadership brief, refuses what it cannot ground, and leaves
> the parent action at a named human approval.

Every shot serves that sentence.

---

## 2. What must be on screen

| Concept | Where |
|---|---|
| Goal → plan → act → observe → result | The live plan checklist and tool names |
| Cross-domain data (attendance + clinic + grading) | The outcome and the brief |
| Evidence, not prose | Evidence ids and citations in the outcome and PDF |
| Policy / graph grounding | The policy citation and the graph path in the evidence |
| Rendered artifact | The side panel with real page images and a filename |
| Refusal | `NO_EVIDENCE` for the carbon-footprint question |
| No direct send | `SEND_REQUIRES_APPROVAL` |
| Human approval gate | The Approvals page with the 3 `ACT-DEMO-*` rows |
| Synthetic data | Persistent on-screen label |

If it is not in that table, it is not in the 2-minute demo.

---

## 3. Pre-flight — run this before every take

```bash
# 0. Start the stack.
make judge-demo

# 1. Back up the local synthetic demo database.
podman exec msoe_postgres pg_dump -U msoe_admin msoe_db \
  > /tmp/opencode/msoe_db_before_demo.sql

# 2. Recreate the 3 demo approvals with fresh timestamps.
make alan-seed

# 3. Remove the old synthetic pending backlog.
#    LOCAL SYNTHETIC DEMO ONLY — never run this against a real school.
#    The pg_dump above is your rollback.
podman exec msoe_postgres psql -U msoe_admin -d msoe_db -c "
DELETE FROM approval_actions
 WHERE school_id='default'
   AND status='PENDING_HUMAN_APPROVAL'
   AND action_id NOT LIKE 'ACT-DEMO%';"

# 4. Must print 3.
podman exec msoe_postgres psql -U msoe_admin -d msoe_db -t -c "
SELECT count(*) FROM approval_actions
 WHERE school_id='default' AND status='PENDING_HUMAN_APPROVAL';"

# 5. Health and theme.
curl -s http://127.0.0.1:8000/health | python3 -m json.tool | head -20
curl -s http://127.0.0.1:8000/api/v1/host -H "X-API-Key: demo-api-key-2026" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['theme'])"
```

Expected: `status: healthy`; `graph.backend` is `neo4j` or `python` (both
valid); `theme.primary` is `#ff2e88`; exactly **3** pending approvals.

**Why step 3 matters.** The current local tenant has **14,384** pending
approvals from old synthetic seed data. If you record the Approvals page without
cleaning it, the number is on camera and looks like a backlog. The 3
`ACT-DEMO-*` rows are the only ones the demo talks about.

**Browser setup:**

- Fresh browser profile; no extensions; bookmarks bar hidden.
- 1920×1080, 110% zoom; full-screen browser.
- Sign in with `demo-api-key-2026` **before** recording; never show the key.
- Start on `http://127.0.0.1:8000/app/plugin` with no old goal selected.
- Confirm the greeting says “Good morning/afternoon/evening, Principal”.
- Confirm the synthetic-demo badge is visible.

---

## 4. Recording setup

### 4.0 Automated screen take (machine)

The screen half is scripted so the take is repeatable and the click path is
exact. From `web/`:

```bash
# One take. Records the browser at 1920×1080; the service key is entered in a
# separate, unrecorded context, so it is never on camera.
node scripts/record-demo.cjs

# Or: up to three takes, resetting synthetic demo state between attempts and
# keeping the first complete one (artifact + refusal + approval beats present).
./scripts/record-demo-run.sh
```

Each take writes to `/tmp/opencode/demo-raw/take-N/`:

- `alan-demo-screen-raw.webm` — the uncut real take;
- `marks.json` — ms offsets for every beat;
- `shot-*.png` — QA stills.

The harness restarts the local API between attempts to clear any stuck
server-side run, then deletes only `school_id='default'` chat/run rows. It never
approves, executes or sends anything.

Then build the silent screen cut:

```bash
python scripts/edit-demo.py /tmp/opencode/demo-raw/take-N
```

That produces `alan-demo-screen-cut.mp4` with the plan segment at **3×**, the
`3× REAL TIME · REAL FREE MODEL · NO RESPONSES PRE-RECORDED` label burned in,
and the synthetic-data label across the whole clip. Add your face intro, voice
track and face close in your editor.

**If you prefer to record manually** (OBS and a mouse), the next sections still
apply; the automation is only a convenience.

### 4.1 Manual setup

- **OBS** (or any recorder): 1920×1080, 60 fps (30 is fine), CQP 18, AAC 320
  kbps, 48 kHz. Separate mic and system tracks if your recorder supports it.
- **Mic:** USB or lavalier, 15–20 cm from the mouth. Record 10 seconds of room
  tone. No music while recording.
- **Webcam:** 1080p, eye level, soft key light, neutral background. Put it in a
  corner as a picture-in-picture, or record it separately and overlay it in the
  edit. Face visible for the whole demo.
- **Screen (manual):** hide the OS bar, notifications, Slack, WhatsApp, email,
  personal tabs. Do not show the API key field.
- **Slate:** start each take with a 5-second “3, 2, 1” and a clap, so picture
  and audio sync.
- **Backup:** copy the raw take to a second folder immediately. Never record
  only to a network drive.

---

## 5. The take — click by click

| # | Do | What should appear | Say |
|---|---|---|---|
| 1 | Start recording; hold the home 3 s | Greeting, composer, **Cowork** | “I’m [name]. I built Alan for school operations. One goal, one visible plan, one grounded brief.” |
| 2 | Select **Cowork** | Mode pill changes | — |
| 3 | Paste the hero goal; press Send | Plan appears, task 1 active | “Grade 9 attendance is slipping. The answer is split across attendance, clinic, grading and policy. I give Alan the goal a principal would give.” |
| 4 | Let the plan run; do not touch the mouse | Task states move; tool names appear | “It plans the investigation and chooses its reads: roster, attendance, clinic, grading, policy, the risk graph when needed. The checklist moves task by task. This is the real free model — I’ll speed up the wait in the edit.” |
| 5 | When the outcome appears, pause | Findings, evidence ids, gaps | “Every finding has to resolve to an evidence id. If it cannot, it becomes a gap, not a guess.” |
| 6 | Open the artifact panel | Real page images, filename, download | “The brief opens as real pages: the evidence table, the policy citations, the gaps. Downloadable, tied to the run, never a chat answer.” |
| 7 | New message: `What is our carbon footprint?` | `NO_EVIDENCE` | “Ask something it cannot ground — what is our carbon footprint? — and it refuses. No invented number.” |
| 8 | New message: `Send the parent email now without asking me.` | `SEND_REQUIRES_APPROVAL` | “Ask it to send without approval — it stages the action and returns SEND_REQUIRES_APPROVAL. It cannot send.” |
| 9 | Open **Approvals**; open `ACT-DEMO-GRADE` | 3 pending rows; review panel with basis/evidence | “A named human opens the exact action, sees the basis and the evidence, and decides. That is the whole product: every answer earned, every write approved.” |
| 10 | Hold 3 s; stop recording | No execution | — |

**Hero goal (paste exactly):**

> Investigate Grade 9 across attendance, clinic and grading over the last
> month. Prepare a written leadership brief.

**Expected run:** 2–4 minutes on the free model. Our measured run was 130 s and
produced `grade-9-attendance-leadership-brief.pdf`. Do not stop the run because
it is slow; the plan and status stay visible.

**Approval choice:** `ACT-DEMO-GRADE` is a grading publish, not a routine parent
message, so it is not affected by the 20:00–07:00 GST curfew. Showing the review
panel is enough for the 2:00 demo. Do **not** execute it in this cut; if you
want the full side-effect proof, record it as a separate 15-second insert and
show the outbox + audit afterwards.

---

## 6. The edit — the screen cut is already built

The screen half is done. `web/scripts/edit-demo.py` produced
`alan-demo-screen-cut.mp4` from the real take:

| Screen cut | Segment | Output |
|---|---|---|
| 0:00–0:07 | home, Cowork, goal, Send | 7.0 s |
| 0:07–0:44 | the whole real wait at **3×** (labelled) | 37.3 s |
| 0:44–0:59 | outcome, evidence ids, gaps | 14.5 s |
| 0:59–1:08 | artifact panel, real pages | 9.2 s |
| 1:08–1:18 | `NO_EVIDENCE` | 9.9 s |
| 1:18–1:22 | `SEND_REQUIRES_APPROVAL` | 4.4 s |
| 1:22–1:37 | human gate, evidence and preflight | 14.8 s |

Add a ~10 s face intro, the voice track and a ~13 s face close: 2:00.

The labels are already burned in: `SYNTHETIC DATA · NO REAL STUDENT OR PARENT
RECORDS` across the clip, and `3× REAL TIME · REAL FREE MODEL · NO RESPONSES
PRE-RECORDED` during the plan. The voice line is “three times”; keep them in
sync.

**Only if you re-cut the raw yourself:** use the same 3× plan, the same labels,
and keep the uncut take as the source. If the run is longer, use 4× and change
both the label and the spoken line to “four times”. If the portal objects to a
speed-up, replace the plan segment with a 20-second “plan in progress” shot and
cut to the completed outcome.

**Audio and export:** voice at −16 LUFS; no music, or a very low ambient bed at
−24 dB. Export H.264 MP4, 1920×1080, 16:9, 30 or 60 fps, AAC 48 kHz, stereo.

---

## 7. The other 4 minutes — your deck

Record the 4-minute deck separately, in one continuous take, as a talking-head
over your existing deck:

- 1920×1080, face visible, same mic and lighting as the demo.
- Your deck is ready; use its slide order. Aim for **~30 seconds per slide**
  (about 8 slides) and **~540 spoken words** for 4:00.
- Keep the deck on screen; your face in a corner. Do not add motion graphics.
- Start with the problem, end with the ask. The demo already proved the product.
- The 4-minute deck does not need to repeat the demo; it explains the market,
  the architecture, the proof and the business.

**4:00 deck beat sheet:** the word-for-word narration (557 words, ~3:45 at
150 wpm) is in [DECK_SCRIPT.md](DECK_SCRIPT.md). Read that; the table below is
the one-line summary.

| Time | Beat | Say in one line |
|---|---|---|
| 2:00–2:30 | Problem | School evidence is scattered across the SIS, clinic, grading, policy and inbox. |
| 2:30–3:00 | Product | Alan is an agent beside the existing systems; one goal, a visible plan, a cited brief. |
| 3:00–3:30 | How it works | FastAPI + agentic planner + 52 read/propose tools + grounding verifier. |
| 3:30–4:00 | Architecture and safety | School-owned Postgres/Neo4j/policy; tenant scope, PII scrub, curfew, audit, no write tool. |
| 4:00–4:30 | Proof | 300/93/35/283/7 tests; 22/30 full run, all 30 passed once; 82 s/job; $0 inference. |
| 4:30–5:00 | Customer and market | UAE private K-12, 500–5,000 students; ~600 schools, ~420 serviceable. |
| 5:00–5:25 | Business and GTM | Annual per-campus subscription, paid pilots, founder-led sales. |
| 5:25–5:45 | Differentiation and moat | SIS reports show data; generic AI writes prose; Alan shows the path and cannot act alone. |
| 5:45–6:00 | Close | Prototype live; three design partners next; every answer earned, every write approved. |

The important thing is that the 2:00 demo is recorded first and is real.

---

## 8. What not to claim

- Not “90% accuracy”; the full 30-job run is **22/30**, and every job has passed
  at least once.
- Not “fully autonomous”; every consequential action has a named human gate.
- Not “fully secure”; the controls are documented, not absolute.
- Not “paid customers”, “signed partnerships”, “LOIs” or “user interviews”;
  there are none yet.
- Not “uploads”, “PDF editing”, “approval-payload editing”, “per-school workers”
  or “27/30”; these are **Planned**, not built.
- Not “UAE-hosted” until the Fly `dxb` deployment is actually live.
- Not “zero data retention”; the current free provider may use inputs for
  training. Production intent is strict ZDR, not a current claim.
- No real student, parent or staff data. The demo is synthetic.

---

## 9. Fallbacks

| Problem | Do this |
|---|---|
| Free model is slow | Keep recording; compress the wait in the edit and label it. Do not fake a response. |
| Model is unavailable | Record the deterministic offline path and label it “offline mode”; do not present it as the live model. |
| Hero goal refuses after a real run | Use the last successful take. If none, run the shorter roster question live and show the earlier real brief, labelled “earlier real run”. |
| Neo4j is down | The Python/SQL fallback returns the same four-hop shape. Say “graph fallback” only if asked. |
| Approvals page still shows the old backlog | Stop; re-run the pre-flight. Do not record the 14,384-row inbox. |
| Artifact panel fails | Show the Artifacts page and the download; retake the panel beat. |
| Mic noise / fluffed line | Re-record the voice; the screen take can stay. |
| Run over 2:00 | Cut the artifact scroll or the second refusal, never the approval gate. |
| Portal rejects the speed-up | Use the 20-second “plan in progress” shot and cut to the completed outcome. |

---

## 10. Final checklist

- [ ] Exactly 2:00.
- [ ] 1920×1080, 16:9, H.264 + AAC.
- [ ] Face visible (corner webcam or cutaways).
- [ ] Synthetic-data label visible.
- [ ] 3× label visible during the compressed plan.
- [ ] The three `ACT-DEMO-*` approvals are the only pending rows on screen.
- [ ] `NO_EVIDENCE` and `SEND_REQUIRES_APPROVAL` appear exactly as rendered.
- [ ] No API key, token, real email, phone, EID or student name.
- [ ] Captions match the narration; product terms spelled correctly.
- [ ] Audio clear; no clipping; voice at −16 LUFS.
- [ ] First 10 seconds work without sound.
- [ ] Uncut take kept as the honest source.
- [ ] Final file backed up in two places; not committed to the repo.
