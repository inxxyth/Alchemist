# Connect & Admin / Group / Compliance

- **Connect:** shows the state of connectors and outbox health. When a connector
  health feed is not wired or no credential is configured, it says "not
  connected" honestly; it never displays fake sync status.
- **Admin:** view the access matrix, standing rules, audit chain/break-glass,
  outbox, usage/limits and retention. Changes to retention policy, feature flags
  or the kill switch are staged through the Gate with two approvers; the screen
  shows `applied=false` until executed.
- **Group:** group directors see schools and aggregate-only benchmarks. Small
  cells are suppressed and shown as suppressed, never as values.
- **Compliance:** displays the compliance pack as `not_certified` with findings
  and recorded DR drills; certification is an external audit gate.
- **Advanced views (from Connect & Admin):** advisory-only analytics and
  early-warning review, voice/document ingestion with quarantine and verification,
  parent conversation inbox with staged replies only, GCC regional profiles with
  honest `not-provisioned` external integrations, and local-inference status
  shown `not-provisioned` with synthetic offline route evaluation.
