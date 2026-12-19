-- P6.0 additive durable conversation store (threads/messages/events).
-- Idempotent DDL only; every row is group/school scoped with RLS.

CREATE SEQUENCE IF NOT EXISTS ent_thread_id_seq;

CREATE TABLE IF NOT EXISTS ent_conversation_thread (
  thread_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  owner_actor_id text NOT NULL,
  mode text NOT NULL,
  title text NOT NULL,
  project_id text,
  outputs jsonb NOT NULL DEFAULT '[]'::jsonb,
  sources jsonb NOT NULL DEFAULT '[]'::jsonb,
  approval_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  UNIQUE (group_id, school_id, thread_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_conversation_message (
  group_id text NOT NULL,
  school_id text NOT NULL,
  thread_id text NOT NULL,
  message_id text NOT NULL,
  sequence integer NOT NULL,
  role text NOT NULL,
  content text NOT NULL,
  citations jsonb NOT NULL DEFAULT '[]'::jsonb,
  evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  approval_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  tool_trace jsonb NOT NULL DEFAULT '[]'::jsonb,
  follow_ups jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL,
  PRIMARY KEY (group_id, school_id, thread_id, message_id),
  FOREIGN KEY (group_id, school_id, thread_id)
    REFERENCES ent_conversation_thread(group_id, school_id, thread_id)
);

-- Durable event inbox / worker triage state.
CREATE TABLE IF NOT EXISTS ent_event_inbox (
  event_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  source text NOT NULL,
  event_type text NOT NULL,
  title text NOT NULL,
  text text NOT NULL,
  occurred_at text NOT NULL,
  triage jsonb NOT NULL DEFAULT '{}'::jsonb,
  received_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, event_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

DO $$
DECLARE
  t text;
  policy_name text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ent_conversation_thread','ent_conversation_message','ent_event_inbox'] LOOP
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
