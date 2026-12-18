# ADR 0025 — Certified connectors and Bridge deployment (P5.20)

- **Status:** Accepted (2026-12-18)
- **Context:** P5.20 needs Tier-1 connector adapters and an outbound-only Bridge
  manifest without introducing new dependencies or live credentials.
- **Decision:**
  - `connectors/certified/providers.py` defines iSAMS, ManageBac/Faria,
    Microsoft 365 and Google Workspace adapters behind the existing connector
    port, with credentials referenced by environment variable name only, a fake
    transport for deterministic tests and fail-closed behavior when credentials
    are absent.
  - `connectors/registry/store.py` persists certification/health records in a
    tenant-scoped JSON store using atomic temp-file replace, rejects secret-like
    fields and forces re-certification on drift.
  - `connectors/bridge/deployment.py` emits an outbound-only bridge manifest
    (`published_ports: []`, `listen_ports: []`, allowlisted outbound hosts,
    read-only root, no-new-privileges, dropped capabilities, tmpfs buffer).
- **Consequences:** Real school connector credentials and vendor sandboxes remain
  external gate E3; no live network calls are made in tests or review.
