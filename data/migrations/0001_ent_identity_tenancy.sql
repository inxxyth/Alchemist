-- Phase 1 P1.1: tenancy, identity, sessions and SCIM directory.
-- Additive and idempotent DDL only: CREATE ... IF NOT EXISTS, no removals or rewrites.
-- Every tenant row carries group_id and school_id; RLS checks app.group_id and
-- app.school_id set by the authenticated request context.

CREATE TABLE IF NOT EXISTS ent_group (
  group_id text PRIMARY KEY,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ent_school (
  school_id text PRIMARY KEY,
  group_id text NOT NULL REFERENCES ent_group(group_id),
  name text NOT NULL,
  timezone text NOT NULL DEFAULT 'Asia/Dubai',
  locale text NOT NULL DEFAULT 'en',
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_identity (
  actor_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  provider text NOT NULL,
  subject_id text NOT NULL,
  user_name text NOT NULL,
  display_name text,
  active boolean NOT NULL DEFAULT true,
  mfa_required boolean NOT NULL DEFAULT true,
  external_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, provider, subject_id),
  UNIQUE (group_id, school_id, external_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_role_assignment (
  assignment_id bigserial PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL REFERENCES ent_identity(actor_id),
  role_id text NOT NULL,
  scope text NOT NULL,
  assigned_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, actor_id, role_id, scope)
);

CREATE TABLE IF NOT EXISTS ent_session (
  session_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL REFERENCES ent_identity(actor_id),
  provider text NOT NULL,
  subject_id text NOT NULL,
  token_hash text NOT NULL UNIQUE,
  mfa_verified boolean NOT NULL,
  issued_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ent_scim_identity (
  external_id text NOT NULL,
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL REFERENCES ent_identity(actor_id),
  active boolean NOT NULL DEFAULT true,
  mfa_required boolean NOT NULL DEFAULT true,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, external_id)
);

CREATE INDEX IF NOT EXISTS ent_identity_tenant_idx
  ON ent_identity (group_id, school_id);
CREATE INDEX IF NOT EXISTS ent_session_tenant_actor_idx
  ON ent_session (group_id, school_id, actor_id);
CREATE INDEX IF NOT EXISTS ent_role_assignment_tenant_actor_idx
  ON ent_role_assignment (group_id, school_id, actor_id);
CREATE INDEX IF NOT EXISTS ent_scim_identity_tenant_actor_idx
  ON ent_scim_identity (group_id, school_id, actor_id);

ALTER TABLE ent_group ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_school ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_role_assignment ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE ent_scim_identity ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_group' AND policyname = 'ent_group_tenant_isolation') THEN
    CREATE POLICY ent_group_tenant_isolation ON ent_group
      USING (group_id = current_setting('app.group_id', true))
      WITH CHECK (group_id = current_setting('app.group_id', true));
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_school' AND policyname = 'ent_school_tenant_isolation') THEN
    CREATE POLICY ent_school_tenant_isolation ON ent_school
      USING (group_id = current_setting('app.group_id', true))
      WITH CHECK (group_id = current_setting('app.group_id', true));
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_identity' AND policyname = 'ent_identity_tenant_isolation') THEN
    CREATE POLICY ent_identity_tenant_isolation ON ent_identity
      USING (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      )
      WITH CHECK (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      );
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_role_assignment' AND policyname = 'ent_role_assignment_tenant_isolation') THEN
    CREATE POLICY ent_role_assignment_tenant_isolation ON ent_role_assignment
      USING (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      )
      WITH CHECK (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      );
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_session' AND policyname = 'ent_session_tenant_isolation') THEN
    CREATE POLICY ent_session_tenant_isolation ON ent_session
      USING (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      )
      WITH CHECK (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      );
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'ent_scim_identity' AND policyname = 'ent_scim_identity_tenant_isolation') THEN
    CREATE POLICY ent_scim_identity_tenant_isolation ON ent_scim_identity
      USING (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      )
      WITH CHECK (
        group_id = current_setting('app.group_id', true)
        AND school_id = current_setting('app.school_id', true)
      );
  END IF;
END $$;
