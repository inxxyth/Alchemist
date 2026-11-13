# Oracle brief — frozen execution plan (ALAN-1)

**Status:** FROZEN 2026-11-13. Source: oracle review of `PLAN.md` +
`REPO-CONTEXT-PACK.md`. **Corrected against the repository before freezing.**
**Executor rule:** follow this brief in order. Do not re-plan. If reality
diverges, return a DELTA (what was different, evidence, proposed fix) instead
of silently changing scope.

---

## 0. Corrections to the oracle (read before executing)

The oracle reasoned from the context pack, not the code. These are the deltas
that matter. Everything else in its answer stands.

| # | Oracle said | Reality | Correction |
|---|---|---|---|
| D1 | new table `alan_operational_memory` | Day 1 already creates `agent_memory` | Use `agent_memory`. **No new table.** |
| D2 | new table `alan_artifacts` | Day 1 creates `chat_artifacts` | Use `chat_artifacts`. **No new table.** |
| D3 | `alan/manifest.py`, `alan/artifacts.py` | Day 1 names are `alan/tool_manifest.py`, `alan/artifact_service.py` | Use the Day 1 names. |
| D4 | assumes `rejection_reason` may exist | `approval_actions` has no such column; reject stores only an audit detail | Add one additive column: `ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS rejection_reason TEXT`. A column, not a table. |
| D5 | artifact libs may already be present | `requirements.txt` has none; local env has only `python-docx` and `Pillow` | Day 1 adds `python-docx`, `python-pptx`, `openpyxl`, `reportlab`, `pypdf`. `Dockerfile` already installs `requirements.txt`. |
| D6 | new module `alan/data_health.py` | no such seam; attendance staging lives in `attendance_comms.py`, preflight in `approval_preflight.py` | Put the guard in those two files. No new module. |
| D7 | Arabic staff mode is ~1 day | `policy_pack` has no Arabic strings; full RTL across new views | Keep the move, raise effort to **M**, and scope to `/plugin` + `/chat` + clause captions, not every legacy page. |
| D8 | its 10-day sequence silently drops Teacher Studio, subagents, Calendar/Drive | plan Days 4–6 include them | Make the cut explicit in §3. Accepted: defer Teacher Studio and subagents to post-freeze. |
| D9 | some garbled phrases in the output | model glitch | Not adopted; no action. |

**Net table impact: zero new tables beyond the Day 1 schema.**

---

## 1. Decision

Adopt all ten moves, in the oracle's ranked order, with the corrections above
and one explicit cut (Teacher Studio / subagents / live Calendar+Drive OAuth).
The thesis being adopted:

> Alan's ceiling is not breadth. It is **closed-loop depth**: observe a human
> rejection or a failed outbox row, learn the constraint, and re-stage a better
> plan across systems — deterministically, offline.

---

## 2. The ten moves (ordered work items)

Each item lists: what, files, acceptance, effort, day.

### M1 — Closed-loop rejection & outbox reconciler
- **What:** On `REJECTED` or outbox `FAILED`/`dead_letter`, Alan wakes, records
  the constraint in `agent_memory`, re-runs the relevant tool, and stages
  Revision #2. Hard cap `max_replans = 2`, then `REFUSED: EXHAUSTED_ALTERNATIVES`.
- **Files:** `alan/reconciler.py` (new), `agent_memory` (Day 1), `main.py`
  reject path, `action_outbox.py`, `test_alan_reconciler.py`.
- **Acceptance:** reject a substitute with a note → within 3s the thread shows a
  memory chip, an excluded candidate, and a re-staged action. Works with
  `MSOE_LLM_EXTERNAL=off`. Second rejection terminates cleanly.
- **Effort:** S · **Day 3**

### M2 — 07:15 GST zero-prompt morning triage
- **What:** One consolidated read on `/plugin` launch: staff absences + cover,
  attendance escalations, clinic follow-ups due, curfew-queued messages, ROI.
  Three cards, each with a pre-staged batch approval.
- **Files:** `alan/morning_brief.py` (new), `attendance_comms.py`,
  `clinic_service.py`, `curfew_guard.py`, `roi_model.py`, `Plugin.tsx`.
- **Acceptance:** zero typing; first paint < 500ms on the seeded tenant; every
  number maps to a row; no LLM call required offline.
- **Effort:** S · **Day 5**

### M3 — Cross-silo welfare convergence
- **What:** Composite scan joining clinic visits, Friday/holiday absence
  pattern, grade drop and SEN profile. Replaces a punitive truancy notice with
  a safeguarding-intervention proposal and a non-punitive family message.
- **Files:** `alan/welfare.py` (new orchestrator), `clinic_service.py`,
  `attendance_comms.py`, `grading_engine.py`, `graph_fallback.py`,
  `policy_pack.py`, `test_alan_welfare.py`.
- **Acceptance:** seeded Student #104 (3 clinic visits + Friday pattern + Math
  drop) yields a policy-cited intervention, cancels the truancy template, and
  leaks no diagnosis or third-party name into the parent payload.
- **Threshold:** ≥2 clinic visits/14d AND ≥1 attendance flag AND grade delta
  ≤ −15%. Deterministic, no LLM.
- **Effort:** M · **Day 4**

### M4 — Deterministic inspector evidence pack
- **What:** Four templates (DOCX, XLSX, PPTX, PDF) filled from Postgres rows,
  never free-form prose. Footer carries `school_id`, clause IDs, graph path and
  audit event IDs.
- **Files:** `alan/artifact_service.py`, `templates/artifacts/*.md`,
  `chat_artifacts`, `evidence/alan/spike/`.
- **Acceptance:** four files render, reopen, and every number matches the source
  row; SHA-256 recorded; works offline.
- **Effort:** M · **Day 1 spike, Day 3 full**

### M5 — Bad-data-day circuit breaker
- **What:** Before staging cohort parent outreach, check homeroom registration
  completeness (<80% → refuse) and SIS sync age (>4h → refuse). Stage an
  internal nudge instead: `REFUSED: UPSTREAM_REGISTER_INCOMPLETE`.
- **Files:** `attendance_comms.py`, `approval_preflight.py`, `connectors/state`.
- **Acceptance:** a 0/28 Grade 9B register blocks that section only; other
  sections still process; blocker is visible in preflight and audited.
- **Effort:** S · **Day 6**

### M6 — Arabic-first staff mode
- **What:** EN / العربية toggle on `/plugin` and `/chat`, RTL layout, bilingual
  clause captions, Arabic intent routing. Outbound Arabic already exists.
- **Files:** `alan/bilingual.py` (new lookup), `policy_pack.py` (add `ar`
  titles), `Plugin.tsx`, `Chat.tsx`, `styles.css` (logical properties).
- **Acceptance:** full RTL walkthrough; clause captions shown in both languages;
  no layout break at 1280×800; English remains default.
- **Effort:** M · **Day 7**

### M7 — Timetable disruption repair (not generation)
- **What:** Repair a day/week of cover while protecting statutory MoE Arabic,
  Islamic and UAE Social Studies minutes. Never pull a statutory-subject teacher
  for general cover.
- **Files:** `alan/timetable.py`, `timetable_slots` (Day 1), `auth_gibbon.py`
  (`timetable.generate`, `timetable.self`), XLSX/PDF artifact.
- **Acceptance:** 3 absences → repaired grid; statutory minutes protected at
  100%; teacher sees read-only self view; non-leadership gets 403.
- **Effort:** M · **Day 6**

### M8 — Portal sinker co-sign card
- **What:** Surface `/api/v1/sinker/*` in `/chat` as a field-by-field readiness
  matrix. Refuse the export pack on snapshot drift.
- **Files:** `alan/sinker_copilot.py` (thin wrapper), `integrations/dom_sinker/`,
  `Plugin.tsx`.
- **Acceptance:** 12/12 verified on `adek_esis.html`; mutated fixture →
  `REFUSED: PORTAL_SCHEMA_MISMATCH`, selector named, audit row written.
- **Effort:** S · **Day 5**

### M9 — Sports clearance gate
- **What:** Team sheet generation is a safeguarding check, not sports CRUD.
  Block a student without return-to-play clearance or a valid consent token.
- **Files:** `alan/sports.py`, `sports_entries` (Day 1), `clinic_service.py`,
  `consent_tokens`.
- **Acceptance:** seeded squad blocks one clinic case and one missing consent;
  stages a consent ping; PDF sheet carries emergency notes.
- **Effort:** S · **Day 7**

### M10 — Family anti-fatigue shield
- **What:** Visual before/after: N raw alerts across siblings → 1 deduplicated,
  PII-scrubbed, curfew-held digest. Show the reduction ratio.
- **Files:** `family_inbox.py` (existing), `pii_guard.py`, `curfew_guard.py`,
  `Plugin.tsx`.
- **Acceptance:** 18 raw alerts → 1 digest; third-party name redacted in the
  preview; delivery timestamp shows 07:00 GST.
- **Effort:** S · **Day 8**

---

## 3. Cut list (accepted)

| Cut | Why | Replacement in the narrative |
|---|---|---|
| Live OAuth for M365 Calendar/Drive | Token refresh + tenant consent + network break the offline promise | `.ics` export, XLSX/DOCX/PDF packs, existing Graph Education connector |
| Master timetable generation | NP-hard; illegal schedule on stage | Disruption repair with statutory-minute protection |
| Streaming/full-duplex voice | Venue audio and socket state | Push-to-talk → deterministic transcript → staged proposal |
| Free-form LLM slide layout | Broken RTL, invented numbers | Four fixed regulation-grade templates |
| Sports CRUD / fixtures | Non-agentic | Clearance gate |
| **Teacher Studio + subagents (Days 4–6 of the plan)** | Duplicates artifact output; adds no agentic depth; competes with M3/M5 | **Post-freeze amendment.** Not before 20 Dec. |
| New routes inside `main.py` | 5,649 lines already | `alan/router.py` mounted with one `include_router` line |

---

## 4. Frozen 10-day sequence

Day 1 is the locked gate and includes the M4 spike.

| Day | Work | Gate |
|---|---|---|
| 1 | Schema (15 tables + `rejection_reason`), permissions, `alan/` skeletons, 4-format artifact spike, `/plugin` + `/chat` shell, connector/voice fixture spikes, tool manifest | four files open; plugin renders; baseline 179+14+45 green; no approval rows created |
| 2 | Chat spine + evidence contract: every answer carries citation pills (clause, graph path, row count) or `NO_EVIDENCE` | ungrounded question refuses; no write tool exists |
| 3 | M1 reconciler + M4 full artifacts | rejection → memory → re-stage in <3s; second rejection terminates |
| 4 | M3 welfare convergence | seeded case cites policy, cancels truancy, no PII leak |
| 5 | M2 morning brief + M8 sinker card | brief <500ms offline; drift → `REFUSED` |
| 6 | M5 data-health breaker + M7 timetable repair | 0/28 register blocks one section; statutory minutes 100% |
| 7 | M6 Arabic staff mode + M9 sports clearance + front-office view | RTL walkthrough; squad blocks two students; role isolation |
| 8 | M10 family shield + voice polish + connector replay safety | 18→1 digest; push-to-talk stages offline |
| 9 | Adversarial: cross-tenant body spoof, curfew bypass, batch force, medication override, Neo4j-down parity | `make test-full` green; zero high/medium findings |
| 10 | `make demo-alan` seed + runbook; rehearse 3 loops with Wi-Fi off | 20 Dec freeze tag |

**If a day's gate fails:** stop feature work, fix the gate, do not start the
next day. If Day 6 is red, cut M7 before M5.

---

## 5. The three signature loops (demo spine)

**Loop 1 — morning cover + rejection learning.**
Two staff absent → statutory check → internal ranking → principal rejects one
candidate with a reason → memory rule → re-rank excluding them → Revision #2
XLSX. *Proof: the diff between revisions and the memory chip.*

**Loop 2 — welfare convergence.**
Day-6 absence scan → data-health check passes → clinic visits + Friday pattern +
grade drop + SEN profile → safeguarding clause instead of truancy → Arabic
digest staged with redaction → held by curfew if after 20:00.

**Loop 3 — grading + portal verification.**
Moderation scan → anomaly in Section B → refuse publish → stage moderation →
human resolves → sinker verifies field-by-field → export pack refused on drift.

---

## 6. Guardrail checklist (apply to every move)

- [ ] No new `write` tool; effects are `read` or `propose`.
- [ ] No direct email/WhatsApp/portal send; `approval_id` mandatory.
- [ ] `school_id` from the authenticated caller, never the body.
- [ ] PII scrubbed before any preview or payload; no third-party names.
- [ ] Curfew checked at staging **and** preflight.
- [ ] Additive DDL only; no `DROP`.
- [ ] Works with `MSOE_LLM_EXTERNAL=off`.
- [ ] Audit decision + side effect; no provider payload in `audit_log`.
- [ ] Existing routes and the 362-test baseline stay green.

---

## 7. Oracle's open questions — answered from the repo

1. **Table names:** `chat_threads`, `chat_messages`, `chat_artifacts`,
   `chat_thread_reads`, `agent_memory`, `artifact_templates`, `agent_schedules`,
   `connector_accounts`, `connector_events`, `voice_sessions`,
   `timetable_slots`, `sports_houses`, `sports_categories`, `sports_events`,
   `sports_entries`.
2. **Artifact libs:** not in `requirements.txt`; only `python-docx` and `Pillow`
   are installed locally. Day 1 adds `python-pptx`, `openpyxl`, `reportlab`,
   `pypdf`.
3. **Rejection column:** absent. Add `rejection_reason TEXT` (additive).
4. **Timetable shape:** no period columns on `staff`/`leave_requests`. Use
   Day 1 `timetable_slots` rows; do not invent a JSONB schedule blob.
5. **Voice offline:** browser capture → backend endpoint → deterministic
   transcript fixture when offline. Yes.
6. **Permissions:** one additive `ROLE_PERMISSIONS` update for `chat`,
   `front_office`, `timetable.generate`, `timetable.self`, `sports`.
7. **Arabic policy strings:** none today. Add a `clause_id -> {en, ar}` lookup;
   do not machine-translate at runtime.
8. **Demo hardware:** founder decision. Default to the local laptop with
   `podman-compose`; treat hosted as unsupported until tested.

Still founder-owned: the 20 Dec cut decision if Day 6 slips, and whether
Teacher Studio is post-freeze or dropped entirely.

---

## 8. Execution protocol

1. Start with `/alan-kickoff`; Day 1 gate only.
2. One move per day, in the order above.
3. Commit at each gate; message names the move.
4. On divergence, write a DELTA block in `scratch/ORACLE-DELTA.md`:
   `move | expected | actual | evidence | proposed fix`, and stop.
5. No oracle round-trip for mechanical failures (missing lib, typo, flaky test);
   fix and continue. Round-trip only for scope or architecture contradictions.

The oracle is a planning instrument. This brief is the instruction. The
repository is the truth.
