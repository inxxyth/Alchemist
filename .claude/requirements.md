# Alchemist + Gibbon — Phase G0 Requirements

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G0 ("Restore and prove Gibbon").

## Acceptance Criteria (G0)
- G0.1: Pin Gibbon source (`v31.0.00`, commit `65f86bf061fa6e5d6d748b00df51b134a5b32cc0`) via `.gitmodules` and/or `scripts/gibbon/bootstrap.sh`.
- G0.2: Add compose `build:` for `gibbon_app` (`gibbon_build/Dockerfile`) and `api` (root `Dockerfile`), plus `Makefile`.
- G0.3: Write `gibbon/config.php` from env (`DB_HOST`, `DB_NAME`, `DB_USERNAME`, `DB_PASSWORD`, `ABSOLUTE_URL`) via `scripts/gibbon/config.php.template` (uncommitted `gibbon/config.php`).
- G0.4: Composer install in the Gibbon tree inside `gibbon_app`.
- G0.5: Preserve existing DB volumes (`gibbon_db`, `msoe_postgres`) to `/tmp/opencode/`, then load `gibbon.sql` + `gibbon_demo.sql` into compose-managed MySQL volume (`scripts/gibbon/restore-db.sh`).
- G0.6: Run `gibbon_bootstrap_settings.py` and `gibbon_install_msoe_module.py`.
- G0.7: Recreate `gibbon/modules/MSOE Dashboard/{msoeDashboard.php,moduleFunctions.php}` and verify `probe_dashboard.py` passes (HTTP 200, no access denied).
- G0.8: Run `gibbon_bridge.py` and verify non-zero counts; `GET /health` healthy; `test_api.py` 9/9.

# Phase G3 Requirements — Gibbon SSO embed

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G3.

## Acceptance Criteria (G3)
- G3.1: `POST /api/v1/auth/gibbon` verifies HMAC over `{person_id, role, school_id, ts, nonce}` with `MSOE_GIBBON_SHARED_SECRET`; expired and replayed assertions are rejected; issues a short-lived session.
- G3.2: `GET /api/v1/me` returns the user and role/permissions for admin/principal/compliance/teacher.
- G3.3: API accepts `X-API-Key` (service) or bearer/HttpOnly cookie (browser); `/health` stays public.
- G3.4: Gibbon module signs the assertion and renders a full-page iframe; `moduleFunctions.php`, `msoeDashboard.php`, `msoeDashboard.css`.
- G3.5: CORS is restricted to the Gibbon origin; responses carry `CSP: frame-ancestors http://127.0.0.1:8080 http://localhost:8080`; no wildcard; no `X-Frame-Options`.
- G3.6: Preferred same-origin reverse proxy `/alchemist/*` on the Gibbon origin; direct iframe remains documented fallback.
- G3.7: Branding (product name, logo URL, primary colour, English/Arabic locale) is driven from `client.manifest.yml`.
- G3.8: No API key or long-lived secret appears in page source or browser storage; the SPA holds only a short-lived in-memory session.
- Acceptance: `msoe_admin` login → menu → dashboard SPA; SPA shows role from `/me`; teacher cannot see compliance/executive; no CORS/X-Frame errors; survives container restart.

# Phase G4 Requirements — Approved write-back

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G4.

## Acceptance Criteria (G4)
- G4.1: `integrations/gibbon/write.py` provides `create_leave_request`, `assign_substitute`, `create_messenger_draft`; a dedicated MySQL user holds only the required SELECT/INSERT/UPDATE grants.
- G4.2: leave approval writes `gibbonStaffAbsence` + `gibbonStaffAbsenceDate` with the correct person/date, `coverageRequired='Y'`, and policy status.
- G4.3: substitute approval writes `gibbonStaffCoverage` + `gibbonStaffCoverageDate` with `requestType='Assigned'` and status `Requested`/`Accepted`.
- G4.4: parent-letter approval writes a `gibbonMessenger` draft (`status='Draft'`, `email='Y'`) plus target/receipt rows; nothing is auto-sent by the SIS.
- G4.5: `action_outbox` records `idempotency_key`, `action_id`, `target`, `payload`, `status`, `attempts`, `last_error`, `result`.
- G4.6: `execute_approval` dispatches the adapter, records the outbox row, and audits `EVENT_SIDE_EFFECT` with the real result.
- G4.7: MailHog service runs; `send_notification` delivers to MailHog and records the message id.
- G4.8: repeated approval returns the stored result; adapter writes are transactional; failures mark `FAILED` and are retryable.
- G4.9: `test_gibbon_writeback.py` proves each write and asserts no duplicate rows on retry.
- Acceptance: approve leave → absence row; approve substitute → coverage row; approve parent letter → messenger draft + visible MailHog email; audit shows APPROVED + EXECUTED with real table/id; double approval does not duplicate; failures remain visible in the outbox.

# Phase G5 Requirements — Operational sync

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G5.

## Acceptance Criteria (G5)
- G5.1: A sync loop runs unattended (`scripts/gibbon/sync_loop.py`, compose sidecar or `--watch`), with a one-shot mode for CI.
- G5.2: `GET /api/v1/sis/status` exposes last success time, last error, row counts, watermark, failure count and dead-letter state.
- G5.3: The dashboard surfaces connector health, last sync time and any error.
- G5.4: Sync failures retry with exponential backoff and become an explicit dead letter after a bounded number of attempts; failed outbox rows gain `next_attempt_at`/`dead_letter` and are retried automatically when due.
- G5.5: `make sync`, `make demo`, `make test`, `make first-run` exist and do what they say.
- G5.6: Optional Gibbon event hook/polling is P2 — not required for this phase.
- Acceptance: a new Gibbon student appears within the interval; the dashboard shows last sync time and any error; no manual bridge is needed for the demo.

# Phase G6 Requirements — Prove it end-to-end

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G6.

## Acceptance Criteria (G6)
- G6.1: `fixtures/gibbon/` carries a deterministic synthetic dataset with 50 students, their parents, 10 staff, attendance, fees, absences, and timetable rows; no real PII.
- G6.2: Playwright E2E logs into Gibbon and proves login → dashboard → compliance → approve → real Gibbon row + MailHog email → audit entry.
- G6.3: Python integration tests cover auth, mappings, write-back, and idempotency (existing suites plus dataset validity).
- G6.4: `probe_dashboard.py` asserts rendered SPA assets/content and authenticated API calls, not iframe count.
- G6.5: Evidence (logs, screenshots, counts, runbook) is recorded under `evidence/g6/`.
- G6.6: A clean-machine runbook documents clone → bootstrap → up → demo.
- Acceptance: one command from a clean checkout to a working demo; all tests green; a non-technical reviewer can click through the four services.

# Phase G7 Requirements — Host-agnostic integration

Source: `Alchemist+Gibbon-First-Run.md` §7 Phase G7.

## Acceptance Criteria (G7)
- G7.1: `integrations/host.py` defines a runtime-checkable `HostAdapter` with `launch_token`, `verify_launch_token`, `read_roster`, `write_leave`, `write_coverage`, `write_message`, and `theme`.
- G7.2: Gibbon-specific signing, roster, write tables, MailHog delivery, and theme live under `integrations/gibbon/`; `main.py` and `web/src/` contain no direct Gibbon dependency or host-specific copy. A second adapter (`integrations/synthetic.py`) works without touching `web/`.
- G7.3: `client.manifest.yml` drives host name, base URL, launch parameter, launch secret environment-variable name, exchange path, role map, theme, branding, and policy pack; public `/api/v1/host` exposes only safe values.
- G7.4: Cookie mutations require CSRF; auth and general API traffic have separate rate limits; CSP/frame rules, TLS/secrets guidance, and least-privilege DB grants are documented/enforced.
- G7.5: `README.md`, `docs/architecture.md`, and `docs/security.md` cover setup, architecture, security, DPA/DPIA notes, and the Gibbon GPLv3 license boundary.
- Acceptance: a second SIS implements the adapter without editing `web/`; the same SPA build renders under Gibbon and the synthetic host.




