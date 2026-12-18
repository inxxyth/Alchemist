-- Phase 5 P5.3: additive auth, SSO/SCIM and service-identity columns.
-- Additive and idempotent DDL only: ADD COLUMN IF NOT EXISTS / CREATE INDEX IF NOT EXISTS.
-- RLS remains enabled on the existing 0001/0002 tables; no new tenant table is added.
-- Every tenant row still carries group_id and school_id and is governed by the
-- existing app.group_id / app.school_id policies. No destructive DDL or rewrites.

-- Persisted SCIM directory fields (ent_scim_identity already has tenant keys,
-- actor_id, active, mfa_required and updated_at in 0001).
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS provider text NOT NULL DEFAULT 'sso-synthetic';
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS subject_id text NOT NULL DEFAULT '';
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS user_name text NOT NULL DEFAULT '';
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS role_ids jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS scopes jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE ent_scim_identity
  ADD COLUMN IF NOT EXISTS updated_by text;

-- Persisted service identity fields (ent_service_identity already has tenant
-- keys, owner_actor_id, scopes, expiry and revocation columns in 0002).
ALTER TABLE ent_service_identity
  ADD COLUMN IF NOT EXISTS role_ids jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE ent_service_identity
  ADD COLUMN IF NOT EXISTS token_hash text;

CREATE UNIQUE INDEX IF NOT EXISTS ent_service_identity_token_hash_idx
  ON ent_service_identity (token_hash)
  WHERE token_hash IS NOT NULL;
