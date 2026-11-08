---
title: Alchemist × UAE EdTech Audit — Gap Analysis & Execution Plan
date: 2026-11-02
authors: Mir Inayath Ali + Argon (Orchestrator)
status: ready-for-execution (100% audit coverage, 6 plays, 7 audit blind spots closed)
subject: Alchemist — UAE K-12 sidecar operations, compliance & assurance layer
---

# Alchemist × UAE EdTech Audit: Complete Gap Analysis & Orchestrated Execution Plan

────────────────────────────────────────────────────────────────────────────────

## 1. Analysis of the GCC Competitive Audit (100% Coverage Mapping)

### Core Strategic Thesis
The GCC EdTech audit (`Alef Education, Lunero AI, SchoolVoice, Weeklik`) proves that UAE/GCC schools are trapped between rigid regulator/operator systems of record (`ADEK eSIS`, `GEMS Phoenix RISE`, `Taaleem ERP`, `MoE / SPEA portals`) and fragile classroom/parent tools (`Alef`, `Arabits`, `Lunero AI`, `SchoolVoice`, `Weeklik`, and unmanaged `WhatsApp` groups).

Selling another monolithic LMS or standalone parent app fails because:
1. **Admin Double-Entry (`§1, §2.2, §3.1, §4.2`):** Regulator-owned `eSIS` (Abu Dhabi), `Phoenix RISE` (GEMS), and `Taaleem ERP` offer no public write-back APIs for third-party vendors, forcing manual reconciliation of attendance, grades, and SEN records.
2. **Parent App Rejection & WhatsApp Shadow Workflows (`§1, §4.1, §4.3`):** Even schools paying for apps default to official/shadow WhatsApp groups (30+ class groups per 800-student school). SchoolVoice sits at 2.9★ on Google Play (crashing at the 8 AM attendance rush, broken Android 14 PDF downloads, slow manager-approval bottlenecks, and non-UAE AWS `eu-west-1` Ireland hosting). Meanwhile, unmanaged WhatsApp exposes parent phone numbers (UAE PDPL violation) and forces schools like Sharjah Indian School to impose 8:00 PM messaging curfews.
3. **Upstream AI Grading & Progression Failures (`§2.1, §3.1, §3.2`):** Alef Education suffers from report-card-corrupting scoring bugs (67% score cap when all answers are right, auto-submit 0% on blank items, adaptive progression dead-ends, and Arabits microphone lockups). Lunero AI claims handwritten Arabic grading without published benchmarks despite SOTA Arabic HTR sitting at 7.91%–70% CER, and fails at the paper-scan triage step (crossed-out answers, margin notes, mixed handwriting).
4. **Partial Attendance-Policy Automation (`§4.2, §4.3`):** The UAE’s 2025–26 attendance policy mandates Friday/holiday-adjacent **double-counting**, staged warnings (**Day 1 → 3 → 6 → 10 → 15**), strict excuse-document time windows, and **Students of Determination exemptions**—none of which SchoolVoice or incumbents compute end-to-end.
5. **Unaccountable SEN / Inclusion Documentation (`§5.2, §7.5`):** ADEK mandates that Students of Determination (SEN) and Individual Assistant provisions be recorded in `eSIS / PASS`. Weeklik pitches "inclusive AI" with zero deployments, zero AI-safety posture, and zero `eSIS / PASS` write-back.
6. **Curriculum Rigidity in Premium International Schools (`§2.2, §2.3, §3.1, §7.6`):** Alef is structurally locked to the MoE curriculum, leaving high-fee British (IGCSE), IB, and CBSE schools without a rubric-native, curriculum-agnostic assessment and mark-scheme normalization layer.

### Why Alchemist Wins as the Sidecar Operations Layer
Alchemist’s architecture—a PostgreSQL multi-tenant canonical store (`schema.sql`), a 3-tier connector framework (`connectors/`), a Neo4j regulatory knowledge graph (`build_knowledge_graph.py`), a sovereign UAE posture (`residency_check.py` + `MSOE_LLM_EXTERNAL=off`), and a human-verified durable outbox (`ApprovalStore` + `ActionOutbox`)—is purpose-built to sit **between** fragmented classroom tools and rigid regulator/operator ERPs across all **6 Market-Level Plays**.

────────────────────────────────────────────────────────────────────────────────

## 2. Where Alchemist Currently Stands (Verified Codebase Baseline)

| Architectural Layer | Current Implementation in Alchemist | Strategic Value Against Audited Competitors |
| :--- | :--- | :--- |
| **Canonical Store & Multi-School Isolation** | `schema.sql` + `sis_adapter.py`: 5 canonical entities (`students`, `attendance_logs`, `fee_ledgers`, `staff`, `leave_requests`) + `roi_events`, `approval_actions`, `action_outbox`, `connector_state`, `audit_log`, all scoped by `school_id`. | Ready for multi-campus groups (GEMS, Taaleem, PACE, DPS, Al Shola, Habitat) with strict tenant isolation. |
| **3-Tier Read Connectors** | `connectors/`: Tier 1 (`oneroster`, `graph_education`), Tier 2 (`gibbon`, `isams`, `powerschool`, `openeducat`, `canvas`), Tier 3 (`csv_drop`), plus `connector_state` delta watermarks. | Ingests rosters, attendance, and marks from almost any GCC school stack with zero vendor lock-in. |
| **Regulatory Knowledge Graph** | `build_knowledge_graph.py` + `policy_pack.py` + `validate_policy_pack.py` + `policy_vault/`: Parses Markdown policies into Neo4j `(:Policy)<-[:PART_OF]-(:Standard)<-[:ADDRESSED_BY]-(:RiskFlag)<-[:HAS_RISK]-(:Student)`. | Directly powers Play #4 (SEN/Inclusion), Play #2 (2025–26 Attendance Policy Engine), and Play #3 (Grade Integrity). |
| **Guardrail & Durable Outbox** | `main.py` (`ApprovalStore`) + `action_outbox.py` (`ActionOutbox` with `idempotency_key`, exponential backoff, dead-letter queue) + `approval_preflight.py`. | The exact human-in-the-loop verification backbone required by Play #1 (DOM Sinker) and Play #3 (Grade Adjudication SLA). |
| **Sovereign UAE & PDPL Posture** | `residency_check.py` (`uae-north` / `uae-central` verified at `GET /health`), `llm_client.py` (`MSOE_LLM_EXTERNAL=off` kill-switch + `DeterministicLLM`), `audit_log.py`, `retention_sweep.py`. | Neutralizes SchoolVoice (`eu-west-1` Ireland hosting flaw), Lunero (unverified self-attestation), and Weeklik (no AI safety). |
| **Embedded SPA + Playwright** | `web/` (React/Vite SPA mounted via `HostAdapter` SSO) + `web/node_modules/playwright` (`web/e2e/gibbon-dashboard.spec.ts`). | Playwright is already installed—ready to power Play #1 (`eSIS` / `Phoenix RISE` / `ADEK PASS` DOM-Sinker). |

────────────────────────────────────────────────────────────────────────────────

## 3. Complete Gap Matrix: All 6 Audit Plays vs. Alchemist Today

| Audit Play (from `.docx` §2–§7) | What Alchemist Has Today | Exact Gap to Close (Zero Leftovers) |
| :--- | :--- | :--- |
| **Play #1: eSIS / Phoenix RISE / ADEK PASS Data-Sinking Engine & ERP Bridges** (`§1, §2.2, §5.2, §7.1`) | • `ActionOutbox` (`action_outbox.py`) for durable, idempotent write execution.<br>• `HostAdapter` (`integrations/host.py`).<br>• `csv_drop` connector (`connectors/csv_drop/`). | • **API-less Portal Write Adapter:** Write-backs only target SQL (`integrations/gibbon/write.py`) or memory (`synthetic.py`).<br>• **Headless DOM-Sinker:** Needs `integrations/dom_sinker/` with Playwright field mapping, VLM selector fallback, and pre-save screenshot hash verification for `eSIS`, `Phoenix RISE`, and `ADEK PASS` (SEN Individual Assistant reporting).<br>• **Regional ERP CSV Profiles:** Add field-map profiles in `connectors/csv_drop/field_maps.py` for `orison`, `campuscare`, `taaleem`, `alef`, and `lunero`. |
| **Play #2: WhatsApp Compliance, Group Relay, 8 PM Curfew & 2025–26 Attendance Engine** (`§1, §4.1–§4.3, §7.2`) | • HMAC webhook receiver (`POST /api/v1/sis/webhook`).<br>• Outbound SMTP notifications (`SEND_PARENT_NOTIFICATION`).<br>• `audit_log.py` & `security.py`. | • **WhatsApp Webhook + Group Archive Relay:** Needs `POST /api/v1/comms/whatsapp/webhook` and group-export log parser so parent phone numbers remain masked.<br>• **PDPL PII Scrubber:** `pii_guard.py` redacting `+971` phones, `784-` Emirates IDs, and other students' names.<br>• **8:00 PM GST Curfew Gate:** Outbound quiet-hours queue holding non-emergency teacher messages between 20:00 and 07:00 GST (`§1` Sharjah curfew rule).<br>• **UAE 2025–26 Attendance Engine:** `attendance_policy.py` implementing Friday/holiday double-counting, Day `1→3→6→10→15` staged warnings, excuse-document windows, and SEN exemptions (`§4.2–§4.3`).<br>• **Single-Use Consent Tokens:** `consent_tokens` table + `GET/POST /api/v1/consent/{token}`. |
| **Play #3: Grade-Integrity, VLM Scan Triage & Alef Progression-Lock Assurance Layer** (`§2.1, §2.3, §3.1–§3.3, §7.3`) | • `ApprovalStore` for coordinator review.<br>• `connectors/canvas/field_maps.py` placeholder for scores. | • **Gradebook & Audit Schema:** Needs `grade_submissions` table in `schema.sql` with SLA timestamps (`disputed_at`, `adjudicated_at`, `sla_due_at`).<br>• **Alef Bug & Progression-Lock Engine:** Catch 67% cluster caps, 0% blank auto-submits, and adaptive level progression locks / Arabits mic lockups (`§2.1`).<br>• **Internal VLM Arabic Scan Triage & Benchmark:** Compute scan legibility & CER inside Alchemist (`scan_triage.py`) for crumpled/crossed-out/multi-handwriting scripts (`§3.1`) rather than trusting Lunero, plus a "Validation-as-a-Product" benchmark harness (`§3.3`).<br>• **Teacher "Alef Liberator" Exporter:** Transform/export utility pulling trapped Alef lesson/attempt data into clean teacher planning CSV/JSON (`§2.3`). |
| **Play #4: Automated SEN / Inclusion Compliance Assistant with `eSIS/PASS` Write-Back** (`§5.1–§5.3, §7.5`) | • Neo4j 4-hop policy graph (`build_knowledge_graph.py`, `policy_pack.py`).<br>• Gibbon DB has `gibbonIN` tables. | • **SEN Canonical Tables:** `sen_profiles` (including `individual_assistant_hours`, `pass_sync_status`, `attendance_exempt`) and `sen_interventions` in `schema.sql`.<br>• **SPEA + Inclusion Policy Pack:** Add `SPEA` (Sharjah) to `policy_vault/pack.config.yml` and add `policy_vault/khda_adek_spea_inclusion_framework.md` + `policy_vault/uae_attendance_policy_2025_2026.md`.<br>• **Regulator Report + `ADEK PASS` Sinker:** `POST /api/v1/inclusion/report` + staging `SYNC_SEN_TO_ESIS_PASS` into `ActionOutbox` (`§5.2`). |
| **Play #5: Family-Level Unified Inbox & Multilingual Digest (EN / AR-RTL / FR / HI)** (`§4.2, §4.3, §7.4`) | • `students` stores `parent_phone` and `parent_email`.<br>• `connectors/gibbon/connector.py` queries `gibbonFamily`. | • **Family Grouping & Deduplication:** Add `family_id` and `preferred_language` (`en`, `ar`, `fr`, `hi`, `ur`) to `students` + `family_notifications` table.<br>• **Multi-App Aggregator:** Deduplicate and rank alerts across SIS, Alef, Seesaw, and WhatsApp into one sibling-consolidated digest.<br>• **Arabic RTL & French Support:** Localized digest rendering in English, Arabic (with RTL wrapper), French (closing SchoolVoice's Francophone gap in `§4.2`), and Hindi/Urdu. |
| **Play #6: Premium-Curriculum (IGCSE / IB / British / CBSE) Rubric & Mark-Scheme Engine** (`§2.2, §2.3, §3.1, §7.6`) | • `students.curriculum_track` already enforces `('British','IB','CBSE','MoE')` in `schema.sql`. | • **Rubric & Mark-Scheme Schema:** Add `assessment_rubrics` table supporting IGCSE point schemes, IB 1–7 criterion descriptors, CBSE marking schemes, and MoE rubrics across 4 cognitive dimensions (`RECALL`, `UNDERSTAND`, `APPLY`, `ANALYZE`).<br>• **Mark-Scheme Normalizer & Evaluator:** `rubric_engine.py` + `POST /api/v1/assessments/evaluate-rubric` so premium international schools get curriculum-native AI grading + human moderation that Alef cannot offer (`§7.6`) and Lunero fails to structure (`§3.1`). |
| **Foundation: Multi-Model AI Router (`llm_client.py`)** | • Single-model OpenRouter client (`nvidia/nemotron-3.5-lightning`) + `DeterministicLLM`. | • **Workload-Tiered Model Router:** Route high-volume JSON/classification/code tasks to `deepseek/deepseek-v4.1-flash-1017`, vision/scan-triage/DOM tasks to VLM (`MSOE_MODEL_VISION`), and complex multi-hop policy synthesis to reasoning models (`MSOE_MODEL_REASONING`), with 100% deterministic fallback when `MSOE_LLM_EXTERNAL=off`. |

────────────────────────────────────────────────────────────────────────────────

## 4. Orchestrated Execution Plan (Engineering Work-Orders)

> **Execution Order Rationale:**
> 1. **Epic 0** upgrades `llm_client.py` so `deepseek/deepseek-v4.1-flash-1017` is wired as the fast JSON/execution engine with strict schema validation.
> 2. **Epic 4** runs next because 80% of the Neo4j graph engine already exists—giving a live KHDA/ADEK/SPEA Inclusion + 2025–26 Attendance Policy compliance demo in minimal time.
> 3. **Epic 1** builds the WhatsApp Compliance Bridge, PII Scrubber, 8 PM Curfew Gate, and 2025–26 Attendance Decision Engine.
> 4. **Epic 5** layers the Family-Level Unified Inbox & Multilingual (EN/AR-RTL/FR/HI) Digest on top of Epic 1.
> 5. **Epic 3 & Epic 6** deliver the Grade-Integrity Assurance Layer, VLM Arabic Scan Triage, Alef Liberator Exporter, and IGCSE/IB/CBSE Rubric Engine.
> 6. **Epic 2** wires the Playwright Visual DOM-Sinker for `eSIS`, `Phoenix RISE`, and `ADEK PASS` + regional ERP CSV profiles (`orison`, `campuscare`, `taaleem`).

---

### Epic 0: Multi-Model Router & Strict JSON Engine (`llm_client.py`)

**Goal:** Enable task-tier routing (`FAST_JSON` → `deepseek/deepseek-v4.1-flash-1017`, `VISION_SANITY` → VLM, `POLICY_SYNTHESIS` → reasoning model) and strict JSON-schema extraction while preserving `MSOE_LLM_EXTERNAL=off` deterministic fallback.


* [x] **Episode 0.1 — Task-Tier Model Routing in `llm_client.py`**
  * **Target File:** `llm_client.py`
  * **Exact Specification:**
    1. Add constants:
       * `TASK_FAST_JSON = "FAST_JSON"`
       * `TASK_VISION_SANITY = "VISION_SANITY"`
       * `TASK_POLICY_SYNTHESIS = "POLICY_SYNTHESIS"`
    2. Read environment variables with defaults:
       * `MODEL_FAST_JSON = os.environ.get("MSOE_MODEL_FAST", "deepseek/deepseek-v4.1-flash-1017")`
       * `MODEL_VISION = os.environ.get("MSOE_MODEL_VISION", FALLBACK_MODEL)`
       * `MODEL_REASONING = os.environ.get("MSOE_MODEL_REASONING", DEFAULT_MODEL)`
    3. Add helper `resolve_model_for_task(task_tier: Optional[str] = None) -> str` returning the configured model for the tier (defaulting to `DEFAULT_MODEL` when `task_tier is None`).
    4. Expose `model_routing_status() -> dict[str, Any]` so `GET /health` in `main.py` reports configured task-tier models alongside `external_allowed`.
  * **Hard Invariants:** Do not break existing `OpenRouterLLM` constructor or `DEFAULT_MODEL` tests. Never log `OPENROUTER_API_KEY`.

* [x] **Episode 0.2 — `chat_json()` Validator & Deterministic Fallback Helper**
  * **Target File:** `llm_client.py` + `test_model_router.py` (new test file)
  * **Exact Specification:**
    1. Add method `chat_json(self, system_prompt: str, user_prompt: str, *, required_keys: tuple[str, ...], fallback_fn: Callable[[], dict[str, Any]], task_tier: str = TASK_FAST_JSON) -> dict[str, Any]` on `OpenRouterLLM` and `DeterministicLLM`.
    2. Strip markdown code fences (````json ... ````) if present, parse with `json.loads()`, verify `isinstance(data, dict)` and all `required_keys` are present.
    3. If `not external_inference_allowed()`, or if network/JSON parsing/key validation fails, immediately return `fallback_fn()`.
  * **Verification Gate:** `pytest test_model_router.py test_api.py -q`

---

### Epic 4: Automated SEN / Inclusion & Regulatory Graph Expansion (Play #4)

**Goal:** Pre-empt Weeklik (`§5`) and expand the Neo4j regulatory graph to cover **SPEA (Sharjah)**, **KHDA/ADEK/SPEA Inclusion & `eSIS/PASS` mandates**, and the **UAE 2025–26 Attendance Policy** (`§4.2–§4.3, §5.2, §7.5`).


* [x] **Episode 4.1 — SEN Canonical Tables (`sen_profiles`, `sen_interventions`) & Connectors**
  * **Target Files:** `schema.sql`, `sis_adapter.py`, `connectors/gibbon/connector.py`, `connectors/isams/connector.py`
  * **Exact Specification:**
    1. Append idempotent DDL to `schema.sql`:
       ```sql
       CREATE TABLE IF NOT EXISTS sen_profiles (
           sen_id                      BIGSERIAL PRIMARY KEY,
           school_id                   VARCHAR(64) NOT NULL DEFAULT 'default',
           student_id                  BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
           sen_category                VARCHAR(64) NOT NULL,
           tier                        SMALLINT NOT NULL DEFAULT 1,
           iep_review_date             DATE NOT NULL,
           individual_assistant_hours  NUMERIC(5,2) NOT NULL DEFAULT 0.00,
           accommodations              JSONB NOT NULL DEFAULT '[]',
           attendance_exempt           BOOLEAN NOT NULL DEFAULT FALSE,
           pass_sync_status            VARCHAR(24) NOT NULL DEFAULT 'PENDING_PASS_SYNC',
           updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
           CONSTRAINT sen_profiles_tier_check CHECK (tier BETWEEN 1 AND 3),
           CONSTRAINT sen_profiles_pass_status_check CHECK (pass_sync_status IN ('PENDING_PASS_SYNC','SYNCED','EXEMPT'))
       );
       CREATE UNIQUE INDEX IF NOT EXISTS sen_profiles_school_student_uidx ON sen_profiles (school_id, student_id);

       CREATE TABLE IF NOT EXISTS sen_interventions (
           intervention_id   BIGSERIAL PRIMARY KEY,
           school_id         VARCHAR(64) NOT NULL DEFAULT 'default',
           student_id        BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
           staff_id          INTEGER REFERENCES staff(staff_id),
           intervention_date DATE NOT NULL,
           domain            VARCHAR(64) NOT NULL DEFAULT 'academic',
           notes             TEXT NOT NULL,
           outcome_metric    VARCHAR(128),
           created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
       );
       CREATE INDEX IF NOT EXISTS idx_sen_interventions_student ON sen_interventions (school_id, student_id, intervention_date);
       ```
    2. Add `upsert_sen_profile()`, `record_sen_intervention()`, and `get_sen_compliance_gaps(school_id: str, reference_date: Optional[date] = None)` in `sis_adapter.py`.

* [x] **Episode 4.2 — Add `SPEA`, Inclusion Policy Pack & 2025–26 Attendance Policy Pack (`policy_vault/`)**
  * **Target Files:** `policy_vault/pack.config.yml`, `policy_vault/khda_adek_spea_inclusion_framework.md` (new), `policy_vault/uae_attendance_policy_2025_2026.md` (new)
  * **Exact Specification:**
    1. In `policy_vault/pack.config.yml`:
       * Add `{name: "SPEA", full_name: "Sharjah Private Education Authority", jurisdiction: "Sharjah"}` to `DEPARTMENTS`.
       * Add `POLICY_DEPT_RULES` entries matching `"Inclusion"` → `KHDA`, `ADEK`, `SPEA`, `Student Welfare`, and `"Attendance"` → `MoE`, `ADEK`, `KHDA`, `SPEA`.
       * Add to `RISK_POLICY_MAP`:
         * `SEN_IEP_OVERDUE`: `policy_file: "khda_adek_spea_inclusion_framework"`, `clause_keyword: "IEP Review"`
         * `SEN_INTERVENTION_GAP`: `policy_file: "khda_adek_spea_inclusion_framework"`, `clause_keyword: "Intervention Logging"`
         * `SEN_PASS_UNSYNCED`: `policy_file: "khda_adek_spea_inclusion_framework"`, `clause_keyword: "eSIS and PASS Provision"`
         * `ATTENDANCE_STAGE_ESCALATION`: `policy_file: "uae_attendance_policy_2025_2026"`, `clause_keyword: "Staged Warning"`
    2. Author both `.md` files strictly adhering to `policy_vault/FORMAT.md` (`# Title`, `## 1. ...`, `### 1.1 ...`).
  * **Hard Invariant:** Run `python validate_policy_pack.py policy_vault/` and verify exit code `0` with zero violations and zero warnings.

* [x] **Episode 4.3 — Autonomous Inclusion Audit Endpoint & `ADEK eSIS/PASS` Outbox Staging**
  * **Target Files:** `main.py`, `llm_client.py`, `test_inclusion_assistant.py` (new)
  * **Exact Specification:**
    1. Sync `SEN_IEP_OVERDUE`, `SEN_INTERVENTION_GAP`, and `SEN_PASS_UNSYNCED` risk flags into Neo4j in `sis_adapter.py` / `build_knowledge_graph.py`.
    2. Add `POST /api/v1/inclusion/report` in `main.py` (scoped by caller `school_id`). Queries the 4-hop Neo4j path `(Student)-[:HAS_RISK]->(RiskFlag)-[:ADDRESSED_BY]->(Standard)-[:PART_OF]->(Policy)`, combines with `sen_profiles` and `sen_interventions`, and generates a citation-grounded inspection report (`DeterministicLLM` fallback when `MSOE_LLM_EXTERNAL=off`).
    3. When `pass_sync_status == 'PENDING_PASS_SYNC'`, automatically stage a `SYNC_SEN_TO_ESIS_PASS` action in `ApprovalStore` (`PENDING_HUMAN_APPROVAL`) so Individual Assistant hours and IEP status are queued for Epic 2's `eSIS/PASS` DOM-Sinker (`§5.2`).
  * **Verification Gate:** `python validate_policy_pack.py policy_vault/ && pytest test_inclusion_assistant.py test_policy_pack.py -q`

---

### Epic 1: WhatsApp Compliance Bridge, 8 PM Curfew Gate & 2025–26 Attendance Engine (Play #2)

**Goal:** Capture the official/shadow WhatsApp workflow (`§1, §4.1–§4.3, §7.2`) with zero parent app install, automatic PDPL PII scrubbing, Sharjah-style 8:00 PM GST curfew queueing, single-use digital consent tokens, and the full **2025–26 UAE Attendance Policy Decision Engine**.


* [x] **Episode 1.1 — PDPL PII Scrubber & Group-Archive Sanitizer (`pii_guard.py`)**
  * **Target File:** `pii_guard.py` (new)
  * **Exact Specification:**
    1. Implement `strip_pii_for_broadcast(text: str, *, allowed_student_names: Optional[set[str]] = None, school_id: str = "default", actor: str = "system") -> dict[str, Any]`.
    2. Redact UAE/GCC phone numbers (`+971...`, `00971...`, `05[024568]...` → `[REDACTED_PHONE]`), Emirates IDs (`784-\d{4}-\d{7}-\d` → `[REDACTED_EID]`), email addresses (`[REDACTED_EMAIL]`), and any third-party student full names not in `allowed_student_names`.
    3. Return `{"sanitized_text": ..., "redaction_count": int, "redacted_types": list[str]}`.
    4. When `redaction_count > 0`, call `audit_log.record(audit_log.EVENT_SIDE_EFFECT, "pii_guard_redaction", "redacted", actor=actor, school_id=school_id, detail={"redaction_count": ..., "redacted_types": ...})` (respecting `audit_log.EVENT_TYPES`).
    5. Implement `parse_whatsapp_group_export(export_text: str, school_id: str) -> list[dict[str, Any]]` that parses standard WhatsApp `.txt` chat exports into PDPL-archived, phone-masked records (`sender_hash`, `timestamp_iso`, `sanitized_text`) so schools can archive existing class WhatsApp groups into `audit_log` (`§1, §4.3`).

* [x] **Episode 1.2 — 8:00 PM GST Quiet-Hours / Curfew Gate (`curfew_guard.py`)**
  * **Target File:** `curfew_guard.py` (new)
  * **Exact Specification:**
    1. Solve the Sharjah Indian School / UAE teacher messaging curfew problem (`§1`): implement `evaluate_curfew_window(now_utc: Optional[datetime] = None, *, priority: str = "ROUTINE", curfew_start_hour_gst: int = 20, curfew_end_hour_gst: int = 7) -> dict[str, Any]`.
    2. Convert `now_utc` to UAE Gulf Standard Time (`UTC+04:00`).
    3. If local time is within `[20:00, 07:00)` and `priority != "URGENT_COMPLIANCE"`, return `{"allowed_now": False, "release_at_utc": <next 07:00 GST in UTC ISO>, "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST"}`; otherwise `{"allowed_now": True, "release_at_utc": None, "reason": "OPEN_WINDOW_OR_URGENT"}`.

* [x] **Episode 1.3 — UAE 2025–26 Attendance Policy Decision Engine (`attendance_policy.py`)**
  * **Target File:** `attendance_policy.py` (new)
  * **Exact Specification:**
    1. Encode the exact 2025–26 UAE attendance rules that SchoolVoice fails to automate (`§4.2, §4.3`):
       * **Friday / Holiday Double-Counting:** `compute_effective_absence_days(absence_dates: list[date], public_holidays: Optional[set[date]] = None) -> dict[str, Any]`. Any unexcused absence falling on a Friday (`weekday() == 4`) or immediately adjacent (±1 calendar day) to a `public_holidays` date counts as `2.0` effective absence days; regular days count as `1.0`.
       * **Staged Warning Sequence (`Day 1 → 3 → 6 → 10 → 15`):** `resolve_escalation_stage(effective_days: float, *, is_sen_exempt: bool = False) -> dict[str, Any]`.
         * If `is_sen_exempt` is `True` (linked to `sen_profiles.attendance_exempt`), cap escalation at `STAGE_SEN_SUPPORT_REVIEW` without punitive expulsion/retention triggers (`§4.2`).
         * Otherwise map thresholds: `<1: NONE`, `1–2.5: DAY_1_NOTICE`, `3–5.5: DAY_3_FIRST_WARNING`, `6–9.5: DAY_6_SECOND_WARNING_COUNSELOR`, `10–14.5: DAY_10_FINAL_WARNING_GUARDIAN_PLEDGE`, `>=15: DAY_15_REGULATOR_REFERRAL_ESIS`.
       * **Excuse-Document Window Validator:** `validate_excuse_submission(absence_date: date, submitted_at: date, *, max_window_days: int = 3, document_mime: Optional[str] = None) -> dict[str, Any]`. Rejects excuses submitted more than `max_window_days` after return and verifies mobile-safe direct link/PDF integrity (`§4.1`).

* [x] **Episode 1.4 — Inbound WhatsApp Classifier (`EN` + `AR`) & Webhook Endpoint**
  * **Target Files:** `llm_client.py`, `main.py`
  * **Exact Specification:**
    1. Add `classify_parent_message(text: str) -> dict[str, Any]` in `llm_client.py` using `chat_json(..., task_tier=TASK_FAST_JSON)` with deterministic regex fallback supporting both **English and Arabic** keywords (`غياب`, `مريض`, `طبيب`, `عذر`, `رسوم`, `قسط`, `موافق`, `absent`, `sick`, `fever`, `fee`, `invoice`, `agree`, `consent`).
    2. Output schema: `{"intent": "ABSENCE_NOTICE" | "FEE_QUERY" | "CONSENT_REPLY" | "GENERAL_INQUIRY", "date": Optional[str], "reason": str, "language": "ar" | "en", "confidence": float}`.
    3. Add `POST /api/v1/comms/whatsapp/webhook` in `main.py` verifying `X-Hub-Signature-256` HMAC (`MSOE_WHATSAPP_WEBHOOK_SECRET`), matching student by `parent_phone` within `school_id`, running `attendance_policy.validate_excuse_submission()`, and staging `UPDATE_ATTENDANCE_EXCUSED` in `ApprovalStore`.
    4. Add `POST /api/v1/comms/whatsapp/archive-group` in `main.py` calling `parse_whatsapp_group_export()` to archive shadow WhatsApp group logs into `audit_log`.

* [x] **Episode 1.5 — Single-Use E-Transactions Consent Tokens**
  * **Target Files:** `schema.sql`, `main.py`, `test_whatsapp_bridge.py` (new)
  * **Exact Specification:**
    1. Add `consent_tokens` table to `schema.sql` (`token_hash VARCHAR(64) PRIMARY KEY`, `school_id`, `student_id`, `policy_slug`, `expires_at`, `consumed_at`, `signer_ip`, `signer_user_agent`).
    2. Add `POST /api/v1/consent/issue` and `POST /api/v1/consent/{token}/sign` in `main.py`. Consuming a token marks `consumed_at = NOW()` atomically (`WHERE consumed_at IS NULL`) and writes an `EVENT_APPROVAL` record to `audit_log.py`.
  * **Verification Gate:** `pytest test_whatsapp_bridge.py test_security.py -q`

---

### Epic 5: Family-Level Unified Inbox & Multilingual Digest (Play #5)

**Goal:** Eliminate multi-child, multi-app notification fatigue (`GEMS Connect` + `Seesaw` + `Alef Guardian` + `SchoolVoice` + `WhatsApp`, `§4.3, §7.4`) and close SchoolVoice’s **Francophone (`FR`) and Arabic RTL (`AR`)** localization gap (`§4.2`).


* [x] **Episode 5.1 — Family Grouping Schema & Multi-Source Event Deduplicator (`family_inbox.py`)**
  * **Target Files:** `schema.sql`, `family_inbox.py` (new)
  * **Exact Specification:**
    1. Add `ALTER TABLE students ADD COLUMN IF NOT EXISTS family_id VARCHAR(64);` and `ALTER TABLE students ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(8) NOT NULL DEFAULT 'en';` to `schema.sql`. Backfill `family_id` deterministically from `school_id + ':' + regexp_replace(parent_phone, '[^0-9]', '', 'g')`.
    2. Create table `family_notifications` in `schema.sql`:
       ```sql
       CREATE TABLE IF NOT EXISTS family_notifications (
           notification_id BIGSERIAL PRIMARY KEY,
           school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
           family_id       VARCHAR(64) NOT NULL,
           student_id      BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
           source_app      VARCHAR(32) NOT NULL DEFAULT 'sis',
           priority        VARCHAR(24) NOT NULL DEFAULT 'ROUTINE_DIGEST',
           dedup_hash      VARCHAR(64) NOT NULL,
           title           VARCHAR(255) NOT NULL,
           body            TEXT NOT NULL,
           dispatched      BOOLEAN NOT NULL DEFAULT FALSE,
           release_at      TIMESTAMPTZ,
           created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
           CONSTRAINT family_notifications_priority_check CHECK (
               priority IN ('URGENT_COMPLIANCE','ATTENDANCE_ALERT','GRADE_ANOMALY','ROUTINE_DIGEST')
           )
       );
       CREATE UNIQUE INDEX IF NOT EXISTS family_notifications_dedup_uidx ON family_notifications (school_id, family_id, dedup_hash);
       ```
    3. In `family_inbox.py`, implement `ingest_family_event()` (deduplicating repeated upstream alerts from `alef`, `seesaw`, `schoolvoice`, `sis`, `whatsapp` by `dedup_hash`) and sorting by priority (`URGENT_COMPLIANCE > ATTENDANCE_ALERT > GRADE_ANOMALY > ROUTINE_DIGEST`).

* [x] **Episode 5.2 — Multilingual Digest Renderer (`EN`, `AR` RTL, `FR`, `HI`) & Endpoints**
  * **Target Files:** `family_inbox.py`, `main.py`, `test_family_inbox.py` (new)
  * **Exact Specification:**
    1. Implement `render_family_digest(family_id: str, events: list[dict], *, language: str = "en")` in `family_inbox.py` supporting:
       * `en` (English)
       * `ar` (Arabic with explicit Unicode RTL directionality markers `\u202B...\u202C` and RTL HTML wrapper `dir="rtl"`)
       * `fr` (French — directly closing the GCC Francophone international-school gap noted against SchoolVoice in `§4.2`)
       * `hi` (Hindi — for high-volume UAE CBSE schools)
    2. Run every rendered digest through `pii_guard.strip_pii_for_broadcast()` (allowing only the sibling names belonging to `family_id`) and `curfew_guard.evaluate_curfew_window()`.
    3. Expose `GET /api/v1/families/{family_id}/inbox` and `POST /api/v1/families/{family_id}/dispatch-digest` in `main.py`.
  * **Verification Gate:** `pytest test_family_inbox.py -q`

---

### Epic 3: Grade-Integrity Assurance, VLM Scan Triage & Alef Liberator (Play #3)

**Goal:** Own the independent "Assessment Assurance Layer" above Alef Education (`§2.1, §2.3`) and Lunero AI (`§3.1–§3.3, §7.3`) by catching scoring bugs, progression dead-ends, and unvalidated Arabic handwritten OCR errors before they corrupt `eSIS` or report cards.


* [x] **Episode 3.1 — `grade_submissions` Schema with Adjudication SLAs**
  * **Target File:** `schema.sql`
  * **Exact Specification:**
    ```sql
    CREATE TABLE IF NOT EXISTS grade_submissions (
        submission_id       BIGSERIAL PRIMARY KEY,
        school_id           VARCHAR(64) NOT NULL DEFAULT 'default',
        student_id          BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
        course_code         VARCHAR(64) NOT NULL,
        assessment_ref      VARCHAR(128) NOT NULL,
        source_system       VARCHAR(32) NOT NULL DEFAULT 'manual',
        raw_score           NUMERIC(6,2) NOT NULL,
        max_score           NUMERIC(6,2) NOT NULL DEFAULT 100.00,
        historical_mean     NUMERIC(6,2),
        attempt_count       SMALLINT NOT NULL DEFAULT 1,
        progression_locked  BOOLEAN NOT NULL DEFAULT FALSE,
        mic_permission_fail BOOLEAN NOT NULL DEFAULT FALSE,
        arabic_script_flag  BOOLEAN NOT NULL DEFAULT FALSE,
        ocr_cer_estimate    NUMERIC(5,4),
        scan_legibility     NUMERIC(5,4),
        anomaly_status      VARCHAR(32) NOT NULL DEFAULT 'CLEAN',
        anomaly_reasons     JSONB NOT NULL DEFAULT '[]',
        sla_due_at          TIMESTAMPTZ,
        adjudicated_by      VARCHAR(128),
        adjudicated_at      TIMESTAMPTZ,
        created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT grade_submissions_source_check CHECK (
            source_system IN ('alef','arabits','lunero','manual','sis','igcse_ib_rubric')
        )
    );
    CREATE INDEX IF NOT EXISTS idx_grade_submissions_school_status ON grade_submissions (school_id, anomaly_status);
    ```

* [x] **Episode 3.2 — VLM Scan-Step Triage (`scan_triage.py`) & Anomaly Detector (`grade_integrity.py`)**
  * **Target Files:** `scan_triage.py` (new), `grade_integrity.py` (new)
  * **Exact Specification:**
    1. In `scan_triage.py`, solve Lunero's paper-to-scan breakpoint (`§3.1, §3.2`): implement `evaluate_handwritten_scan(scan_metadata: dict[str, Any]) -> dict[str, Any]`.
       * Inspects script flags (`crossed_out_ratio`, `margin_overflow`, `multi_handwriting_detected`, `diacritics_stripped`, `contrast_score`) and estimates `ocr_cer_estimate` and `scan_legibility` inside Alchemist (using `TASK_VISION_SANITY` when image payload is provided, or deterministic heuristic scoring when `MSOE_LLM_EXTERNAL=off`).
       * Flags scripts that need human grading triage so weak students with messy handwriting are never silently misgraded (`§3.1`).
    2. In `grade_integrity.py`, implement `audit_submission_batch(submissions: list[dict[str, Any]], *, sla_hours: int = 24) -> dict[str, Any]` detecting all 5 audited failure modes:
       * `ALEF_BLANK_SUBMISSION_SUSPECT`: Student with `historical_mean >= 75.0` drops to `<= 25.0%` or `67.0%` on auto-submit (`§2.1`).
       * `SYSTEMIC_SCORING_CAP_SUSPECT`: $\ge 3$ students in the same `(school_id, course_code, assessment_ref)` cluster at the exact same anomalous non-100% score such as `67.0%` (`§2.1`).
       * `ALEF_PROGRESSION_LOCK_SUSPECT`: `attempt_count >= 3` with `progression_locked == True` or `mic_permission_fail == True` on `alef` / `arabits` (`§2.1`).
       * `ARABIC_CER_HIGH_RISK`: `arabic_script_flag == True` and (`ocr_cer_estimate > 0.08` or `scan_legibility < 0.80`) (`§3.2`).
       * `SCAN_TRIAGE_MANUAL_REQUIRED`: `multi_handwriting_detected == True` or `crossed_out_ratio > 0.30` (`§3.1`).
    3. Stamp `sla_due_at = now + timedelta(hours=sla_hours)` on every anomalous submission to enforce the **Human-in-the-Loop Adjudication SLA** (`§3.3`).

* [x] **Episode 3.3 — "Validation-as-a-Product" Benchmark Harness & Teacher "Alef Liberator" Exporter**
  * **Target Files:** `grade_integrity.py`, `main.py`, `test_grade_integrity.py` (new)
  * **Exact Specification:**
    1. Implement `compute_vendor_accuracy_benchmark(records: list[dict[str, Any]]) -> dict[str, Any]` in `grade_integrity.py` (`§3.3` "Validation-as-a-Product"): computes stratified MAE, Pearson correlation $r$, CER bucket breakdown, and dispute overturn rate by `(source_system, curriculum_track, grade_level, handwriting_tier)`.
    2. Implement `export_alef_teacher_plan(submissions: list[dict[str, Any]]) -> dict[str, Any]` (`§2.3` "Teacher-side Alef liberator"): transforms raw Alef/Arabits lesson attempts into a clean teacher lesson-planning summary (identifying students blocked by progression locks vs. genuine concept gaps).
    3. Expose `POST /api/v1/audit/grade-integrity`, `GET /api/v1/audit/grade-benchmark`, and `POST /api/v1/audit/alef-liberator-export` in `main.py`. Anomalous submissions automatically stage `REVIEW_GRADE_ANOMALY` in `ApprovalStore`.
  * **Verification Gate:** `pytest test_grade_integrity.py -q`

---

### Epic 6: Premium-Curriculum (IGCSE / IB / British / CBSE) Rubric & Mark-Scheme Engine (Play #6)

**Goal:** Capture Wedge #6 from `§7.6` (and close `§2.2, §2.3, §3.1`) by giving British/IGCSE, IB, and CBSE schools a curriculum-agnostic, rubric-native mark-scheme translator and 4-dimension cognitive evaluator (`RECALL`, `UNDERSTAND`, `APPLY`, `ANALYZE`).


* [x] **Episode 6.1 — Multi-Curriculum Rubric Schema & Mark-Scheme Translator (`rubric_engine.py`)**
  * **Target Files:** `schema.sql`, `rubric_engine.py` (new)
  * **Exact Specification:**
    1. Append `assessment_rubrics` table to `schema.sql`:
       ```sql
       CREATE TABLE IF NOT EXISTS assessment_rubrics (
           rubric_id          BIGSERIAL PRIMARY KEY,
           school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
           rubric_code        VARCHAR(64) NOT NULL,
           curriculum_track   VARCHAR(16) NOT NULL,
           subject            VARCHAR(64) NOT NULL,
           grade_level        SMALLINT NOT NULL,
           max_marks          NUMERIC(6,2) NOT NULL,
           criteria_json      JSONB NOT NULL DEFAULT '[]',
           created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
           CONSTRAINT assessment_rubrics_track_check CHECK (curriculum_track IN ('British','IB','CBSE','MoE'))
       );
       CREATE UNIQUE INDEX IF NOT EXISTS assessment_rubrics_school_code_uidx ON assessment_rubrics (school_id, rubric_code);
       ```
    2. In `rubric_engine.py`, implement `normalize_mark_scheme(raw_scheme: dict[str, Any], curriculum_track: str) -> dict[str, Any]` translating heterogeneous schemes (IGCSE point-based mark schemes, IB 1–7 level descriptors, CBSE step-marking keys, MoE standards) into canonical criteria tagged with the 4 cognitive dimensions (`RECALL`, `UNDERSTAND`, `APPLY`, `ANALYZE`).

* [x] **Episode 6.2 — Rubric-Grounded Evaluator Endpoint & Tests**
  * **Target Files:** `rubric_engine.py`, `main.py`, `test_rubric_engine.py` (new)
  * **Exact Specification:**
    1. Implement `evaluate_against_rubric(student_response: str, normalized_rubric: dict[str, Any], *, language: str = "en") -> dict[str, Any]` using `chat_json(..., task_tier=TASK_FAST_JSON)` with deterministic criterion-keyword matching fallback when `MSOE_LLM_EXTERNAL=off`.
    2. Returns per-criterion marks, 4-dimension cognitive breakdown (`RECALL`, `UNDERSTAND`, `APPLY`, `ANALYZE`), and stages the result into `grade_submissions` (`source_system='igcse_ib_rubric'`) for coordinator sign-off.
    3. Expose `POST /api/v1/assessments/rubrics` and `POST /api/v1/assessments/evaluate-rubric` in `main.py`.
  * **Verification Gate:** `pytest test_rubric_engine.py -q`

---

### Epic 2: The eSIS / Phoenix RISE / ADEK PASS Visual DOM-Sinker & Regional ERP Bridges (Play #1)

**Goal:** Eliminate admin double-entry (`§1, §2.2, §5.2, §7.1`) by turning `ActionOutbox` into a verified portal writer for API-less government/corporate portals (`ADEK eSIS`, `ADEK PASS`, `GEMS Phoenix RISE`, `MoE / SPEA portals`) and adding instant CSV-drop ingestion for regional ERPs (`Orison`, `CampusCare`, `Taaleem`).


* [x] **Episode 2.1 — Regional ERP CSV-Drop Profiles (`orison`, `campuscare`, `taaleem`, `alef`)**
  * **Target Files:** `connectors/csv_drop/field_maps.py`, `connectors/csv_drop/connector.py`, `test_csv_drop.py`
  * **Exact Specification:**
    1. Add pre-built header alias maps in `connectors/csv_drop/field_maps.py` for:
       * **Orison ERP** & **CampusCare ERP** (the two dominant ERPs in UAE CBSE schools like DPS Ajman/Sharjah: `AdmissionNo`, `EmiratesIDNo`, `StudName`, `ClassSec`, `FeeBalance`, `MobileNo1`).
       * **Taaleem ERP** & **GEMS Phoenix RISE** exports (`PupilID`, `EIDNumber`, `YearGroup`, `Curriculum`, `ParentMobile`).
       * **Alef Education** export (`AlefStudentID`, `MoE_ID`, `LessonScore`, `Attempts`, `ProgressionStatus`).

* [x] **Episode 2.2 — Portal Selector Profiles & Pre-Save Visual Verification Gate (`integrations/dom_sinker/`)**
  * **Target Files:** `integrations/dom_sinker/__init__.py` (new), `integrations/dom_sinker/mapper.py` (new), `integrations/dom_sinker/sinker.py` (new)
  * **Exact Specification:**
    1. In `integrations/dom_sinker/mapper.py`, define portal field-selector maps for:
       * `adek_esis` (attendance, markbook reconciliation, student transfer fields)
       * `adek_pass` (Students of Determination IEP status, `individual_assistant_hours`, accommodations — closing `§5.2`)
       * `phoenix_rise` (GEMS attendance & pastoral records)
       * `moe_spea_portal` (Northern Emirates / Sharjah attendance & grade sync)
    2. Implement `resolve_form_fields(html_snapshot: str, portal_target: str, payload: dict[str, Any]) -> dict[str, Any]` mapping canonical payload keys to DOM selectors, with VLM/heuristic fallback when DOM class names shift.
    3. In `integrations/dom_sinker/sinker.py`, implement `DOMSinker.execute_sink(action_id: str, portal_target: str, payload: dict[str, Any], *, html_fixture: Optional[str] = None) -> dict[str, Any]`:
       * Populates fields, performs a **Pre-Save Readback Verification** (asserting every populated DOM field value matches `payload` 1:1), computes a deterministic SHA-256 evidence digest (`evidence_sha256`) + saves evidence metadata under `evidence/sinker/{action_id}.json`.
       * If any field readback mismatches `payload`, immediately aborts before clicking Save/Submit and raises `DOMParityMismatchError` so `ActionOutbox` marks the attempt `FAILED`.

* [x] **Episode 2.3 — Wire `DOMSinker` into `ActionOutbox` & End-to-End Tests**
  * **Target Files:** `main.py`, `test_dom_sinker.py` (new)
  * **Exact Specification:**
    1. Wire `POST /api/v1/sinker/execute` in `main.py` (and hook into approval execution for `SYNC_SEN_TO_ESIS_PASS`, `UPDATE_ATTENDANCE_EXCUSED`, and `SYNC_VERIFIED_GRADES`) so approved actions execute through `ActionOutbox` → `DOMSinker` and log `EVENT_SIDE_EFFECT` with `evidence_sha256` into `audit_log.py`.
  * **Verification Gate:** `pytest test_dom_sinker.py test_csv_drop.py -q`

────────────────────────────────────────────────────────────────────────────────

## 5. Ground-Level Prioritization for DPS Ajman & UAE School Group Meetings

> **Critical Jurisdiction Note (Corrected):**
> * **DPS Ajman** operates in the Emirate of Ajman under the **UAE Ministry of Education (MoE — Ajman Private Education Office)**, **not** SPEA.
> * **SPEA (Sharjah Private Education Authority)** regulates schools in the Emirate of **Sharjah** (such as DPS Sharjah or Sharjah Indian School).
> * Always address DPS Ajman leadership with **MoE (Ajman) + UAE Federal PDPL + 2025–26 Federal Attendance Policy** framing, while referencing **SPEA** only when discussing Sharjah sister schools or Northern Emirates cross-campus operations.

### Interview & Demo Sequence for DPS Ajman Headmaster

1. **Lead With Play #2 + Play #5: WhatsApp Compliance Bridge, 8 PM Curfew Gate & 2025–26 Attendance Engine (Epics 1 & 5)**
   * **Why it lands immediately at DPS Ajman:** High-volume CBSE schools in Ajman/Sharjah run on parent WhatsApp messages for morning absences, transport changes, and fee reminders, and many families have 2–4 siblings across primary and secondary grades.
   * **What to show live:**
     1. A parent sends an English or Arabic WhatsApp absence text → Alchemist scrubs PII (`pii_guard.py`), classifies the excuse, checks the **2025–26 UAE Attendance Policy** (Friday/holiday double-counting + Day `1→3→6→10→15` stage calculation), and stages `UPDATE_ATTENDANCE_EXCUSED` for human approval.
     2. A teacher queues a broadcast at 9:15 PM → Alchemist’s **8:00 PM GST Curfew Gate** automatically holds it until 7:00 AM GST and bundles sibling notifications into a single **English / Arabic RTL / Hindi** family digest.
   * **Question to ask the Headmaster:** *"How many hours every morning do your receptionists and class teachers spend copying parent WhatsApp absence messages into Orison/CampusCare—and how are you tracking Friday/holiday double-counting and Day 1-3-6-10-15 escalations under the 2025–26 attendance policy?"*

2. **Follow With Play #1: Ministry (`MoE / eSIS`) Portal DOM-Sinker & Orison/CampusCare Bridge (Epic 2)**
   * **Why it lands at DPS Ajman:** CBSE schools maintain an internal ERP (Orison or CampusCare) and must manually re-key attendance, marks, and transfer records into federal MoE portals.
   * **Question to ask the Headmaster:** *"How many staff hours per term are lost double-entering attendance, examination marks, and transfer certificates between your internal ERP and the Ministry portal?"*

3. **Close With Play #4 & Play #6: Automated SEN / Inclusion Graph + CBSE/IGCSE Rubric Engine (Epics 4 & 6)**
   * **Why it differentiates Alchemist from every local startup:** Show a 4-hop Neo4j regulatory graph query generating a citation-backed Inclusion & IEP audit report in seconds, plus CBSE/IGCSE step-wise mark-scheme evaluation—proving Alchemist is live infrastructure, not slideware like Weeklik or unvalidated OCR like Lunero.

────────────────────────────────────────────────────────────────────────────────

## 6. Master Verification Gate (Full Suite Acceptance Criteria)

Master verification command:

```bash
python validate_policy_pack.py policy_vault/ && \
pytest test_model_router.py test_inclusion_assistant.py test_whatsapp_bridge.py \
       test_family_inbox.py test_grade_integrity.py test_rubric_engine.py \
       test_dom_sinker.py test_csv_drop.py test_policy_pack.py test_security.py \
       test_api.py -q
```

**Definition of Done:**
* `validate_policy_pack.py` exits `0` with `0` violations and `0` warnings across all policies (`KHDA`, `ADEK`, `SPEA`, `MoE`, `MoHAP`, `Civil Defence`).
* All existing and new `pytest` suites pass with `MSOE_LLM_EXTERNAL=off` (proving 100% deterministic sovereign operation) and with `MSOE_MODEL_FAST=deepseek/deepseek-v4.1-flash-1017`.
* All 6 Market-Level Plays and all 7 previously missed audit gaps from the GCC Competitive Audit `.docx` are implemented, tested, and audit-logged.
