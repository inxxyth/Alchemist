# Security, privacy, and licensing

This document describes the reference deployment. A production school must
review and adapt it with its own risk assessment and legal counsel.

## Transport and framing

The demo runs HTTP on loopback. Production **must** terminate TLS in front of
the API and the host (reverse proxy or load balancer) and keep the backend on a
private network.

- Set `MSOE_COOKIE_SECURE=1` so session cookies carry `Secure`.
- Enable HSTS at the TLS terminator.
- Restrict `MSOE_ALLOWED_ORIGINS` and `MSOE_FRAME_ANCESTORS` to the exact host
  origins; never use `*`.
- The API sends `Content-Security-Policy: frame-ancestors ...` and deliberately
  omits `X-Frame-Options` because it is the framed app. The current CSP covers
  framing only; add `default-src`/`script-src`/`connect-src` at the proxy or
  in `main.py` before exposing the app beyond the demo.

## Secrets

Manifests hold environment-variable **names**, never values. The validator
rejects secret-shaped literals.

- `MSOE_GIBBON_SHARED_SECRET` (or the manifest's `host.launch.secret_env`) is
  the launch/session HMAC key. It must be at least 32 random bytes.
- Database and mail credentials are read from the environment at process
  start. Use Podman secrets, systemd credentials, or a secrets manager; do not
  commit `.env` files.
- Rotate the launch secret by issuing a new value to the host and API together.
  Existing sessions expire by TTL (default 30 minutes, hard-capped at 24 hours).
- The SPA keeps the short-lived session in memory only and never stores the
  service API key.

## Authentication and CSRF

- Service integrations use `X-API-Key`, verified against `MSOE_API_KEYS`.
- Browsers exchange a single-use, HMAC-signed launch assertion for a session.
  Assertions expire after 120 seconds and replays are rejected.
- Cookie-authenticated `POST`/`PUT`/`PATCH`/`DELETE` requests require
  `X-MSOE-CSRF`. The token is `HMAC(secret, "csrf:" + session_token)` and is
  returned by the exchange, `/api/v1/me`, and never stored in browser storage.
- Bearer sessions and API keys are not CSRF-gated because the browser does not
  attach them automatically.
- `/api/v1/auth/gibbon` is retained as an alias for `/api/v1/auth/launch`; both
  use the configured host adapter.

## Rate limits

`security.RateLimiter` is a thread-safe fixed-window counter:

| Traffic | Default | Env |
| --- | --- | --- |
| Auth exchange | 20/min per client | `MSOE_AUTH_RATE_LIMIT_PER_MINUTE` |
| Other `/api/v1/*` | 240/min per client | `MSOE_RATE_LIMIT_PER_MINUTE` |

Exceeding a limit returns `429` with `Retry-After: 60`. The counter is
process-local; a multi-worker deployment must move it to Redis so limits are
shared. The limiter is not a substitute for a gateway/WAF.

## Database least privilege

- The API's general account is `msoe_admin` for migrations and reads.
- Write-back uses the dedicated `msoe_write@%` account. It has only
  `SELECT, INSERT, UPDATE` on the seven target tables; no `DELETE`, no DDL.
- Apply grants with `make writeback-grants`
  (`scripts/gibbon/apply-writeback-grants.sh`) and review
  `scripts/gibbon/writeback-grants.sql`.
- PostgreSQL and MySQL are not published beyond the compose network except for
  the demo's loopback bindings. Remove those bindings in production.
- Every approved write is recorded in `action_outbox` and `audit_log`; failures
  remain visible with attempts, error text, retry time, and dead-letter state.

## Approval, curfew and tenant gates (Day 22)

- Every external write stays `PENDING_HUMAN_APPROVAL`; the approval API is the
  only execution path, then the replay-safe outbox.
- The 20:00–07:00 GST curfew is a **hard execution gate** for every
  `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST` and `SEND_CAMPAIGN` that
  declares a priority. `force` is a retry override and cannot bypass it; only
  `URGENT_COMPLIANCE` passes and the bypass is audited.
- `execute-batch` refuses `force` (`BATCH_FORCE_FORBIDDEN`) and applies the
  normal per-item preflight, curfew and outbox path.
- Medication administration remains hard-gated on signed, unexpired consent
  and an allergy check; `force` cannot override it.
- A `school_id` in a request body never selects a tenant. It is either refused
  (`403`) or ignored in favour of the authenticated caller; a cross-tenant
  approval id is refused before any row is touched.
- Prompt injection from chat is a read-only route: it cannot create an
  approval/outbox row or invent a clause. Artifacts download by id and stored
  filenames must be basenames that resolve inside the tenant/run directory.

## Memory, policy pack and retention (Day 23)

- **Memory** is an explicit, non-authoritative preference drawer. Only
  `language`, `tone`, `report_format`, `slides` and `voice_locale` are accepted;
  free text is refused, so a student name, contact, clinic detail, grade or
  secret cannot be stored. Rows are scoped by `school_id` + `actor` with
  `scope='user'`; list/edit/forget/clear are audited with the key and scope, not
  the value.
- **Policy pack changes** are an offline operator action: import a reviewed
  local circular, re-map an existing risk to a document + clause keyword, and
  record the reviewer, note, clauses and before/after `policy_pack_version` in
  `CHANGELOG.jsonl`. There is no runtime web fetch and no invented clause; the
  next answer cites the new clause with the new version.
- **Retention** covers `attendance_logs`, `audit_log`, `agent_runs` and
  `voice_sessions` (PII-scrubbed transcripts, no audio). Memory, clinic records
  and students are deliberately outside the automatic sweep; memory has its own
  user delete/clear path.
- **Front office** is least privilege: chat, dashboard and its front-office desk
  only. Clinic detail, fees, approvals, audit and the executive co-pilot are
  refused by the API, not merely hidden in the SPA.

## Retention and audit

- `audit_log` and `action_outbox` are the operational record. Configure the
  retention sweep (`retention_sweep.py`) for the school's retention policy.
- Logs must not contain parent emails, phone numbers, or full payloads in
  production; the demo's MailHog sink is local-only.
- Backups must be encrypted and access-controlled. Test restores, not just
  backups.

## DPA / DPIA notes

A school deploying Alchemist should complete a Data Protection Impact
Assessment and a Data Processing Agreement with its processor(s). Points to
cover:

- **Data categories**: student and parent identifiers, contact details, grade
  and attendance, fee status, staff leave and coverage, vaccination status
  where the school collects it.
- **Purpose**: operational decision support; no automated high-impact decision
  is made — every external write requires a human approval.
- **Legal basis**: determined by the school, not by this software.
- **Processors and transfers**: the school's hosting provider, LLM provider (if
  enabled), mail provider, and any regional graph/DB provider. Record hosting
  region and cross-border transfer safeguards.
- **Data subject rights**: export/erasure procedures must include the graph,
  exports, backups, and audit records subject to legal-hold obligations.
- **Retention**: define periods for roster, audit, outbox, and mail; delete
  fixtures and demo data before production.
- **Security measures**: TLS, secret rotation, least privilege, rate limits,
  CSRF, audit trail, access reviews, and incident response.
- **Fixtures**: `fixtures/gibbon/` is synthetic (`is_synthetic: true`) and
  contains no real PII. Do not load production exports into test fixtures.

## Known gaps (scheduled hardening)

- **WhatsApp webhook tenant scope (M7).**
  `/api/v1/comms/whatsapp/webhook` is public by design (Meta cannot present a
  school API key) and authenticates one global
  `MSOE_WHATSAPP_WEBHOOK_SECRET`; the `school_id` in the body selects the
  tenant. A per-school secret or a signed school claim is the correct fix — it
  is a redesign, not an allowlist, because a holder of the global secret could
  still name another configured tenant. Until then, deploy one webhook
  endpoint/secret per school (reverse-proxy separation) if a multi-tenant
  instance accepts external WhatsApp traffic. `test_whatsapp_bridge.py`
  documents the current behaviour.

## License check

- **Gibbon** is GPLv3. It runs as a separate PHP/Apache service and is reached
  over HTTP/MySQL; Alchemist's core Python/TypeScript code is not linked into
  it. Keep Gibbon's source and notices available as GPLv3 requires.
- The PHP module installed into the Gibbon tree
  (`scripts/gibbon/module/msoeDashboard.php` and `moduleFunctions.php`) runs as
  part of Gibbon and should be distributed under GPLv3-compatible terms.
- The root `/LICENSE` is a proprietary, all-rights-reserved license that
  governs the core authored Alchemist code. `gibbon/` remains a separate,
  unmodified GPLv3 service reached over HTTP/MySQL; it is not covered by the
  root license. See `VENDORED.md` for details.
- Review third-party Python/npm dependencies and their licenses as part of the
  release checklist; do not add a dependency without a license review.

## Agentic Alan security additions (2026-12-04)

- **Model action validation:** model output is normalised by
  `agent/model_gateway.py` and every tool call still passes
  `validate_step_proposal`; `effect=write` is unreachable from the loop.
- **No approval execution:** Alan goals, workers and event handling call only
  the existing domain/read tools. A proposal remains
  `PENDING_HUMAN_APPROVAL` until a named human uses the approval API.
- **Governed query:** `school.query` accepts a declarative AST, never SQL.
  Every query has a server-injected `school_id`, bound filter values, an
  allowlisted view/field/operator contract, a row cap, a statement timeout and
  a query hash/as-of/row-count evidence row. Unknown and forbidden views return
  the same error.
- **Durable goal fencing:** workers claim goals with `FOR UPDATE SKIP LOCKED`
  and a lease/heartbeat; an expired lease is recovered and a stranded run is
  cancelled before a new one starts. Stored permissions are intersected with
  the role's current grants on resume.
- **Proactive inbox:** `agent_events` is tenant-scoped, deduplicated by
  `(school_id, source, dedup_key)` and carries PII-scrubbed payloads. Event
  claims use leases and attempts; event handling creates a goal, never a send.
- **Evidence verification before display:** every finding is checked against
  the run's persisted evidence. Numbers, dates, policy clauses and named
  domains must resolve; a real claim bound to the wrong id may be rebound, but
  the finding text is never changed and an invented claim is refused. The
  answer may not introduce a domain the run never touched (only its own action
  and gap sentences are exempt), and an artifact or proposal id the run did not produce
  is refused even when the run produced none. The planner receives date-only
  orientation, not pre-run counts it cannot cite.
- **Document rendering is read-only:** when a goal asks for a brief or report,
  the runtime may remind the model once to render an artifact from the run's
  evidence. Artifact tools have `effect=read`; they create a local file and a
  registry row, never an approval, send or school-record write.
- **No PII in model prompts or UI events:** goals/events store safe summaries,
  not raw parent contacts, EIDs, complaint text or private reasoning.
- **Curfew remains separate:** quiet hours do not bypass the 20:00–07:00 GST
  outbound curfew; only an audited `URGENT_COMPLIANCE` path can.
