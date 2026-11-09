-- MSOE canonical schema.
-- Safe to run against a greenfield or existing database: every statement is
-- CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS /
-- ALTER TABLE ... ADD COLUMN IF NOT EXISTS.  Never DROPs data.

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
    executed_result JSONB
);

ALTER TABLE approval_actions ADD COLUMN IF NOT EXISTS school_id VARCHAR(64) NOT NULL DEFAULT 'default';
CREATE SEQUENCE IF NOT EXISTS approval_actions_seq START 1;
CREATE INDEX IF NOT EXISTS idx_approval_actions_status ON approval_actions (status);
CREATE INDEX IF NOT EXISTS idx_approval_actions_school  ON approval_actions (school_id);

-- ---------------------------------------------------------------------------
-- action_outbox  (Phase G4: idempotent approved side effects)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS action_outbox (
    id              BIGSERIAL    PRIMARY KEY,
    idempotency_key TEXT         NOT NULL UNIQUE,
    action_id       VARCHAR(16)  NOT NULL,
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
                                     'SUCCEEDED','REFUSED','BUDGET_EXCEEDED','FAILED')),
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

-- Widen the phase CHECK on databases created before PROPOSE existed.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'agent_steps'::regclass
          AND conname = 'agent_steps_phase_check'
          AND pg_get_constraintdef(oid) LIKE '%PROPOSE%'
    ) THEN
        ALTER TABLE agent_steps DROP CONSTRAINT IF EXISTS agent_steps_phase_check;
        ALTER TABLE agent_steps ADD CONSTRAINT agent_steps_phase_check
            CHECK (phase IN ('PLAN','ACT','OBSERVE','VERIFY','REVISE','PROPOSE'));
    END IF;
END $$;
