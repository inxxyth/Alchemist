# Round 2 progress — P0 live AI/proactive wiring

> Superseded for current state and remaining blockers by
> [`PROGRESS-2026-12-20.md`](PROGRESS-2026-12-20.md). Keep this file for the
> Round 2 history only.

Date: 2026-12-19
Branch: `phase-1-foundation`

## Implemented

1. **External-AI routing is no longer hardcoded offline** (`app/routes_workspace.py`):
   - Ask/Research and Work honor explicit `MSOE_LLM_EXTERNAL=on` plus the
     configured OpenRouter runtime env; otherwise they keep the offline path.
   - `Settings.llm_external_off` still forces offline.
   - Added `bench/with_external_ai.sh` (sources optional
     `~/.config/alan-test/openrouter.conf`, never prints keys) and made
     `bench/start_review_backend.sh` source that optional conf last.
   - Thread responses now include assistant `evidence_ids`, `approval_ids`,
     planner metadata (`used_model`, `tool_calls`, `steps`, `elapsed_ms`) and
     read/propose `tool_trace` entries; staged Work actions link to approval IDs.
2. **Shared Gate state** (`app/api.py`, `app/routes_workspace.py`):
   - Gate router state is passed into the workspace router.
   - Work mode receives the shared `ApprovalService`; `stage_work_action`
     stages real `PENDING_HUMAN_APPROVAL` rows visible in `/approvals`, Work
     Queue and Today.
   - Shared `WorkQueueService`: `/api/enterprise/v1/work/tasks` (Ask/Work) and
     `/work-queue/tasks` (Work Queue) now operate on one store in the app.
   - External AI Work mode without an approval service fails closed with a
     plain refusal instead of crashing.
3. **Live proactive wiring** (`app/proactive_runtime.py`, `app/routes_knowledge.py`,
   `app/routes_gate.py`, `app/api.py`):
   - Proactive pipeline is built lazily per tenant from the real
     `app.state.workspace_dataset`, using the Gate's shared audit, approvals
     and outbox.
   - `/api/enterprise/v1/proactive/run`, `/proactive/signals` and `/today`
     share the same pipeline/last-run; `/today` merges proactive signal cards
     with approvals/work tasks and includes school-day/rhythm fields.
   - Duplicate runs dedupe and do not duplicate Today cards.

## Verification

- `python3 -m pytest evals/phase5/test_p6_ai_wiring.py evals/phase5/test_p6_proactive_routes.py -q` → 5 passed
- `python3 -m pytest evals -q` → 426 passed
- `MSOE_LLM_EXTERNAL=off python3 -m pytest evals -q` → 426 passed
- Bench restart + `bash bench/verify_bench.sh` → exit 0, `BENCH_READY=true`
- Live signed-in `/proactive/run`, `/proactive/signals`, `/today` → 200;
  Today returned 22 cards (FYI 4, WATCHING 18) from 59 signals / 24 cases;
  pending approvals 0, outbox 0
- `cd web && npx playwright test` → 11 passed (37.3s)

## Remaining blockers / next high-impact gaps

- **No `OPENROUTER_API_KEY` in the environment or
  `~/.config/alan-test/openrouter.conf` yet**, so the live real-model call
  could not be executed. The external-AI routes are wired and proven with a
  scripted fake OpenRouter transport only; add a free OpenRouter key/conf and
  run the new `BT-AI-00..03` checks for a real model trace.
- Work-mode staging hands off to the Gate, but approved external actions still
  have no production outbox handler registered in app wiring (Gmail send is
  still harness-injected); next priority after live model run.
- Investigation route still uses deterministic `InvestigationServiceV1` rather
  than `ai_planner` for arbitrary natural-language "why" requests; and the
  scheduler/worker `sentinel.run` handler plus event ingress are still not
  registered as a live background loop (proactive runs today via API/`Today`,
  not yet via background worker/events). These are the remaining P0/P1 items
  in `ROUND-2-PLAN.md`.
