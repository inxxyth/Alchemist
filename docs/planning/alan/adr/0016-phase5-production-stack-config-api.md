# ADR 0016 — Phase 5 production stack, config, API skeleton and persistence direction

- Status: accepted for P5.1 (owner approval 2026-12-18; Phase 5 plan commit `bb3f03a`)
- Date: 2026-12-18
- Branch: `phase-1-foundation`
- Scope: production platform bootstrap only; no real school data, secrets or
  live provider credentials.

## Context

Phase 0–4 delivered deterministic synthetic backend contracts in Python, tested
offline and in normal mode, with no production API, runtime Postgres/RLS
application, durable workers or real provider adapters. Phase 5 closes those
gaps package by package. P5.1 adds only the approved dependency/config baseline
and the FastAPI service skeleton; later packages add persistence, auth, routes,
workers, frontend and adapters.

## Decisions

1. **Backend layout and namespace.** Add an `app/` package:
   `app/api.py` (FastAPI `create_app` factory and module-level `app`),
   `app/config.py`, `app/errors.py`, `app/middleware.py` and `app/__main__.py`.
   Public API routes mount under `/api/enterprise/v1/*`; `/health` and `/ready`
   are unauthenticated operational probes returning no tenant data or secrets.
   No legacy module or route names are reintroduced.
2. **Approved dependencies (owner-approved 2026-12-18).** Add to
   `requirements.txt`: `fastapi>=0.115`, `uvicorn[standard]>=0.30`,
   `pydantic>=2.7`, `httpx>=0.27`, `psycopg[binary]>=3.2`,
   `python-multipart>=0.0.9`. No frontend dependency was added (existing React
   19, Vite, Router, Vitest, Playwright remain). P5.1 code currently imports
   only `fastapi`, `starlette`, `pydantic` and stdlib; `psycopg` and
   `python-multipart` are reserved for P5.2/P5.6 use.
3. **Approved env names (owner-approved 2026-12-18).** No `.env*` file is
   created or committed because repository rules forbid touching `.env*`; env
   names are documented here only. Values come from the deployment secret
   store, never source control.

   | Env name | Contract |
   |---|---|
   | `MSOE_APP_ENV` | `development` (default), `test`, `staging`, `production` |
   | `MSOE_DATABASE_URL` | PostgreSQL URL (`postgresql://` or `postgres://`); secret; required in `staging`/`production` |
   | `MSOE_TEST_DATABASE_URL` | PostgreSQL URL for integration tests only; secret; never required at runtime |
   | `MSOE_SESSION_SECRET` | Session signing secret; minimum 32 characters; secret; required in `staging`/`production` |
   | `MSOE_AUTH_MODE` | `local_synthetic` (development/test default), `host_launch`, `oidc`, `saml`; explicit in production; `local_synthetic` forbidden in production |
   | `MSOE_BIND_HOST` | Bind host; default `127.0.0.1` |
   | `MSOE_BIND_PORT` | Bind port `1–65535`; default `8000` |
   | `MSOE_CORS_ORIGINS` | Comma-separated browser origins; closed by default; no wildcard/path/userinfo; HTTPS required in production |
   | `MSOE_HOST_EMBED_ORIGINS` | Comma-separated iframe parent origins for CSP `frame-ancestors`; closed by default; HTTPS required in production |
   | `MSOE_FEATURE_FLAGS` | Comma-separated known enterprise flag IDs (ADR 0009); empty means all off |

   Existing `MSOE_LLM_EXTERNAL=off` remains the deterministic offline switch and
   is reported by `/health`; it is not a new key. No model/policy/provider
   endpoint or credential key is added in P5.1.
4. **Fail-closed config and secret hygiene.** `load_settings` validates all
   values before app creation; invalid config raises `ConfigError` before
   serving. Secret fields use `repr=False`/slots and are omitted from
   `to_public_dict`; validation errors name only the offending env variable,
   never its value. Production rejects `local_synthetic` auth and HTTP origins.
5. **API envelopes and baseline middleware.** Errors and refusals use structured
   JSON envelopes with plain-English messages and a request ID; machine codes
   stay in the envelope metadata, never as the user-facing headline. Validation
   errors never echo submitted input. Request IDs accept only a safe bounded
   token pattern. Responses receive `X-Content-Type-Options`, `Referrer-Policy`,
   `Cache-Control: no-store`, `Permissions-Policy` and a restrictive CSP with
   `frame-ancestors` from `MSOE_HOST_EMBED_ORIGINS` (or `'none'`); no
   `X-Frame-Options` is sent. CORS is closed by default and scoped to configured
   origins. A per-client fixed-window rate-limit hook (default 120 requests per
   60 seconds on `/api/*`, health exempt) returns a `429` envelope; later
   packages replace/augment it with tenant budgets. A safe 500 envelope is
   emitted from the request-context middleware so request IDs/security headers
   survive unhandled errors without leaking exception text.
6. **Feature flags.** The four ADR 0009 flags remain default-off; only known
   flag IDs are accepted and `MSOE_FEATURE_FLAGS` opt-in is explicit.
7. **Persistence and deployment direction (for P5.2+).** PostgreSQL is the
   system of record with RLS and additive migrations only; the owner approved an
   ephemeral local Postgres 16 container (locally cached image, no pull,
   synthetic data only) for P5.2 integration tests. The Phase 5 plan's proposed
   direction (Postgres-backed worker queue first; graph starting in
   Postgres/JSONB behind a later Neo4j port; local-FS artifacts in dev with an
   S3-compatible port later) remains the working plan for those packages and
   will be confirmed in their ADRs before schema/worker changes. No schema,
   migration or worker is added in P5.1.

## Out of scope for P5.1

Authentication/session/CSRF/SSO/SCIM enforcement (P5.3), Postgres schema/RLS
and repositories (P5.2/P5.4), durable workers (P5.5), full surface routes/SSE
(P5.6), observability/SIEM/backup (P5.7), KMS/secrets manager/upload hardening
(P5.8), all frontend surfaces (P5.9–P5.18), and real providers/pilots/legal
gates (E1–E10).

## Consequences

- The production API boots locally with `/health`, `/ready` and
  `/api/enterprise/v1/meta`; invalid deployment config fails before serving.
- Existing Phase 0–4 modules and tests are untouched and remain green in normal
  and `MSOE_LLM_EXTERNAL=off` modes.
- Next package is P5.2 additive migrations/RLS for the first vertical slice,
  using the approved local Postgres 16 container.
