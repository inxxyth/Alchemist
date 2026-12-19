# Round 2 live AI results (2026-12-19)

External AI was enabled using the OpenRouter key loaded silently from the repo
`.env` (never printed) with the free planner model
`nvidia/nemotron-3.5-lightning:free`. Bench backend `/health` reported
`llm_external=on`.

## Implemented in this slice

1. **AI-first Ask/Work routing** (`app/routes_workspace.py`): live external
   model env is passed when explicitly enabled; offline remains fallback.
2. **Broad deterministic school-data tool** (`domain_engines/investigation/school_data.py`,
   wired into `ai_planner.py`, `ask_agent.py`, `work_agent.py`):
   `query_school_records` computes verified aggregates for overview, roster,
   attendance, assessment, finance, staff roles/counts, clinic and compliance,
   with grade/section/subject filters, tenant checks, no individual PII, and
   explicit caveats (e.g. teacher observations are not connected).
3. **Thread trace** now includes `query_school_records` / investigation tool
   use and planner model metadata.
4. **Live proactive Today** and shared Gate/Work Queue from previous slice.
5. Bench startup now defaults to external AI on when `.env` has
   `OPENROUTER_API_KEY` (use `MSOE_BENCH_EXTERNAL_AI=off` for offline mode).

## Live proofs (real free model, synthetic dataset)

- **Ask / Research**: asked “How many active students are in the school, and
  what is the total outstanding and overdue fee amount in AED?”
  - HTTP 200, status ok, 3 tool calls, 9.56s
  - model `nvidia/nemotron-3.5-lightning:free`
  - answer: **516 active students; AED 991,800 outstanding; AED 991,800
    overdue** (grounded in `query_school_records`)
  - zero approvals/outbox created.
- **Work**: goal “Prepare an attendance follow-up parent circular for Grade 8
  families and stage it for my approval.”
  - HTTP 200, status ok, 3 tool calls (`query_school_records`,
    `stage_work_action`, `finish_work_plan`), 14.23s
  - answer cites Grade 8 attendance rate 86.88% from the deterministic tool
  - staged approval `apr_000001`, action `parent_circular`, status
    `PENDING_HUMAN_APPROVAL`, destination `gmail:school-verified`
  - zero outbox rows, nothing sent.
- **Policy MCP live**: `bench/policy_mcp_server.py` fetches official MoE/KHDA/ADEK/SPEA pages live
  (catalog `domain_engines/knowledge/policy_catalog.py`, sources doc
  `docs/planning/alan/UAE-POLICY-SOURCES.md`). Live Ask test using
  `lookup_policy` answered from the MoE National Child Protection Policy page
  with cited source/revision in 1 tool call, 8.1s. (KHDA/SPEA live fetches can
  fail upstream; server returns honest 502/503 and client falls back/refuses.)
- **Unit/integration gates**:
  - `python3 -m pytest evals -q` → 426 passed (plus new school-data test run
    targeted)
  - `bash bench/verify_bench.sh` → 23 PASS, `BENCH_READY=true`
  - new tests: `evals/phase5/test_p6_ai_wiring.py`,
    `test_p6_proactive_routes.py`, `test_p6_school_data.py`
  - `cd web && npx playwright test e2e/battle-ui.spec.ts -g "BT-UI-05"` → passed
    with live model refusal path.

## Still pending for the full vision

- **Policy MCP live upstream**: client/runtime contract exists, but an actual
  live UAE MoE/emirate policy source endpoint/credentials and MCP server are
  not configured; no policy claims should be made until supplied.
- **Connector write execution**: Google Classroom write scopes need OAuth
  re-consent; production Gmail/Classroom/Teams outbox handlers are not yet
  registered (Work drafts stage approvals but approved execute still has no
  handler in the live app).
- **Always-on event worker**: proactive brief runs on `/today` or
  `/proactive/run`; Classroom/Gmail/ERP event polling/webhooks, durable worker
  job handler, and AI event triage/workflow are next.
- **Role-specific surfaces & richer streaming UI / memory learning loop**.
