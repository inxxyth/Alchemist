# Host integration — iframe launch, role map and the extension fallback

Day 18 of ALAN-1. This document covers the boundary between a school SIS
(iSAMS, PowerSchool, Gibbon) and the Alan plugin. It is the operator runbook
for framing, roles and the fallback path.

Nothing here adds a second authentication path. There is **one** launch
endpoint (`POST /api/v1/auth/launch`, alias `/api/v1/auth/gibbon`), **one**
launch secret per host profile, and **no** token in a URL, cookie-readable
storage, log, analytics event or screenshot.

## 1. Launch flow

```text
host SIS page
  ├─ host backend signs a 120 s assertion:
  │    person_id, role, school_id, ts, nonce   (HMAC-SHA256, single use)
  └─ iframe  /app/plugin?embed=1
        ├─ host page posts {type:"alchemist:launch", assertion} to the iframe
        ├─ plugin checks event.origin against host.plugin.bridge_origins
        ├─ plugin POSTs the assertion to /api/v1/auth/launch (same origin)
        ├─ API verifies, consumes the nonce, issues the HttpOnly session
        └─ plugin reloads into the session and calls /api/v1/me
```

The assertion is held in memory by the host page and the plugin. The plugin
never writes it to `localStorage`, `sessionStorage`, the URL or an analytics
event. The session is an HttpOnly `msoe_session` cookie (or an in-memory
bearer for API-key callers).

`?embed=1` removes the SPA sidebar and top bar. The same components render in
the standalone `/chat` surface without any embed flag.

### Typed refusals

A refusal returns HTTP 401 (or 403 for a tenant mismatch) with a stable code
and writes one `audit_log` row (`outcome=launch_refused`). No cookie is issued.

| Code | Meaning |
|---|---|
| `UNSIGNED_ASSERTION` | empty or missing assertion |
| `MALFORMED_ASSERTION` | not `base64url(payload).base64url(signature)` |
| `BAD_SIGNATURE` | HMAC does not match |
| `MISSING_FIELDS` | the payload lacks a required claim |
| `WRONG_TOKEN_TYPE` | a session token presented as an assertion |
| `INVALID_TIMESTAMP` | `ts` is not an integer |
| `FUTURE_ASSERTION` | `ts` is beyond the 60 s clock skew |
| `EXPIRED_ASSERTION` | older than 120 s |
| `INVALID_NONCE` | nonce missing or too short |
| `REPLAYED_ASSERTION` | the nonce was already consumed |
| `SCHOOL_MISMATCH` | the body's `school_id` disagrees with the signed claim |

The plugin renders `alan-host-refusal` with the code and a localized sentence;
it never shows a blank frame for a refused launch.

## 2. Role map and role audit

`client.manifest.yml` (or the active host profile) owns `host.role_map`:

```yaml
host:
  id: gibbon
  role_map:
    "Head Teacher": principal
    "Teacher": teacher
    "School Nurse": nurse
```

Resolution order:

1. an exact entry in the manifest role map → `role_source="host"`;
2. a canonical Alan role name in the signed token (`teacher`, `principal`,
   `nurse`, ...) → `role_source="host"`;
3. anything else → `guest` with `role_source="default"`.

An unmapped role is **never** normalised to the teacher default and **never**
to admin. The UI says “Your school role is not mapped yet. Ask your
administrator.” and the API grants `chat` only.

Shipped baselines for Gibbon, iSAMS and PowerSchool live in
`integrations/host_roles.py`; a manifest entry always wins. A guidance
counsellor is deliberately unmapped: the school must decide whether that role
gets `compliance`.

`/api/v1/me` returns `role_source`, `host_role`, `host` and the permission
list. The client renders those values and never derives a role itself.
`GET /api/v1/plugin/host` is the read-only card: adapter, host name, role
provenance, mapped role, embed URL, ancestors, fallback, and — for the
synthetic host — the exact missing input. It carries no secret, secret value,
token or parent contact and has no write control.

The `session_issued` audit row records `role`, `role_source`, `host_role` and
`host`; it never records a token, an assertion, an email or a phone number.

## 3. Host bridge (`postMessage`)

The bridge is mounted above the router, so the launch handshake works before
the plugin surface has a session.

| Direction | Message | Payload |
|---|---|---|
| plugin → host | `alchemist:resize` | `height` (clamped 240–4000) |
| plugin → host | `alchemist:close` | none |
| plugin → host | `alchemist:open` | `path` (app path only, no URL) |
| host → plugin | `alchemist:launch` | `assertion` |
| host → plugin | `alchemist:theme` | `{ primary?: "#rrggbb", mode?: "light" \| "dark" }` |
| host → plugin | `alchemist:locale` | `"en"` or `"ar"` |

Rules:

- `event.origin` is compared exactly with `host.plugin.bridge_origins`
  (defaults to `frame_ancestors`). A wildcard is rejected at manifest load.
- A message carrying `role`, `roles`, `permission`, `permissions`,
  `school_id`, `tenant`, `tenant_id` or `token` is discarded. A role, tenant
  or permission never crosses the bridge.
- `alchemist:open` accepts `/path` only: no scheme, no `//`, no `..`, no
  whitespace.
- Theme and locale are applied as CSS custom properties (`--accent`,
  `--host-mode`) and locale state. No inline script, no HTML string, no
  `eval`.
- Outbound messages use the verified host origin as `targetOrigin`; `*` is
  never used.
- A refused message is reported to `POST /api/v1/plugin/host/bridge-event`
  as a code plus the bare origin (capped at five reports per page). The API
  writes one audit row and **zero** approval/outbox rows.
- The plugin survives a resize: the composer is React state inside the frame,
  and the height report is a `ResizeObserver`, not a remount.

Responsive proof: 360 px, 768 px, 1024×768 and 1440×900 with no horizontal
scroll; `?embed=1` hides `.sidebar` and `.topbar`.

## 4. CSP, framing and the non-listed ancestor

`Content-Security-Policy: frame-ancestors` is built from the active manifest:

- synthetic profile: `http://127.0.0.1:8000 https://sis.example.test`
- Gibbon profile: `http://127.0.0.1:8080 http://localhost:8080`

`MSOE_FRAME_ANCESTORS` (space separated, bare origins) is the operational
override for a proxy domain or a second school domain. It is never a wildcard,
and it is not set by `docker-compose.yml` — the manifest is the default.

**A non-listed ancestor is refused by the browser**, before our code runs. The
frame shows the browser's CSP error, not a blank Alan page. That is a support
case, not a silent failure:

1. find the ancestor origin in the browser console (the `frame-ancestors`
   violation names it);
2. add it to `host.plugin.frame_ancestors` in the host profile (or export
   `MSOE_FRAME_ANCESTORS` as a deliberate override);
3. recreate the API container so the manifest is reloaded;
4. reload the host page once; the browser caches the refused frame for the
   page lifetime.

The browser refuses framing by *any* non-listed ancestor, including a
different port on the same host. Do not “fix” a blank frame by widening the
list to `*`.

## 5. Extension fallback

For a host that sends `X-Frame-Options` or a CSP that refuses framing,
`extension/` is the minimal fallback: a toolbar click opens the **standalone**
`/app/chat` surface in a side window. It reads nothing from the host page,
injects no script, carries no token and calls no launch endpoint — the existing
signed-launch path is still the only authentication. No Alchemist source or
server code ships in the extension; it loads the app from our origin.

**Status: BLOCKED for runtime proof.** The code and manifest are shipped and
statically validated, but this environment cannot prove the runtime because
it has:

- no Chrome/Edge extension host (Playwright's Chromium is not an extension
  host here);
- no real iSAMS/PowerSchool/Gibbon tenant that refuses framing;
- no store listing or enterprise policy to distribute the extension.

No store publication, no host source change and no real host credential is
part of Day 18.

## 6. Proof commands

```bash
# Python: launch, refusals, role map, bridge audit, isolation
python3 -m pytest -q test_alan_host.py

# Web: allow-list and message validation
npm --prefix web test

# Browser: prototype host, hostile ancestor, unmapped role, resize, embed
cd web && npx playwright test e2e/host.spec.ts

# Full gate
make test
npm --prefix web run build
```

The mock host is `fixtures/host/mock_host.html`; it is synthetic and holds no
credential. The Playwright spec signs the assertion with the demo fixture
secret from the environment (the same value the Python suites use).
