# ADR 0007 — Live Policy MCP client interface

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
`domain_engines/knowledge/policy_mcp.py` defines:

- `PolicyTransport.fetch(document_id, *, timeout) -> Mapping | None` — injectable,
  timeout-bounded, no credentials in prompts/logs.
- `PolicyMCPClient(transport, store=None, ttl_seconds=3600, timeout_seconds=5.0, clock=...)`
- Validation of `document_id`, `title`, `source`, `revision`, `effective_date`
  (`YYYY-MM-DD`), `content`, `clauses` (non-empty, unique clause IDs) and optional
  `content_hash`; responses failing validation are never returned as live.
- `PolicySnapshot` is frozen/immutable (including clauses) with a deterministic
  `snapshot_id`, `content_hash`, source, revision, effective date and `fetched_at`;
  `SnapshotStore` is append-only history.
- Within TTL the client serves the fresh cached snapshot without a transport call. On
  transport outage, missing document or invalid response it returns the last-known
  snapshot with explicit `as_of` and a caveat that policy may have changed. Without any
  snapshot it returns a justified `POLICY_MCP_UNAVAILABLE` / `POLICY_NOT_FOUND` refusal.
- `answer()` returns the clause text plus a citation carrying exact source/revision/
  effective date/snapshot/clause IDs; unknown clauses refuse rather than inventing text.
- No policy text is bundled in production modules. Phase 0 tests use clearly labelled
  synthetic transport fixtures only. Production MCP credentials and live transport are a
  Phase 1 owner decision.
