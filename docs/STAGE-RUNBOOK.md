# Stage runbook — Grand Final (one page)

Read this at the venue, not the repo. Everything below runs on the laptop,
offline, with the synthetic host. Nothing here needs the internet.

**The two rules on stage:** nothing leaves the system without a human
approval, and every claim maps to a record or the agent refuses.

---

## 0. Ten minutes before (do not skip)

```bash
make offline        # synthetic host, external inference OFF, stack up
curl -s http://127.0.0.1:8000/health | python3 -c \
  'import json,sys; o=json.load(sys.stdin)["offline"]; print(o["active"], o["label"], o["components"])'
# expect: True  100% offline (MSOE_LLM_EXTERNAL=off)  {'inference':'local','host':'synthetic','graph':...}'
```

Then open **<http://127.0.0.1:8000/app/>** and sign in with the demo service
key `demo-api-key-2026` (printed as `MSOE_API_KEYS` in `docker-compose.yml`).

Checklist:

- [ ] The Agent page shows the chip **`100% offline (MSOE_LLM_EXTERNAL=off)`**.
- [ ] `/health` says `"status": "healthy"` and `graph.backend` is
      `neo4j` or `python` (both fine).
- [ ] **Look at the clock.** The UAE quiet-hours gate holds routine parent
      messages **20:00–07:00 GST**. Outside that window the Approve beat
      executes the write; inside it, Approve is correctly refused
      (`409 APPROVAL_BLOCKED`, "held until 07:00 GST") and the approval stays
      pending. The plan, refusal and portal beats are **not** gated.
- [ ] Do the full click-through once. Do **not** run `make coldstart` now:
      it deliberately stops the stack for ~30 s (it is a measurement, not a
      warm-up).

Warm restart if anything looks stale: `make demo-fast` (keeps the data,
seconds, not ~30 s).

---

## 1. The exact goal strings (copy-paste; do not improvise)

| Beat | Page | Goal |
|---|---|---|
| Hero trace | Agent | `Why did Grade 7 attendance drop this term, and what should we do?` |
| Refusal | Agent | `What is our carbon footprint?` |
| Portal + drift | Portal sinker | `Fill the ADEK eSIS attendance excusal form in the portal for the top Grade 7 case.` |

---

## 2. The four beats

**Beat 1 — plan and tool trace (≈0.1–0.3 s).** Agent → hero goal → **Run**.
Expect `AWAITING_HUMAN`, `[PLAN]`, `[ACT]` lines (`attendance.classify`,
`policy.lookup`, `graph.evidence`, `notification.draft`), `[PROPOSE]
notification → #ACT-xxxxx`, and the measured elapsed value under 300 ms.
`22 of 22` style invariants are on the panel: **Unapproved writes: 0**,
`outbox_id: None`.

**Beat 2 — ungrounded goal refuses before any tool runs.** Agent → carbon
goal → **Run**. Expect the refusal banner `REFUSED / NO_EVIDENCE` and **no**
`[ACT]` line. Say the line: *"It refuses rather than invent a number."*

**Beat 3 — the human gate.** On the hero run, click the approval link
(`#ACT-xxxxx`). The Approval inbox scrolls to and expands that action.
Read the Preflight checks, then **Approve**:

- outside 20:00–07:00 GST → `Write executed.` and the audit shows
  `approval_decision/APPROVED` **and** `side_effect/EXECUTED`;
- inside the window → the enforced hold: `Routine parent message held until
  07:00 GST`, the approval stays `PENDING_HUMAN_APPROVAL`, and no side
  effect exists. Do **not** tick "Force execution" on stage — that is an
  operator override, not the demo.

**Beat 4 — split-screen portal + drift + recovery.** Portal sinker → portal
goal → **Run portal goal**. Left: the real staged approval, 6/6 fields,
`save_clicked FALSE`. Right: the reviewed ADEK eSIS mock form filling field
by field; **Save is disabled**. Then:

1. Approve that action (Approvals page, same as Beat 3) and press
   **Load approval** on the sinker page.
2. **Portal drift (demo)** → `Drift: field removed upstream`. The form shows
   the unresolved field (`minutes_present`); Save stays disabled.
3. **Attempt execution against this snapshot** → `409 DOM_PARITY_MISMATCH —
   field 'minutes_present' not found … save_clicked: FALSE`, FAILED outbox
   row, `side_effect/FAILED` audit entry.
4. **Portal drift (demo)** → `No drift (reviewed snapshot)` →
   **Attempt execution** again → `VERIFIED` read-back, `save_clicked:
   FALSE`, exactly one SUCCEEDED outbox row.

Say the line: *"Same approved data, different portal DOM — it refuses, then
recovers when the portal is restored. It never saved."*

---

## 3. If X fails

| Symptom | Do this |
|---|---|
| Chip says `Online — …` instead of `100% offline` | `make offline` (recreates the API with `MSOE_LLM_EXTERNAL=off`), re-check `/health`. |
| Neo4j is down / `graph.backend: python` | Nothing. The Python/SQL fallback serves the same 4-hop paths. Do not restart mid-beat. |
| "held until 07:00 GST" on Approve | It is the quiet-hours gate, not a bug. Use Beat 4 (not gated) or run the approval beat after 07:00; do not use Force. |
| Approval was already executed (re-run) | Approving again is idempotent; stage a fresh hero run for a fresh `#ACT-xxxxx`. |
| "No portal approval staged for this goal." | The goal text was edited, or the run refused (no Grade 7 absence in the data). Use the exact string above. |
| SPA blank or old build | `make web` (the API serves `web/dist` read-only), then hard-refresh. |
| API unhealthy after a code change | `podman build -t msoe-api:latest . && podman rm -f msoe_api && make demo-fast`. |
| Port already in use (8000/5432/7474/7687/8025) | `podman ps`, stop the conflicting container; `make demo-fast`. |
| Approval page still loading thousands of rows | Filter by the `#ACT` link from the run, never by scrolling. |

---

## 4. Reset between rehearsals

- **Normal reset:** run a fresh goal. Each run stages a new `#ACT-xxxxx`;
  old pending approvals are inert. `make demo-fast` restarts the stack in
  seconds and keeps the data.
- **Do not** run `podman compose down -v` on stage: it deletes the demo
  volume and `make demo-fast` does not re-seed it.
- **Do not** run `seed_sis.py`: it drops and rebuilds tables.

---

## 5. Numbers you may quote (and where they come from)

| Claim | Provenance |
|---|---|
| 20 cold-start agent requests: min 52.9 ms, median 56.7 ms, max 81.7 ms, 0 LLM calls | `evidence/g7/coldstart.json` (2026-11-10) |
| Stack boot from stopped: 26.6 s (reported separately; start before you present) | same file, `stack_start.ready_ms` |
| Hero run measured 188 ms in the browser | `evidence/g7/agent-curfew-blocked.json` (`measured_elapsed_ms`); E2E gate is <300 ms |
| Portal drift → `409 DOM_PARITY_MISMATCH`, recovery → `VERIFIED`, `save_clicked: false` | `evidence/g7/sinker-result.json`, `sinker-drift.png` |
| `make test` → 225 tests green offline; `make test-full` → 240 | `IMPLEMENTATION-LEDGER.md`, this runbook |
| Offline mode is derived, not asserted: no egress with trapped transports | `test_offline_mode.py`, `/health.offline` |

Never quote a number you did not measure. If asked for one you do not have,
say "I don't have that measurement" — that is the same rule the agent follows.


## Clinic demo (CLINIC-1)

```bash
make demo-fast
make clinic-seed
make e2e-clinic
```

The seed is synthetic (`CLINIC-DEMO-*`). Open `/app/clinic`. The trust beat is
medication refusal without consent, followed by a signed consent and the real
approval path.

Expected flow:

1. `CLINIC-DEMO-003` + paracetamol → visible `REFUSED / NO_CONSENT`; zero
   approval rows and zero outbox rows for that episode.
2. `CLINIC-DEMO-002` (valid seeded consent) + paracetamol → approval staged;
   approve it → MAR row `ADMINISTERED`.
3. Stage `medical_excused` → approve → `attendance_logs.status = 'excused'`.
4. Stage the parent message (urgent episode) → approve → outbox success and a
   `family_inbox` event with `source_app = clinic`.
5. Close the episode → `CLOSED` with a 64-character `episode_hash`; build the
   evidence pack → 64-character `pack_hash`.
6. Patterns panel shows repeat visits, possible outbreak, safeguarding review,
   incomplete episode and overdue follow-up.

Evidence: `evidence/clinic/clinic-result.json` (real approval ids, hashes,
pattern counts), `clinic.png`, `clinic-refusal.png`.


## Grading demo (GRADING-1)

```bash
make demo-fast
make grading-seed
make e2e-grading
```

The seed is synthetic (`GRADING-DEMO-*`). Open `/app/grading`. The trust beat is
that a low-confidence essay and an untranscribed scan are **not** given a raw
published mark: they enter the moderation queue, and publication only happens
through the real approval inbox.

Expected flow:

1. Select **IGCSE Physics — Forces**; show the five questions, boundaries and
   normalised rubric.
2. Grade the exact submission in the UI → deterministic MCQ/numeric/short
   answer evidence at 100% confidence.
3. Open the low-confidence essay → rubric evidence, confidence below 0.80,
   `LOW_CONFIDENCE` / `DETERMINISTIC_FALLBACK`.
4. Open the scan → `SCAN_TRIAGE_MANUAL` / `NO_TRANSCRIPT`, score `—`.
5. Moderate the essay answers with a reason → totals recalculate.
6. Stage publish → a `PUBLISH_GRADING_RESULT` approval; approve it → one
   `grade_submissions` row with `source_system='alchemist_grading'`.
7. Analytics shows score distribution, question difficulty, review rate and
   rubric gaps. The agent can explain the queue but cannot write a grade.

Measured run (2026-11-12, `MSOE_LLM_EXTERNAL=off`):
assessment `404`, submissions `448–452`, low-confidence essay `451`, scan
`452`, approval `ACT-11261`, gradebook row `97`, source `alchemist_grading`,
analytics `NEEDS_REVIEW 4 / PUBLISHED 1`.

Evidence: `evidence/grading/grading-result.json`, `grading-exact-evidence.png`,
`grading-queue.png`, `grading-essay-review.png`, `grading-scan-queue.png`,
`grading-publish-staged.png`, `grading-analytics.png`.

---

## Alan Day 24 demo (synthetic seed + 20 golden prompts)

The Alan-specific 20-minute path lives in
[`docs/alan-demo-runbook.md`](alan-demo-runbook.md). It covers:

```bash
make demo-fast
make alan-seed          # synthetic, idempotent, tenant-scoped
make alan-golden        # 20 prompts -> evidence/alan/day24-golden-prompts.json
make e2e-alan           # full ALAN browser set + first-paint proof
```

Use it for the plugin/chat/Arabic/voice beats. The four beats above remain the
stage runbook for the Agent, refusal, approval and portal demonstrations.
