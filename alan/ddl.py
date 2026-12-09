"""Alan Day 1 schema — idempotent, additive, applied at runtime.

The same DDL is appended to ``schema.sql`` so a fresh database, the API
container and the test bootstrap all converge on one shape.  Every statement
is ``CREATE TABLE IF NOT EXISTS``, ``CREATE INDEX IF NOT EXISTS`` or
``ALTER TABLE ... ADD COLUMN IF NOT EXISTS``.  There is no ``DROP TABLE``,
no ``TRUNCATE`` and no data rewrite; the one constraint swap widens an
enum-like CHECK and loses no rows.

``ensure_schema()`` is safe to call on every boot and safe to call twice.
It is a no-op when PostgreSQL is unreachable only for callers that pass
``required=False``; the API treats a failed schema as a hard boot error.
"""

from __future__ import annotations

from typing import Optional

# The connection config lives in db_config.py so the DDL, the API, the worker
# and the seed scripts resolve one database instead of each keeping a copy.
from db_config import PG_CONFIG, PG_CONNECT_TIMEOUT  # noqa: F401

# Day 1 creates exactly these tables.  The tuple is the contract the tests
# assert against; adding a table means adding it here and to schema.sql.
ALAN_TABLES: tuple[str, ...] = (
    "chat_threads",
    "chat_messages",
    "chat_artifacts",
    "chat_thread_reads",
    "agent_memory",
    "artifact_templates",
    "agent_schedules",
    "connector_accounts",
    "connector_events",
    "voice_sessions",
    "timetable_slots",
    "sports_houses",
    "sports_categories",
    "sports_events",
    "sports_entries",
    "agent_goals",
    "agent_run_events",
    "agent_events",
)

ALAN_DDL = """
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
"""

_schema_ready = False


def ensure_schema(required: bool = True) -> bool:
    """Apply the Day 1 DDL.  Idempotent; safe to call once per process.

    Returns True when the schema is in place.  With ``required=False`` a
    connection failure returns False instead of raising — use that only on
    optional boot paths, never on a path that will then read Alan tables.
    """
    global _schema_ready
    if _schema_ready:
        return True
    import psycopg2

    try:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
    except Exception:
        if required:
            raise
        return False
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
        _schema_ready = True
        return True
    finally:
        conn.close()


def reset_schema_cache() -> None:
    """Test hook — production never calls this."""
    global _schema_ready
    _schema_ready = False


__all__ = ["ALAN_DDL", "ALAN_TABLES", "PG_CONFIG", "ensure_schema", "reset_schema_cache"]
