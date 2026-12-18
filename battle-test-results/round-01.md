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

---

# Round 1 continuation — BT-CHAT, BT-GATE, BT-SEC, BT-GMAIL, BT-GCLASS, BT-UI, BT-PERF, BT-REL (2026-12-19)

Same bench, same synthetic data. One synthetic Gmail message was sent to the
connected own allowlisted account through the approved Gate/outbox path only;
no `@example.invalid` address was ever contacted.

## Commands and results

| Check | Command | Result |
|---|---|---|
| BT-CHAT-01..05 | `python3 -m bench.battle_chat` | 19/19 checks PASS |
| BT-GATE-01..04 | `python3 -m bench.battle_gate` | 21/21 checks PASS |
| BT-SEC-01..06 | `python3 -m bench.battle_sec` | 27/27 checks PASS |
| BT-GMAIL-02/03 | `bash bench/with_google_token.sh python3 -m bench.battle_gmail` | 6/6 checks PASS |
| BT-GCLASS-02/03 | `bash bench/with_google_token.sh python3 -m bench.battle_classroom` | 6/6 checks PASS |
| BT-UI-01/02/03/05 | `cd web && npx playwright test e2e/battle-ui.spec.ts` | 4 passed (21 screenshots) |
| BT-UI-04 | `cd web && node scripts/qa_bundle_budget.mjs` | `status: ok` |
| BT-PERF-01/02 | `python3 -m bench.battle_perf` | 16/16 checks PASS |
| BT-REL-01 | release-gate commands (below) | all exit 0 |

## BT-REL release gate (exact results)

| Command | Result |
|---|---|
| `python3 -m pytest evals -q` | 421 passed, 1 warning in 22.33s (exit 0) |
| `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` | 421 passed, 1 warning in 18.58s (exit 0) |
| `cd web && npx tsc --noEmit && npm test -- --run && npm run build` | exit 0 (tsc clean, vitest green, vite build 1.44s) |
| `cd web && node scripts/qa_bundle_budget.mjs` | `status: ok` (JS 197,875/256,000; CSS 20,522/51,200; largest 81,458/163,840) |
| `cd web && npx playwright test` | 11 passed in 36.7s |
| `python3 -m app.security_scan --requirements requirements.txt` | exit 0, `status: ok` |
| `podman-compose -f infra/compose/compose.yaml --profile dev config` (synthetic env) | exit 0, 4 services + 1 volume |
| `git diff --check` | clean |

## Findings and fixes

1. **Google Classroom had no working connector.** `PROVIDER_PROFILES["google_workspace"]`
   points at Admin Directory/Classroom collection URLs with generic
   `items`/`next_cursor` pagination, but the real Classroom API returns
   `courses`/`teachers`/`courseWork`/`announcements` and `nextPageToken`, needs
   course-scoped paths (`/v1/courses/{id}/students`), and the live profile read
   returned `HTTP_STATUS_ERROR` for users/courses/roster.
   - Added read-only `connectors/classroom/google_classroom.py`: 6 read
     entities (`courses`, `teachers`, `students`, `roster`, `coursework`,
     `announcements`), zero write actions, pageToken pagination, course-id
     validation, `COURSE_ACCESS_DENIED` on 403/404, untrusted-content tagging
     and injection findings on coursework/announcements, and a
     `prompt_context()` view that redacts teacher/student names and emails and
     quarantines instruction-like content (`executable: false`).
   - `SdkHttpClient.paginate` gained `cursor_param` (Google uses `pageToken`)
     and `allow_missing_items` (an empty Classroom resource omits the key).
     Existing connector suite stays green (7 passed).
   - Regression: `evals/phase5/test_p5_31_google_classroom.py` (4 tests; the
     red run first failed on the missing module).
   - Live proof: course 7A read with 1 teacher, 2 students, 2 coursework and 1
     announcement; all calls GET; write blocked; other course denied;
     prompt/log views leak 0 of 6 sensitive values.

2. **No product defects found in BT-CHAT/BT-GATE/BT-SEC/BT-GMAIL/BT-UI/BT-PERF.**
   The earlier failures were in the new battle scripts themselves (gate staging
   through the client-facing route rejects tenant fields by design, so the Gmail
   test stages server-side like `ParentMessagingService`; `Recipient` has no
   `address` field; UI tabs are nested under the `Advanced views` view).

## Observations / follow-ups (not matrix failures)

- Ask & Work shows a transient "Live updates interrupted; reconnecting…" banner
  after a message because `/threads/{id}/events` is a finite replay stream and
  the client reconnects on clean stream end (4 attempts, then "Live updates
  stopped"). Everything is already loaded and the send response updates the
  thread, so this is cosmetic; a follow-up could treat a clean end-of-replay as
  `closed` instead of a reconnect.
- Google Classroom `topics` need `classroom.topics.readonly`, which is not in
  the granted scopes; topics are not read (non-blocking).
- Arabic UI keeps the server-provided refusal body/missing/next-steps in
  English (headline is localized). Plain English is acceptable per the matrix,
  but backend localization is a follow-up.
