-- MSOE canonical schema.
-- Safe to run against a greenfield or existing database: every statement is
-- CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS /
-- ALTER TABLE ... ADD COLUMN IF NOT EXISTS.  Never DROPs data.

-- ---------------------------------------------------------------------------
-- schools (Wave O tenant registry — fresh installs)
-- ---------------------------------------------------------------------------
-- The always-run boot step in main.py applies the same additive DDL
-- (_SCHOOLS_DDL / _ensure_schools_schema) to existing databases, so this is
-- the greenfield copy, never the only migration path.  `sandbox` is the
-- per-tenant outbound hard-disable flag (docs/PROD-READINESS-PLAN.md §4).
CREATE TABLE IF NOT EXISTS schools (
    school_id    VARCHAR(64)  PRIMARY KEY,
    name         VARCHAR(256) NOT NULL DEFAULT '',
    timezone     VARCHAR(64)  NOT NULL DEFAULT 'Asia/Dubai',
    policy_pack  VARCHAR(128),
    sandbox      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- students
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS students (
    student_id         BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64)  NOT NULL DEFAULT 'default',
    source_student_id  VARCHAR(64),
    emirates_id        VARCHAR(15),
    first_name         VARCHAR(64)  NOT NULL,
    last_name          VARCHAR(64)  NOT NULL,
    gender             VARCHAR(10)  NOT NULL,
    -- M1: nullable — a missing DOB is NULL, never a fabricated date.
    date_of_birth      DATE,
    grade_level        SMALLINT     NOT NULL,
    curriculum_track   VARCHAR(16)  NOT NULL,
    school_name        VARCHAR(128) NOT NULL,
    emirate            VARCHAR(32)  NOT NULL,
    nationality        VARCHAR(64)  NOT NULL,
    parent_full_name   VARCHAR(128) NOT NULL,
    parent_email       VARCHAR(128) NOT NULL,
    -- ALAN-1 Day 12: the SIS-issued student address is the first routing
    -- choice for a student-facing circular.  Nullable: a school without one
    -- falls back to parent_email, never to a guessed address.
    student_email      VARCHAR(128),
    parent_phone       VARCHAR(20)  NOT NULL,
    vaccination_status VARCHAR(16)  NOT NULL,
    vaccination_expiry DATE,
    enrollment_date    DATE         NOT NULL,
    is_active          BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT students_grade_level_check     CHECK (grade_level BETWEEN 1 AND 12),
    CONSTRAINT students_curriculum_track_check CHECK (curriculum_track IN ('British','IB','CBSE','MoE')),
    CONSTRAINT students_vaccination_status_check CHECK (vaccination_status IN ('up_to_date','partial','expired','missing'))
);

-- Migration for tables created before school_id / source_student_id existed.
ALTER TABLE students ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
ALTER TABLE students ADD COLUMN IF NOT EXISTS source_student_id VARCHAR(64);
ALTER TABLE students ADD COLUMN IF NOT EXISTS student_email VARCHAR(128);
-- The old mock hash-synthesised emirates_id occupied a NOT NULL UNIQUE slot.
-- A missing national ID is NULL — never a fabricated one.
ALTER TABLE students ALTER COLUMN emirates_id DROP NOT NULL;

-- M1: a missing date of birth is NULL — never the old date(2015,1,1) default.
ALTER TABLE students ALTER COLUMN date_of_birth DROP NOT NULL;

-- Replace global-UNIQUE (emirates_id) with per-school composite.
ALTER TABLE students DROP CONSTRAINT IF EXISTS students_emirates_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS students_school_emirates_uidx
    ON students (school_id, emirates_id);
CREATE UNIQUE INDEX IF NOT EXISTS students_school_source_uidx
    ON students (school_id, source_student_id);
CREATE INDEX IF NOT EXISTS idx_students_curriculum ON students (curriculum_track);
CREATE INDEX IF NOT EXISTS idx_students_grade      ON students (grade_level);

-- Back-fill source_student_id from the old PK (it held the SIS-native id).
UPDATE students SET source_student_id = student_id::text
WHERE source_student_id IS NULL;

-- ---------------------------------------------------------------------------
-- attendance_logs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS attendance_logs (
    attendance_id   BIGSERIAL PRIMARY KEY,
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    student_id      BIGINT       NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    attendance_date DATE         NOT NULL,
    status          VARCHAR(16)  NOT NULL,
    minutes_present SMALLINT     NOT NULL DEFAULT 0,
    notes           VARCHAR(255),
    CONSTRAINT attendance_logs_status_check CHECK (status IN ('present','absent','late','excused'))
);

ALTER TABLE attendance_logs ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
-- Teacher Sector Step 1 (§4): provenance of the day's single row.  Existing
-- rows keep the 'sis' default; writers stamp their own value explicitly
-- (sis_adapter='sis', clinic_service='clinic', teacher register=
-- 'teacher_register').  Mirrored in main.py's always-run boot DDL.
ALTER TABLE attendance_logs ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT 'sis';
CREATE UNIQUE INDEX IF NOT EXISTS attendance_logs_student_date_uidx
    ON attendance_logs (student_id, attendance_date);
CREATE INDEX IF NOT EXISTS idx_attendance_status ON attendance_logs (status);

-- ---------------------------------------------------------------------------
-- fee_ledgers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fee_ledgers (
    fee_id         BIGSERIAL PRIMARY KEY,
    school_id      VARCHAR(64)   NOT NULL DEFAULT 'default',
    student_id     BIGINT        NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    invoice_number VARCHAR(32)   NOT NULL,
    term_label     VARCHAR(32)   NOT NULL,
    amount_due     NUMERIC(12,2) NOT NULL,
    amount_paid    NUMERIC(12,2) NOT NULL DEFAULT 0,
    currency       VARCHAR(3)    NOT NULL DEFAULT 'AED',
    due_date       DATE          NOT NULL,
    paid_date      DATE,
    status         VARCHAR(16)   NOT NULL,
    days_overdue   INTEGER       NOT NULL DEFAULT 0,
    notes          VARCHAR(255),
    CONSTRAINT fee_ledgers_amount_due_check  CHECK (amount_due  >= 0),
    CONSTRAINT fee_ledgers_amount_paid_check CHECK (amount_paid >= 0),
    CONSTRAINT fee_ledgers_status_check CHECK (status IN ('current','partial','overdue','paid','waived'))
);

ALTER TABLE fee_ledgers ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
-- invoice_number was globally UNIQUE — two schools both emitting INV-1 collided.
ALTER TABLE fee_ledgers DROP CONSTRAINT IF EXISTS fee_ledgers_invoice_number_key;
CREATE UNIQUE INDEX IF NOT EXISTS fee_ledgers_school_invoice_uidx
    ON fee_ledgers (school_id, invoice_number);
CREATE INDEX IF NOT EXISTS idx_fees_status  ON fee_ledgers (status);
CREATE INDEX IF NOT EXISTS idx_fees_student ON fee_ledgers (student_id);

-- ---------------------------------------------------------------------------
-- staff
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS staff (
    staff_id        SERIAL PRIMARY KEY,
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    source_staff_id VARCHAR(64),
    full_name       VARCHAR(128) NOT NULL,
    email           VARCHAR(128) NOT NULL,
    role            VARCHAR(32)  NOT NULL DEFAULT 'teacher',
    subjects        TEXT[]       NOT NULL DEFAULT '{}',
    is_available    BOOLEAN      NOT NULL DEFAULT TRUE,
    max_periods     SMALLINT     NOT NULL DEFAULT 6,
    assigned        SMALLINT     NOT NULL DEFAULT 0
);

ALTER TABLE staff ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
ALTER TABLE staff ADD COLUMN IF NOT EXISTS source_staff_id VARCHAR(64);
-- FX.3 cost-aware cover ranking (additive only). is_agency defaults false for
-- SIS-sourced staff; day_rate stays NULL when no rate is known (sorts last).
ALTER TABLE staff ADD COLUMN IF NOT EXISTS is_agency BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE staff ADD COLUMN IF NOT EXISTS day_rate NUMERIC(10,2);
ALTER TABLE staff DROP CONSTRAINT IF EXISTS staff_email_key;
CREATE UNIQUE INDEX IF NOT EXISTS staff_school_email_uidx
    ON staff (school_id, email);
CREATE UNIQUE INDEX IF NOT EXISTS staff_school_source_uidx
    ON staff (school_id, source_staff_id);

-- Back-fill source_staff_id from the old PK.
UPDATE staff SET source_staff_id = staff_id::text
WHERE source_staff_id IS NULL;

-- ---------------------------------------------------------------------------
-- leave_requests
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS leave_requests (
    leave_id   SERIAL PRIMARY KEY,
    school_id  VARCHAR(64)  NOT NULL DEFAULT 'default',
    staff_id   INTEGER      NOT NULL REFERENCES staff(staff_id),
    leave_date DATE         NOT NULL,
    periods    NUMERIC(4,2) NOT NULL DEFAULT 1.00,
    reason     VARCHAR(255),
    subject_needed VARCHAR(64),
    source_leave_id VARCHAR(64),
    status     VARCHAR(32)  NOT NULL DEFAULT 'PENDING_HUMAN_APPROVAL',
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS periods NUMERIC(4,2) NOT NULL DEFAULT 1.00;
ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS subject_needed VARCHAR(64);
ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS source_leave_id VARCHAR(64);
CREATE UNIQUE INDEX IF NOT EXISTS leave_requests_school_source_uidx
    ON leave_requests (school_id, source_leave_id);

-- ---------------------------------------------------------------------------
-- roi_events
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roi_events (
    roi_event_id  BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64)  NOT NULL DEFAULT 'default',
    engagement_id VARCHAR(64)  NOT NULL DEFAULT 'default',
    service       VARCHAR(64)  NOT NULL,
    unit          VARCHAR(64)  NOT NULL,
    qty           NUMERIC(12,2) NOT NULL DEFAULT 1,
    minutes_each  NUMERIC(8,2)  NOT NULL,
    role          VARCHAR(32)  NOT NULL,
    minutes_total NUMERIC(12,2) NOT NULL,
    detail        JSONB,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

ALTER TABLE roi_events ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
CREATE INDEX IF NOT EXISTS idx_roi_events_engagement ON roi_events (engagement_id);
CREATE INDEX IF NOT EXISTS idx_roi_events_service    ON roi_events (service);
CREATE INDEX IF NOT EXISTS idx_roi_events_created    ON roi_events (created_at);

-- ---------------------------------------------------------------------------
-- approval_actions  (durable ApprovalStore)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS approval_actions (
    action_id       VARCHAR(16)  PRIMARY KEY,
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    action          VARCHAR(64)  NOT NULL,
    category        VARCHAR(32)  NOT NULL DEFAULT 'WRITE',
    reason          TEXT         NOT NULL,
    payload         JSONB        NOT NULL DEFAULT '{}',
    status          VARCHAR(32)  NOT NULL DEFAULT 'PENDING_HUMAN_APPROVAL',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    resolved_at     TIMESTAMPTZ,
    resolution      VARCHAR(32),
    executed_result JSONB,
    release_at      TIMESTAMPTZ,
    deferred_reason VARCHAR(32),
    release_claimed_at TIMESTAMPTZ,
    execution_claimed_at TIMESTAMPTZ
);

ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS release_at TIMESTAMPTZ;
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS deferred_reason VARCHAR(32);
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS release_claimed_at TIMESTAMPTZ;
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS execution_claimed_at TIMESTAMPTZ;
-- Teacher Sector Step 0 (§3.4): grading publish proposals expire 7 days
-- after staging.  NULL on every other action in the pilot.
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
CREATE SEQUENCE IF NOT EXISTS approval_actions_seq START 1;
CREATE INDEX IF NOT EXISTS idx_approval_actions_status ON approval_actions (status);
CREATE INDEX IF NOT EXISTS idx_approval_actions_school  ON approval_actions (school_id);
CREATE INDEX IF NOT EXISTS idx_approval_actions_release
    ON approval_actions (release_at) WHERE status = 'PENDING_RELEASE';
CREATE INDEX IF NOT EXISTS idx_approval_actions_expires
    ON approval_actions (expires_at) WHERE status = 'PENDING_HUMAN_APPROVAL';

-- ---------------------------------------------------------------------------
-- action_outbox  (Phase G4: idempotent approved side effects)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS action_outbox (
    id              BIGSERIAL    PRIMARY KEY,
    idempotency_key TEXT         NOT NULL UNIQUE,
    action_id       VARCHAR(16)  NOT NULL,
    school_id       VARCHAR(64),
    target          VARCHAR(64)  NOT NULL,
    payload         JSONB        NOT NULL DEFAULT '{}',
    status          VARCHAR(16)  NOT NULL DEFAULT 'PENDING',
    attempts        INTEGER      NOT NULL DEFAULT 0,
    last_error      TEXT,
    result          JSONB,
    next_attempt_at TIMESTAMPTZ,
    dead_letter     BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
-- RBAC Phase C: tenant column for RLS.  Nullable on purpose: legacy rows
-- backfill from approval_actions at boot (db_config.backfill_action_outbox_school);
-- orphan rows stay NULL and are fail-closed under strict RLS.
ALTER TABLE action_outbox ADD COLUMN IF NOT EXISTS school_id VARCHAR(64);
CREATE INDEX IF NOT EXISTS idx_action_outbox_school ON action_outbox (school_id);
CREATE INDEX IF NOT EXISTS idx_action_outbox_status ON action_outbox (status);
CREATE INDEX IF NOT EXISTS idx_action_outbox_action ON action_outbox (action_id);
CREATE INDEX IF NOT EXISTS idx_action_outbox_due
    ON action_outbox (next_attempt_at) WHERE status = 'FAILED' AND dead_letter = FALSE;

-- ---------------------------------------------------------------------------
-- connector_state  (delta tokens / watermarks per connector + school_id)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS connector_state (
    connector   VARCHAR(64)  NOT NULL,
    school_id   VARCHAR(64)  NOT NULL,
    state_key   VARCHAR(64)  NOT NULL,
    state_value TEXT,
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (connector, school_id, state_key)
);
CREATE INDEX IF NOT EXISTS idx_connector_state_school ON connector_state (school_id);

-- ---------------------------------------------------------------------------
-- audit_log  (Phase 6 / K.5 — who did what, when, with what outcome)
-- Every approval decision, every side effect executed, every sync run and
-- every auth rejection.  Retention: MSOE_RETENTION_DAYS via retention_sweep.py
-- (see docs/compliance/DATA-RESIDENCY.md).  Never stores secret values.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGSERIAL    PRIMARY KEY,
    school_id   VARCHAR(64)  NOT NULL DEFAULT 'default',
    actor       VARCHAR(128) NOT NULL,
    event_type  VARCHAR(48)  NOT NULL,
    action      VARCHAR(128) NOT NULL,
    outcome     VARCHAR(64)  NOT NULL,
    detail      JSONB        NOT NULL DEFAULT '{}',
    occurred_at TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_audit_log_school ON audit_log (school_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_audit_log_type   ON audit_log (event_type);
CREATE INDEX IF NOT EXISTS idx_audit_log_when   ON audit_log (occurred_at);

-- ---------------------------------------------------------------------------
-- sen_profiles / sen_interventions  (Play #4 — SEN & inclusion compliance)
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- consent_tokens  (Play #2 — single-use PDPL e-transaction consent)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS consent_tokens (
    token_hash        VARCHAR(64) PRIMARY KEY,
    school_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id        BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
    policy_slug       VARCHAR(128) NOT NULL,
    expires_at        TIMESTAMPTZ NOT NULL,
    consumed_at       TIMESTAMPTZ,
    signer_ip         VARCHAR(64),
    signer_user_agent VARCHAR(255),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_consent_tokens_school ON consent_tokens (school_id, expires_at);

-- ---------------------------------------------------------------------------
-- family grouping + family_notifications  (Play #5 — unified family inbox)
-- ---------------------------------------------------------------------------
ALTER TABLE students ADD COLUMN IF NOT EXISTS family_id VARCHAR(64);
ALTER TABLE students ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(8) NOT NULL DEFAULT 'en';
CREATE INDEX IF NOT EXISTS idx_students_family ON students (school_id, family_id);

-- M1: only backfill family_id from a real, unmasked phone (>= 7 digits).
-- Missing/masked/default phones must never merge into one shared family.
UPDATE students
SET family_id = school_id || ':' || regexp_replace(coalesce(parent_phone, ''), '[^0-9]', '', 'g')
WHERE family_id IS NULL
  AND coalesce(parent_phone, '') <> ''
  AND coalesce(parent_phone, '') NOT LIKE '%*%'
  AND length(regexp_replace(coalesce(parent_phone, ''), '[^0-9]', '', 'g')) >= 7;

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
CREATE INDEX IF NOT EXISTS idx_family_notifications_inbox ON family_notifications (school_id, family_id, dispatched, created_at DESC);

-- ---------------------------------------------------------------------------
-- attendance_outreach  (attendance escalation → approved WhatsApp/email)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS attendance_outreach (
    outreach_id      BIGSERIAL PRIMARY KEY,
    batch_id         VARCHAR(32)  NOT NULL,
    school_id        VARCHAR(64)  NOT NULL DEFAULT 'default',
    student_id       BIGINT       NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    outreach_key     VARCHAR(64)  NOT NULL UNIQUE,
    channel          VARCHAR(16)  NOT NULL,
    escalation_stage VARCHAR(40)  NOT NULL,
    effective_days   NUMERIC(5,2) NOT NULL,
    absence_dates    JSONB        NOT NULL DEFAULT '[]',
    language         VARCHAR(8)   NOT NULL DEFAULT 'en',
    status           VARCHAR(24)  NOT NULL DEFAULT 'STAGED',
    approval_id      VARCHAR(16),
    outbox_id        BIGINT,
    provider_message_id VARCHAR(128),
    last_error       TEXT,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    sent_at          TIMESTAMPTZ,
    delivered_at     TIMESTAMPTZ,
    read_at          TIMESTAMPTZ
);
ALTER TABLE attendance_outreach ADD COLUMN IF NOT EXISTS provider_message_id VARCHAR(128);
ALTER TABLE attendance_outreach ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
ALTER TABLE attendance_outreach ADD COLUMN IF NOT EXISTS read_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_student
    ON attendance_outreach (school_id, student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_batch
    ON attendance_outreach (batch_id);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_status
    ON attendance_outreach (school_id, status);
CREATE INDEX IF NOT EXISTS idx_attendance_outreach_provider
    ON attendance_outreach (school_id, provider_message_id);

-- ---------------------------------------------------------------------------
-- school_calendar  (holiday dates used by attendance effective-day math)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS school_calendar (
    calendar_id     BIGSERIAL PRIMARY KEY,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    calendar_date   DATE        NOT NULL,
    kind            VARCHAR(24) NOT NULL DEFAULT 'PUBLIC_HOLIDAY',
    label           VARCHAR(128),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (school_id, calendar_date, kind)
);
CREATE INDEX IF NOT EXISTS idx_school_calendar_window
    ON school_calendar (school_id, calendar_date);

-- ---------------------------------------------------------------------------
-- grade_submissions  (Play #3 — grade integrity & adjudication SLA)
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- assessment_rubrics  (Play #6 — IGCSE / IB / CBSE / MoE rubric engine)
-- ---------------------------------------------------------------------------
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

-- ---------------------------------------------------------------------------
-- agent_runs  (AgentRun — one goal, one plan, one auditable outcome)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id         VARCHAR(24)  PRIMARY KEY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    actor          VARCHAR(128) NOT NULL,
    session_role   VARCHAR(32)  NOT NULL DEFAULT 'service',
    goal           TEXT         NOT NULL,
    goal_digest    VARCHAR(64)  NOT NULL,
    intent         VARCHAR(48),
    status         VARCHAR(24)  NOT NULL DEFAULT 'PLANNING'
                   CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                                     'SUCCEEDED','REFUSED','BUDGET_EXCEEDED',
                                     'FAILED','CANCELLED','NEEDS_INPUT')),
    plan           JSONB        NOT NULL DEFAULT '[]',
    plan_version   SMALLINT     NOT NULL DEFAULT 1,
    outcome        JSONB,
    refusal_code   VARCHAR(48),
    refusal_reason TEXT,
    steps_used     SMALLINT     NOT NULL DEFAULT 0,
    max_steps      SMALLINT     NOT NULL DEFAULT 8,
    llm_calls      SMALLINT     NOT NULL DEFAULT 0,
    max_llm_calls  SMALLINT     NOT NULL DEFAULT 6,
    deadline_at    TIMESTAMPTZ,
    started_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at       TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_school  ON agent_runs (school_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_runs_status  ON agent_runs (status);
CREATE INDEX IF NOT EXISTS idx_agent_runs_digest  ON agent_runs (school_id, goal_digest);

-- Widen the run status CHECK for the Alan Brain clarification state.
-- A CHECK cannot be altered in place in PostgreSQL, so this drops and re-adds
-- the same constraint. It rewrites no rows and only admits one new value; the
-- fresh-install CREATE TABLE above already includes NEEDS_INPUT.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_runs'::regclass
          AND conname = 'agent_runs_status_check'
          AND pg_get_constraintdef(oid) NOT LIKE '%NEEDS_INPUT%'
    ) THEN
        ALTER TABLE agent_runs DROP CONSTRAINT IF EXISTS agent_runs_status_check;
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_status_check
            CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                             'SUCCEEDED','REFUSED','BUDGET_EXCEEDED',
                             'FAILED','CANCELLED','NEEDS_INPUT'));
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- agent_steps  (one row per plan step, tool call, revision or refusal)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_steps (
    step_id      BIGSERIAL    PRIMARY KEY,
    run_id       VARCHAR(24)  NOT NULL REFERENCES agent_runs(run_id) ON DELETE CASCADE,
    school_id    VARCHAR(64)  NOT NULL DEFAULT 'default',
    step_no      SMALLINT     NOT NULL,
    phase        VARCHAR(16)  NOT NULL DEFAULT 'ACT'
                 CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE','PROPOSE')),
    tool         VARCHAR(64),
    args         JSONB        NOT NULL DEFAULT '{}',
    args_digest  VARCHAR(64),
    status       VARCHAR(24)  NOT NULL DEFAULT 'PENDING'
                 CHECK (status IN ('PENDING','EXECUTED','REJECTED','REFUSED',
                                   'PROPOSED','ERROR','SKIPPED')),
    observation  JSONB,
    evidence     JSONB        NOT NULL DEFAULT '[]',
    error_code   VARCHAR(48),
    error_detail TEXT,
    approval_id  VARCHAR(16),
    outbox_id    BIGINT,
    duration_ms  INTEGER,
    started_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ended_at     TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_steps_run_step_uidx ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_run    ON agent_steps (run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_agent_steps_school ON agent_steps (school_id, started_at DESC);

-- Widen the phase CHECK on databases created before PROPOSE / ALAN-1 phases
-- existed.  Constraint swap only: no column and no row is dropped.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_steps'::regclass
          AND conname = 'agent_steps_phase_check'
          AND pg_get_constraintdef(oid) LIKE '%MEMORY%'
    ) THEN
        ALTER TABLE agent_steps DROP CONSTRAINT IF EXISTS agent_steps_phase_check;
        ALTER TABLE agent_steps ADD CONSTRAINT agent_steps_phase_check
            CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE','PROPOSE',
                             'ROUTE','SUBAGENT','SYNTHESIS','ARTIFACT','MEMORY'));
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- Clinic (G7 amendment CLINIC-1, post-qualification)
-- Medical data is school-owned; clinic tables are NOT in retention_sweep.py.
-- ---------------------------------------------------------------------------
ALTER TABLE consent_tokens
    ADD COLUMN IF NOT EXISTS consent_given BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS clinic_student_profiles (
    profile_id              BIGSERIAL PRIMARY KEY,
    school_id               VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id              BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    allergies               JSONB NOT NULL DEFAULT '[]'::jsonb,
    chronic_conditions      JSONB NOT NULL DEFAULT '[]'::jsonb,
    emergency_contact_name  VARCHAR(128),
    emergency_contact_phone VARCHAR(32),
    notes                   TEXT,
    updated_by              VARCHAR(128),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_student_profiles_school_student_uidx
    ON clinic_student_profiles (school_id, student_id);

CREATE TABLE IF NOT EXISTS clinic_episodes (
    episode_id                BIGSERIAL PRIMARY KEY,
    school_id                 VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id                BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    opened_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at                 TIMESTAMPTZ,
    opened_by                 VARCHAR(128) NOT NULL,
    arrival_source            VARCHAR(32) NOT NULL DEFAULT 'walk_in',
    presenting_complaint      VARCHAR(64) NOT NULL,
    complaint_detail          TEXT,
    triage_level              VARCHAR(16) NOT NULL DEFAULT 'routine',
    temperature_c             NUMERIC(3,1),
    observations              JSONB NOT NULL DEFAULT '{}'::jsonb,
    disposition_recommendation JSONB NOT NULL DEFAULT '{}'::jsonb,
    disposition_reason        TEXT,
    attendance_effect         VARCHAR(24) NOT NULL DEFAULT 'none',
    attendance_minutes        SMALLINT,
    attendance_approval_id    VARCHAR(16),
    notification_required     BOOLEAN NOT NULL DEFAULT FALSE,
    notification_approval_id  VARCHAR(16),
    outcome                   VARCHAR(32),
    follow_up_due             DATE,
    safeguarding_flag         BOOLEAN NOT NULL DEFAULT FALSE,
    status                    VARCHAR(24) NOT NULL DEFAULT 'OPEN',
    incomplete_reason         TEXT,
    episode_hash              VARCHAR(64),
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_episodes_arrival_check CHECK (
        arrival_source IN ('walk_in','teacher_referral','self_referral','emergency')),
    CONSTRAINT clinic_episodes_triage_check CHECK (
        triage_level IN ('routine','urgent','emergency')),
    CONSTRAINT clinic_episodes_temperature_check CHECK (
        temperature_c IS NULL OR temperature_c BETWEEN 30.0 AND 45.0),
    CONSTRAINT clinic_episodes_attendance_check CHECK (
        attendance_effect IN ('none','medical_excused','partial_day','sent_home')),
    CONSTRAINT clinic_episodes_outcome_check CHECK (
        outcome IS NULL OR outcome IN ('returned_to_class','collected_by_parent',
                                       'hospital','sent_home_alone','referred_external')),
    CONSTRAINT clinic_episodes_status_check CHECK (
        status IN ('OPEN','AWAITING_ATTENDANCE','AWAITING_NOTIFICATION',
                   'CLOSED','INCOMPLETE'))
);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_student_opened_idx
    ON clinic_episodes (school_id, student_id, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_status_opened_idx
    ON clinic_episodes (school_id, status, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_school_complaint_opened_idx
    ON clinic_episodes (school_id, presenting_complaint, opened_at DESC);
CREATE INDEX IF NOT EXISTS clinic_episodes_followup_due_idx
    ON clinic_episodes (school_id, follow_up_due) WHERE follow_up_due IS NOT NULL;

CREATE TABLE IF NOT EXISTS clinic_observations (
    observation_id BIGSERIAL PRIMARY KEY,
    school_id      VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id     BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id     BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    observed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    kind           VARCHAR(24) NOT NULL DEFAULT 'symptom',
    code           VARCHAR(64) NOT NULL,
    value_text     TEXT,
    value_num      NUMERIC(8,2),
    unit           VARCHAR(16),
    recorded_by    VARCHAR(128) NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_observations_kind_check CHECK (
        kind IN ('symptom','vital','note','injury','exposure'))
);
CREATE INDEX IF NOT EXISTS clinic_observations_school_student_idx
    ON clinic_observations (school_id, student_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS clinic_observations_episode_idx
    ON clinic_observations (school_id, episode_id, observed_at);

CREATE TABLE IF NOT EXISTS clinic_actions (
    clinic_action_id BIGSERIAL PRIMARY KEY,
    school_id        VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id       BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id       BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    action_code      VARCHAR(32) NOT NULL,
    status           VARCHAR(24) NOT NULL DEFAULT 'DONE',
    detail           JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_id      VARCHAR(16),
    acted_by         VARCHAR(128) NOT NULL,
    acted_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_actions_code_check CHECK (
        action_code IN ('rest','medication','first_aid','contact_parent',
                        'send_home','return_to_class','refer_external',
                        'emergency_response')),
    CONSTRAINT clinic_actions_status_check CHECK (
        status IN ('DONE','PENDING_APPROVAL','REFUSED','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_actions_episode_idx
    ON clinic_actions (school_id, episode_id, acted_at);
CREATE INDEX IF NOT EXISTS clinic_actions_school_student_idx
    ON clinic_actions (school_id, student_id, acted_at DESC);

CREATE TABLE IF NOT EXISTS clinic_medications (
    medication_id       BIGSERIAL PRIMARY KEY,
    school_id           VARCHAR(64) NOT NULL DEFAULT 'default',
    episode_id          BIGINT NOT NULL REFERENCES clinic_episodes(episode_id) ON DELETE CASCADE,
    student_id          BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    medication_code     VARCHAR(64) NOT NULL,
    medication_name     VARCHAR(128) NOT NULL,
    dose                VARCHAR(64) NOT NULL,
    route               VARCHAR(24) NOT NULL DEFAULT 'oral',
    consent_token_hash  VARCHAR(64),
    consent_policy_slug VARCHAR(128),
    allergy_check       JSONB NOT NULL DEFAULT '{}'::jsonb,
    status              VARCHAR(24) NOT NULL DEFAULT 'PENDING_APPROVAL',
    refusal_code        VARCHAR(48),
    refusal_reason      TEXT,
    approval_id         VARCHAR(16),
    administered_by     VARCHAR(128),
    administered_at     TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_medications_route_check CHECK (
        route IN ('oral','topical','inhaled','injected','nasal','other')),
    CONSTRAINT clinic_medications_status_check CHECK (
        status IN ('PENDING_APPROVAL','ADMINISTERED','REFUSED','REJECTED','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_medications_school_student_idx
    ON clinic_medications (school_id, student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS clinic_medications_episode_idx
    ON clinic_medications (school_id, episode_id, created_at);
CREATE INDEX IF NOT EXISTS clinic_medications_school_status_idx
    ON clinic_medications (school_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS clinic_followups (
    followup_id   BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    student_id    BIGINT REFERENCES students(student_id) ON DELETE CASCADE,
    episode_id    BIGINT REFERENCES clinic_episodes(episode_id) ON DELETE SET NULL,
    source        VARCHAR(24) NOT NULL DEFAULT 'manual',
    reason_code   VARCHAR(64) NOT NULL,
    reason        TEXT NOT NULL,
    detail        JSONB NOT NULL DEFAULT '{}'::jsonb,
    owner         VARCHAR(64) NOT NULL DEFAULT 'wellbeing_team',
    due_date      DATE NOT NULL,
    status        VARCHAR(24) NOT NULL DEFAULT 'OPEN',
    completed_at  TIMESTAMPTZ,
    completed_by  VARCHAR(128),
    created_by    VARCHAR(128) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT clinic_followups_source_check CHECK (
        source IN ('manual','repeat_visit','outbreak','safeguarding',
                   'incomplete_episode','medication','absence_correlation')),
    CONSTRAINT clinic_followups_status_check CHECK (
        status IN ('OPEN','DONE','CANCELLED'))
);
CREATE INDEX IF NOT EXISTS clinic_followups_school_status_due_idx
    ON clinic_followups (school_id, status, due_date);
CREATE UNIQUE INDEX IF NOT EXISTS clinic_followups_open_uidx
    ON clinic_followups (school_id, COALESCE(student_id, 0), reason_code)
    WHERE status = 'OPEN';


-- ---------------------------------------------------------------------------
-- GRADING-1 (post-qualification) — assessments, submissions, evidence, runs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS grading_assessments (
    assessment_id      BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    title              VARCHAR(160) NOT NULL,
    subject            VARCHAR(64) NOT NULL,
    grade_level        SMALLINT NOT NULL,
    curriculum_track   VARCHAR(16) NOT NULL,
    language           VARCHAR(8) NOT NULL DEFAULT 'en',
    total_marks        NUMERIC(7,2) NOT NULL DEFAULT 0,
    rubric_code        VARCHAR(64),
    grade_boundaries   JSONB NOT NULL DEFAULT '{}'::jsonb,
    status             VARCHAR(24) NOT NULL DEFAULT 'DRAFT',
    created_by         VARCHAR(128) NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_assessments_track_check CHECK (
        curriculum_track IN ('British','IB','CBSE','MoE')),
    CONSTRAINT grading_assessments_status_check CHECK (
        status IN ('DRAFT','ACTIVE','ARCHIVED'))
);
CREATE INDEX IF NOT EXISTS grading_assessments_school_subject_idx
    ON grading_assessments (school_id, subject, grade_level);

CREATE TABLE IF NOT EXISTS grading_questions (
    question_id        BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    assessment_id      BIGINT NOT NULL REFERENCES grading_assessments(assessment_id) ON DELETE CASCADE,
    question_no        SMALLINT NOT NULL,
    question_type      VARCHAR(24) NOT NULL,
    prompt             TEXT NOT NULL,
    max_marks          NUMERIC(6,2) NOT NULL,
    answer_key         JSONB NOT NULL DEFAULT '{}'::jsonb,
    rubric             JSONB NOT NULL DEFAULT '{}'::jsonb,
    cognitive_dimension VARCHAR(16),
    language           VARCHAR(8) NOT NULL DEFAULT 'en',
    media_required     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_questions_type_check CHECK (
        question_type IN ('mcq','multi_select','numeric','short_answer',
                          'structured','essay','math_working','file_upload')),
    CONSTRAINT grading_questions_marks_check CHECK (max_marks > 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_questions_assessment_no_uidx
    ON grading_questions (assessment_id, question_no);

CREATE TABLE IF NOT EXISTS grading_submissions (
    submission_id      BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    assessment_id      BIGINT NOT NULL REFERENCES grading_assessments(assessment_id) ON DELETE CASCADE,
    student_id         BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    external_submission_id VARCHAR(128),
    source_system      VARCHAR(32) NOT NULL DEFAULT 'manual',
    status             VARCHAR(24) NOT NULL DEFAULT 'RECEIVED',
    total_score        NUMERIC(7,2),
    max_score          NUMERIC(7,2),
    percentage         NUMERIC(5,2),
    confidence         NUMERIC(4,3),
    final_grade        VARCHAR(8),
    engine             VARCHAR(32),
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    review_reasons     JSONB NOT NULL DEFAULT '[]'::jsonb,
    anomaly_reasons    JSONB NOT NULL DEFAULT '[]'::jsonb,
    grading_run_id     VARCHAR(24),
    evidence_hash      VARCHAR(64),
    graded_at          TIMESTAMPTZ,
    published_at       TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_submissions_source_check CHECK (
        source_system IN ('manual','csv','sis','alef','arabits','other')),
    CONSTRAINT grading_submissions_status_check CHECK (
        status IN ('RECEIVED','GRADING','DRAFT','NEEDS_REVIEW','READY',
                   'PENDING_APPROVAL','PUBLISHED','REFUSED'))
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_submissions_external_uidx
    ON grading_submissions (school_id, assessment_id, external_submission_id)
    WHERE external_submission_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS grading_submissions_queue_idx
    ON grading_submissions (school_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS grading_answers (
    answer_id          BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    question_id        BIGINT NOT NULL REFERENCES grading_questions(question_id) ON DELETE CASCADE,
    response_text      TEXT,
    response_media_ref TEXT,
    ocr_text           TEXT,
    ocr_confidence     NUMERIC(4,3),
    score              NUMERIC(6,2),
    max_score          NUMERIC(6,2) NOT NULL,
    confidence         NUMERIC(4,3),
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    review_reasons     JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence           JSONB NOT NULL DEFAULT '[]'::jsonb,
    engine             VARCHAR(32),
    graded_at          TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_answers_score_check CHECK (
        score IS NULL OR score >= 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS grading_answers_submission_question_uidx
    ON grading_answers (submission_id, question_id);

CREATE TABLE IF NOT EXISTS grading_reviews (
    review_id          BIGSERIAL PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    answer_id          BIGINT REFERENCES grading_answers(answer_id) ON DELETE SET NULL,
    reviewer           VARCHAR(128) NOT NULL,
    decision           VARCHAR(24) NOT NULL,
    previous_score     NUMERIC(6,2),
    new_score          NUMERIC(6,2),
    reason             TEXT NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT grading_reviews_decision_check CHECK (
        decision IN ('ACCEPT','OVERRIDE','REJECT'))
);
CREATE INDEX IF NOT EXISTS grading_reviews_submission_idx
    ON grading_reviews (school_id, submission_id, created_at DESC);

CREATE TABLE IF NOT EXISTS grading_runs (
    run_id             VARCHAR(24) PRIMARY KEY,
    school_id          VARCHAR(64) NOT NULL DEFAULT 'default',
    submission_id      BIGINT NOT NULL REFERENCES grading_submissions(submission_id) ON DELETE CASCADE,
    status             VARCHAR(24) NOT NULL DEFAULT 'RUNNING',
    engine             VARCHAR(32),
    model              VARCHAR(64),
    prompt_digest      VARCHAR(64),
    llm_calls          SMALLINT NOT NULL DEFAULT 0,
    latency_ms         INTEGER,
    evidence_hash      VARCHAR(64),
    error_detail       TEXT,
    started_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at           TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS grading_runs_submission_idx
    ON grading_runs (school_id, submission_id, started_at DESC);

DO $$
BEGIN
    IF to_regclass('public.grade_submissions') IS NOT NULL THEN
        ALTER TABLE grade_submissions
            ADD COLUMN IF NOT EXISTS grading_submission_id BIGINT;
        ALTER TABLE grade_submissions
            DROP CONSTRAINT IF EXISTS grade_submissions_source_check;
        ALTER TABLE grade_submissions
            ADD CONSTRAINT grade_submissions_source_check CHECK (
                source_system IN ('alef','arabits','lunero','manual','sis',
                                  'igcse_ib_rubric','alchemist_grading'));
        CREATE UNIQUE INDEX IF NOT EXISTS grade_submissions_grading_uidx
            ON grade_submissions (school_id, grading_submission_id)
            WHERE grading_submission_id IS NOT NULL;
    END IF;
END $$;

-- Teacher Sector Step 0 (§3.1) — principal/front-office class assignments.
-- Mirrored in grading_engine.GRADING_DDL and the always-run main.py boot
-- (_TEACHER_CLASS_DDL).  class_ref is the Step-0 grade-token vocabulary
-- matched against students.grade_level (see grading_engine).
CREATE TABLE IF NOT EXISTS teacher_class_assignments (
    school_id  VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id  VARCHAR(128) NOT NULL,
    class_ref  VARCHAR(128) NOT NULL,
    scope_kind VARCHAR(16)  NOT NULL DEFAULT 'class',
    created_by VARCHAR(128) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, class_ref, scope_kind),
    CONSTRAINT teacher_class_scope_kind_check CHECK (
        scope_kind IN ('class', 'department'))
);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_person
    ON teacher_class_assignments (school_id, person_id);
CREATE INDEX IF NOT EXISTS idx_teacher_class_assignments_class
    ON teacher_class_assignments (school_id, class_ref, scope_kind);

-- Teacher Sector Step 2a (§5.1–§5.3) — Mark Book saved column mappings and
-- per-teacher quiet-check suppressions.  Mirrored in
-- grading_engine.GRADING_DDL and the always-run main.py boot
-- (_MARKBOOK_DDL).  Mappings are teacher-local, keyed by
-- (school_id, person_id, headers_fingerprint).
CREATE TABLE IF NOT EXISTS markbook_mappings (
    school_id           VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id           VARCHAR(128) NOT NULL,
    headers_fingerprint VARCHAR(64)  NOT NULL,
    mapping             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    headers             JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id, headers_fingerprint)
);
CREATE TABLE IF NOT EXISTS markbook_check_suppressions (
    suppression_id BIGINT       PRIMARY KEY GENERATED BY DEFAULT AS IDENTITY,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id      VARCHAR(128) NOT NULL,
    check_code     VARCHAR(64)  NOT NULL,
    student_id     BIGINT,
    assessment_id  BIGINT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_markbook_suppressions_person
    ON markbook_check_suppressions (school_id, person_id, check_code);

-- Teacher Sector Step 2b (§5.5–§5.6) — sampled bulk moderation batches and
-- their per-row review record.  Mirrored in grading_engine.GRADING_DDL and
-- the always-run main.py boot (_MODERATION_DDL).
CREATE TABLE IF NOT EXISTS moderation_batches (
    batch_id           VARCHAR(64)  NOT NULL PRIMARY KEY,
    school_id          VARCHAR(64)  NOT NULL DEFAULT 'default',
    grade_level        SMALLINT     NOT NULL,
    assessment_ids     JSONB        NOT NULL DEFAULT '[]'::jsonb,
    created_by         VARCHAR(128) NOT NULL,
    status             VARCHAR(24)  NOT NULL DEFAULT 'COLLECTING',
    seed               VARCHAR(128) NOT NULL,
    total_submissions  INTEGER      NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT moderation_batches_status_check CHECK (
        status IN ('COLLECTING', 'READY', 'PUBLISH_REQUESTED'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_batches_school_grade
    ON moderation_batches (school_id, grade_level, created_at DESC);
CREATE TABLE IF NOT EXISTS moderation_reviews (
    batch_id       VARCHAR(64)  NOT NULL,
    school_id      VARCHAR(64)  NOT NULL DEFAULT 'default',
    answer_id      BIGINT       NOT NULL,
    submission_id  BIGINT       NOT NULL,
    student_id     BIGINT       NOT NULL,
    assessment_id  BIGINT       NOT NULL,
    score          NUMERIC(6,2),
    reason         VARCHAR(16)  NOT NULL,
    reviewer_id    VARCHAR(128),
    decision       VARCHAR(16),
    adjusted_score NUMERIC(6,2),
    review_note    TEXT         NOT NULL DEFAULT '',
    reviewed_at    TIMESTAMPTZ,
    PRIMARY KEY (batch_id, answer_id),
    CONSTRAINT moderation_reviews_reason_check CHECK (
        reason IN ('flagged', 'random', 'extreme')),
    CONSTRAINT moderation_reviews_decision_check CHECK (
        decision IS NULL OR decision IN ('confirm', 'adjust'))
);
CREATE INDEX IF NOT EXISTS idx_moderation_reviews_school_batch
    ON moderation_reviews (school_id, batch_id);

-- ALAN-1 Day 1 schema — mirrored verbatim from alan/ddl.py:ALAN_DDL.
-- Keep the two copies byte-identical; test_alan_schema.py fails on drift.
-- ---------------------------------------------------------------------------
-- ALAN-1 (Day 1) — Alan runtime, memory, artifacts, connectors, voice,
-- timetable and sports.  Additive only.
-- ---------------------------------------------------------------------------

-- M1 rejection reconciler needs the human's reason as a column, not as
-- free text parsed out of an audit detail blob.
ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS rejection_reason TEXT;

-- Chat ownership on the existing run ledger.  No FK to chat_threads here:
-- this statement must stay valid on databases where the Alan tables are
-- created later in the same file.
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS thread_id VARCHAR(24);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS parent_run_id VARCHAR(24);
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS agent_name VARCHAR(32);
CREATE INDEX IF NOT EXISTS idx_agent_runs_thread
    ON agent_runs (school_id, thread_id, started_at DESC);

-- Widen the enum-like CHECK so Alan phases are admissible.  This swaps a
-- constraint, never a row: no column and no data is dropped.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_steps'::regclass
          AND conname = 'agent_steps_phase_check'
          AND pg_get_constraintdef(oid) LIKE '%MEMORY%'
    ) THEN
        ALTER TABLE agent_steps DROP CONSTRAINT IF EXISTS agent_steps_phase_check;
        ALTER TABLE agent_steps ADD CONSTRAINT agent_steps_phase_check
            CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE','PROPOSE',
                             'ROUTE','SUBAGENT','SYNTHESIS','ARTIFACT','MEMORY'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS chat_threads (
    thread_id       VARCHAR(24) PRIMARY KEY,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    created_by      VARCHAR(128) NOT NULL,
    title           VARCHAR(200) NOT NULL DEFAULT 'New conversation',
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
                    CHECK (status IN ('ACTIVE','ARCHIVED','CLOSED')),
    last_message_at TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_chat_threads_school
    ON chat_threads (school_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_threads_actor
    ON chat_threads (school_id, created_by, updated_at DESC);

-- A proactive item opens exactly one conversation per person.  The event id
-- is workspace provenance, not a school record: it lets reopening a caught
-- card return the same transcript instead of spawning duplicates.
ALTER TABLE chat_threads
    ADD COLUMN IF NOT EXISTS source_event_id BIGINT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_threads_source_event
    ON chat_threads (school_id, created_by, source_event_id)
    WHERE source_event_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id      VARCHAR(24) PRIMARY KEY,
    thread_id       VARCHAR(24) NOT NULL
                    REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
    school_id       VARCHAR(64) NOT NULL DEFAULT 'default',
    role            VARCHAR(16) NOT NULL
                    CHECK (role IN ('user','assistant','system','tool')),
    content         TEXT NOT NULL,
    run_id          VARCHAR(24),
    evidence        JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_thread
    ON chat_messages (thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_chat_messages_school
    ON chat_messages (school_id, created_at DESC);

-- Day 2 extension: the answer's typed blocks (metric/table/clause/graph).
-- Derived from the run trace and stored with the message so a transcript
-- replay is stable and the UI never has to ask a model what to draw.
ALTER TABLE chat_messages
    ADD COLUMN IF NOT EXISTS blocks JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS chat_artifacts (
    artifact_id      VARCHAR(24) PRIMARY KEY,
    school_id        VARCHAR(64) NOT NULL DEFAULT 'default',
    thread_id        VARCHAR(24)
                     REFERENCES chat_threads(thread_id) ON DELETE SET NULL,
    run_id           VARCHAR(24),
    kind             VARCHAR(8) NOT NULL
                     CHECK (kind IN ('DOCX','XLSX','PPTX','PDF')),
    filename         VARCHAR(255) NOT NULL,
    mime_type        VARCHAR(128) NOT NULL,
    bytes            BIGINT NOT NULL DEFAULT 0,
    sha256           CHAR(64),
    template_id      BIGINT,
    template_version SMALLINT,
    spec_hash        CHAR(64),
    citations        JSONB NOT NULL DEFAULT '[]'::jsonb,
    as_of            VARCHAR(32),
    status           VARCHAR(16) NOT NULL DEFAULT 'READY'
                     CHECK (status IN ('READY','FAILED','EXPIRED')),
    expires_at       TIMESTAMPTZ,
    created_by       VARCHAR(128) NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_chat_artifacts_school
    ON chat_artifacts (school_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_artifacts_thread
    ON chat_artifacts (thread_id, created_at DESC);
-- Day 10: the artifact viewer shows the citations and as-of that were in force
-- at render time. Additive and defaulted so an existing registry row stays
-- readable; the file itself remains the source of truth for counts and hashes.
ALTER TABLE chat_artifacts
    ADD COLUMN IF NOT EXISTS citations JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE chat_artifacts
    ADD COLUMN IF NOT EXISTS as_of VARCHAR(32);

CREATE TABLE IF NOT EXISTS chat_thread_reads (
    thread_id     VARCHAR(24) NOT NULL
                  REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    actor         VARCHAR(128) NOT NULL,
    last_read_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (thread_id, actor)
);

-- Non-authoritative preferences only.  Never student names, contacts,
-- clinic detail, grades or secrets (see PLAN.md §7).
CREATE TABLE IF NOT EXISTS agent_memory (
    memory_id     BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    actor         VARCHAR(128) NOT NULL,
    scope         VARCHAR(16) NOT NULL
                  CHECK (scope IN ('user','school','workflow')),
    key           VARCHAR(128) NOT NULL,
    value         JSONB NOT NULL DEFAULT '{}'::jsonb,
    source        VARCHAR(16) NOT NULL DEFAULT 'explicit'
                  CHECK (source IN ('explicit','inferred','system')),
    confidence    NUMERIC(4,3) NOT NULL DEFAULT 1.000
                  CHECK (confidence >= 0 AND confidence <= 1),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_memory_uidx
    ON agent_memory (school_id, actor, scope, key);

CREATE TABLE IF NOT EXISTS artifact_templates (
    template_id      BIGSERIAL PRIMARY KEY,
    school_id        VARCHAR(64) NOT NULL DEFAULT 'default',
    kind             VARCHAR(8) NOT NULL
                     CHECK (kind IN ('DOCX','XLSX','PPTX','PDF')),
    name             VARCHAR(128) NOT NULL,
    spec_markdown    TEXT NOT NULL DEFAULT '',
    sample_filename  VARCHAR(255),
    sample_sha256    CHAR(64),
    version          SMALLINT NOT NULL DEFAULT 1,
    is_active        BOOLEAN NOT NULL DEFAULT FALSE,
    created_by       VARCHAR(128) NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS artifact_templates_version_uidx
    ON artifact_templates (school_id, kind, version);
CREATE UNIQUE INDEX IF NOT EXISTS artifact_templates_active_uidx
    ON artifact_templates (school_id, kind) WHERE is_active;

CREATE TABLE IF NOT EXISTS agent_schedules (
    schedule_id   BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    name          VARCHAR(128) NOT NULL,
    workflow      VARCHAR(64) NOT NULL,
    cron          VARCHAR(64) NOT NULL,
    timezone      VARCHAR(64) NOT NULL DEFAULT 'Asia/Dubai',
    enabled       BOOLEAN NOT NULL DEFAULT TRUE,
    last_run_at   TIMESTAMPTZ,
    next_run_at   TIMESTAMPTZ,
    created_by    VARCHAR(128) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_schedules_uidx
    ON agent_schedules (school_id, workflow);

-- token_ref is a vault/KMS reference.  A token itself is never stored here.
CREATE TABLE IF NOT EXISTS connector_accounts (
    account_id       BIGSERIAL PRIMARY KEY,
    school_id        VARCHAR(64) NOT NULL DEFAULT 'default',
    connector        VARCHAR(32) NOT NULL,
    external_account VARCHAR(128),
    scopes           JSONB NOT NULL DEFAULT '[]'::jsonb,
    token_ref        VARCHAR(128) NOT NULL,
    status           VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
                     CHECK (status IN ('ACTIVE','EXPIRED','REVOKED','ERROR')),
    last_sync_at     TIMESTAMPTZ,
    created_by       VARCHAR(128) NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS connector_accounts_uidx
    ON connector_accounts (school_id, connector, external_account);

-- ALAN-1.1: a connection belongs to a staff member, not the whole school.
-- Every teacher/administrator connects their own mailbox and apps, so the
-- account row is keyed by the authenticated person as well as the school.
ALTER TABLE connector_accounts ADD COLUMN IF NOT EXISTS person_id VARCHAR(128);
CREATE INDEX IF NOT EXISTS connector_accounts_person_idx
    ON connector_accounts (school_id, connector, person_id);
-- ALAN-1 Day 14: one account per person per connector.  Additive; the
-- existing school-level unique key stays for service accounts.
CREATE UNIQUE INDEX IF NOT EXISTS connector_accounts_person_uidx
    ON connector_accounts (school_id, connector, person_id)
    WHERE person_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS connector_events (
    event_id      BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    connector     VARCHAR(32) NOT NULL,
    external_id   VARCHAR(128) NOT NULL,
    event_type    VARCHAR(48) NOT NULL,
    direction     VARCHAR(8) NOT NULL DEFAULT 'inbound'
                  CHECK (direction IN ('inbound','outbound')),
    summary       TEXT,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    pii_scrubbed  BOOLEAN NOT NULL DEFAULT TRUE,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS connector_events_uidx
    ON connector_events (school_id, connector, external_id);
CREATE INDEX IF NOT EXISTS idx_connector_events_school
    ON connector_events (school_id, received_at DESC);

-- Transcript + consent only.  No raw audio column by design.
CREATE TABLE IF NOT EXISTS voice_sessions (
    voice_id    VARCHAR(24) PRIMARY KEY,
    school_id   VARCHAR(64) NOT NULL DEFAULT 'default',
    thread_id   VARCHAR(24) REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
    mode        VARCHAR(16) NOT NULL DEFAULT 'push_to_talk'
                CHECK (mode IN ('push_to_talk','hands_free','call_assist','phone')),
    provider    VARCHAR(32) NOT NULL,
    status      VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'
                CHECK (status IN ('ACTIVE','ENDED','FAILED')),
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at    TIMESTAMPTZ,
    transcript  JSONB NOT NULL DEFAULT '[]'::jsonb,
    consent     JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_voice_sessions_school
    ON voice_sessions (school_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_voice_sessions_thread
    ON voice_sessions (thread_id, started_at DESC);
-- Day 19: a push-to-talk session belongs to the authenticated staff member,
-- not only to the tenant. Additive, with a safe default for old rows.
ALTER TABLE voice_sessions ADD COLUMN IF NOT EXISTS person_id VARCHAR(128)
    NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_voice_sessions_person
    ON voice_sessions (school_id, person_id, started_at DESC);

CREATE TABLE IF NOT EXISTS timetable_slots (
    slot_id      BIGSERIAL PRIMARY KEY,
    school_id    VARCHAR(64) NOT NULL DEFAULT 'default',
    class_name   VARCHAR(64) NOT NULL,
    subject      VARCHAR(64) NOT NULL,
    teacher_ref  VARCHAR(128),
    room         VARCHAR(64),
    day_of_week  SMALLINT NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    period       SMALLINT NOT NULL CHECK (period BETWEEN 1 AND 12),
    term         VARCHAR(32) NOT NULL DEFAULT 'TERM-1',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS timetable_slots_uidx
    ON timetable_slots (school_id, class_name, term, day_of_week, period);
CREATE INDEX IF NOT EXISTS idx_timetable_slots_teacher
    ON timetable_slots (school_id, teacher_ref, day_of_week, period);

CREATE TABLE IF NOT EXISTS sports_houses (
    house_id   BIGSERIAL PRIMARY KEY,
    school_id  VARCHAR(64) NOT NULL DEFAULT 'default',
    name       VARCHAR(64) NOT NULL,
    colour     VARCHAR(32),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS sports_houses_uidx
    ON sports_houses (school_id, name);

CREATE TABLE IF NOT EXISTS sports_categories (
    category_id BIGSERIAL PRIMARY KEY,
    school_id   VARCHAR(64) NOT NULL DEFAULT 'default',
    name        VARCHAR(64) NOT NULL,
    age_group   VARCHAR(32),
    gender      VARCHAR(8) NOT NULL DEFAULT 'mixed'
                CHECK (gender IN ('male','female','mixed')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS sports_categories_uidx
    ON sports_categories (school_id, name);

CREATE TABLE IF NOT EXISTS sports_events (
    event_id      BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    category_id   BIGINT REFERENCES sports_categories(category_id) ON DELETE SET NULL,
    name          VARCHAR(128) NOT NULL,
    scheduled_on  DATE,
    venue         VARCHAR(128),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sports_events_school
    ON sports_events (school_id, scheduled_on);

CREATE TABLE IF NOT EXISTS sports_entries (
    entry_id    BIGSERIAL PRIMARY KEY,
    school_id   VARCHAR(64) NOT NULL DEFAULT 'default',
    event_id    BIGINT NOT NULL REFERENCES sports_events(event_id) ON DELETE CASCADE,
    student_id  BIGINT NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    house_id    BIGINT REFERENCES sports_houses(house_id) ON DELETE SET NULL,
    status      VARCHAR(16) NOT NULL DEFAULT 'NOMINATED'
                CHECK (status IN ('NOMINATED','CLEARED','BLOCKED','WITHDRAWN')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS sports_entries_uidx
    ON sports_entries (event_id, student_id);

-- ---------------------------------------------------------------------------
-- ALAN-1 Day 2 — the chat spine's data guarantees.
-- ---------------------------------------------------------------------------

-- One active run per thread.  The API returns 409, but the database is what
-- actually forbids a second concurrent run: without this index two requests
-- racing on the same thread could both start.
CREATE UNIQUE INDEX IF NOT EXISTS agent_runs_thread_active_uidx
    ON agent_runs (school_id, thread_id)
    WHERE thread_id IS NOT NULL AND status IN ('PLANNING','RUNNING');

-- Cancel must be an honest terminal state, not a REFUSED answer.  Widen the
-- enum-like CHECK; no row is dropped or rewritten.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_runs'::regclass
          AND conname = 'agent_runs_status_check'
          AND pg_get_constraintdef(oid) LIKE '%CANCELLED%'
    ) THEN
        ALTER TABLE agent_runs DROP CONSTRAINT IF EXISTS agent_runs_status_check;
        ALTER TABLE agent_runs ADD CONSTRAINT agent_runs_status_check
            CHECK (status IN ('PLANNING','RUNNING','AWAITING_HUMAN',
                              'SUCCEEDED','REFUSED','BUDGET_EXCEEDED',
                              'FAILED','CANCELLED'));
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- ALAN-1 Day 3 — template provenance (M4).
-- ---------------------------------------------------------------------------
-- A template row records the hash of the contract it represents, so a render
-- can name the exact spec that produced it. Additive; the shipped markdown in
-- templates/artifacts/ stays the fallback when a school has no active row.
ALTER TABLE artifact_templates ADD COLUMN IF NOT EXISTS spec_hash CHAR(64);

-- ---------------------------------------------------------------------------
-- Agentic Alan v3 — durable goals, safe run events and proactive inbox.
-- Additive only.  agent_runs.goal_id is nullable so every existing trace writer
-- remains valid even when it does not know about goals.
-- ---------------------------------------------------------------------------
ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS goal_id VARCHAR(24);
CREATE INDEX IF NOT EXISTS idx_agent_runs_goal
    ON agent_runs (school_id, goal_id, started_at DESC);

CREATE TABLE IF NOT EXISTS agent_goals (
    goal_id           VARCHAR(24) PRIMARY KEY,
    school_id         VARCHAR(64) NOT NULL DEFAULT 'default',
    thread_id         VARCHAR(24)
                      REFERENCES chat_threads(thread_id) ON DELETE SET NULL,
    actor             VARCHAR(128) NOT NULL,
    mode              VARCHAR(16) NOT NULL DEFAULT 'chat'
                      CHECK (mode IN ('chat','cowork')),
    status            VARCHAR(24) NOT NULL DEFAULT 'ACTIVE'
                      CHECK (status IN ('ACTIVE','WAITING_INPUT',
                                        'WAITING_APPROVAL','WAITING_EVENT',
                                        'SCHEDULED','PAUSED','SUCCEEDED',
                                        'CANCELLED','FAILED')),
    goal_text         TEXT NOT NULL,
    clarification     TEXT,
    session_role      VARCHAR(32) NOT NULL DEFAULT 'service',
    permissions       JSONB NOT NULL DEFAULT '[]'::jsonb,
    current_plan      JSONB NOT NULL DEFAULT '[]'::jsonb,
    plan_version      SMALLINT NOT NULL DEFAULT 1,
    active_run_id     VARCHAR(24),
    wake_at           TIMESTAMPTZ,
    waiting_reason    TEXT,
    budget            JSONB NOT NULL DEFAULT '{}'::jsonb,
    lease_owner       VARCHAR(128),
    lease_expires_at  TIMESTAMPTZ,
    heartbeat_at      TIMESTAMPTZ,
    wakes_used        SMALLINT NOT NULL DEFAULT 0,
    version           INTEGER NOT NULL DEFAULT 1,
    idempotency_key   VARCHAR(128),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_agent_goals_school_status
    ON agent_goals (school_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_goals_thread
    ON agent_goals (school_id, thread_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_goals_actor
    ON agent_goals (school_id, actor, updated_at DESC);
ALTER TABLE agent_goals
    ADD COLUMN IF NOT EXISTS clarification TEXT;
ALTER TABLE agent_goals
    ADD COLUMN IF NOT EXISTS session_role VARCHAR(32) NOT NULL DEFAULT 'service';
ALTER TABLE agent_goals
    ADD COLUMN IF NOT EXISTS permissions JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE agent_goals
    ADD COLUMN IF NOT EXISTS wakes_used SMALLINT NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_agent_goals_wake
    ON agent_goals (school_id, wake_at)
    WHERE status IN ('ACTIVE','SCHEDULED');
CREATE UNIQUE INDEX IF NOT EXISTS agent_goals_idempotency_uidx
    ON agent_goals (school_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS agent_run_events (
    seq           BIGSERIAL PRIMARY KEY,
    event_key     VARCHAR(160) NOT NULL,
    goal_id       VARCHAR(24) NOT NULL
                  REFERENCES agent_goals(goal_id) ON DELETE CASCADE,
    run_id        VARCHAR(24),
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    event_type    VARCHAR(48) NOT NULL,
    status        VARCHAR(24),
    plan_version  SMALLINT,
    summary       TEXT NOT NULL DEFAULT '',
    evidence_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_run_events_key_uidx
    ON agent_run_events (goal_id, event_key);
CREATE INDEX IF NOT EXISTS agent_run_events_school_seq
    ON agent_run_events (school_id, seq);
CREATE INDEX IF NOT EXISTS agent_run_events_goal_seq
    ON agent_run_events (goal_id, seq);

CREATE TABLE IF NOT EXISTS agent_events (
    event_id      BIGSERIAL PRIMARY KEY,
    school_id     VARCHAR(64) NOT NULL DEFAULT 'default',
    source        VARCHAR(32) NOT NULL,
    external_id   VARCHAR(128),
    event_type    VARCHAR(48) NOT NULL,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    dedup_key     VARCHAR(160) NOT NULL,
    status        VARCHAR(16) NOT NULL DEFAULT 'PENDING'
                  CHECK (status IN ('PENDING','PROCESSING','PROCESSED',
                                    'FAILED','IGNORED')),
    attempts      SMALLINT NOT NULL DEFAULT 0,
    available_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    claimed_by    VARCHAR(128),
    claimed_at    TIMESTAMPTZ,
    lease_expires_at TIMESTAMPTZ,
    processed_at  TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE agent_events
    ADD COLUMN IF NOT EXISTS claimed_by VARCHAR(128);
ALTER TABLE agent_events
    ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;
ALTER TABLE agent_events
    ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;
CREATE UNIQUE INDEX IF NOT EXISTS agent_events_dedup_uidx
    ON agent_events (school_id, source, dedup_key);
CREATE INDEX IF NOT EXISTS agent_events_pending_idx
    ON agent_events (school_id, status, available_at);
CREATE INDEX IF NOT EXISTS agent_events_lease_idx
    ON agent_events (status, lease_expires_at);
