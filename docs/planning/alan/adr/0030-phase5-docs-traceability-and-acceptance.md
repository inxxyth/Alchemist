# ADR 0030 — Documentation, traceability and synthetic acceptance (P5.29–P5.30)

- **Status:** Accepted (2026-12-18)
- **Context:** The final Phase 5 packages close documentation, synthetic seed,
  demo/reset, full-stack acceptance and the release gate while keeping external
  gates explicit.
- **Decision:**
  - P5.29 adds API reference, operator runbook, school onboarding pack, seven
    surface user guides, blueprint traceability matrix, gap-closure report,
    implementation ledger and evidence updates.
  - P5.30 adds deterministic `app.seed`/`app.reset` synthetic Postgres seeding,
    scripts for seed/reset, full-stack API+DB+worker acceptance tests, load/scale
    simulation, backup/restore repeatability, security/ACL matrix and Playwright
    critical paths.
  - Synthetic seed data uses only `example.invalid` addresses and synthetic IDs;
    reset removes only rows belonging to the synthetic seed tenants and never
    runs destructive DDL.
- **Consequences:** Phase 5 is releasable at synthetic/staging scope only when
  the documented release gate passes; external gates E1–E10 remain owner work.
