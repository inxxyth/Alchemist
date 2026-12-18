# Veylora/Alan battle-test scoreboard

- **Last updated:** 2026-12-19 (Round 1: BT-ENV/BT-ERP/BT-DATA battle-tested, 2 product fixes + 1 bench fix)
- **Bench:** simulated ERP `:8100`, review API `:8000`, Vite `:5173`, launcher
  `:5199`, PostgreSQL `:55432` (container `alan-bench-pg`)
- **Current milestone:** Round 1 in progress — BT-ENV, BT-ERP, BT-DATA all PASS.
  BT-CHAT/BT-GATE/BT-SEC/BT-GMAIL/BT-GCLASS-02/03/BT-UI/BT-PERF/BT-REL pending.
  Microsoft/WhatsApp credentials pending (BLOCKED).
- **Command run:** `bash bench/verify_bench.sh`
- **Result:** exit 0, `BENCH_READY=true`; 23 bench checks PASS; Google token
  refresh/Gmail/Classroom API PASS; Classroom active_courses=1; Microsoft and
  WhatsApp not configured (expected pending provider gate).

## Score summary

| Status | Count |
|---|---:|
| PASS | 18 |
| FAIL | 0 |
| BLOCKED | 3 |
| PENDING | 27 |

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
| BT-CHAT-01 | PENDING | |
| BT-CHAT-02 | PENDING | |
| BT-CHAT-03 | PENDING | |
| BT-CHAT-04 | PENDING | |
| BT-CHAT-05 | PENDING | |
| BT-GATE-01 | PENDING | |
| BT-GATE-02 | PENDING | |
| BT-GATE-03 | PENDING | |
| BT-GATE-04 | PENDING | |
| BT-SEC-01 | PENDING | |
| BT-SEC-02 | PENDING | |
| BT-SEC-03 | PENDING | baseline secret scan clean before bench additions; re-run |
| BT-SEC-04 | PENDING | |
| BT-SEC-05 | PENDING | |
| BT-SEC-06 | PENDING | |
| BT-GMAIL-01 | PASS | `verify_bench`: token refresh PASS, Gmail profile PASS, account masked; scopes 11 |
| BT-GMAIL-02 | PENDING | live adapter smoke with `bench/with_google_token.sh` (allowlisted test recipient only) |
| BT-GMAIL-03 | PENDING | inbound reply/injection/curfew/Gate staging |
| BT-GCLASS-01 | PASS | `bench/verify_bench.sh` Classroom API 200; active_courses=1 (Synthetic Battle Test Class — 7A; 1 teacher, 2 students, 2 coursework, 1 announcement) |
| BT-GCLASS-02 | PENDING | Classroom fixture exists (1 teacher, 2 students, 2 coursework, 1 announcement); run read/sync/ACL test |
| BT-GCLASS-03 | PENDING | Classroom content fixture exists; run injection/privacy test |
| BT-UI-01 | PENDING | |
| BT-UI-02 | PENDING | |
| BT-UI-03 | PENDING | |
| BT-UI-04 | PENDING | |
| BT-UI-05 | PENDING | |
| BT-PERF-01 | PENDING | |
| BT-PERF-02 | PENDING | |
| BT-REL-01 | PENDING | run full release gate |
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

- **Round 0 (setup agent):** Built simulated ERP (standard + compact profiles),
  workspace bridge, Postgres CSDM seed (41,386 rows / 732 students), bench
  scripts/verifier, battle-test playbook and results folder. Verified bench
  composition (`BENCH_READY=true`), Google OAuth connected with Gmail API
  reachable, Classroom API reachable but 0 active courses. No product fixes
  started yet; next agent should follow `veylora-battletest.md` and record every
  check here.
