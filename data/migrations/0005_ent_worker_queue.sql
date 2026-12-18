-- Phase 5 P5.5: additive durable worker queue, scheduler dedupe and worker health.
-- Additive and idempotent DDL only: CREATE ... IF NOT EXISTS, conditional DO blocks.
-- Every table carries group_id and school_id with tenant-scoped RLS policies and
-- composite tenant foreign keys. No group-level rows are defined here.

-- 1. Durable job queue with visibility timeout, retry metadata and dead letters.
CREATE TABLE IF NOT EXISTS ent_worker_job (
  job_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  job_type text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('PENDING', 'CLAIMED', 'SUCCEEDED', 'DEAD_LETTER')),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
  visible_at timestamptz NOT NULL DEFAULT now(),
  next_attempt_at timestamptz,
  leased_by text,
  lease_expires_at timestamptz,
  heartbeat_at timestamptz,
  last_error text,
  dead_letter boolean NOT NULL DEFAULT false,
  dead_lettered_at timestamptz,
  result jsonb,
  idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  UNIQUE (group_id, school_id, idempotency_key),
  UNIQUE (group_id, school_id, job_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_worker_job_tenant_due_idx
  ON ent_worker_job (group_id, school_id, status, visible_at);
CREATE INDEX IF NOT EXISTS ent_worker_job_tenant_lease_idx
  ON ent_worker_job (group_id, school_id, status, lease_expires_at);

-- 2. Scheduler dedupe ledger: one row per tenant and deterministic schedule slot.
CREATE TABLE IF NOT EXISTS ent_scheduler_run (
  run_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  schedule_key text NOT NULL,
  job_type text NOT NULL,
  scheduled_for timestamptz NOT NULL,
  job_id text,
  status text NOT NULL DEFAULT 'ENQUEUED',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, schedule_key),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, job_id)
    REFERENCES ent_worker_job(group_id, school_id, job_id)
);

CREATE INDEX IF NOT EXISTS ent_scheduler_run_tenant_time_idx
  ON ent_scheduler_run (group_id, school_id, scheduled_for);

-- 3. Worker health heartbeat ledger (tenant-scoped).
CREATE TABLE IF NOT EXISTS ent_worker_heartbeat (
  group_id text NOT NULL,
  school_id text NOT NULL,
  worker_id text NOT NULL,
  status text NOT NULL DEFAULT 'active',
  current_job_id text,
  last_heartbeat_at timestamptz NOT NULL,
  processed_count integer NOT NULL DEFAULT 0 CHECK (processed_count >= 0),
  failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  dead_letter_count integer NOT NULL DEFAULT 0 CHECK (dead_letter_count >= 0),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, worker_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_worker_heartbeat_tenant_time_idx
  ON ent_worker_heartbeat (group_id, school_id, last_heartbeat_at);

-- 4. Row-level security on every new tenant-scoped table.
DO $$
DECLARE
  t text;
  policy_name text;
  school_scoped text[] := ARRAY[
    'ent_worker_job',
    'ent_scheduler_run',
    'ent_worker_heartbeat'
  ];
BEGIN
  FOREACH t IN ARRAY school_scoped LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    policy_name := t || '_tenant_isolation';
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies
      WHERE schemaname = 'public' AND tablename = t AND policyname = policy_name
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON %I USING (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true)) WITH CHECK (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true))',
        policy_name, t
      );
    END IF;
  END LOOP;
END $$;
