-- Phase 5 P5.22: memory stores, temporal knowledge graph and retrieval index.
-- Additive and idempotent DDL only. Every table is tenant-scoped with RLS.

CREATE TABLE IF NOT EXISTS ent_memory_entry (
  group_id text NOT NULL,
  school_id text NOT NULL,
  entry_id text NOT NULL,
  store text NOT NULL,
  subject text NOT NULL,
  content text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  checksum text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, entry_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_memory_entry_fts_idx
  ON ent_memory_entry USING GIN (to_tsvector('simple', subject || ' ' || content));

CREATE TABLE IF NOT EXISTS ent_memory_receipt (
  group_id text NOT NULL,
  school_id text NOT NULL,
  receipt_id text NOT NULL,
  subject_ref text NOT NULL,
  reason text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, receipt_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_kg_node (
  group_id text NOT NULL,
  school_id text NOT NULL,
  node_id text NOT NULL,
  node_type text NOT NULL,
  domain text NOT NULL,
  source_ref text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, node_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE INDEX IF NOT EXISTS ent_kg_node_fts_idx
  ON ent_kg_node USING GIN (to_tsvector('simple', coalesce(payload->>'properties', '')));

CREATE TABLE IF NOT EXISTS ent_kg_edge (
  group_id text NOT NULL,
  school_id text NOT NULL,
  edge_id text NOT NULL,
  source_id text NOT NULL,
  target_id text NOT NULL,
  edge_type text NOT NULL,
  source_ref text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, edge_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

ALTER TABLE ent_memory_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_memory_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_kg_node ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_kg_edge ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  t text;
  policy_name text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ent_memory_entry', 'ent_memory_receipt', 'ent_kg_node', 'ent_kg_edge'] LOOP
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
