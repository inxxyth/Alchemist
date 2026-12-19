-- Phase 0 durability: globally unique Gate identifiers across restarts/tenants.
-- Additive, idempotent DDL only.

CREATE SEQUENCE IF NOT EXISTS ent_approval_id_seq;
CREATE SEQUENCE IF NOT EXISTS ent_action_outbox_id_seq;
