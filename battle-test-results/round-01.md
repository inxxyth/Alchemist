# Round 1 — BT-ENV, BT-ERP, BT-DATA (2026-12-19)

Bench: ERP :8100, review API :8000, Vite :5173, launcher :5199, Postgres :55432.
All data synthetic; no secrets printed.

## Commands and results

| Check | Command | Result |
|---|---|---|
| BT-ENV-01 | `bash bench/verify_bench.sh` | exit 0, 23 PASS checks, `BENCH_READY=true` |
| BT-ENV-02 | `python3 -m pytest evals/simulation -q` | 10 passed |
| BT-ENV-03 | `python3 -m simulated_erp stats --profile standard` | deterministic hash `703880d3…b0e8f6c8` |
| BT-ENV-04 | `bash bench/start_bench.sh` (repeat) | idempotent; tracked pids/logs in `~/.cache/alan-bench/` |
| BT-ENV-05 | `cd web && npx playwright test` | 7 passed |
| BT-ERP-01..07 | `python3 -m bench.battle_erp` | 34/34 checks PASS |
| BT-DATA-01..03 | `python3 -m bench.battle_data` | 9/9 checks PASS (live + Postgres) |

## Findings and fixes

1. **BT-ERP-07 FAIL → fixed.** `CertifiedProviderAdapter.read(entity="attendance",
   limit=100)` raised `ConnectorError: PAGINATION_LIMIT` because
   `SdkHttpClient.paginate` walked all 278 pages into the default `max_pages=50`
   before `rows_for` sliced to `limit`.
   - Red test: `evals/phase5/test_p5_20_connectors.py::
     test_certified_adapter_bounded_read_stops_at_limit_before_max_pages`
     (failed with `PAGINATION_LIMIT`).
   - Fix: `paginate(..., max_items=None)` stops once enough rows are collected;
     `read` passes `max_items=limit` when `since` is absent (full-scan bound kept
     when `since` is set because filtering may happen server-side).
   - Green: attendance read returns 100 rows in 0.02s; connector suite 7 passed.

2. **BT-DATA-04 FAIL → fixed.** Offline Ask returned `PLANNER_UNAVAILABLE` for
   "what is the current school roster count?" even though records existed.
   - Fix: `ask_with_ai` now has a deliberately narrow deterministic path for
     plain roster/student-count questions: counts active students from the
     connected dataset scoped to the actor's school, cites the school name and
     as-of date, says no external AI was used, and records evidence in planner
     metadata. Any attendance/grade/section/staff qualifier still falls through
     to the normal refusal, so no fabricated metric answers offline.
   - Row requested 732/516/216; the signed-in principal is scoped to Alpha, so
     the answer is 516 (Alpha) and Beta's count is never exposed. Tenancy beats
     the literal expectation; group totals would require a group-scoped actor.
   - Regression: `test_offline_roster_count_answers_from_connected_records_only`.

3. **BT-DATA-02 investigation refused `STALE_DATA` → bench fix.** The injected
   synthetic snapshot keeps `as_of` 2026-12-16 for determinism, so the engine's
   6h freshness gate flagged it 203h stale on 2026-12-19.
   - Fix: `workspace_bridge` accepts `synced_at` (defaults to `as_of` for
     deterministic tests); `bench/review_backend.py` passes injection time.
   - Regression: `test_workspace_bridge_sync_freshness_follows_injection_time`.
   - After restart: attendance investigation returns 201 with 27 evidence items.

4. **Bench verifier updated.** `verify_bench.py` previously asserted the
   offline refusal as proof of dataset injection; it now asserts the grounded
   roster answer.

## Notes / non-defects

- ERP `/` 404 is intentional (API-only simulator); `/docs` serves OpenAPI.
- `data/migrations` has 5 files (0001,0002,0003,0005,0006); all re-apply
  idempotently. Playbook wording "0001–0006" is a range label, not 6 files.
- RLS tested with non-owner role `alan_bench_app` (SELECT granted in bench DB):
  alpha 28,995 + beta 12,391 = 41,386; no context = 0; wrong group = 0.
