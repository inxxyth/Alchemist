# Teacher Sector Spec — Primary Class Teacher (UAE Private School)

**Status:** APPROVED-DESIGN (Plan v2 approved by user) · **Date:** 2026-12-11
**Scope:** the primary class teacher in a UAE private school — one homeroom
class, morning register, class mark book, end-of-term publish, one daily
class update to parents. Nothing below weakens `AGENTS.md` non-negotiables:
approval-only writes, no direct send, `school_id` tenant isolation on every
read/write, PII scrub + 20:00–07:00 GST curfew on outbound messages, additive
DDL only, `MSOE_LLM_EXTERNAL=off` offline path intact, audited refusals that
still answer in plain English (`agent/refusal_text.py`).
**Non-goals:** secondary/subject-teacher workflows, AI auto-grading of free
text as the headline, evidence-pack/photo workflows, draft parent replies,
personal-channel messaging, SIS grade writeback (later step, §6), any new
approve endpoint, any LLM call carrying a student name.

Related decisions already locked elsewhere: `docs/RBAC-PLAN.md` (scopes,
dept marker done, SIS narrowing deferred — Phase B),
`docs/PROD-READINESS-PLAN.md` (curfew queue, PII choke, approved-send).

---

## 1. First principles

A primary teacher's scarcest currency is **minutes between lessons**. Every
feature below is judged by one test: does it give minutes back, or at least
not spend them?

**The 5 jobs:**

1. **Know the class today** — who is here, who is late, who needs following up.
2. **Record marks once** — type them in the teacher's own spreadsheet, never re-type them into a second system.
3. **Publish safely** — marks reach the record only after a second human has checked a sample.
4. **Small admin in 2 taps** — register, daily update, export: phone-first, no desktop-only screens.
5. **Safe parent comms** — one approved message on the school's official channel, never the teacher's own phone/account.

**Trust rules (non-negotiable, inherited from AGENTS.md):**

- AI never edits a mark. It may flag; a human decides (`grading_engine.review_answer`).
- AI never publishes. Publish is staged (`PUBLISH_GRADING_RESULT`) and executes only via `POST /api/v1/approvals/{action_id}/execute` (or the batch equivalent).
- AI never messages parents directly. Teacher selects bullets; Alan formats/schedules; dispatch is the existing approved WhatsApp/mail path only.
- **Maker ≠ checker:** the person who stages a publish cannot execute it. Enforced server-side, not by hoping roles differ (§4).
- **Teacher sees only own class.** `school_id` isolates schools today; class scoping isolates classes inside a school (§4). Until Step 0 ships, teachers must not be given the grading screens in production.
- Missing data is `NO_EVIDENCE`, never an invented mark, count, or clause.

---

## 2. Verified current state (checked in code, 2026-12-11)

| Claim | Evidence |
|---|---|
| CSV-only marks import; no `.xlsx` import | `grading_engine.import_csv()` + `POST /api/v1/grading/assessments/{id}/import/csv` in `main.py`. No xlsx marks parser anywhere (openpyxl is a dependency, used only by `alan/artifact_service.py`). |
| No class×student grid | `list_submissions()` is a flat list; `web/src/pages/Grading.tsx` is a 5-line `PrototypeProgress` stub. One submission at a time. |
| Single-answer review | `grading_engine.review_answer(school_id, submission_id, answer_id, …)` — one answer per call. |
| Single publish; generic batch exists but grading never uses it | `grading_engine.publish_submission()` stages one `PUBLISH_GRADING_RESULT` per submission; its payload carries no `batch_id`. `POST /api/v1/approvals/execute-batch` in `main.py` selects by `payload.batch_id` — grading never stamps one. |
| Two-step publish exists; **no maker≠checker** | `publish_submission()` stages via `approval_store.stage(…, created_by=actor)`; `execute_approval()` in `main.py` checks domain scope + `perm_version`, never `created_by` vs executing actor. Teacher role holds `grading:approve` (`test_rbac_matrix.py`), so self-approval is not blocked today. |
| No teacher register | Product writers of `attendance_logs` are SIS sync (`sis_adapter.py` upsert) and clinic (`clinic_service.py:apply_attendance_effect`). Seeds/tests write rows but are not product paths. No `source` column; one row per `(student_id, attendance_date)` (unique index in `schema.sql`). |
| Approvals have **no expiry** | `approval_actions` has `release_at` (curfew) and `execution_claimed_at` (15-min stale reclaim) — no `expires_at`. A staged proposal waits forever. |
| Teacher currently sees whole-school marks | Grading routes scope by `school_id` only. `dept_scope` exists as a session marker (`auth_gibbon.DEPT_SCOPED_ROLES = {"dept_head"}`, surfaced in `/me`) and is never read by any grading route. `test_rbac_matrix.py` asserts teacher `dept_scope is False`. |
| Photo plumbing exists; no upload endpoint | `response_media_ref` column + CSV `media_ref` ingest in `grading_engine.py`; zero `UploadFile` routes in `main.py`. |
| Export = JSON rows; no grade file download | `grade_integrity.audit_submission_batch()` and `grade_integrity.export_alef_teacher_plan()` (`csv_rows` list) return JSON. The only `FileResponse` in `main.py` serves the SPA index. `alan/artifact_service.render_xlsx()` exists for artifacts and is the renderer to reuse. |
| Gibbon has **no grade writeback** (narrow claim) | `integrations/gibbon/write.py` writes staff absence/coverage/messenger — no gradebook tables. Gibbon grade writeback would be new work (§6, later step). |
| Teacher **can** open the approval queue — claim that teachers are locked out is refuted | `test_rbac_matrix.py::test_pending_list_filters_to_approvable_domains` pins `listed("teacher") == {grading_id}`; teacher execute of a grading-domain action is pinned in the same file. Queue access is domain-filtered server-side (`list_pending_approvals` → `_filter_approval_records`). |

Two further facts that shape Step 0: `students` has **no class/homeroom
field** (only `grade_level` 1–12), and `timetable_slots.class_name` is free
text (`VARCHAR(64)`) with a `teacher_ref`. There is no reliable class source
in the schema today.

---

## 3. Step 0 — Unblockers (design first; no teacher-facing rollout before this)

### 3.1 Class scoping source

New additive table, managed by principal/front-office:

```
teacher_class_assignments(person_id, school_id, class_ref, scope_kind, created_at, updated_at)
-- scope_kind: 'class' (homeroom) | 'department' (...)
```

- **Default decision:** assignments are entered/handled by principal or
  front-office (they already own roster/attendance propose scopes). The table
  is the enforcement source for §3.2, not the timetable.
- **Seeding:** where SIS enrolment or timetable data is available, a
  provisioning script may pre-fill rows (timetable `teacher_ref` +
  `class_name` is the only current candidate). **Fallback, stated plainly:**
  `students` carries no class field, so SIS enrolment today cannot seed
  classes — only `grade_level`. Deriving "class" from grade level would widen
  every teacher to a whole grade; that is forbidden. Where seeding is
  impossible, front-office enters assignments by hand. A teacher with no
  assignment row sees an empty class and a plain-English refusal naming who
  can fix it (Rule 10) — never a whole-school fallback.
- `dept_head` = department scope: one `scope_kind='department'` row widens
  `class_ref` checks to the department's classes (the existing `dept_scope`
  marker becomes the session claim that activates this; marker alone grants
  nothing).

### 3.2 Enforcement points

Class check joins the existing `school_id` check at every grading surface:
list (`list_submissions`, `list_assessments`), detail (`get_submission`),
review (`review_answer`), publish staging (`publish_submission`), and
approval execute (grading re-check in `main.py`). Denial = 403/404 +
audit row, student names never echoed to a caller outside scope.

### 3.3 Maker ≠ checker

At publish execute (single and batch): executing actor ≠ `approval_actions.created_by`,
compared against the **authenticated** `person_id`, never the caller-supplied
`reviewer` string. Violation is a typed refusal with plain-English next step
("ask another approver"), audited. Applies to `PUBLISH_GRADING_RESULT` in the
pilot; generalising it to all domains is a separate decision.

### 3.4 Approval expiry (grading publish proposals)

Additive `expires_at` on `approval_actions`, set only for grading publish
proposals in the pilot: **7 days** from staging.

- Day-3 reminder to the pending approver (in-app queue badge; no parent-facing channel).
- On expiry: status leaves the pending queue, expiry is audited, teacher is notified in-app, submission returns to a re-stageable state (existing `on_approval_resolved` path).
- Re-send = teacher stages a fresh proposal. Expired rows never execute; `force` cannot resurrect them.

### 3.5 Queue access pinned

No change needed: teacher queue access is already correct and pinned by
`test_rbac_matrix.py` (pending-list domain filter, teacher grading execute).
Step 0 adds tests, not permissions: teacher in class A cannot list, open,
review, stage, or execute class B items; dept_head can across the department.

**Step 0 exit criteria:** zero whole-school visibility test (§9) green;
maker≠checker self-execute refused on single + batch; expired proposal
cannot execute and teacher is notified.

---

## 4. Step 1 — Morning register (phone, one tap per child)

**Flow:** Today screen → class list → tap each child once (default = present);
late/absent/excused are single-tap on the child. Submit once.

- Codes map to the existing `attendance_logs.status` check
  (`present|absent|late|excused`) — no new vocabulary. Excused requires no
  note in the pilot; a note field exists but is optional.
- **Idempotent per student + date + source.** Verified constraint: today the
  unique index is `(student_id, attendance_date)` with no `source` column.
  Step 1 adds `source` additively (`teacher_register` | `sis` | `clinic`) and
  keeps **one row per student per day** as the system of record: a teacher
  write updates that day's row and stamps its provenance; it never creates a
  second row beside an SIS/clinic row.
- **Conflict = flag, not overwrite.** If the teacher's mark disagrees with an
  existing SIS/clinic row for that day, the teacher's value is recorded as the
  submitted register, a discrepancy flag goes to front-office, and neither
  value silently destroys the other. Front-office resolves; resolution audited.
- **Edit window:** teacher may edit until the office lock (school-set time,
  default end of school day). After lock, edits become a front-office
  correction proposal — the register is the legal record once locked.
- Writes go through the approval-free read path? No — register submission is
  a teacher propose-scope write recorded with actor + timestamp per AGENTS.md
  audit rule; it is not a parent-facing send, so it does not use the approval
  outbox. (If a school's policy pack requires approval for register edits
  after lock, that is the §4 office-lock proposal path above.)

**Success measure:** used 5 mornings/week by the pilot teacher (§9).

---

## 5. Step 2 — Mark Book: END RE-TYPING (the headline; not AI)

The teacher's spreadsheet stays the teacher's. Alchemist's job is to ingest
it once, check it quietly, moderate a sample, and export it back in the shape
the SIS accepts — so marks are typed **exactly once**.

### 5.1 Import

- `.xlsx` upload added beside existing CSV: parser reuses `import_csv`'s
  grouping logic (rows grouped by student into submissions via
  `ingest_submission`). Wide format (students × columns) is the expected
  teacher file; the parser transposes it into the same internal shape.
- **Per-teacher saved column mapping:** keyed by `(person_id, file
  fingerprint)` — header names + column positions hashed. First upload walks
  a one-time mapping setup ("which column is student ID? which are marks?");
  later uploads of the same-shaped file skip setup. Mapping is teacher-local
  data, editable, never shared across teachers.
- Student matching reuses the existing rule (`student_id` or
  `source_student_id` in this school); unmatched rows are rejected with a
  line-level reason, never guessed.

### 5.2 Grid read-model (working copy only)

Class×student grid rendered over `grading_submissions` + `students` for the
teacher's assigned class only (§3.2). The grid is a **working copy**: the
teacher's file (and the SIS, once exported) remains the source of truth until
publish. After publish + export, the working copy expires (pilot default:
14 days, then only the published `grade_submissions` rows + audit remain).
No grid = no second place marks secretly live.

### 5.3 Quiet local checks

Computed locally, no model call required for any check in the pilot:

- **Missing:** empty cell where the mapping says a mark should be.
- **Duplicate:** same student+column twice in one file, or a re-upload that
  would double-ingest (idempotency keys already exist on ingest).
- **Outlier:** mark outside the column's plausible range / far from the
  column median for this class.

Each flag carries a one-line plain-English reason ("Amira — Maths column is
empty", "Omar — 112 in a 0–100 column"). Each teacher may suppress a check
type for themselves ("stop showing these") — suppression is per-teacher,
recorded, and never hides a publish blocker (missing marks still block).

### 5.4 Privacy: no student names to any LLM

Grid checks are local statistics. If a model call is ever added, it receives
`candidate_ref` only (the existing pseudonymous
`grading_engine.candidate_ref()` sha256 reference) — never a name, never a
free-text response tied to an identity. This document adopts the
ADEK-strict reading as the design assumption; confirming the actual consent
strictness is a pilot DPO check (§7).

### 5.5 Bulk moderation BY SAMPLING (anti rubber-stamp)

Publish is blocked until the sample is complete. The sample is:

- **all flagged rows** (every missing/dup/outlier the teacher did not suppress),
- plus a **random ≥20% of the remainder, minimum 5 students**,
- plus the **extreme values** in each column (highest/lowest per column).

A reviewer (not the uploading teacher where staffing allows; maker≠checker
still governs the final publish) records a **per-row decision** — accept /
correct / reject — reusing `review_answer` semantics extended to grid rows.
The moderation record stores who reviewed which rows, when, and the decision
per row. A single "approve all" click does not exist; the record must show
rows were actually opened. Sample completeness is measurable (§9) and is a
publish precondition enforced server-side, not a UI suggestion.

### 5.6 Two-key publish + export

1. Teacher stages publish (§3.3 maker≠checker, §3.4 expiry apply).
2. Checker executes via the approval queue; execution writes the published
   `grade_submissions` rows exactly as `grading_engine.apply_publish` does today.
3. **Export in SIS-ready format:** CSV and XLSX (via existing
   `alan/artifact_service.render_xlsx`, with a thin grade-shaped request
   builder — the artifact renderer is not a drop-in grade exporter today),
   produced by **inverting the teacher's saved column mapping**, so the file
   comes back in the shape it went in. This is the permanent exit path:
   **Excel export is always available; there is no lock-in.** A school can
   leave by taking the export.
4. **Gibbon grade writeback is a later step**, after the export roundtrip is
   proven with real files. Until then, Gibbon receives marks the way it
   receives them today: from the school, by file.

**Step 2 exit criteria:** timed Excel→export roundtrip with zero re-typing
(§9); sample-complete publish enforced; export re-opens in the teacher's
spreadsheet with matching totals.

---

## 6. Step 3 — Daily class update (compliance-shaped, deliberately small)

**One message type.** The teacher selects today's bullets (from a fixed,
school-approved list — e.g. homework set, trip reminder, class news items);
Alan formats and schedules; a human approves; dispatch uses the existing
approved WhatsApp/mail path (`SEND_PARENT_NOTIFICATION` family, curfew
queue-and-release, consent gate). Leader-visible audit: every daily update
is inspectable by school leadership after the fact.

Hard limits:

- School official channel only. No teacher personal WhatsApp/email, ever.
- Quiet hours inherited: nothing sends 20:00–07:00 GST; queued items release per `docs/PROD-READINESS-PLAN.md` G1.
- **No AI-drafted parent replies.** Alan does not compose answers to parents in the pilot; the teacher's selected bullets are the message.
- One message per class per day in the pilot (no per-student variants).
- PII scrub + consent checks at staging and execute, as today.

**Compliance framing — UNCONFIRMED items, pilot DPO checks.** Design assumes
the strictest reading until confirmed:

- Abu Dhabi parent-communication scope — **UNCONFIRMED** for this exact use.
- Dubai grace period / notice timing for parent messages — **UNCONFIRMED**.
- ADEK consent strictness for parent-channel messaging — **UNCONFIRMED**; design assumes strict opt-in on the official channel only.
- KHDA safeguarding framing for parent comms (who may send, on what channel, with what record) is the reason for the leader-visible audit and the no-personal-channel rule; the school's DPO confirms the current KHDA position at pilot start.

**Step 3 exit criteria:** DPO sign-off on the three UNCONFIRMED items recorded
in writing; one pilot week of daily updates with zero sends outside the
approved path (audit-verifiable).

---

## 7. Screens (task-shaped, phone-first)

| Screen | The one question it answers | Primary action | Phone-first notes |
|---|---|---|---|
| **Today** | "What do I need before first lesson?" | Open register (or see it's done) | One thumb-reach button; shows lock time and any discrepancy flags awaiting office. No charts. |
| **Register** | "Who is here right now?" | One tap per child, submit once | Big tap targets, offline-tolerant draft on device, works one-handed at the classroom door. |
| **My Mark Book** | "Are my marks in, checked, and exportable?" | Upload file / fix flagged cells | Upload + mapping setup on desktop is acceptable once; daily fixes must work on phone. Flags are a list, not a spreadsheet editor. |
| **Check & Sample** | "Has a second human actually checked the sample?" | Record per-row decision | Reviewer-friendly: one row per screen, accept/correct/reject, progress "7 of 12 sampled rows decided". No bulk-approve button. |
| **Published Record** | "What was published, when, and by whom?" | Download export (CSV/XLSX) | Read-only. Shows publish approval, moderation record reference, export button. This screen is the exit door (§5.6). |

Denied/empty states follow Rule 10: what could not be shown, why (no class
assignment / wrong class / expired proposal), and what to do next — in plain
English, never a blank screen.

---

## 8. Pilot measurement plan

**Cohort:** 1–2 real primary teachers, one class each, one school, minimum
two full weeks for Step 1 and one full mark-entry cycle for Step 2.

| Measure | Method | Not this |
|---|---|---|
| Excel → export roundtrip time, and **re-typing elimination** | Timed task: teacher uploads their real file, fixes flags, exports; count cells re-typed into any second system (target: 0). Totals in export vs source file compared cell-by-cell. | No "minutes saved" marketing claim — report the timed roundtrip and the re-type count only. |
| Flag precision | Dismissal rate per check type (missing/dup/outlier), logged from the suppression/dismiss actions. A check teachers dismiss >50% gets redesigned or dropped. | No accuracy claim without dismissal data. |
| Register adoption | Mornings used per week from `attendance_logs` provenance (`source=teacher_register`), by the pilot teacher. | — |
| Moderation completeness | % of sampled rows with a recorded per-row decision before publish; publish attempts blocked by incomplete sample (counted, should be >0 in week 1 — the gate working). | — |
| Visibility isolation | Zero whole-school visibility test (§3.5): scripted attempts to list/open/review/publish another class's data, each must 403/404 + audit. | — |

**Go / no-go per step:**

- **Step 0:** isolation test green + maker≠checker + expiry tests green → go. Any leak = no-go, fix before teachers touch the product.
- **Step 1:** register used ≥4 of 5 mornings in week 2, discrepancy flags resolved by office same-day → go. Teacher reverting to paper = no-go, interview before redesign.
- **Step 2:** roundtrip with zero re-typing on a real file; sample gate blocks an incomplete publish in test; export totals match source → go to Step 3. Flag dismissal >50% on all checks = no-go for that check type only.
- **Step 3:** DPO confirmation recorded for the three UNCONFIRMED items (§6) + one clean week → go. Any unapproved-path send = stop, audit, no-go.

---

## 9. Risks & open decisions

| # | Item | Position in this spec |
|---|---|---|
| 1 | Assignment seeding source | Front-office entry is the default; SIS enrolment cannot seed class today (`students` has no class field). Seeding script only where timetable `teacher_ref`+`class_name` is trustworthy. |
| 2 | `class_ref` vocabulary | SIS vs timetable free text will disagree ("Year 3B" vs "3B"). Open: adopt one canonical vocabulary owned by front-office; timetable strings are aliases at import, never silently merged. |
| 3 | Register one-row-per-day | Verified unique index `(student_id, attendance_date)`. `source` is provenance on the single row; widening uniqueness per-source is rejected (would fork the legal record). Office-lock time is school-set. |
| 4 | Approval expiry duration | 7 days + day-3 reminder is the pilot default for grading publish only. Open: school-configurable duration, and whether expiry later generalises beyond grading. |
| 5 | Export format per SIS | Gibbon CSV shape is the first target (unconfirmed against a live Gibbon gradebook import). Open: confirm column order/types with the school's Gibbon admin during pilot; other SIS shapes follow the same inverted-mapping mechanism. |
| 6 | Reviewer staffing for sampling | A one-teacher class still needs a checker who is not the maker. Open: dept_head as default checker pool; principal fallback. If no checker exists, publish waits — that is the design working, not a bug. |
| 7 | Vendor exit | Excel/CSV export is always available (§5.6); published rows already land in `grade_submissions`; moderation + approval audit is exportable JSON. Exit test: pilot teacher leaves with a usable file on day one, not at contract end. |
| 8 | `.xlsx` parser fidelity | Merged cells, formula cells, and multi-sheet files will break naive parsers. Pilot accepts single-sheet value-only files; rejected files must say why in plain English. |

---

## 10. Build order (after sign-off)

```
Step 0  class scoping + maker≠checker + approval expiry + isolation tests
  → Step 1  morning register (source column, discrepancy flag, office lock)
    → Step 2  Mark Book (.xlsx parser + saved mapping → grid working copy
              → quiet checks → sampling moderation → two-key publish
              → CSV/XLSX export via render_xlsx)
      → Step 3  daily class update (one message type, official channel only)
```

**Explicitly out of the pilot:** evidence-pack/photo upload work
(`response_media_ref` plumbing stays dormant), AI-drafted parent replies,
SIS/Gibbon grade writeback, generalising expiry or maker≠checker beyond
grading publish, and any report/audit surface beyond what the pilot measures
in §8. Each step ships behind the §8 go/no-go gate for that step; no step
starts on the strength of the previous step's promise.
