# Architecture

## Deployment shape

```text
Browser
  └─ Gibbon page (or any host page) iframe / same-origin proxy
       └─ Alchemist SPA (web/)
            ├─ GET  /api/v1/host        (public, safe host + theme)
            ├─ POST /api/v1/auth/launch (host assertion -> session)
            └─ GET/POST /api/v1/*       (session cookie or bearer/API key)
                 └─ main.py
                      ├─ integrations.host.HostAdapter
                      │    ├─ integrations/gibbon/adapter.py
                      │    └─ integrations/synthetic.py
                      ├─ PostgreSQL (roster, approvals, outbox, audit)
                      └─ Neo4j (policy/risk graph)
```

The API is the only component that talks to the host. The SPA is a single
build; it reads `/api/v1/host` at boot and uses the returned launch parameter,
exchange path, and theme.

## Layers

| Layer | Files | Rule |
| --- | --- | --- |
| API | `main.py` | HTTP, middleware, wiring; no host SQL |
| App | `sis_adapter.py`, `gibbon_bridge.py`, `roi_model.py`, `audit_log.py` | orchestration and canonical mapping |
| Domain | `policy_pack.py` | no framework, IO, or ORM imports |
| Infrastructure | `connectors/`, `integrations/`, graph/LLM clients | implements ports |

`.claude/boundaries.json` enforces the forbidden edges that are checked in
this repository. New cross-layer edges need an explicit interface review.

## Host adapter contract

`HostAdapter` (`integrations/host.py`) is a runtime-checkable protocol:
`launch_token`, `verify_launch_token`, `read_roster`, `write_leave`,
`write_coverage`, `write_message`, and `theme`. Two internal methods,
`signing_secret` and `target`, keep secret resolution and outbox target names
out of `main.py`.

`create_adapter()` resolves the manifest's `host.adapter` through a registry.
The reference `gibbon` adapter delegates SSO to `auth_gibbon`, roster reads to
`GibbonConnector`, and approved writes to `integrations/gibbon/write.py`.
The `synthetic` adapter reads `fixtures/gibbon/synthetic_dataset.json`, keeps
writes in memory with idempotency keys, and exposes a different theme.

### Launch sequence

1. The host signs `{person_id, role, school_id, ts, nonce}` and puts the token
   in its iframe URL fragment, e.g. `#gibbon=<token>`.
2. The SPA reads `/api/v1/host`, removes the fragment from history, and POSTs
   the token to the manifest-declared exchange path.
3. `HOST_ADAPTER.verify_launch_token()` verifies the HMAC, TTL, nonce, and role
   map. `_session_payload()` issues an HttpOnly, SameSite=lax session plus a
   CSRF token derived from that session.
4. `/api/v1/me` returns the user, permissions, and CSRF token.

`/api/v1/auth/gibbon` remains as a compatibility alias for
`/api/v1/auth/launch`.

## Manifest

`client.manifest.yml` is the source of truth for:

- connector dialect, school ID map, sync mode/schedule, policy pack;
- branding (product name, logo, colors, locales);
- `host.adapter`, display name, base URL;
- `host.launch.param`, `host.launch.secret_env` (a **name**), exchange path;
- `host.role_map` and `host.theme`.

The loader validates the manifest before startup. Secret-shaped literals are
rejected; only environment-variable names are allowed.

## Writes and failure handling

Every mutating action is staged as `PENDING_HUMAN_APPROVAL`. Approval calls
`_dispatch_side_effect()`, which:

1. asks `HOST_ADAPTER.target(action)` for the external table (or returns
   `simulated` if none);
2. records an `action_outbox` row keyed by `action_id`;
3. replays a `SUCCEEDED` stored result instead of writing twice;
4. calls the adapter inside a transaction;
5. marks `FAILED` with a typed error, retry time, and eventual dead letter.

The sync loop and outbox retries use the same durable state. Seed-only demo
students without a host person fail with a visible error rather than crashing
the request.

## Frontend hosting

`web/dist` is served both by FastAPI at `/app/` and by the Gibbon Apache
reverse proxy at `/alchemist/app/`. Asset and API paths are relative or derived
at runtime (`apiRoot()`/`appBase()`), so one build serves both mounts. No host
name appears in `web/src`; host-specific copy comes from the manifest/branding
or the host config response.
