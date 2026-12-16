# Migrations

Phase 0 creates no DDL and executes no migrations. Phase 1 additive migrations use `NNNN_<name>.sql` with `CREATE TABLE IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS` only; new product tables use the `ent_` prefix and tenant columns (`group_id`, `school_id`).
