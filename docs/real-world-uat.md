# Real-World UAT — Alchemist in a School Environment

Operational testing for Alchemist (MSOE) in a real school: real data paths,
real humans, real portal constraints — without risking production.

This is not a replacement for `pytest` or `validate_policy_pack.py`. Code
tests prove the logic; this runbook proves the operation.

## Companion docs

- `docs/planning/uae-edtech-gap-analysis-and-execution-plan.md` — the 6-play plan
  (Epics 0-6) this UAT validates
- `RUNBOOK.md` — stack startup, bridge, and the 4 institutional services
- `docs/first-run.md` — clean-machine bring-up and demo credentials
- `docs/security.md` — data residency, PII, and retention posture

---

## 0. Mental model (read before touching anything)

The four services **never read Gibbon directly**. They read MSOE's own
canonical store. Gibbon (or any SIS) is a *source system* pushed in through a
bridge. Every mutating action is gated by `ApprovalStore` +
`ActionOutbox` and only executes once a human approves it
(`PENDING_HUMAN_APPROVAL`).

A passing UAT is therefore not "the endpoint returned 200". It is:

> The right human saw the right staged action, with the right cited
> evidence, inside the right window, and nothing else escaped.

```
Gibbon / Orison / iSAMS / csv_drop     MSOE backend (FastAPI :8000)
   source systems  ──connector──▶  Postgres :5432  ──▶  4 services
                                           │
                                           └──▶ Neo4j :7687 (graph grounding)
                                           │
Registrar / Teacher  ──approves──▶  Approvals queue ──ActionOutbox──▶  sink
        (WhatsApp / SPA / sinker)        PENDING_HUMAN_APPROVAL       eSIS / PASS / Gibbon / email
```

---

## 1. Environment tiers & promotion gates

Never test in production. Three tiers, in order:

| Tier | What it is | What you may do there |
| --- | --- | --- |
| **Lab** | `podman compose` stack from `docker-compose.yml` (`msoe_postgres`, `msoe_neo4j`, `msoe_api`, `msoe_sync`, `gibbon_db`, `gibbon_app`, `mailhog`) | Smoke tests, script rehearsals, synthetic data only |
| **Staging** | Same images, anonymized dump of one real school's export, encrypted at rest | Headmaster demos, timed UAT scripts (§5), load replay |
| **Shadow (read-only prod)** | Production image, `MSOE_LLM_EXTERNAL=off`, all writes staged, nothing auto-applies | Real roster/attendance ingest, real WhatsApp classification, zero write-back until signed off |

### Promotion gates (all must pass before moving up)

- [ ] **G0 Policy gate:** `python validate_policy_pack.py policy_vault/` → exit 0, `0 violations, 0 warnings`
- [ ] **G1 Code gate:** full pytest suite (§3) green with `MSOE_LLM_EXTERNAL=off`
- [ ] **G2 Soak gate:** 7 consecutive days in the current tier with zero unapproved writes in `audit_log` and zero sinker `FAILED` without a human-readable reason
- [ ] **G3 Sign-off:** Registrar + one Senior Teacher sign the pilot exit checklist (§8); evidence bundle archived under `evidence/uat/<date>/`

Promotion moves one tier at a time. A single gate failure sends you back
to Lab — no partial promotion.

---

## 2. Realistic data, quarantined

1. Take a **frozen export** from one campus (CSV or API dump) — Orison
   (`AdmissionNo, EmiratesIDNo, StudName, ClassSec, FeeBalance`), CampusCare,
   Taaleem (`PupilID, EIDNumber, YearGroup`), or Alef
   (`AlefStudentID, MoE_ID, LessonScore, Attempts`). Header maps live in
   `connectors/csv_drop/field_maps.py`.
2. **Anonymize before staging:**
   - Hash `EmiratesID` / `784-...` numbers; pseudonymize student names but keep
     sibling links so `family_id` (derived from `school_id + parent_phone`
     digits in `schema.sql`) can be verified.
   - Replace parent phones with test numbers provisioned for the school.
   - Keep `preferred_language` (`en|ar|fr|hi|ur`) distribution realistic.
3. Load via the connector, then verify canonicalization in Postgres — not in
   the connector logs:
   - `students` count matches source unique count; `attendance_logs` covers
     the frozen date range; `sen_profiles.attendance_exempt` set for SEN cohort.
   - Re-run the same connector: `connector_state` watermark must make it a
     no-op (idempotent, `dedup_hash` in `family_notifications`).
4. Record the snapshot hash in the evidence bundle. Every later step in §5
   runs against this exact snapshot.

**Never** run raw student PII through test WhatsApp numbers or unencrypted
media, and never email a real export to a personal inbox.

---

## 3. Code gate (run first, every time)

The `Makefile` `test` target is a subset. Use the plan's master gate:

```bash
export MSOE_API_KEYS=default:demo-api-key-2026   # un-ignores test_fixes.py
export MSOE_LLM_EXTERNAL=off                     # deterministic; no outbound LLM
export MSOE_MODEL_FAST=deepseek/deepseek-v4.1-flash-1017

python validate_policy_pack.py policy_vault/
python -m pytest \
  test_model_router.py test_inclusion_assistant.py test_whatsapp_bridge.py \
  test_family_inbox.py test_grade_integrity.py test_rubric_engine.py \
  test_dom_sinker.py test_csv_drop.py test_policy_pack.py test_security.py \
  test_api.py test_fixes.py test_synthetic_dataset.py test_gibbon_mapping.py \
  test_gibbon_sso.py test_host_adapter.py test_approval_preflight.py \
  test_query_scope.py test_oneroster.py test_isams.py test_powerschool.py \
  test_graph_education.py -q --tb=short -p no:cacheprovider
```

Then container E2E (inside the compose network, where `msoe_api` must be healthy):

```bash
podman wait --condition=healthy msoe_api msoe_postgres msoe_neo4j
podman exec -e BASE=http://127.0.0.1:8000 msoe_api python -u test_api.py
podman exec msoe_api python -u test_gibbon_writeback.py
podman exec msoe_api python -u test_sync_operational.py
python3 probe_dashboard.py
```

> Regional note: **DPS Ajman is under MoE (Ajman Private Education Office),
> not SPEA.** SPEA is Sharjah. Frame Ajman demos as MoE + UAE Federal PDPL +
> 2025-26 Federal Attendance Policy; use SPEA only for Sharjah sister schools.

---

## 4. Connector verification (per SIS)

For each connector in `connectors/` (`oneroster`, `gibbon`, `isams`,
`powerschool`, `canvas`, `openeducat`, `csv_drop`, `graph_education`):

- [ ] **Frozen snapshot first:** run against the §2 snapshot file. Diff
      canonical Postgres before/after. Assert row counts and `school_id`
      scoping (no cross-tenant leakage).
- [ ] **Idempotency:** run twice; second run changes zero rows.
- [ ] **Error path:** corrupt one header/field; connector must fail loudly,
      not silently coerce. Confirm dead-letter/backoff in `msoe_sync`.
- [ ] **Shadow read:** point at the live read-only API/fetch; confirm
      `audit_log` records `sync_run` and no `SEND_PARENT_NOTIFICATION` leaves
      the system except to Mailhog.

---

## 5. Timed UAT scripts (the product)

Recruit two human roles: a **Registrar/Admin** and a **Senior Teacher /
Coordinator**. Run against the §2 snapshot in staging. Time each script.

### Script A — Attendance morning rush (target < 2 min, zero app install, zero double-entry)
- [ ] Parent sends EN and AR WhatsApp texts (`غياب / absent / sick / fever`).
- [ ] `POST /api/v1/comms/whatsapp/webhook` verifies HMAC, strips PII
      (`pii_guard.strip_pii_for_broadcast` → `[REDACTED_PHONE]` / `[REDACTED_EID]`),
      classifies (`classify_parent_message` → intent, language, confidence),
      checks excuse window (`attendance_policy.validate_excuse_submission`).
- [ ] `UPDATE_ATTENDANCE_EXCUSED` appears in Approvals as
      `PENDING_HUMAN_APPROVAL` — **not** applied.
- [ ] Registrar approves; verify `UPDATE_ATTENDANCE_EXCUSED` executed once and
      Friday/holiday double-count + Day 1→3→6→10→15 staging (`resolve_escalation_stage`)
      is correct for a synthetic Friday absence.
- **Fail if:** any attendance row appears without a matching approval decision
  in `audit_log` (`EVENT_APPROVAL`).

### Script B — Curfew + family digest
- [ ] Queue a teacher broadcast at 9:15 PM GST. `curfew_guard.evaluate_curfew_window`
      must return `allowed_now=False`, `release_at_utc` = next 07:00 GST.
- [ ] Mark one message `URGENT_COMPLIANCE` — it must bypass the curfew.
- [ ] Sibling events from SIS + Alef + WhatsApp arrive → `ingest_family_event`
      dedups by `dedup_hash`, sorts `URGENT_COMPLIANCE > ATTENDANCE_ALERT >
      GRADE_ANOMALY > ROUTINE_DIGEST`, groups by `family_id`.
- [ ] `render_family_digest` renders EN, AR (`dir="rtl"`, U+202B/U+202C
      markers), FR, HI. Every render passes `pii_guard` (only sibling names allowed).
- **Fail if:** a held routine message is dispatched before 07:00, or a digest
  leaks a non-sibling student name / phone number.

### Script C — Grade adjudication (SLA)
- [ ] Seed `grade_submissions` with the five audited failure modes:
      `ALEF_BLANK_SUBMISSION_SUSPECT`, `SYSTEMIC_SCORING_CAP_SUSPECT` (≥3 at 67%),
      `ALEF_PROGRESSION_LOCK_SUSPECT`, `ARABIC_CER_HIGH_RISK`,
      `SCAN_TRIAGE_MANUAL_REQUIRED`.
- [ ] `POST /api/v1/audit/grade-integrity` flags all five, stamps
      `sla_due_at = now + 24h`, stages `REVIEW_GRADE_ANOMALY`.
- [ ] Coordinator reviews within SLA; `GET /api/v1/audit/grade-benchmark`
      shows stratified MAE / correlation / dispute-overturn by
      `(source_system, curriculum_track, grade_level, handwriting_tier)`.
- [ ] `POST /api/v1/audit/alef-liberator-export` separates progression-lock
      blocks from genuine concept gaps.
- **Fail if:** an anomalous submission reaches `eSIS` / report card while
  `anomaly_status != CLEAN`.

### Script D — Inclusion & IEP (citation-grounded — no slideware)
- [ ] Pick a student with overdue IEP review in `sen_profiles`.
- [ ] `POST /api/v1/inclusion/report` returns a report where **every** claim
      cites `source_file` + `clause_number` + Neo4j node IDs (4-hop
      `Student → RiskFlag → Standard → Policy`).
- [ ] With `pass_sync_status='PENDING_PASS_SYNC'`, a `SYNC_SEN_TO_ESIS_PASS`
      action is staged — **not** executed.
- [ ] Verify `sen_profiles.attendance_exempt` caps escalation at
      `STAGE_SEN_SUPPORT_REVIEW` (no punitive Day-15 referral).
- **Fail if:** any SEN claim appears without a graph citation, or PASS sync
  fires without human approval.

---

## 6. Portal sinker protocol (API-less portals)

`integrations/dom_sinker/` targets `adek_esis`, `adek_pass`, `phoenix_rise`,
`moe_spea_portal` — none of which offer public write APIs.

1. **Fixture mode (default):** record sanitized *form-page* HTML snapshots
   (no saved data) per portal. Run `POST /api/v1/sinker/execute` with
   `html_fixture`. Expect `evidence/sinker/{action_id}.json` with SHA-256
   (`evidence_sha256`) + `EVENT_SIDE_EFFECT` audit entry.
2. **Pre-save verification (non-negotiable):** `DOMSinker` populates fields,
   then reads every field back. Any mismatch aborts **before** Save with
   `DOMParityMismatchError`; `ActionOutbox` marks the attempt `FAILED`.
   **Fail the UAT if any field is saved while readback ≠ payload.**
3. **Live mode (shadow only):** one test student, school-provided MoE/portal
   test credentials, one human watching, before/after screenshots archived.
   Never load-test a ministry portal; never run unattended.

---

## 7. Load, residency, sovereignty

- [ ] **8AM replay:** replay 30 class WhatsApp messages + 1,000 attendance
      rows/min against staging. Record p95 for `/health`, webhook, and
      `msoe_sync` retry/dead-letter counters.
- [ ] **Residency:** `GET /health` → `residency_check` = `uae-north`/`uae-central`.
      With `MSOE_LLM_EXTERNAL=off`, block outbound traffic and confirm all
      four services still respond via `DeterministicLLM` (§3 proves this in CI;
      reproduce it once in staging).
- [ ] **PDPL & retention:** run `retention_sweep.py`; confirm old `audit_log`
      archived; confirm `pii_guard` redaction counts for `+971`, `00971`,
      `784-...` IDs in the group-archive path
      (`POST /api/v1/comms/whatsapp/archive-group`).
- [ ] **Consent:** issue a token (`POST /api/v1/consent/issue`), sign it once,
      then replay the same token — second sign must be rejected
      (`consumed_at IS NULL` atomic) and audited as `EVENT_APPROVAL`.

---

## 8. Pilot exit checklist (measurable, not opinion)

Pick **one** school. Exit when, for **2 consecutive weeks** in shadow:

- [ ] Admin double-entry hours between ERP and MoE portal: measured before/after,
      target ≥ 70% reduction (Script A timing log).
- [ ] WhatsApp shadow-group archive: 100% of groups parsed, **zero** parent
      phone numbers visible in exported logs (PII audit, Script B).
- [ ] Zero unapproved writes: every mutating row in `action_outbox` has a
      matching `EVENT_APPROVAL` decision; `audit_log.EVENT_TYPES` contains
      only the 4 canonical types (`approval_decision`, `side_effect`,
      `sync_run`, `auth_rejection`) — sub-classification in `detail={}` only.
- [ ] Zero grade-anomaly escapes: every `grade_submissions.anomaly_status`
      `!= CLEAN` adjudicated within SLA (Script C).
- [ ] Every inclusion claim cited: spot-check 10 SEN report lines against
      Neo4j node IDs (Script D).
- [ ] Evidence bundle archived: `evidence/uat/<date>/` { snapshot hash,
      timing logs, audit-log extracts, sinker evidence JSONs, screenshots,
      this checklist signed by Registrar + Coordinator }.

Only then promote to live write-back — and even then, the sinker and every
connector write stays behind the human approval gate.

---

## 9. Roles & responsibilities

| Role | Owns |
| --- | --- |
| UAT lead | §2 snapshot, §5 timings, evidence bundle, G0-G3 calls |
| Registrar/Admin | Script A approvals, consent review, double-entry baseline |
| Senior Teacher / Coordinator | Scripts B–D approval decisions, grade adjudication within SLA |
| Platform engineer | §3–§4, §6–§7, residency & retention checks, no prod creds in tests |
| School IT / MoE liaison | Portal test credentials (shadow only), anonymized export, test numbers |

## 10. Troubleshooting quick table

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `relation "students" does not exist` | DB restore not finished | Re-run restore with stack healthy |
| `psycopg2.OperationalError` in pytest | Postgres down (new Epic suites need it) | `podman wait --condition=healthy msoe_postgres` first |
| Sink saved but readback mismatch | Selector drift in a portal release | Do **not** force save — update `mapper.py` profile, re-run fixture mode |
| Digest dispatched before 07:00 | `priority` mislabeled urgent | Re-run Script B; fix priority taxonomy |
| SEN report without citations | Neo4j graph not synced | Re-run `build_knowledge_graph.py`, re-validate policy pack |
