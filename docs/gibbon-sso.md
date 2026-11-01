# Gibbon → Alchemist single sign-on (G3)

## Flow

1. A logged-in Gibbon user opens **MSOE Dashboard**.
2. `msoeDashboard.php` maps the Gibbon role to `admin | principal | compliance |
   teacher`, signs a **single-use assertion** with
   `MSOE_GIBBON_SHARED_SECRET`, and embeds the SPA with
   `#gibbon=<assertion>`.
3. The SPA removes the fragment from history, posts it to
   `POST /api/v1/auth/gibbon`, and receives a short-lived bearer session
   (`MSOE_SESSION_TTL_S`, default 1800s).
4. The SPA calls `GET /api/v1/me` and renders only the permitted navigation.
   The API enforces the same permissions even if a route is typed directly.
5. The assertion expires after 120s and its nonce is rejected on reuse. The
   shared secret is never rendered; it stays in container env on both sides.

Token format (identical in `auth_gibbon.py` and `moduleFunctions.php`):

```
base64url(payload_json) "." base64url(HMAC-SHA256(secret, payload_b64))
```

## Deployment A — reverse proxy (preferred)

`gibbon_build/alchemist.conf` proxies `/alchemist/*` on the Gibbon origin to
`http://msoe_api:8000/`. The module's default `MSOE_WEB_URL` is
`/alchemist/app/`, so the iframe, assets, API calls, and session cookie are all
first-party to `http://127.0.0.1:8080`. No CORS is involved.

Rebuild and recreate after changing the proxy config:

```bash
make build up
```

## Deployment B — direct iframe fallback

Set `MSOE_WEB_URL=http://127.0.0.1:8000/app/` for `gibbon_app` and recreate it.
The SPA is served directly by FastAPI, calls its own origin, and carries the
session in the `Authorization` header. `MSOE_ALLOWED_ORIGINS` remains restricted
to the Gibbon origins for any cross-origin calls; there is no wildcard.

## Auth inputs accepted by the API

| Caller | Credential | Permissions |
|---|---|---|
| Service / connector | `X-API-Key` | all |
| Browser (proxy or iframe) | `Authorization: Bearer` or HttpOnly `msoe_session` cookie | role matrix |
| SIS webhook | `X-API-Key` + `X-MSOE-Signature` only | service |

Teachers receive `dashboard`, `curriculum`, `graph`. Compliance officers add
`compliance` and `audit`. Principals/admins receive all permissions. The SPA
hides unauthorised navigation and the API returns `403` for unauthorised paths.

## Framing and headers

Responses carry `Content-Security-Policy: frame-ancestors
http://127.0.0.1:8080 http://localhost:8080` and never send
`X-Frame-Options`. Override the allow-list with `MSOE_FRAME_ANCESTORS` (space
separated origins). Static `/docs` remains available for service operators.

## Local sign-in

Without a Gibbon session the SPA shows a service-key form. The key is held in
memory only, exchanged at `POST /api/v1/auth/session`, and never written to
browser storage or the built bundle.
