-- Phase 0 durability: persisted work queue, investigation records and
-- in-app notification state. Additive, idempotent DDL with tenant RLS.

CREATE SEQUENCE IF NOT EXISTS ent_work_item_id_seq;
CREATE SEQUENCE IF NOT EXISTS ent_investigation_record_id_seq;

CREATE TABLE IF NOT EXISTS ent_work_item (
  item_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  title text NOT NULL,
  source text NOT NULL,
  owner_id text NOT NULL,
  status text NOT NULL,
  due_at timestamptz,
  evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  approval_id text,
  requires_gate boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  decision_log jsonb NOT NULL DEFAULT '[]'::jsonb,
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_work_item_tenant_idx
  ON ent_work_item (group_id, school_id, status, owner_id);

CREATE TABLE IF NOT EXISTS ent_investigation_record (
  group_id text NOT NULL,
  school_id text NOT NULL,
  record_id text NOT NULL,
  record_version integer NOT NULL,
  artifact_id text NOT NULL,
  topic text NOT NULL,
  pattern text NOT NULL,
  title text NOT NULL,
  status text NOT NULL,
  owner_actor_id text NOT NULL,
  replay_hash text NOT NULL,
  created_at timestamptz NOT NULL,
  record_json jsonb NOT NULL,
  PRIMARY KEY (group_id, school_id, record_id, record_version),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_investigation_record_artifact_idx
  ON ent_investigation_record (group_id, school_id, artifact_id, record_version DESC);

CREATE TABLE IF NOT EXISTS ent_approval_notification_state (
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL,
  notification_id text NOT NULL,
  status text NOT NULL,
  updated_at timestamptz NOT NULL,
  PRIMARY KEY (group_id, school_id, actor_id, notification_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

DO $$
DECLARE
  t text;
  policy_name text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'ent_work_item',
    'ent_investigation_record',
    'ent_approval_notification_state'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    policy_name := t || '_tenant_isolation';
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t AND policyname=policy_name
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON %I USING (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true)) WITH CHECK (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true))',
        policy_name, t
      );
    END IF;
  END LOOP;
END $$;
