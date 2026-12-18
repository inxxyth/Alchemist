# Veylora/Alan battle-test scoreboard

- **Last updated:** 2026-12-18 (Round 0 bench verification by setup agent)
- **Bench:** simulated ERP `:8100`, review API `:8000`, Vite `:5173`, launcher
  `:5199`, PostgreSQL `:55432` (container `alan-bench-pg`)
- **Current milestone:** bench ready/verified; Google Classroom fixture now live
  (1 teacher, 2 students, 2 coursework, 1 announcement). Core-100% battle tests
  still pending; Microsoft/WhatsApp credentials pending.
- **Command run:** `bash bench/verify_bench.sh`
- **Result:** exit 0, `BENCH_READY=true`; 19 bench checks PASS; Google token
  refresh/Gmail/Classroom API PASS; Classroom active_courses=0 (WARN); Microsoft
  and WhatsApp not configured (expected pending provider gate).

## Score summary

| Status | Count |
|---|---:|
| PASS | 13 |
| FAIL | 1 |
| BLOCKED | 3 |
| PENDING | 31 |

## Check log

| ID | Status | Evidence / notes |
|---|---|---|
| BT-ENV-01 | PASS | `bash bench/verify_bench.sh` → `BENCH_READY=true`; ERP 732 (516/216), Postgres 41,386 CSDM rows/732 Student rows, workspace bridge, review auth/health/ready/workspace dataset injection, Vite/launcher reachable, Google refresh/Gmail/Classroom reachable |
| BT-ENV-02 | PASS | `python3 -m pytest evals/simulation -q` → 9 passed (ERP + workspace bridge tests) |
| BT-ENV-03 | PASS | `python3 -m simulated_erp stats --profile standard`; dataset hash `703880d3e2f379d9b9647bafa941cbd8cf2b41cc4ff2cea88f5cb6ccb0e8f6c8` |
| BT-ENV-04 | PASS | `bash bench/start_bench.sh` idempotent; tracked pids/logs under `~/.cache/alan-bench/`; all four ports up |
| BT-ENV-05 | PASS | `cd web && npx playwright test` → 7 passed against `http://127.0.0.1:5199/`; production shell authenticated as Principal; no fallback |
| BT-ERP-01 | PASS | verified in `verify_bench`: `roster_counts={alpha:516,beta:216}`, `/health` 200, `/` 404 API-only |
| BT-ERP-02 | PASS | verified in `verify_bench`: students pagination `total=732` and `next_cursor`; full pagination/error checks still needed in battle test |
| BT-ERP-03 | PENDING | full auth/tenant matrix (`verify_bench` checked no-auth 401 only) |
| BT-ERP-04 | PASS | verified in `verify_bench`: POST students → 405 `READ_ONLY_SIMULATION`; full audit/leak check pending |
| BT-ERP-05 | PENDING | run full module/field/edge-case audit (dataset generation verified by `evals/simulation` compact tests; standard details need battle pass) |
| BT-ERP-06 | PENDING | run incremental `/changes` checks per key |
| BT-ERP-07 | PENDING | connector compatibility/scale check; known `max_pages` risk |
| BT-DATA-01 | PASS | `python3 -m pytest evals/simulation -q` (bridge compact) and `verify_bench` standard (732 students / 44 sections); markers/roster counts match; emails `@example.invalid` |
| BT-DATA-02 | PASS | `verify_bench`: `review_workspace_dataset_injected` code `PLANNER_UNAVAILABLE`, not `NO_EVIDENCE`; full catalog/investigation checks pending |
| BT-DATA-03 | PASS | `verify_bench`: Postgres `students=732`, `total=41386`; full RLS/migration idempotency battle checks pending |
| BT-DATA-04 | FAIL (open) | expected from screenshot/known offline limitation: offline chat cannot answer roster count yet (`PLANNER_UNAVAILABLE`); fix/document under battle test |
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

- **Round 0 (setup agent):** Built simulated ERP (standard + compact profiles),
  workspace bridge, Postgres CSDM seed (41,386 rows / 732 students), bench
  scripts/verifier, battle-test playbook and results folder. Verified bench
  composition (`BENCH_READY=true`), Google OAuth connected with Gmail API
  reachable, Classroom API reachable but 0 active courses. No product fixes
  started yet; next agent should follow `veylora-battletest.md` and record every
  check here.
