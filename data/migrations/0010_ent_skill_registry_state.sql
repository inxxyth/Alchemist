-- Live skill registry durable state (version history, usage, pins, locks).
-- Additive and idempotent DDL only. Tenant-scoped with RLS.

CREATE TABLE IF NOT EXISTS ent_skill_registry_state (
  group_id text NOT NULL,
  school_id text NOT NULL,
  skill_id text NOT NULL,
  state jsonb NOT NULL DEFAULT '{}'::jsonb,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, skill_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

ALTER TABLE ent_skill_registry_state ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  policy_name text := 'ent_skill_registry_state_tenant_isolation';
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies
    WHERE schemaname = 'public'
      AND tablename = 'ent_skill_registry_state'
      AND policyname = policy_name
  ) THEN
    EXECUTE format(
      'CREATE POLICY %I ON ent_skill_registry_state USING (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true)) WITH CHECK (group_id = current_setting(''app.group_id'', true) AND school_id = current_setting(''app.school_id'', true))',
      policy_name
    );
  END IF;
END $$;
