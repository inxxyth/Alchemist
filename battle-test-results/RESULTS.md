# Veylora/Alan battle-test scoreboard

- **Last updated:** 2026-12-19 (Round 1 complete: BT-ENV → BT-REL battle-tested; Core-100%)
- **Bench:** simulated ERP `:8100`, review API `:8000`, Vite `:5173`, launcher
  `:5199`, PostgreSQL `:55432` (container `alan-bench-pg`)
- **Current milestone:** Round 1 finished. Every available matrix row
  (BT-ENV, BT-ERP, BT-DATA, BT-CHAT, BT-GATE, BT-SEC, BT-GMAIL, BT-GCLASS,
  BT-UI, BT-PERF, BT-REL) is PASS with recorded evidence. Microsoft Teams,
  Outlook and WhatsApp remain BLOCKED pending provider credentials.
- **Command run:** `bash bench/verify_bench.sh`, then
  `python3 -m bench.battle_erp|battle_data|battle_chat|battle_gate|battle_sec`,
  `bash bench/with_google_token.sh python3 -m bench.battle_gmail`,
  `bash bench/with_google_token.sh python3 -m bench.battle_classroom`,
  `python3 -m bench.battle_perf`, `cd web && npx playwright test e2e/battle-ui.spec.ts`,
  and the BT-REL release-gate commands.
- **Result:** exit 0, `BENCH_READY=true`; 23 bench checks PASS; Google token
  refresh/Gmail/Classroom API PASS; Classroom active_courses=1; Microsoft and
  WhatsApp not configured (expected pending provider gate).

## Score summary

| Status | Count |
|---|---:|
| PASS | 45 |
| FAIL | 0 |
| BLOCKED | 3 |
| PENDING | 0 |

## Check log

| ID | Status | Evidence / notes |
|---|---|---|
| BT-ENV-01 | PASS | `bash bench/verify_bench.sh` after fixes → 23 PASS checks, exit 0, `BENCH_READY=true`; ERP 732 (516/216), Postgres 41,386/732, workspace dataset injection grounded answer, Vite/launcher, Google checks PASS |
| BT-ENV-02 | PASS | `python3 -m pytest evals/simulation -q` → 10 passed (incl. new sync-freshness bridge test) |
| BT-ENV-03 | PASS | `python3 -m simulated_erp stats --profile standard`; dataset hash `703880d3e2f379d9b9647bafa941cbd8cf2b41cc4ff2cea88f5cb6ccb0e8f6c8` |
| BT-ENV-04 | PASS | `bash bench/start_bench.sh` idempotent; tracked pids/logs under `~/.cache/alan-bench/`; all four ports up |
| BT-ENV-05 | PASS | `cd web && npx playwright test` → 7 passed against `http://127.0.0.1:5199/`; production shell authenticated as Principal; no fallback |
| BT-ERP-01 | PASS | `bench/battle_erp.py`: meta 200 `roster_counts={alpha:516,beta:216}`; `/health` 200 ok; `GET /` 404 API-only |
| BT-ERP-02 | PASS | `bench/battle_erp.py`: cursor walk limit=50 → 732 unique IDs; limit=5 count=5 next_cursor present; invalid cursor → 400 `INVALID_CURSOR`; limit=0/10000 → 400 `INVALID_LIMIT` |
| BT-ERP-03 | PASS | `bench/battle_erp.py`: no key 401 `AUTH_REQUIRED`; bad key 401 `AUTH_INVALID`; alpha sees 516 Alpha only; beta sees 216 Beta only; alpha→beta school_id 403 `TENANT_FORBIDDEN`; cross-school detail 404; `/__sim/requests` alpha 403, group 200 |
| BT-ERP-04 | PASS | `bench/battle_erp.py`: POST/PUT/PATCH/DELETE → 405 `READ_ONLY_SIMULATION` (4 paths); audit log recorded writes (status 405) and leaked zero API keys |
| BT-ERP-05 | PASS | `bench/battle_erp.py`: 20/20 modules non-empty; 0 non-`@example.invalid` emails, 0 non-synthetic phones; statuses P/A/L/E; unmarked sessions; 1 hidden draft assessment; expired/withdrawn/missing consents; paid/partial/pending/overdue invoices; 8-visit flu cluster; pending docs + open staff absences |
| BT-ERP-06 | PASS | `bench/battle_erp.py`: `/changes?since=0` ordered cursors 1..24, `since=latest` empty, full walk=24 rows, alpha/beta changes scoped to own school |
| BT-ERP-07 | PASS | `bench/battle_erp.py`: SimulatedERPClient 732 students; CertifiedProviderAdapter iSAMS students=100/timetable=100; attendance=100 in 0.02s after bounded-read fix (`max_items` in `paginate`); wrong token fails closed `ConnectorError`. Regression: `evals/phase5/test_p5_20_connectors.py` |
| BT-DATA-01 | PASS | `bench/battle_data.py`: compact 22 students/4 sections markers {alpha:18,beta:4}; standard 732/44 markers {alpha:516,beta:216}; 0 missing refs; 0 non-`@example.invalid` emails |
| BT-DATA-02 | PASS | `bench/battle_data.py`: live review backend Ask roster count → grounded 516 answer (`connected roster`); investigation attendance grade 8 → 201 with 27 evidence items (after bench sync-freshness fix) |
| BT-DATA-03 | PASS | `bench/battle_data.py`: Postgres 732 Student rows / 41,386 `simulated_erp` CSDM rows; reseed skipped idempotently; 5 migrations re-applied idempotently; RLS non-owner role: alpha=28,995 beta=12,391 sum=41,386, no-context=0, cross-group=0 |
| BT-DATA-04 | PASS | `bench/battle_data.py` + `verify_bench`: signed-in Alpha principal asks roster count → `The connected roster shows 516 active students ... as of 2026-12-16; no external AI was used.` Grounded, tenant-scoped, no invented numbers; attendance/other offline questions still honestly refuse `PLANNER_UNAVAILABLE`. Regression: `test_offline_roster_count_answers_from_connected_records_only` |
| BT-CHAT-01 | PASS | `bench/battle_chat.py` 19/19 checks: thread messages persisted; SSE replay deterministic and resumes from `Last-Event-ID`; PII scrubbed in response and stored thread (`[EMAIL_REDACTED]`, `[PHONE_REDACTED]`) |
| BT-CHAT-02 | PASS | Grounded roster answer (516) from connected records; attendance/grade questions refuse `PLANNER_UNAVAILABLE` with a plain message and next steps, never a bare code or invented number |
| BT-CHAT-03 | PASS | Work-mode staging returns an internal `OPEN` task only: no approval row, no outbox row, nothing sent |
| BT-CHAT-04 | PASS | Investigation returns evidence and caveats, suppresses small cells; cross-tenant section → 422 `INSUFFICIENT_DATA`; grade 99 → 422 refusal |
| BT-CHAT-05 | PASS | Prompt injection in chat text, transcript and document is quarantined; zero approvals and zero outbox rows created |
| BT-GATE-01 | PASS | `bench/battle_gate.py` 21/21 checks: missing/invalid Origin → `CSRF_FAILED`; client-supplied `school_id` → 403 `UNTRUSTED_CONTEXT`; stage → `PENDING_HUMAN_APPROVAL` with no token/snapshot/outbox; early execute → 409 `NOT_APPROVED` |
| BT-GATE-02 | PASS | Approve → `APPROVED` with no outbox; execute without a handler → 422 `HANDLER_UNAVAILABLE` with zero outbox rows; L5 dual control rejects the same approver (`409 DUAL_CONTROL_REQUIRED`) and accepts a second distinct principal; teacher approve 403; cross-tenant get/approve 403 |
| BT-GATE-03 | PASS | Classifier: high-stakes requires dual control; L4/L5 external denied; standing-rule external denied; untrusted-content origin denied; standing rules may only cover `DRAFT_INTERNAL`/`INTERNAL_WRITE` |
| BT-GATE-04 | PASS | In-process outbox: transient failure → FAILED → explicit retry → SUCCEEDED, replay does not re-run; fatal handler exhausts 3 attempts → `DEAD_LETTER`, retry 409 `DEAD_LETTER`; admin audit/outbox show no token/Bearer leak; audit hash chain valid; write tool spec/register blocked; `direct_call` blocked; static scan finds zero direct sends; bare read routes create no approvals/outbox |
| BT-SEC-01 | PASS | `bench/battle_sec.py` 27/27 checks: unauth 401 `AUTH_REQUIRED` (no traceback/secret); security headers on `/health`; launch replay/expired/tampered/wrong-scope → 401 with no cookie; revoke → 200 then 401; rate limit → 429 `RATE_LIMITED` with `Retry-After` |
| BT-SEC-02 | PASS | Client tenant/role headers and query params → 403 `UNTRUSTED_CONTEXT` (4/4); cross-tenant Beta gets 403/404 for Alpha thread/approval/investigation/artifact; Beta lists hide Alpha IDs; Beta grounding is 216, never 516; body tenant context ignored |
| BT-SEC-03 | PASS | Secret scan: 3 known values searched across 546 files, 0 leaks; config files mode 600; zero tracked env/pem/key files; error responses echo no secret |
| BT-SEC-04 | PASS | PII scrub verified in chat response and stored thread; helper scrub clean; zero non-synthetic consumer email files in the tree |
| BT-SEC-05 | PASS | Injected instruction blocked at comms stage; zero messages created |
| BT-SEC-06 | PASS | 6 consent/curfew/template/disclosure tests pass; 27 offline targeted tests pass; `/health` reports `llm_external=off` |
| BT-GMAIL-01 | PASS | `verify_bench`: token refresh PASS, Gmail profile PASS, account masked; scopes 11 |
| BT-GMAIL-02 | PASS | `bash bench/with_google_token.sh python3 -m bench.battle_gmail` → 6/6 checks: Gmail profile/messages list 200 with token never echoed; missing token → `CHANNEL_AUTH_NOT_CONFIGURED` before network; unapproved template → `CHANNEL_TEMPLATE_NOT_APPROVED`; unresolved recipient → `CHANNEL_RECIPIENT_UNRESOLVED`; approved stage→approve→execute through Gate/outbox→Gmail: exactly one send to the connected own allowlisted address, receipt `SENT` with provider ref fetchable from Gmail, idempotent replay did not re-send (outbox 1 row, 1 attempt); responses contain no token, session secret, account address or `example.invalid` |
| BT-GMAIL-03 | PASS | Inbound reply ingested with PII scrubbed; clean reply staged `PENDING_HUMAN_APPROVAL` (`sent:false`, no transport call, payload free of addresses); injected reply → 422 `UNTRUSTED_INSTRUCTION`, approvals unchanged, zero sends |
| BT-GCLASS-01 | PASS | `bench/verify_bench.sh` Classroom API 200; active_courses=1 (Synthetic Battle Test Class — 7A; 1 teacher, 2 students, 2 coursework, 1 announcement) |
| BT-GCLASS-02 | PASS | `bash bench/with_google_token.sh python3 -m bench.battle_classroom` → 6/6 checks: read-only manifest (6 entities, 0 write actions), healthy live sync of course/1 teacher/2 students/2 coursework/1 announcement with normalized fields, roster = teachers+students, every HTTP call GET, write blocked, other course → `COURSE_ACCESS_DENIED` |
| BT-GCLASS-03 | PASS | Prompt context is PII-scrubbed (6 sensitive values, 0 leaked), counts match, 0 sensitive hits in 7 scanned log/result files; adversarial injection fixture: 2 items quarantined as `quarantined_injection`, `executable:false`, 0 leaked terms, all GET |
| BT-UI-01 | PASS | `cd web && npx playwright test e2e/battle-ui.spec.ts` → 4 passed: all seven surfaces authenticated, no unconnected fallback, no 5xx/404 API responses (only allowed anonymous `/whoami` 401, group-benchmarks 403 and marketplace 503), one h1 each, no bare `NO_EVIDENCE` |
| BT-UI-02 | PASS | Skill detail with Evals/Versions; memory stores + forget staged (not deleted); compliance `not_certified`; group view aggregate-only with small-cell suppression; connectors honest "not connected"; advanced GCC `not-provisioned` and local inference `provisioned:false` |
| BT-UI-03 | PASS | Skip link + single main/nav/h1; every surface has named buttons and labelled fields, `html lang`; keyboard Tab reaches links/buttons/inputs; Arabic RTL at 390px: no horizontal overflow on any surface; console clean except the allowed anonymous 401/403 |
| BT-UI-04 | PASS | `node scripts/qa_bundle_budget.mjs` → `status: ok` (JS 197,875/256,000; CSS 20,522/51,200; largest 81,458/163,840) |
| BT-UI-05 | PASS | 21 screenshots recorded under `battle-test-results/screens/` (7 surfaces EN + AR, admin compliance/group/advanced, EN/AR refusal, EN error, AR mobile 390). Refusal/error states are plain language with next steps, no bare machine code; no real PII |
| BT-PERF-01 | PASS | `bench/battle_perf.py` 16/16 checks: full 732-student cursor walk in 0.07s; limit=50 bounded (50/732); attendance date filter 50 rows in 0.02s and student filter bounded; limit=1 → 498-byte payload; ERP RSS 86.5 MB (< 1024 MB cap) |
| BT-PERF-02 | PASS | health 0.002s, ready 0.001s, meta 0.001s, launcher 0.002s, Vite 0.004s, today 0.002s, threads 0.002s; bundle budget ok; `run_load_test` design-target simulation passed=True (simple p95 14s, deep p95 118s, success 0.9999); Playwright 11 passed in 37.7s |
| BT-REL-01 | PASS | `python3 -m pytest evals -q` → 421 passed; `MSOE_LLM_EXTERNAL=off` rerun → 421 passed; `cd web && npx tsc --noEmit && npm test -- --run && npm run build` exit 0; bundle budget ok; Playwright 11 passed; `python3 -m app.security_scan --requirements requirements.txt` exit 0 `status: ok`; `podman-compose ... --profile dev config` exit 0 (4 services); `git diff --check` clean |
| BT-MSTEAMS-01 | BLOCKED | Microsoft 365 test tenant/Entra app/Teams fixture not supplied |
| BT-OUTLOOK-01 | BLOCKED | Microsoft OAuth/mailbox fixture not supplied |
| BT-WHATSAPP-01 | BLOCKED | WhatsApp Business Cloud credentials not supplied |

## Round notes

- **Round 1 (battle-test agent, 2026-12-19):** full detail in `round-01.md`.
  - BT-ENV re-verified: verify 23 PASS checks, simulation 10 passed.
  - BT-ERP 34/34 checks PASS via new `bench/battle_erp.py`.
    - Fixed `CertifiedProviderAdapter.read` walking every page into `max_pages`
      on large datasets (attendance 27,776 rows): `SdkHttpClient.paginate` gained
      `max_items`; bounded reads now stop at `limit`. Red-first regression test
      added in `evals/phase5/test_p5_20_connectors.py`.
  - BT-DATA 9/9 checks PASS via new `bench/battle_data.py`.
    - Fixed offline roster-count chat: `ask_with_ai` now answers a narrow set of
      roster-count questions deterministically from connected records (tenant
      scoped, evidence in planner metadata) instead of `PLANNER_UNAVAILABLE`.
      Regression test in `evals/phase5/test_p5_6_workspace_routes.py`.
    - Fixed bench staleness: workspace bridge stamps sync watermarks at injection
      time (`synced_at`) so live investigations are not refused `STALE_DATA`
      because the seed date is days old. Regression test in
      `evals/simulation/test_bench_bridge.py`.
  - `verify_bench.py` now asserts the grounded roster answer as dataset-injection
    proof (previously asserted the refusal).
  - BT-CHAT 19/19, BT-GATE 21/21, BT-SEC 27/27 PASS via new
    `bench/battle_chat.py`, `battle_gate.py`, `battle_sec.py`.
  - BT-GMAIL 6/6 PASS via new `bench/battle_gmail.py` (one synthetic message sent
    to the connected own allowlisted Gmail account through the approved
    Gate/outbox path only; idempotent replay did not re-send).
  - BT-GCLASS 6/6 PASS via new `bench/battle_classroom.py` and a new read-only
    `connectors/classroom/google_classroom.py` adapter (the generic
    `google_workspace` profile cannot express Classroom's course-scoped shapes).
    `SdkHttpClient.paginate` gained `cursor_param`/`allow_missing_items`;
    regression `evals/phase5/test_p5_31_google_classroom.py` (4 tests).
  - BT-UI-01/02/03/05 PASS via new `web/e2e/battle-ui.spec.ts`
    (4 Playwright tests, 21 screenshots); BT-UI-04 bundle budget ok.
  - BT-PERF 16/16 PASS via new `bench/battle_perf.py`; BT-REL release gate green.

- **Round 0 (setup agent):** Built simulated ERP (standard + compact profiles),
  workspace bridge, Postgres CSDM seed (41,386 rows / 732 students), bench
  scripts/verifier, battle-test playbook and results folder. Verified bench
  composition (`BENCH_READY=true`), Google OAuth connected with Gmail API
  reachable, Classroom API reachable but 0 active courses. No product fixes
  started yet; next agent should follow `veylora-battletest.md` and record every
  check here.

---

## Round 2 — Vision / external-AI planning (not yet executed)

Round 1 above is the **offline/deterministic platform baseline (Core-100%)**.
It does not prove the blueprint's live AI/proactive vision because the matrix
ran with `MSOE_LLM_EXTERNAL=off` and the live workspace routes hardcode the
offline path.

- Gap analysis: [`BLUEPRINT-GAP-ANALYSIS.md`](BLUEPRINT-GAP-ANALYSIS.md)
- Highest-impact fix plan: [`ROUND-2-PLAN.md`](ROUND-2-PLAN.md)
- New external-AI matrix in playbook: `BT-AI-00..10` in
  [`../veylora-battletest.md`](../veylora-battletest.md)

Next round must run with external AI **on** (free OpenRouter default/fallback
key outside repo) plus the offline regressions, then record results here.
