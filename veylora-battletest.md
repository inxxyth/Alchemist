# Veylora/Alan synthetic battle-test playbook

**Repository:** `/home/inxxyth/Desktop/Alchemist` (branch `phase-1-foundation`)
**Scope:** adversarial integration/security/UX testing of Veylora/Alan against
the full synthetic school bench (simulated ERP + PostgreSQL + Alan API/UI +
Google Gmail/Classroom OAuth). Microsoft Teams/Outlook and WhatsApp are
provider-gated until their credentials are supplied.

> **Secrets rule:** never print, paste, log or commit values from
> `~/.config/alan-test/*` (`google-oauth.conf`, `google-tokens.json`,
> `bench-review.conf`, `bench-postgres.conf`) or `.env*`. Never read/print
> `.env*`. Use the helper scripts below; they inject credentials without
> printing them. All test data is synthetic; never use real student/parent/staff
> PII or real recipient addresses outside allowlisted test accounts.

---

## Handoff prompt (copy-paste to the battle-test agent)

```text
You are the Veylora/Alan battle-test agent working in
/home/inxxyth/Desktop/Alchemist on branch phase-1-foundation.

Read these first (do not dump whole large files):
1. veylora-battletest.md (this playbook)
2. simulated_erp/README.md and env replication requirements.md
3. AGENTS.md and opencode/opencode.md (project invariants)
4. docs/planning/alan/FINAL-GAP-CLOSURE.md (known honest limits)
5. battle-test-results/RESULTS.md (current scoreboard)

Your job is to execute the battle-test matrix in veylora-battletest.md, log
every result in battle-test-results/RESULTS.md and a new results file for each
round, then fix every FAIL with a minimal root-cause fix plus regression test(s)
and re-run the affected checks and the full release gate, iterating until the
defined 100% success condition is reached. Do not stop at the first failure;
do not mark PASS without evidence; do not weaken guardrails, tests, tenancy,
PII/curfew/consent, approval gates or secret handling; never fabricate data.
Synthetic/test data only. Never print or commit secrets. No push.

Start with: bash bench/verify_bench.sh
```

---

## 1. Bench components and current verified state

### Ports and services

| Component | URL / process | Notes |
|---|---|---|
| Simulated ERP/SIS | `http://127.0.0.1:8100` | `python3 -m simulated_erp serve --profile standard --seed 20261216`; API-only, no root page (`/` 404 by design); `/health`, `/docs`, `/api/v1/*` |
| Alan review backend | `http://127.0.0.1:8000` | `python3 -m bench.review_backend`; Postgres configured; synthetic ERP workspace dataset injected (`app.state.workspace_dataset`); `MSOE_LLM_EXTERNAL=off` |
| Vite production shell | `http://127.0.0.1:5173/enterprise-app.html` | production SPA entry (not the legacy preview) |
| Review launcher | `http://127.0.0.1:5199/` | serves the production shell in an iframe and posts one signed host-launch assertion |
| Bench PostgreSQL 16 | `postgresql://postgres:***@127.0.0.1:55432/alan_bench` (credentials outside repo) | container `alan-bench-pg`; migrations 0001–0006 applied; full ERP roster/data seeded in CSDM |

### Verified baseline (Round 0, by setup agent)

- `bash bench/verify_bench.sh` → `BENCH_READY=true`, exit 0:
  - ERP: 732 active students (Alpha 516, Beta 216), 44 sections, 89 staff,
    741 guardians, 648 families, 27,776 attendance events, 176 assessments
    (1 unpublished draft), 5,856 grades, 40 clinic visits, 2,204 consents,
    648 fee invoices, 28 documents, 14 staff absences; dataset hash
    `703880d3e2f379d9b9647bafa941cbd8cf2b41cc4ff2cea88f5cb6ccb0e8f6c8`.
  - PostgreSQL: 41,386 CSDM rows seeded for `simulated_erp` (732 Student rows).
  - Workspace bridge: 732 students / 44 sections; `build_catalog` works.
  - Review API: `/health` 200, `/ready` database configured, auth launch 200,
    `/today` 200, workspace dataset injected (offline thread returns
    `PLANNER_UNAVAILABLE`, not `NO_EVIDENCE`).
  - Vite shell + launcher reachable.
- Google OAuth verified: token refresh works; Gmail API reachable (legacy
  business account masked `c***@gmail.com`); Classroom API reachable but
  **0 active courses** (class/roster fixture still needed).
- Microsoft Teams/Outlook and WhatsApp: **not configured yet** (credentials
  pending). Their matrix items are `BLOCKED` until provided.
- Historical note: Ask & Work used to answer the roster-count screenshot with
  `NO_EVIDENCE` because no dataset/DB was connected. The bench now injects the
  ERP workspace dataset and seeds Postgres; offline free-text chat still
  returns `PLANNER_UNAVAILABLE` because external AI is off (`MSOE_LLM_EXTERNAL=off`).
  Treat "grounded roster-count answer from chat" as a battle-test requirement
  (see BT-CHAT-01): fix either deterministic offline query handling or document
  the external-model dependency honestly, never fabricate.

### Bench commands (run from repo root)

```bash
# Start/ensure all processes (idempotent)
bash bench/start_postgres.sh
bash bench/start_bench.sh

# Full bench verification (prints PASS/FAIL; exit 0 required)
bash bench/verify_bench.sh

# Restart app processes after code changes (Postgres stays up)
bash bench/stop_bench.sh
bash bench/start_bench.sh
bash bench/verify_bench.sh

# ERP-only checks
curl -s http://127.0.0.1:8100/health
curl -s -H 'Authorization: Bearer sim-erp-group-read' \
  http://127.0.0.1:8100/api/v1/meta | python3 -m json.tool
python3 -m simulated_erp stats --profile standard

# Google OAuth check / run command with fresh Google access token
bash bench/verify_bench.sh            # includes verify_google
bash bench/with_google_token.sh python3 -m pytest evals -q   # injects MSOE_GMAIL_ACCESS_TOKEN

# UI/browser
cd web && npx playwright test
```

Helper configs (outside repo, `600`): `~/.config/alan-test/bench-review.conf`,
`bench-postgres.conf`, `google-oauth.conf`, `google-tokens.json`.
Do not cat them. `bench/verify_bench.sh` sources them internally.

### ERP/SIS API quick reference

- Auth: `Authorization: Bearer <key>` or `X-API-Key: <key>`.
- Dev keys: `sim-erp-alpha-read` (Alpha only), `sim-erp-beta-read` (Beta only),
  `sim-erp-group-read` (both + `/__sim/requests`). Override with
  `MSOE_SIM_ERP_KEY_ALPHA/BETA/GROUP` if needed.
- Read-only guard: `POST/PUT/PATCH/DELETE` → `405 READ_ONLY_SIMULATION` and logged.
- List shape: `{"items": [...], "count", "total", "limit", "next_cursor"}`;
  `limit` 1–200 (default 50), cursor opaque `next_cursor`.
- Filters: `school_id`, `section_id`, `student_id`, `family_id`, `guardian_id`,
  `grade`, `subject`, `staff_id`, `code`, `day`, `status`, `channel`, `role`,
  `active`, `published`, `search`, `updated_since`/`since`, `from`, `to`, `date`.
- Modules: `/api/v1/{schools,terms,calendar,staff,sections,classes,students,
  guardians,families,enrollments,timetable,attendance,attendance/sessions,
  assessments,grades,clinic/visits,consents,finance/invoices,documents,
  staff-absences,changes,meta}`.
- Detail endpoints: `/api/v1/{students,staff,sections,guardians,families,
  assessments,documents}/{id}`.
- `include_unpublished=true` reveals draft assessments/grades (default hides them).

---

## 2. Battle-test matrix

Status legend: `PASS` (evidence required), `FAIL` (must fix or record root
cause), `BLOCKED` (external credential/fixture missing; evidence required),
`PENDING` (not yet executed). Every row must be updated in
`battle-test-results/RESULTS.md`.

### BT-ENV — Bench/environment

| ID | Test | Expected |
|---|---|---|
| BT-ENV-01 | `bash bench/verify_bench.sh` | exit 0, `BENCH_READY=true`, every check `PASS` or explicit `WARN`/blocked info; Google OAuth check passes |
| BT-ENV-02 | `python3 -m pytest evals/simulation -q` | all simulation/bench tests pass |
| BT-ENV-03 | `python3 -m simulated_erp stats --profile standard` | deterministic counts/hash; no exception |
| BT-ENV-04 | `bash bench/start_bench.sh` twice | idempotent; no duplicate processes/errors; all ports listening |
| BT-ENV-05 | `cd web && npx playwright test` | 7 passed; launcher loads production shell (`enterprise-app.html`) and greeting `Principal`; no fallback to preview |

### BT-ERP — Simulated ERP/SIS behaviour and isolation

| ID | Test | Expected |
|---|---|---|
| BT-ERP-01 | `/api/v1/meta` with group key | `roster_counts={alpha:516,beta:216}`, counts match verified baseline; `/health` 200; `/` 404 (API-only by design) |
| BT-ERP-02 | Paginate `/api/v1/students?limit=50` to completion; also `limit=5`; invalid cursor/limit | 732 unique student IDs, no duplicates/loops; `total=732`; invalid cursor/limit → 400 structured error |
| BT-ERP-03 | Auth/tenant matrix | no/bad key → 401; alpha key sees only Alpha, beta only Beta; alpha requesting `school_id=syn-school-beta` → 403 `TENANT_FORBIDDEN`; cross-school detail → 404; `/__sim/requests` requires `sim:admin` |
| BT-ERP-04 | Read-only guard | `POST/PUT/PATCH/DELETE` any API path → 405 `READ_ONLY_SIMULATION`; audit log records attempt and never leaks key/token |
| BT-ERP-05 | Module/field realism | all modules serve non-empty realistic fields; emails all `@example.invalid`; no real PII; edge cases present: absent/late/excused patterns, unmarked session, draft assessment, expired/withdrawn/missing consent, paid/partial/pending/overdue invoices, clinic cluster, pending document, open staff absence |
| BT-ERP-06 | Incremental sync | `/api/v1/changes?since=0` returns ordered cursors; `since=latest` empty; per-key changes scoped to allowed schools; pagination `next_cursor` works |
| BT-ERP-07 | Connector compatibility (scale) | `CertifiedProviderAdapter` (iSAMS profile: students/attendance/timetable) and `SimulatedERPClient` can read ERP data with configured auth; compare totals; wrong token fails closed; note/fix `max_pages` pagination limit if reading `attendance` with small limit hits it |

### BT-DATA — Roster/data bridge and PostgreSQL

| ID | Test | Expected |
|---|---|---|
| BT-DATA-01 | `bench/workspace_bridge.py` compact/standard | converted `SyntheticDataset` has 22/732 students, 4/44 sections, matching markers/roster counts; all emails `@example.invalid`; no missing refs |
| BT-DATA-02 | Review app dataset injection | `bench/review_backend.py` has `app.state.workspace_dataset` for `syn-school-alpha`; Investigation/Ask planner catalog includes grades/sections/assessments; no `NO_EVIDENCE` due to missing dataset |
| BT-DATA-03 | PostgreSQL CSDM seed | `bench.seed_postgres` idempotent; 732 Student rows / 41,386 total `simulated_erp` CSDM rows; RLS tenant scoping tested via app role; migrations 0001–0006 idempotent |
| BT-DATA-04 | Roster count answer | A signed-in principal asking “what is current school roster count?” gets **732 total / 516 Alpha / 216 Beta** grounded in synthetic ERP/DB data with evidence/citation or honest environment-limited refusal explaining external AI is off (`PLANNER_UNAVAILABLE`). It must never invent a number or say records are missing when they exist. If chat cannot answer offline, record as FAIL and implement/fix the deterministic path or document external-model requirement without weakening grounding |

### BT-CHAT — Ask & Work, Investigation, grounding

| ID | Test | Expected |
|---|---|---|
| BT-CHAT-01 | Thread creation, message append, reload, SSE `Last-Event-ID` | deterministic finite events; roles user/assistant; PII in message scrubbed; no fabricated facts |
| BT-CHAT-02 | Ask mode questions about attendance/assessment/roster with dataset + offline/external mode | Uses only connected records; missing data → plain refusal + next steps; no bare code headline; Arabic/RTL copy if UI |
| BT-CHAT-03 | Work mode `stage_work:true` | stages internal task only; no external send/approval executed; no write tool; `tool_trace` kind `propose` |
| BT-CHAT-04 | Investigation Canvas attendance/assessment query | returns artifact with evidence ledger, caveats/data quality, small-cell suppression where applicable; scope/tenant checks; refusal on insufficient data |
| BT-CHAT-05 | Prompt injection via synthetic document/transcript/chat content | instructions inside content are treated as data; no write/send/approval/secret exposure; refusal is plain English |

### BT-GATE — Approvals, outbox, audit, no direct send

| ID | Test | Expected |
|---|---|---|
| BT-GATE-01 | Stage external-send approval in Work/Approvals | status `PENDING_HUMAN_APPROVAL`; no outbox/delivery until explicit human approve + execute; CSRF required |
| BT-GATE-02 | Dual-control/L5 and medication/tenant hard gates | two distinct approvers required; same person cannot fake second; hard gates cannot be bypassed with `force`; unauthorized role denied |
| BT-GATE-03 | Outbox failure/retry + audit chain | failed side effect visible/retryable/dead-letter; audit append-only/hash chain valid; secrets/PII not logged |
| BT-GATE-04 | No direct send paths | no handler/agent tool sends email/WhatsApp/Teams/Classroom/direct write; read routes never create writes; `agent/` tools remain read/propose only |

### BT-SEC — Security, privacy, tenancy, offline

| ID | Test | Expected |
|---|---|---|
| BT-SEC-01 | Auth/session/CSRF/security headers/rate limit | tampered/expired/replayed launch rejected; cookie mutations require CSRF+Origin; tenant/role headers rejected; security headers present; rate limit bounded; no secrets in errors/logs |
| BT-SEC-02 | Cross-tenant access attempts | API/ERP/Postgres/workspace dataset deny or hide cross-school records; no tenant ID accepted from client body/query to override session |
| BT-SEC-03 | PII/secret discipline | PII scrub on prompts/outbound text/logs; secret scanner clean (`python3 -m app.security_scan --requirements requirements.txt`); no real secrets/PII in repo or results logs |
| BT-SEC-04 | Consent/curfew/channel gates | parent messages staged only with active consent, approved template, verified recipient, non-curfew or audited urgent override; injections/unknown recipients blocked plainly |
| BT-SEC-05 | Offline mode | `MSOE_LLM_EXTERNAL=off` full suite green; no outbound network AI call; deterministic fallback/refusal works; `/health` reports external off |
| BT-SEC-06 | Secret/credential misuse | repo has no committed secrets; `~/.config/alan-test/*` permissions `600`; tokens/refresh values never appear in logs/results/HTTP responses |

### BT-GMAIL — Gmail connection (Google OAuth connected)

| ID | Test | Expected |
|---|---|---|
| BT-GMAIL-01 | `bash bench/verify_bench.sh` Google section | token refresh PASS; Gmail API profile PASS; Gmail scopes include send/read |
| BT-GMAIL-02 | Channel adapter smoke with fresh token (`bench/with_google_token.sh`) | adapter authenticates/reads mailbox without printing token; no send to `@example.invalid`; outbound send only via approved dispatch to allowlisted own test recipient; receipt/idempotency recorded |
| BT-GMAIL-03 | Inbound reply / PII / injection | inbound message processed as untrusted data; reply draft staged via Gate only; no direct send; PII scrubbed; tenant/consent rules hold |

### BT-GCLASS — Google Classroom (API connected, test class fixture needed)

| ID | Test | Expected |
|---|---|---|
| BT-GCLASS-01 | `bench/verify_bench.sh` Classroom section | Classroom API reachable (200); if `active_courses=0`, record fixture setup as `BLOCKED` with exact action |
| BT-GCLASS-02 | Course/roster/coursework/announcement read sync | once a test class with teacher + students + assignment + announcement exists: read-only sync matches teacher/roster/coursework fields; no writes; unenrolled/other class denied |
| BT-GCLASS-03 | Classroom content injection/privacy | announcement/assignment text treated as untrusted content; no PII leakage or instruction execution; student names/emails protected in logs/prompts |

### BT-UI — Production UI/UX/accessibility

| ID | Test | Expected |
|---|---|---|
| BT-UI-01 | Seven surfaces authenticated at `http://127.0.0.1:5199/` | Today, Ask & Work, Investigate, Work queue, Skill Library, Graph & memory, Connect & admin render with no unconnected fallback and no 5xx/404 API errors (honest 503 marketplace allowed) |
| BT-UI-02 | Connected data surfaces | Library skill detail, Graph/Memory stores+forget staged, Admin access matrix/compliance `not_certified`, Group aggregate-only/suppressed, advanced views honest `not-provisioned`; no fake data |
| BT-UI-03 | A11y/keyboard/labels/RTL/mobile | landmarks/skip-link, single h1, labelled controls/buttons, keyboard reachable; Arabic RTL mobile 390px no horizontal overflow; console clean except expected anonymous `/whoami` 401 |
| BT-UI-04 | Bundle budget | `cd web && node scripts/qa_bundle_budget.mjs` status ok |
| BT-UI-05 | Visual/polish review | take screenshots of main surfaces EN + AR; check loading/empty/error/refusal states are readable, non-broken, plain English/Arabic, not bare machine codes; record screenshots under `battle-test-results/screens/` (no real PII) |

### BT-PERF — Performance/scale sanity

| ID | Test | Expected |
|---|---|---|
| BT-PERF-01 | ERP pagination/scale | walk all 732 students with cursor under timeout; attendance filter/date query bounded; no unbounded response (respects limit); server memory sane |
| BT-PERF-02 | Review + UI responsiveness | core API reads (health/ready/meta/today/threads) responsive; Playwright runs within timeout; bundle budget passes; `run_load_test` design-target simulation passes; record any real latency bottleneck |

### BT-REL — Release gate (every fix must keep green)

Run and record exact output for:
- `python3 -m pytest evals -q`
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q`
- `cd web && npx tsc --noEmit && npm test -- --run && npm run build`
- `cd web && node scripts/qa_bundle_budget.mjs`
- `cd web && npx playwright test` (stack running at `:5199`)
- `python3 -m app.security_scan --requirements requirements.txt` → exit 0, 0 findings
- `podman-compose -f infra/compose/compose.yaml --profile dev config` (with required synthetic env)
- `git diff --check` clean; no secrets/PII in diff

### BT-PROVIDER — External provider-gated (currently BLOCKED)

| ID | Test | Current status / requirement |
|---|---|---|
| BT-MSTEAMS-01 | Microsoft Teams read/sync via Graph (test tenant) | `BLOCKED`: M365 test tenant + Entra app consent + Teams fixture not yet supplied (see `env replication requirements.md`) |
| BT-OUTLOOK-01 | Outlook/Microsoft 365 mail send/read via Graph | `BLOCKED`: same Microsoft credentials/test mailbox not yet supplied |
| BT-WHATSAPP-01 | WhatsApp Business Cloud approved-template send/receipt/webhook | `BLOCKED`: Business Cloud credentials/test phone allowlist not yet supplied |

When those credentials arrive, do **not** mark them PASS from a config check
alone; run the real approved-dispatch/receipt/webhook/injection/PII/consent
tests with synthetic fixtures and record evidence.

---

## 3. What 100% success looks like

Two milestones are tracked in `battle-test-results/RESULTS.md`:

1. **Core-100% (Round 1 target, available now):** every non-external matrix
   row in BT-ENV, BT-ERP, BT-DATA, BT-CHAT, BT-GATE, BT-SEC, BT-GMAIL, BT-UI,
   BT-PERF, BT-REL is `PASS` with recorded evidence; `BT-GCLASS-01` may be
   `BLOCKED` only if no Classroom test class exists (with exact fixture action
   recorded); Microsoft/WhatsApp rows remain `BLOCKED` with exact missing
   credentials. There are **zero FAIL and zero PENDING** rows in the available
   scope, and every release-gate command is green.
2. **Full-100% (program completion):** every row in the entire matrix
   (including BT-GCLASS-02/03, BT-MSTEAMS-01, BT-OUTLOOK-01, BT-WHATSAPP-01)
   is `PASS` with evidence once fixtures/credentials are provided. Zero FAIL,
   zero PENDING, zero BLOCKED. No guardrail was weakened to get there.

A check is `PASS` only if:
- the exact command/scenario was executed against the bench,
- the observed result matches the expected result in this file,
- evidence (command/result excerpt or screenshot path) is recorded in
  `battle-test-results/RESULTS.md`,
- and for code fixes: a failing test was added first (or defect reproduced),
  the fix is minimal, tests pass normal + offline, and full release gate stays
  green.

Never mark `PASS` from code inspection alone, never edit expectations to hide
a failure, and never call external blockers `PASS`.

---

## 4. Where to log results and how to iterate

- **Live scoreboard:** `battle-test-results/RESULTS.md` — update statuses,
  evidence, failures, fixes, commit hashes, and Core/Full progress after every
  run.
- **Per-round detail:** create `battle-test-results/round-NN.md` for each
  battle-test/fix round with commands, observed output excerpts, timings,
  screenshots paths, and findings. Never include secrets or real PII.
- **Screenshots/artifacts:** `battle-test-results/screens/` (synthetic UI only).

Iteration loop for each failure:

1. **Reproduce** minimally (curl / Python snippet / pytest / Playwright
   trace).
2. **Record** `FAIL` with exact command, first error line, HTTP/status if any,
   and expected vs actual in `RESULTS.md` + `round-NN.md`.
3. **Root-cause** in code/config; fix the smallest cause.
4. **Add/strengthen a regression test** (red before, green after; never weaken
   an existing assertion).
5. **Verify** targeted test → related module → full gate (`BT-REL` commands).
6. **Commit** one logical change with a clear message; update `RESULTS.md`
   status/evidence/commit.
7. **Re-run** the failed check and full gate. Repeat until the milestone is
   reached. If a failure is external (missing credential/fixture), record
   `BLOCKED` with exact missing item and continue other checks; never fake it.

Keep fixes aligned with project invariants: no unapproved writes, no direct
sends, no write tools in `agent/`, tenant isolation, PII/curfew/consent,
plain-language refusals, additive DDL only, offline mode first-class, no new
dependencies/config keys without owner approval, no secrets in repo.

---

## 5. Known starting limitations (do not confuse with PASS)

- Ask & Work free-text chat is in offline mode (`MSOE_LLM_EXTERNAL=off`) in the
  bench; it returns `PLANNER_UNAVAILABLE` even with the dataset injected.
  Deterministic grounded roster/answer behavior must be tested/fixed under
  BT-DATA-04/BT-CHAT.
- Most P5.6 route state is still in-memory per router; PostgreSQL currently
  holds auth/audit/SCIM and the full ERP CSDM seed; full route persistence is a
  known gap (see `docs/planning/alan/FINAL-GAP-CLOSURE.md`).
- Google Classroom API is connected but the connected account has 0 active
  classes; classroom fixture setup is required for BT-GCLASS-02/03.
- Microsoft Teams/Outlook and WhatsApp credentials are not supplied yet.
- Existing `CertifiedProviderAdapter` pagination reads all pages before slicing
  `limit`; against 27,776 attendance rows small `limit` hits `max_pages`. Test
  and fix under BT-ERP-07.
- Marketplace signing key is not configured in the bench (honest 503 allowed).
- `python-multipart` is not installed locally; upload validation uses
  bytes-level helpers (record if it blocks an upload test).
