-- Phase 5 P5.2: additive schema and RLS for the first vertical slice.
-- Additive and idempotent DDL only: CREATE ... IF NOT EXISTS, no removals or rewrites.
-- Scope: service identity extension, approvals/tokens/outbox/audit/evidence,
-- CSDM bronze/watermark/entity/data health/metrics, skills/evals/telemetry/
-- marketplace packs, and proactive Today signals/cases/tasks/briefs.
-- Every table carries group_id/school_id. Only ent_marketplace_pack has a
-- documented group-level row (school_id IS NULL) and its policy is group-bound.

-- 1. Service identities (tenant-scoped extension of 0001 identity tables).
CREATE TABLE IF NOT EXISTS ent_service_identity (
  service_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  owner_actor_id text NOT NULL,
  scopes jsonb NOT NULL DEFAULT '[]'::jsonb,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  recertified_at timestamptz,
  recertified_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

-- 2. The Gate: approvals, decisions, tokens, outbox, audit and evidence.
CREATE TABLE IF NOT EXISTS ent_approval_action (
  approval_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  action_type text NOT NULL,
  action_class text NOT NULL,
  autonomy_level text NOT NULL,
  proposer_actor_id text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  content_hash text NOT NULL,
  destination text,
  recipients jsonb NOT NULL DEFAULT '[]'::jsonb,
  evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  metric_definitions jsonb NOT NULL DEFAULT '[]'::jsonb,
  policy_checks jsonb NOT NULL DEFAULT '[]'::jsonb,
  recommendation text,
  risk_notes text,
  expires_at timestamptz,
  status text NOT NULL DEFAULT 'PENDING_HUMAN_APPROVAL',
  approver_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  decision_reason text,
  decision_at timestamptz,
  approval_token_hash text,
  idempotency_key text NOT NULL,
  requires_dual_approval boolean NOT NULL DEFAULT false,
  required_approver_roles jsonb NOT NULL DEFAULT '[]'::jsonb,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, idempotency_key),
  UNIQUE (group_id, school_id, approval_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_approval_decision (
  decision_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  approval_id text NOT NULL,
  actor_id text NOT NULL,
  decision text NOT NULL,
  reason text,
  content_hash text NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, approval_id)
    REFERENCES ent_approval_action(group_id, school_id, approval_id)
);

CREATE TABLE IF NOT EXISTS ent_approval_token (
  token_hash text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  approval_id text NOT NULL,
  content_hash text NOT NULL,
  idempotency_key text NOT NULL,
  action_type text NOT NULL,
  issued_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, approval_id)
    REFERENCES ent_approval_action(group_id, school_id, approval_id)
);

CREATE TABLE IF NOT EXISTS ent_action_outbox (
  outbox_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  approval_id text NOT NULL,
  action_type text NOT NULL,
  action_class text NOT NULL,
  idempotency_key text NOT NULL,
  status text NOT NULL DEFAULT 'PENDING',
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 3,
  result jsonb,
  last_error text,
  next_attempt_at timestamptz,
  dead_letter boolean NOT NULL DEFAULT false,
  compensation_note text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, approval_id, idempotency_key),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, approval_id)
    REFERENCES ent_approval_action(group_id, school_id, approval_id)
);

CREATE TABLE IF NOT EXISTS ent_audit_log (
  seq bigserial PRIMARY KEY,
  event_id text NOT NULL UNIQUE,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL,
  event_type text NOT NULL,
  subject_id text,
  payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
  prev_hash text,
  record_hash text NOT NULL,
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_evidence_item (
  evidence_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  metric_id text NOT NULL,
  metric_version text NOT NULL,
  query_id text NOT NULL,
  query_plan_hash text,
  source_system text NOT NULL,
  source_scope text NOT NULL,
  as_of timestamptz NOT NULL,
  row_range_or_aggregate_hash text,
  access_check jsonb NOT NULL DEFAULT '{}'::jsonb,
  calculation jsonb NOT NULL DEFAULT '{}'::jsonb,
  value jsonb NOT NULL,
  unit text,
  caveats jsonb NOT NULL DEFAULT '[]'::jsonb,
  citations jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

-- 3. CSDM canonical entities, bronze batches, watermarks, data health and metrics.
CREATE TABLE IF NOT EXISTS ent_csdm_entity (
  entity_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  entity_type text NOT NULL,
  source_system text NOT NULL,
  source_id text NOT NULL,
  data_class text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  effective_from timestamptz,
  effective_to timestamptz,
  source_updated_at timestamptz,
  ingested_at timestamptz NOT NULL DEFAULT now(),
  content_hash text NOT NULL,
  UNIQUE (group_id, school_id, entity_type, source_system, source_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_csdm_bronze_batch (
  batch_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  source_system text NOT NULL,
  entity_type text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(),
  watermark text,
  row_count integer NOT NULL DEFAULT 0,
  skipped_count integer NOT NULL DEFAULT 0,
  content_hash text NOT NULL,
  status text NOT NULL DEFAULT 'RECEIVED',
  drift_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_csdm_watermark (
  group_id text NOT NULL,
  school_id text NOT NULL,
  source_system text NOT NULL,
  entity_type text NOT NULL,
  watermark text NOT NULL,
  last_digest text,
  revision text,
  last_success_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, source_system, entity_type),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_data_health (
  health_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  dataset text NOT NULL,
  score double precision,
  grade text,
  reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
  remediation jsonb NOT NULL DEFAULT '[]'::jsonb,
  freshness_minutes double precision,
  checked_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_metric_definition (
  group_id text NOT NULL,
  school_id text NOT NULL,
  metric_id text NOT NULL,
  version text NOT NULL,
  title text NOT NULL,
  definition text NOT NULL,
  unit text NOT NULL,
  aggregation text NOT NULL,
  required_entities jsonb NOT NULL DEFAULT '[]'::jsonb,
  published_only boolean NOT NULL DEFAULT true,
  definition_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, metric_id, version),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_metric_result (
  result_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  metric_id text NOT NULL,
  metric_version text NOT NULL,
  scope jsonb NOT NULL DEFAULT '{}'::jsonb,
  value jsonb NOT NULL,
  unit text,
  numerator double precision,
  denominator double precision,
  sample_size integer,
  suppressed boolean NOT NULL DEFAULT false,
  reason text,
  calculation jsonb NOT NULL DEFAULT '{}'::jsonb,
  query_plan jsonb NOT NULL DEFAULT '{}'::jsonb,
  aggregate_descriptor text,
  caveats jsonb NOT NULL DEFAULT '[]'::jsonb,
  computed_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

-- 4. Skills, evals, telemetry and group/school marketplace packs.
CREATE TABLE IF NOT EXISTS ent_skill (
  group_id text NOT NULL,
  school_id text NOT NULL,
  skill_id text NOT NULL,
  version text NOT NULL,
  name text NOT NULL,
  description text NOT NULL DEFAULT '',
  owner_actor_id text NOT NULL,
  scope_level text NOT NULL DEFAULT 'school',
  scope_role_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  category text,
  status text NOT NULL DEFAULT 'draft',
  protected_core boolean NOT NULL DEFAULT false,
  two_key_promotion boolean NOT NULL DEFAULT false,
  activated boolean NOT NULL DEFAULT false,
  scheduled boolean NOT NULL DEFAULT false,
  checksum text,
  package jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, school_id, skill_id, version),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_skill_eval (
  eval_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  skill_id text NOT NULL,
  version text NOT NULL,
  status text NOT NULL,
  results jsonb NOT NULL DEFAULT '{}'::jsonb,
  validated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, skill_id, version)
    REFERENCES ent_skill(group_id, school_id, skill_id, version)
);

CREATE TABLE IF NOT EXISTS ent_skill_telemetry (
  telemetry_id bigserial PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  skill_id text NOT NULL,
  version text NOT NULL,
  event_type text NOT NULL,
  actor_id text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, skill_id, version)
    REFERENCES ent_skill(group_id, school_id, skill_id, version)
);

CREATE TABLE IF NOT EXISTS ent_marketplace_pack (
  group_id text NOT NULL,
  pack_id text NOT NULL,
  version text NOT NULL,
  school_id text,
  title text NOT NULL,
  scope text NOT NULL,
  publisher_actor_id text,
  publisher_group_id text,
  publisher_school_id text,
  digest text NOT NULL,
  signature text,
  key_id text,
  status text NOT NULL DEFAULT 'imported',
  findings jsonb NOT NULL DEFAULT '[]'::jsonb,
  provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
  skills jsonb NOT NULL DEFAULT '[]'::jsonb,
  imported_by text,
  imported_at timestamptz NOT NULL DEFAULT now(),
  certified_by text,
  certified_at timestamptz,
  PRIMARY KEY (group_id, pack_id, version),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

-- 5. Proactive Today: signals, cases, decisions, briefs and tasks.
CREATE TABLE IF NOT EXISTS ent_proactive_signal (
  signal_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  sentinel_id text NOT NULL,
  role_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  section_id text,
  family_id text,
  bucket text NOT NULL DEFAULT 'REVIEW_TODAY',
  title text NOT NULL,
  summary text NOT NULL DEFAULT '',
  why_seeing_this text NOT NULL DEFAULT '',
  source_type text NOT NULL,
  source_id text NOT NULL,
  priority_score double precision,
  impact double precision,
  urgency double precision,
  role_relevance double precision,
  confidence double precision,
  actionability double precision,
  effort double precision,
  noise_risk double precision,
  urgent boolean NOT NULL DEFAULT false,
  evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  labels jsonb NOT NULL DEFAULT '[]'::jsonb,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  dedupe_key text,
  status text NOT NULL DEFAULT 'open',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, signal_id),
  UNIQUE (group_id, school_id, dedupe_key),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_proactive_case (
  case_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  signal_id text,
  thread_id text,
  title text NOT NULL,
  state text NOT NULL DEFAULT 'OPEN',
  owner_role text,
  owner_actor_id text,
  approval_id text,
  outbox_id text,
  evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  outcome text,
  sla_due_at timestamptz,
  follow_up_due_at timestamptz,
  escalation_level integer NOT NULL DEFAULT 0,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, case_id),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, signal_id)
    REFERENCES ent_proactive_signal(group_id, school_id, signal_id)
);

CREATE TABLE IF NOT EXISTS ent_case_decision (
  decision_id bigserial PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  case_id text NOT NULL,
  actor_id text NOT NULL,
  state text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}'::jsonb,
  decided_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id),
  FOREIGN KEY (group_id, school_id, case_id)
    REFERENCES ent_proactive_case(group_id, school_id, case_id)
);

CREATE TABLE IF NOT EXISTS ent_today_brief (
  brief_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  actor_id text NOT NULL,
  brief_date date NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (group_id, school_id, actor_id, brief_date),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

CREATE TABLE IF NOT EXISTS ent_proactive_task (
  task_id text PRIMARY KEY,
  group_id text NOT NULL,
  school_id text NOT NULL,
  title text NOT NULL,
  owner_role text NOT NULL,
  owner_actor_id text,
  status text NOT NULL DEFAULT 'OPEN',
  due_date date,
  source_type text NOT NULL,
  source_id text NOT NULL,
  section_id text,
  evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (group_id, school_id) REFERENCES ent_school(group_id, school_id)
);

-- 6. Covered indexes for tenant, lookup and outbox/scheduler paths.
CREATE INDEX IF NOT EXISTS ent_service_identity_tenant_idx
  ON ent_service_identity (group_id, school_id, owner_actor_id);
CREATE INDEX IF NOT EXISTS ent_approval_action_tenant_status_idx
  ON ent_approval_action (group_id, school_id, status, created_at);
CREATE INDEX IF NOT EXISTS ent_approval_decision_tenant_approval_idx
  ON ent_approval_decision (group_id, school_id, approval_id, decided_at);
CREATE INDEX IF NOT EXISTS ent_approval_token_tenant_expiry_idx
  ON ent_approval_token (group_id, school_id, expires_at);
CREATE INDEX IF NOT EXISTS ent_action_outbox_tenant_due_idx
  ON ent_action_outbox (group_id, school_id, status, next_attempt_at);
CREATE INDEX IF NOT EXISTS ent_audit_log_tenant_time_idx
  ON ent_audit_log (group_id, school_id, occurred_at);
CREATE INDEX IF NOT EXISTS ent_evidence_item_tenant_metric_idx
  ON ent_evidence_item (group_id, school_id, metric_id, as_of);
CREATE INDEX IF NOT EXISTS ent_csdm_entity_tenant_type_idx
  ON ent_csdm_entity (group_id, school_id, entity_type, ingested_at);
CREATE INDEX IF NOT EXISTS ent_csdm_bronze_batch_tenant_source_idx
  ON ent_csdm_bronze_batch (group_id, school_id, source_system, entity_type, received_at);
CREATE INDEX IF NOT EXISTS ent_data_health_tenant_dataset_idx
  ON ent_data_health (group_id, school_id, dataset, checked_at);
CREATE INDEX IF NOT EXISTS ent_metric_result_tenant_metric_idx
  ON ent_metric_result (group_id, school_id, metric_id, computed_at);
CREATE INDEX IF NOT EXISTS ent_skill_tenant_status_idx
  ON ent_skill (group_id, school_id, status, updated_at);
CREATE INDEX IF NOT EXISTS ent_skill_eval_tenant_skill_idx
  ON ent_skill_eval (group_id, school_id, skill_id, version, validated_at);
CREATE INDEX IF NOT EXISTS ent_skill_telemetry_tenant_skill_idx
  ON ent_skill_telemetry (group_id, school_id, skill_id, version, created_at);
CREATE INDEX IF NOT EXISTS ent_marketplace_pack_tenant_status_idx
  ON ent_marketplace_pack (group_id, status, imported_at);
CREATE INDEX IF NOT EXISTS ent_proactive_signal_tenant_bucket_idx
  ON ent_proactive_signal (group_id, school_id, status, bucket, created_at);
CREATE INDEX IF NOT EXISTS ent_proactive_case_tenant_state_idx
  ON ent_proactive_case (group_id, school_id, state, sla_due_at);
CREATE INDEX IF NOT EXISTS ent_case_decision_tenant_case_idx
  ON ent_case_decision (group_id, school_id, case_id, decided_at);
CREATE INDEX IF NOT EXISTS ent_today_brief_tenant_actor_date_idx
  ON ent_today_brief (group_id, school_id, actor_id, brief_date);
CREATE INDEX IF NOT EXISTS ent_proactive_task_tenant_status_idx
  ON ent_proactive_task (group_id, school_id, status, due_date);

-- 7. Append-only guard for the audit log.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public'
      AND p.proname = 'ent_audit_log_append_only'
      AND pg_get_function_identity_arguments(p.oid) = ''
  ) THEN
    CREATE FUNCTION ent_audit_log_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    BEGIN
      RAISE EXCEPTION 'ent_audit_log is append-only';
    END;
    $fn$;
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_trigger
    WHERE tgname = 'ent_audit_log_no_update_delete'
      AND tgrelid = 'ent_audit_log'::regclass
  ) THEN
    CREATE TRIGGER ent_audit_log_no_update_delete
      BEFORE UPDATE OR DELETE ON ent_audit_log
      FOR EACH ROW EXECUTE FUNCTION ent_audit_log_append_only();
  END IF;
END $$;

-- 8. Row-level security on every new table.
DO $$
DECLARE
  t text;
  policy_name text;
  school_scoped text[] := ARRAY[
    'ent_service_identity',
    'ent_approval_action',
    'ent_approval_decision',
    'ent_approval_token',
    'ent_action_outbox',
    'ent_audit_log',
    'ent_evidence_item',
    'ent_csdm_entity',
    'ent_csdm_bronze_batch',
    'ent_csdm_watermark',
    'ent_data_health',
    'ent_metric_definition',
    'ent_metric_result',
    'ent_skill',
    'ent_skill_eval',
    'ent_skill_telemetry',
    'ent_proactive_signal',
    'ent_proactive_case',
    'ent_case_decision',
    'ent_today_brief',
    'ent_proactive_task'
  ];
  group_scoped text[] := ARRAY['ent_marketplace_pack'];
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

  FOREACH t IN ARRAY group_scoped LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    policy_name := t || '_tenant_isolation';
    IF NOT EXISTS (
      SELECT 1 FROM pg_policies
      WHERE schemaname = 'public' AND tablename = t AND policyname = policy_name
    ) THEN
      EXECUTE format(
        'CREATE POLICY %I ON %I USING (group_id = current_setting(''app.group_id'', true) AND (school_id IS NULL OR school_id = current_setting(''app.school_id'', true))) WITH CHECK (group_id = current_setting(''app.group_id'', true) AND (school_id IS NULL OR school_id = current_setting(''app.school_id'', true)))',
        policy_name, t
      );
    END IF;
  END LOOP;
END $$;
