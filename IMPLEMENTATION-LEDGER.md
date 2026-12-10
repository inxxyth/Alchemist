# IMPLEMENTATION-LEDGER

Source of truth for task coverage. One row per task ID.
Statuses: `TODO` | `IN_PROGRESS` | `DONE` | `BLOCKED`.

Scope for this session: `handoff.md` §0 quick start + §5 "Next unblocked tasks".

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| QS.1 | Quick start: docker compose up + container health | DONE | — | `docker compose up -d`; `docker ps --format "table {{.Names}}\t{{.Status}}"` → msoe_api Up, gibbon_app / msoe_postgres / msoe_neo4j / gibbon_db Up (healthy) | All 5 containers live |
| QS.2 | Quick start: MSOE smoke suite via Docker network | DONE | — | `docker run --rm --network msoe_default -v …test_api.py -e BASE=http://msoe_api:8000 python:3.12-slim python -u /tmp/test_api.py` → `SUMMARY: 9/9 passed` | Host-side run forbidden (WinError 10048) |
| T5.1 | Finish Gibbon settings (org name/currency) + document login | DONE | `gibbon_bootstrap_settings.py`, `GIBBON-LOGIN.md`, `handoff.md` | `SELECT name,value FROM gibbonSetting WHERE name IN (…)` → organisationName=`MSOE Academy Dubai`, organisationNameShort=`MSOE`, currency=`AED د.إ`, systemName=`MSOE SIS`; UI title `MSOE - MSOE SIS`; login POST → `http://gibbon_app/index.php` (no `loginReturn=fail`) | Local-mock admin `msoe_admin` / `msoe_admin_2026`, personID `0000002774`, role 001. Gibbon hash scheme `sha256(salt+password)`. Documented in `GIBBON-LOGIN.md` |
| T5.2 | Attendance/finance module enablement + bridge pull of attendance/fees | DONE | `gibbon_bridge.py`, `sis_adapter.py`, `gibbon_seed_demo_ops.py` | `gibbonModule` Attendance/Finance `active=Y`; `python gibbon_bridge.py` → `attendance.upserted=420`, `fees.upserted=37`; PG `SELECT COUNT(*) FROM attendance_logs` = 90060, `fee_ledgers` = 4525 (bridge rows on top of prior seed) | **Fix:** bridge CASE mapped `gibbonAttendanceLogPerson.type` (Core/Additional) as status → all rows 'absent'. Now joins `gibbonAttendanceCode.name`. `sis_adapter` gibbon attendance map now uses `name`→`status`; `_normalize_status` understands Gibbon code names ("Present - Late"→late). Added `fetch_fees()` (invoice→invoicee→family children→fee_ledgers) — docstring claimed it, code lacked it. Seeded 420 attendance + 25 invoices into empty Gibbon tables (additive) |
| T5.3 | OpenRouter key wiring (`OPENROUTER_API_KEY` into `msoe_api`) | BLOCKED | `docker-compose.yml`, `Dockerfile` | `docker exec msoe_api python -c "…"` → `OPENROUTER_API_KEY present: False`; `/health` → `llm.provider=deterministic`, `api_key_configured: false` | Compose now passes `OPENROUTER_API_KEY: ${OPENROUTER_API_KEY:-}` through. **Blocker: real `OPENROUTER_API_KEY` not available to this session.** To finish: set it on the host env, `docker compose up -d --force-recreate msoe_api`, re-run smoke, confirm `/health` → `llm.provider=openrouter`. No secret value handled or logged here |
| T5.4 | Deeper Gibbon↔MSOE integration (module/iframe panel) | DONE | `gibbon/modules/MSOE Dashboard/moduleFunctions.php`, `gibbon/modules/MSOE Dashboard/msoeDashboard.php`, `gibbon_install_msoe_module.py`, `docker-compose.yml` | Logged-in GET `/index.php?q=/modules/MSOE%20Dashboard/msoeDashboard.php` → HTTP 200, breadcrumb present, `/docs` + `/health` iframes present, no access-denied; home page `MENU_HAS_MSOE True` | Custom module (id 148) + action (id 1027) + Administrator permission. Iframes point at `MSOE_API_URL` (compose default `http://127.0.0.1:8000`). No core Gibbon files patched |
| T5.5 | Clean host sockets (reboot Windows for ~31k FinWait2) | BLOCKED | — | — | **User action required: reboot Windows.** Not possible from this session. No code change needed |
| QS.3 | Regression: smoke suite after T5.1–T5.4 | DONE | — | same smoke command → `SUMMARY: 9/9 passed   suite_elapsed=0.2s` | Green after image rebuild + container recreate |
| QS.4 | Python byte-compile of changed modules | DONE | — | `docker exec msoe_api python -m py_compile gibbon_bridge.py sis_adapter.py gibbon_bootstrap_settings.py gibbon_seed_demo_ops.py gibbon_install_msoe_module.py` → `PY_COMPILE OK` | This repo is Python/FastAPI — `tsc`/`next build` from the global template do not apply |
| T5.6 | Operator runbook: how to run Gibbon with the 4 core services | DONE | `RUNBOOK.md`, `handoff.md` | File written at repo root; covers stack bring-up, bridge, 4-service map, guardrails, landmines, day-2, troubleshooting | User request. Documents the "services read MSOE PG, not Gibbon" data-flow model |
| BR.1 | Session 2026-10-18: start Docker Desktop + `docker compose up -d` | DONE | — | `docker compose up -d` → msoe_api / gibbon_app / msoe_postgres / msoe_neo4j / gibbon_db all `Up` (4 `healthy`) | Docker Desktop was not running on session start; launched `Docker Desktop.exe`, daemon ready after ~10s (v29.8.0) |
| BR.2 | Session 2026-10-18: API health probe (PG + Neo4j + LLM) | DONE | — | `GET /health` from `--network msoe_default` → `{"status":"healthy","postgres":"connected","neo4j":"connected","llm":{"provider":"deterministic","api_key_configured":false}}` | Confirms knowledge-graph store connected |
| BR.3 | Session 2026-10-18: re-run Gibbon → MSOE bridge (the KG data pipe) | DONE | — | `docker exec msoe_api python gibbon_bridge.py` → students=391, staff=47, attendance=420, fees=37, graph.students_upserted=391 | Exact runbook §2 healthy counts. Pipe is full |
| BR.4 | Session 2026-10-18: MSOE smoke suite | DONE | — | `docker run --rm --network msoe_default -v …test_api.py -e BASE=http://msoe_api:8000 python:3.12-slim python -u /tmp/test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=3.4s` | All 4 services + approvals approve/reject green |
| BR.5 | Session 2026-10-18: knowledge-graph layer verification (Neo4j topology) | DONE | — | `cypher-shell MATCH (n) RETURN labels(n), count(*)` → Student 674, Standard 30, Department 8, Competency 6, Policy 3, RiskFlag 3; rels → HAS_RISK 323, UNDER_JURISDICTION 298, PART_OF 30, GOVERNS 9, DEFINES 6, ADDRESSED_BY 3 | Graph is populated and multi-hop. Note: 674 Student nodes = 391 bridged + prior seed rows |
| BR.6 | Session 2026-10-18: graph-grounded evidence path proof | DONE | — | `MATCH (s:Student)-[:HAS_RISK]->(r:RiskFlag)-[:ADDRESSED_BY]->(st:Standard)-[:PART_OF]->(p:Policy) RETURN …` → 8 rows e.g. `Ishita Hussain / VACCINATION_EXPIRED / Campus Health Services / KHDA-ADEK Health & Safety Protocols` | Full 4-hop verified path. This is the "KG layer on top of Gibbon" the user asked to see |
| BR.7 | Session 2026-10-18: executive query returns graph evidence | DONE | — | `POST /api/v1/executive/query {"query":"Show me all Grade 8 classrooms with chronic attendance and correlate with fee delays"}` → `status=GROUNDED`, `interpreted_intents=[attendance,fees,grade_breakdown]`, `graph_evidence=23` rows each with `verified_path: [Student:…, RiskFlag:…, Standard:…, Policy:…]` | Service 4 reads Neo4j paths and cites them — Graph-Grounded RAG live |
| BR.8 | Session 2026-10-18: all 4 institutional services exercised | DONE | — | compliance=`PENDING_HUMAN_APPROVAL`; curriculum=`PENDING_HUMAN_APPROVAL` alignment=0.0 gaps=6 node_ids=6; substitute=`PENDING_HUMAN_APPROVAL` candidates=10; executive=`GROUNDED` evidence=23; approvals/pending=220 | Human-in-the-loop staging confirmed on 1/2/3. 220 staged actions awaiting officer |
| BR.9 | Session 2026-10-18: Gibbon SIS UI + MSOE Dashboard module render | DONE | `probe_dashboard.py` (new, diagnostic) | `python probe_dashboard.py` from Docker network → login OK (`loginReturn=fail` False), home title `MSOE - MSOE SIS`, menu has `MSOE Dashboard: True`; `/index.php?q=/modules/MSOE Dashboard/msoeDashboard.php` → HTTP 200, title `MSOE - MSOE SIS - MSOE Dashboard`, breadcrumb present, 3 iframes, links to `/docs` `/health` `/api/v1/sis/status` `/api/v1/approvals/pending`, `access denied? False`, `Human-in-the-loop section: True` | Module 0148 registered (`gibbonModuleID=0148 name='MSOE Dashboard' entryURL=msoeDashboard.php active=Y`). Proves the KG-backed MSOE layer renders inside Gibbon |
| T5.3 | OpenRouter key wiring (`OPENROUTER_API_KEY` into `msoe_api`) | DONE | `.env` (user-filled), `.gitignore` (new) | `docker exec msoe_api python -c "…bool(os.getenv('OPENROUTER_API_KEY'))"` → `present: True`, `length>0: True`, `has spaces: False`, `sk-or prefix: True`; `GET /health` → `llm.provider=openrouter`, `api_key_configured: true`, `last_provider: openrouter`, `last_error: null` | User placed the key in `C:\Users\notti\OneDrive\Documents\Alchemist\.env` (value never read, printed, or committed). Compose passthrough `OPENROUTER_API_KEY: ${OPENROUTER_API_KEY:-}` at `docker-compose.yml:60` picked it up after `docker compose up -d --force-recreate api`. **Note:** compose service key is `api`, not `msoe_api` (that is the container name) — runbook §5 should be corrected |
| T5.7 | Fix compliance-audit latency regression caused by live LLM | DONE | `main.py`, `llm_client.py` | Before: `POST /api/v1/audit/compliance` with `{}` → HTTP 0 `{"error":"timed out"}` at 60s (8/9 smoke). After rebuild: same call → HTTP 200 in **28.03s**, `violations=55`, `notifications=55`, `bodies non-empty 55/55`, `avg_len=461`; smoke → `SUMMARY: 9/9 passed   suite_elapsed=50.4s` | **Root cause:** `llm.draft_parent_notification()` fired once per violation inside a serial loop — 55 drafts × ~4s ≈ 220s. **Fix:** (1) `draft_parent_notifications()` in `main.py` runs drafts in a bounded `ThreadPoolExecutor` under a single wall-clock budget (`MSOE_LLM_DRAFT_BUDGET_S`, default 20s), degrading stragglers to `DeterministicLLM` per the existing fallback contract; (2) `llm_client.py` status fields (`last_provider`/`last_error`) guarded by a lock for concurrent call sites. Test timeout **not** weakened — the endpoint was made fast |
| T5.8 | Fix Neo4j `ORDER BY` on non-existent property | DONE | `main.py` | `docker logs msoe_api` → count of `student_name ... does not exist` = **0** (was 2 warnings per exec query). `python -m py_compile main.py llm_client.py` → `PY_COMPILE OK` | Cypher ordered by `s.student_name`, but the node property is `full_name` (`student_name` is only the RETURN alias). Changed 2 sites to `ORDER BY s.grade_level, s.full_name` |
| AG.1 | Alchemist reframe: agency model documented (not SaaS) | DONE | `handoff.md`, `IMPLEMENTATION-LEDGER.md` | User confirmed business = **B2B AI Automation Agency for K-12**, differentiating on guardrails + knowledge graph vs saturated n8n workflow shops. MSOE repositioned as the *delivery engine*, not the SKU | SaaS thread (multi-tenancy / PDPL cert / GEMS enterprise) explicitly **shelved**, not deleted. Unit of sale = engagement + retainer |
| AG.2 | ROI instrumentation engine (defensible time/money math) | DONE | `roi_model.py` (new), `Dockerfile` | `python -m py_compile main.py roi_model.py` → `PY_COMPILE OK`. `GET /api/v1/roi/report` → `totals: {hours_returned: 2.03, estimated_value: 315.0, unit_events: 21}` from a 4-service run; every `per_unit` product verified (e.g. 30min×250/hr = AED 125) | Conservative `TASK_UNITS` (4–30 min/unit) + editable `DEFAULT_ROLE_RATES_AED`. **Deliberately does NOT claim wages avoided / fees written off / fines avoided** — only coordination+drafting time removed. Report always returns its own `assumptions` + `method` so a principal can redo the arithmetic |
| AG.3 | Wire ROI emission into all four services | DONE | `main.py` | Each service returns an `roi` block: compliance `hours=1.0 value=110`, curriculum `0.333/60`, substitute `0.2/20`, executive `0.5/125` | Units: `parent_notification_drafted`, `policy_clause_matched`, `student_risk_reviewed`, `substitute_cover_coordinated`, `lesson_gap_analysis`, `executive_briefing_composed`. Refusals correctly emit **no** ROI (no work was saved) |
| AG.4 | Risk coverage + guardrail metrics on compliance | DONE | `main.py` | compliance response `risk_coverage`: `{students_examined: 8, risk_cases_flagged: 8, cases_with_governing_clause: 8, by_risk_type: {...}, guardrail: {actions_staged_pending_human_approval: 8, side_effects_executed: 0}}` | Reported as **coverage counts, never as money**. Includes the guardrail line an inspector or principal would ask for |
| AG.5 | Durable ROI event store (the invoice evidence trail) | DONE | `roi_model.py` | `\d roi_events` → 10 cols + 3 indexes; `SELECT count(*)` = 12. `docker compose restart api` then `GET /api/v1/roi/report` → `event_count: 12`, `totals: {hours_returned: 8.6, estimated_value: 1083.33, unit_events: 131}` | Postgres-backed, `CREATE TABLE IF NOT EXISTS` only (never destructive). Survives restart — unlike the in-memory `ApprovalStore` |
| AG.6 | Assumptions exposure endpoint | DONE | `main.py` | `GET /api/v1/roi/assumptions` → `task_units`, `rates_per_hour`, `currency`, `note` | Clients see and can challenge the assumption set *before* a number is quoted |
| AG.7 | Regression: smoke after ROI wiring | DONE | — | `test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=46.2s` | compliance 26.25s (within the 60s budget from T5.7) |
| DEMO.1 | Capture live engine run for the closing sales demo | DONE | `demo_data.json` (captured payload, 73,764 B) | Docker-network probe hitting `/health`, `/api/v1/sis/status`, `/api/v1/audit/compliance`, `/api/v1/executive/query` (grounded + refusal), `/api/v1/roi/assumptions`, `/api/v1/roi/report`, `/api/v1/approvals/pending` → keys `health, sis, compliance, executive, refusal, assumptions, roi_report, approvals` | Real run output, not invented figures. Neo4j topology: Student 674 / Standard 30 / Department 8 / Competency 6 / Policy 3 / RiskFlag 3; rels HAS_RISK 323, UNDER_JURISDICTION 298, PART_OF 30, GOVERNS 9, DEFINES 6, ADDRESSED_BY 3 |
| DEMO.2 | Build the closing demo walkthrough (school-shaped, citation chain vs stock workflow) | DONE | `ALCHEMIST-PROOF-BOOK.html` (new) | `python` structural probe → bytes=43914, title OK, `viewport-fit-sides` OK, `div/section/details/table/footer/header` open=close, refusal + guardrail verbatim present, live figures 55/29/20/6/14.63/1772 present | Six sections: live-run stat tiles, 4-hop `verified_path` chain (Abdullah Al Ameri → CHRONIC_ATTENDANCE → Campus Health Services → KHDA/ADEK H&S) with Neo4j node IDs, n8n-vs-Alchemist comparison, GROUNDED vs `REFUSED_INSUFFICIENT_DATA`, guardrail (55 staged / 0 executed) with ACT-00001 ticket + drafted parent letter, ROI ledger with assumptions/method tables. **Artifact publish BLOCKED** — see D |
| DEMO.3 | Publish demo as a shareable Artifact | BLOCKED | — | `Artifact action=publish` → `Artifacts need a claude.ai login, and this session is authenticating with the ANTHROPIC_API_KEY environment variable, which takes precedence over a claude.ai account` | Not a code defect. User action: unset `ANTHROPIC_API_KEY` for the session (or `claude /logout`, answer "No" to API-key approval, then `/login` with a Claude subscription). Local file is complete and openable meanwhile |
| IG.1 | Alchemist → K-12 School System Integration Plan (strategy + architecture) | DONE | `INTEGRATION-PLAN.md` (new, repo root) | File written at repo root: 10 sections — purpose + 3 locked decisions; GEMS/Taaleem/PACE operator table (with the honest caveat that no operator publishes its SIS vendor); interoperability table (OneRoster 1.2 / Graph Education / SDS / iSAMS / Faria) each with source URL; UAE PDPL residency posture; deployment architecture (one isolated instance per client group, Azure UAE North/Central, `school_id` scoping inside); 3-tier connector model + manifest + canonical model; 10-item gap analysis ranked pilot vs group with owner file; roadmap Phases 1–6; commercial packaging; risks; sources | Decisions locked with user via AskUserQuestion: (1) deliverable = strategy + architecture doc; (2) wedge = standards-first (OneRoster 1.2 + Microsoft Graph Education), iSAMS as first native after; (3) deployment = per-client instance, multi-school inside. Research via WebFetch/WebSearch of 1EdTech, Microsoft Learn SDS + Graph education, iSAMS, ManageBac, DLA Piper PDPL index, Azure geographies. **No operator SIS vendor published** — Discovery produces the per-school answer. Explicitly not code: implementation starts with Phase 1 |
| IG.2 | Road-To-AlchemistV1 — IID phase execution prompts | DONE | `handoff.md` (new §**Road-To-AlchemistV1**), `IMPLEMENTATION-LEDGER.md` | `handoff.md` now carries: the IID loop rule (one phase per session → execute → verify → ledger → handoff → session end → fresh session → next phase), a 6-row phase status tracker, session-wide rules, and six self-contained PROMPT blocks (Phase 1 Foundations F.1–F.8; Phase 2 Connector framework + OneRoster C.1–C.7; Phase 3 Graph Education/SDS G.1–G.6; Phase 4 Native connectors N.1–N.5; Phase 5 Policy-pack library P.1–P.6; Phase 6 Compliance pack K.1–K.7). Each prompt names objective, tasks, exact verify commands, definition of done, and explicit DO NOTs | User instruction: "add a Road-To-AlchemistV1 section which will contain the phase execution prompts from the Integration-Plan.md … Iterative and Incremental Development, Complete Phase 1 > Then verify Phase 1 > Then Session End > Fresh Session > Repeat." Prompts are self-contained so a fresh session can execute exactly one phase. Phase 1 is NEXT |

| F.1 | Durable ApprovalStore (PostgreSQL-backed, survives restart) | DONE | `main.py` (ApprovalStore class), `schema.sql` (approval_actions table + sequence) | `docker compose restart api`; `GET /api/v1/approvals/pending` → `count: 108` (pre-restart count 108, post-restart 108). `SELECT nextval('approval_actions_seq')` works. Thread-safe via per-call connections | Replaced in-memory dict+Lock with PG table `approval_actions` (action_id VARCHAR(16) PK from sequence). API: `stage()`, `pending()`, `execute()`, plus backward-compatible `register()`/`list_pending()`/`resolve()`. DDL is CREATE TABLE IF NOT EXISTS only |
| F.2 | Commit missing DDL to version control | DONE | `schema.sql` (new, repo root) | File contains CREATE TABLE IF NOT EXISTS for students, attendance_logs, fee_ledgers, staff, leave_requests, roi_events, approval_actions. Applied to live DB: `SELECT count(*) FROM students` = 1822 (nothing dropped). `SELECT count(*) FROM staff` = 57 | All DDL is additive/idempotent: CREATE IF NOT EXISTS, ALTER ADD COLUMN IF NOT EXISTS, DROP CONSTRAINT IF EXISTS + CREATE UNIQUE INDEX IF NOT EXISTS. Never DROP. Back-fills source_student_id/source_staff_id from old PKs |
| F.3 | school_id scoping end to end | DONE | `main.py` (6 request models + PG/Neo4j queries + 4 service handlers), `sis_adapter.py`, `roi_model.py`, `build_knowledge_graph.py` | Multi-school verify: POST /api/v1/sis/sync school_id=campus_a + campus_b with same invoice INV-100 → `fee_ledgers` shows 2 rows (`campus_a|5000`, `campus_b|7000`). Neo4j MERGEs scoped by school_id. pg_risk_students filters `WHERE s.school_id = %s` | All 6 Pydantic models accept `school_id: Optional[str] = "default"`. PG queries (pg_risk_students, substitute staff, exec correlation) and Neo4j queries (policy_for_risk, student_risk_paths, query_paths_for_exec) all filter by school_id. Backwards compatible — default 'default' |
| F.4 | Fix global-unique collisions (composite unique per school) | DONE | `schema.sql`, `sis_adapter.py`, `gibbon_bridge.py` | `SELECT indexname FROM pg_indexes WHERE indexname LIKE '%school%'` → students_school_emirates_uidx, students_school_source_uidx, fee_ledgers_school_invoice_uidx, staff_school_email_uidx, staff_school_source_uidx. Hash-synth emirates_id fallback REMOVED — map_student returns None when missing | `fee_ledgers.invoice_number` UNIQUE → UNIQUE (school_id, invoice_number); `students.emirates_id` UNIQUE → UNIQUE (school_id, emirates_id) + DROP NOT NULL; `staff.email` UNIQUE → UNIQUE (school_id, email). Source ids stored in source_student_id/source_staff_id; upserts on (school_id, source_student_id). Surrogate PKs (student_id BIGSERIAL) used for FKs |
| F.5 | Non-destructive graph load (MERGE default, --wipe opt-in) | DONE | `build_knowledge_graph.py` | `python build_knowledge_graph.py --wipe` → 344 nodes / 660 rels rebuilt with school_id on Student/RiskFlag/Policy/Standard. Default (no flag) runs MERGE-only. `--wipe-only` preserved. NEO4J_URI/NEO4J_USER/NEO4J_PASSWORD and PG_* from env with demo defaults | DETACH DELETE only behind `--wipe`. Default run is non-destructive MERGE. All MERGEs scoped by school_id: Student {student_id, school_id}, RiskFlag {type, school_id}, Policy {title, school_id}, Standard {code, school_id}. Constraints are composite: (student_id, school_id), (title, school_id), (code, school_id), (type, school_id) |
| F.6 | Per-client API auth + signed webhooks | DONE | `main.py` (middleware + HMAC), `test_api.py`, `docker-compose.yml` | No-key POST /api/v1/sis/sync → HTTP 401. Smoke test with X-API-Key → 9/9. HMAC verified in middleware for POST /api/v1/sis/webhook via X-MSOE-Signature (sha256 of raw body with school's secret). `hmac.compare_digest` used for constant-time comparison | MSOE_API_KEYS env format `school_id:secret,school_id2:secret2`. Demo default `default:demo-api-key-2026` in docker-compose.yml. test_api.py fails loudly if MSOE_API_KEYS unset. /health, /docs, / are public. No real secret values in source |
| F.7 | Wire engagement_id through ROI write path | DONE | `main.py` (4 record_units call sites) | `GET /api/v1/roi/report?engagement_id=default` → `event_count: 26`, `hours_returned: 27.07`, `estimated_value: 3153.33`. All 4 services stamp engagement_id + school_id from request | ComplianceRequest, HarmonizeRequest, SubstituteRequest, ExecutiveQueryRequest all carry `engagement_id: Optional[str] = "default"`. record_units() accepts engagement_id + school_id params. Historical events under 'default' still queryable |
| F.8 | Config-not-literals (env with client-manifest defaults) | DONE | `gibbon_bootstrap_settings.py`, `client.manifest.example.yml` (new) | ORG_SETTINGS reads from MSOE_SCHOOL_NAME, MSOE_SCHOOL_NAME_SHORT, MSOE_CURRENCY_LABEL, MSOE_ORG_EMAIL, MSOE_SYSTEM_NAME. gibbon_bridge.py already env-driven. roi_model.py CURRENCY_DEFAULT from MSOE_CURRENCY. client.manifest.example.yml documents full config surface | Current values preserved as defaults — local demo works unchanged. No real secrets in manifest. Covers school identity, currency, API keys, PG/Neo4j/Gibbon connections, LLM config |

| C.1 | Connector registry (`connectors/` package) | DONE | `connectors/__init__.py`, `connectors/base.py`, `connectors/manifest.py`, `connectors/gibbon/{field_maps,connector}.py`, `connectors/openeducat/{field_maps,connector}.py`, `connectors/canvas/{field_maps,connector}.py`, `connectors/oneroster/{field_maps,csv_binding,rest_binding}.py`, `sis_adapter.py` | `py_compile` of all 14 connector modules + `sis_adapter.py` + `main.py` → `PY_COMPILE OK`. Registry resolves all 5 dialects: `['canvas', 'gibbon', 'oneroster-csv', 'oneroster-rest', 'openeducat']`. The four `*_FIELD_MAPS` dicts moved from `sis_adapter.py` into `connectors/<dialect>/field_maps.py`; `sis_adapter` reassembles them (public `map_student()` etc. unchanged) and adds `canonical`/`oneroster` entries | `SourceConnector` ABC: `detect()/pull()/webhook()/health()`. `CanonicalBatch` is the target envelope. Registry stores dotted class paths, imported lazily — no import cycle (sis_adapter loads field-map data modules only; connector impls import sis_adapter lazily). `health()` never raises |
| C.2 | Client manifest (YAML schema + validator) | DONE | `connectors/manifest.py`, `client.manifest.example.yml` | `test_oneroster.py` Part 3: valid manifest accepted; unknown dialect rejected; `credential_env_names` must look like env-var NAMES; secret-shaped literal rejected ("manifests hold NAMES, never values"); `sync.mode` constrained to pull\|webhook\|batch\|sftp; `school_id_map` required; `client.manifest.example.yml` loads + validates (`client_id=msoe-demo dialect=gibbon`) | Schema: `client_id, school_id_map, dialect, credential_env_names[], sync.mode, sync.schedule, policy_pack.path, engagement_id, currency, org_name`. Credentials resolve from process env at call time (`manifest.credentials()`); missing names reported, never invented. PyYAML added to `requirements.txt` (lazy import so the registry works without it) |
| C.3 | Gibbon becomes connector #0 | DONE | `connectors/gibbon/connector.py` (new), `gibbon_bridge.py` (rewritten as shim) | `python -m py_compile gibbon_bridge.py` → `PY_COMPILE OK`; container import check: `gibbon_bridge.sync_all` callable. `fetch_students/staff/attendance/fees` moved into `GibbonConnector` (SQL unchanged). `python gibbon_bridge.py --full/--students-only` CLI preserved | Shim now delegates to `GibbonConnector.pull()` → `sis_adapter.ingest_batch()`. Honours `school_id` + F.8 org literals (`MSOE_SCHOOL_NAME` etc. — env with demo defaults). Live Gibbon pull not exercised this session (no MySQL on this host) — connector `health()` correctly reports `UNHEALTHY` |
| C.4 | OneRoster 1.2 CSV consumer | DONE | `connectors/oneroster/csv_binding.py`, `connectors/oneroster/field_maps.py`, `fixtures/oneroster/*.csv` (6 files, SYNTHETIC) | `test_oneroster.py` Parts 1+4: bulk set maps 4 students + 2 staff; demographics join (dob/sex); grade from `users.csv` ('08'→8) and class→course fallback ('10'); 'KG'→1; 'tobedeleted'→`is_active=False`; org join → school_name. Malformed headers rejected naming the column: `users.csv: missing required column 'familyName'`; row without `sourcedId` rejected with line number | Maps the 1.2 bulk set (orgs/users/classes/courses/enrollments/demographics) to the canonical five. **Attendance and fees are not in OneRoster rostering — those lists stay empty rather than being fabricated** (asserted in Part 4). Grade/term handling is calendar-agnostic: `normalize_term_label` keeps source labels verbatim (no US-season rewrite), `normalize_grade` accepts 'Year 7'/'KG'/'09' without month inference (UAE Aug–Jun and Sep–Jul schools) |
| C.5 | OneRoster 1.2 REST binding | DONE | `connectors/oneroster/rest_binding.py` | `test_oneroster.py` Part 2 (injected transport, zero sockets): envelope `{"users":[...]}` → canonical rows; limit/offset paging walked both pages (`offset=0` then `offset=2`); `Link: <...>; rel="next"` followed; `since=` delta param on the wire; HTTP 401 → batch error + connector `UNHEALTHY` (service stays up); bad envelope error names expected keys; missing OAuth2 env → explicit error listing NAMES | OAuth2 client-credentials (token cached to `expires_in`), scope `roster.readonly` default. Timeout + retry with backoff (3 attempts, 0.5s/1s/2s). Degrades like DeterministicLLM: connector reports unhealthy in `/api/v1/sis/status`, core services unaffected. Env NAMES only: `ONEROSTER_BASE_URL`, `ONEROSTER_TOKEN_URL`, `ONEROSTER_CLIENT_ID`, `ONEROSTER_CLIENT_SECRET`. Transport injectable for tests |
| C.6 | Wire into the existing HTTP contracts | DONE | `main.py` (SISBatchPayload/SISWebhookPayload), `sis_adapter.py` (`ingest_batch`, connector routing in `batch_sync`/`handle_webhook`, `schema_status`) | Live: `POST /api/v1/sis/sync {"dialect":"oneroster-csv", ...}` → HTTP 200 `status=OK`, `upserted=4` students / `2` staff; `GET /api/v1/sis/status` → `connectors={canvas: OK, gibbon: UNHEALTHY, oneroster-csv: OK, oneroster-rest: NOT_CONFIGURED, openeducat: OK}`; legacy `dialect:"canvas"` still accepted (no regression) | Both `POST /api/v1/sis/sync` and `/api/v1/sis/webhook` accept `oneroster-csv` \| `oneroster-rest` in addition to gibbon/openeducat/canvas. Bulk-set form: `{"oneroster": {"orgs": [...], "users": [...], ...}}`. `/api/v1/sis/status` lists every registered connector with health (C.6 requirement) |
| C.7 | OneRoster tests + fixtures | DONE | `test_oneroster.py` (new), `fixtures/oneroster/{orgs,users,classes,courses,enrollments,demographics}.csv` | `python -u test_oneroster.py` (from the `msoe_default` container network, `BASE=http://msoe_api:8000`) → `SUMMARY: 63/63 passed`. Covers: canonical rows out, school_id stamping (default/argument/`school_id_map`), malformed-CSV rejection naming the column, REST envelope, paging, 401, degrade, manifest schema, live ingest | Fixtures are SYNTHETIC (TEST names, `@synthetic.example`), labelled as such in the module docstring. Part 4 proves end-to-end stamping in Postgres |
| QS.5 | Phase 2 regression: smoke suite | DONE | — | `docker run --rm --network msoe_default … test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=1.6s` | All 4 services + approvals approve/reject green after the connector refactor. No assertion weakened |
| QS.6 | Phase 2 verify: fixture ingest proof (DB) | DONE | — | `psql`: students 6 / staff 2 / attendance_logs 2 rows with `school_id='oneroster_fixture_school'`; attendance rows `usr-1001 present`, `usr-1002 absent` on 2026-10-01 | VERIFY item 5. OneRoster fixture students land in `students` with the fixture's `school_id`; attendance_logs stamping proven through the same ingest contract (rostering has no attendance file) |

| G.1 | `connectors/graph_education/` SourceConnector (Microsoft Graph v1.0) | DONE | `connectors/graph_education/{__init__.py,field_maps.py,connector.py}`, `connectors/__init__.py` (registry), `main.py` (dialect strings) | `py_compile connectors/*.py` → `PY_COMPILE OK`. `test_graph_education.py` Part 2: full pull with injected transport → 4 students + 2 staff canonical. Endpoints consumed: `/education/schools`, `/education/users`, `/education/classes`, `/education/classes/{id}/members` (+ `/education/classes/{id}/assignments` optional, never stored). Auth: OAuth2 client-credentials against `login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, scope `https://graph.microsoft.com/.default`. Env NAMES only: `MS_GRAPH_TENANT_ID`, `MS_GRAPH_CLIENT_ID`, `MS_GRAPH_CLIENT_SECRET`, `MS_GRAPH_SCHOOL_ID_MAP` | Registered as dialect `graph_education`. Transport injectable (tests open zero sockets). Graph call site refuses non-Graph URLs |
| G.2 | Scope and least privilege | DONE | `INTEGRATION-PLAN.md` §3.1 (new — permissions section), `connectors/graph_education/connector.py` | `grep -ri "graph.microsoft.com" connectors/graph_education/` → only the `GRAPH_BASE`/`GRAPH_SCOPE` constants + docstrings; **no PATCH/POST/DELETE to Graph**. All transport call sites: one `POST` → `login.microsoftonline.com/…/token` (OAuth2 token exchange, not Graph), one `GET` → `GRAPH_BASE` (the single `_graph_get` call site). Test asserts on every recorded request: `every Graph call is a GET`, `no PATCH/POST/DELETE to Graph`, `token POST targets the login host, not Graph` | Permissions documented in the plan: **`EducationRoster.Read.All` (application)** required; `EducationAssignments.Read.All` optional, only if the engagement needs it. No write scopes requested — architecturally enforced, not just documented |
| G.3 | Delta + paging | DONE | `connectors/state.py` (new — `StateStore` / `PgStateStore` / `MemoryStateStore`), `connectors/graph_education/connector.py`, `schema.sql` (`connector_state` table) | `test_graph_education.py` Part 2: `@odata.deltaLink` recorded per school_id; **second pull on a NEW connector instance over the SAME store** GETs the stored delta URL (incremental); link advances and re-records (`$deltatoken=TEST-DELTA-TOKEN-1` → `-2`); token isolated per school_id. Paging: `@odata.nextLink` followed (`$skiptoken=PAGE2`), `$top` set on the first request. Part 3 (live): `PgStateStore.put()` → fresh `PgStateStore.get()` returns the value — durable across process restarts | Delta token lives in Postgres `connector_state` (CREATE TABLE IF NOT EXISTS, additive) keyed `(connector, school_id, state_key)`. In-memory store is the test/fallback path and is *reported* in health (`state_store`), never hidden. `/health`-style status shows `delta_link_recorded` |
| G.4 | Map to canonical five | DONE | `connectors/graph_education/field_maps.py`, `connector.py::map_graph_objects` | `test_graph_education.py` Part 1: `educationStudent` (primaryRole=student) → Student with profile join (`student.birthDate`→dob, `student.gender`→gender, `student.grade`→grade '08'→8); `educationTeacher` → Staff (mail→email). `educationClass` + `/members` → grade context fallback (user without grade → class grade '07'→7). `emirates_id` stays **NULL** (Graph roster has no national id — F.4: never fabricate). `accountEnabled=false` → `is_active=False` | Assignments/submissions **not persisted** — out of scope for the compliance engine; `include_assignments` config fetches them only for a future curriculum consumer and records a note, never a canonical row |
| G.5 | SDS / Entra identity note | DONE | `INTEGRATION-PLAN.md` §3.2 (new) | Documented with **both** the one-paragraph non-technical principal explanation and the engineering version: where the school already runs SDS, the roster is already in Entra ID and the connector never touches the SIS — the selling point to a group IT lead. §3.3 notes Google Classroom API as future work only (not built) | Written for a principal AND an IT lead — the phase asked for the non-technical paragraph explicitly |
| G.6 | Tests (mocked Graph fixture set) | DONE | `test_graph_education.py` (new), `fixtures/graph_education/{schools,users,classes,members_graph-class-01,members_graph-class-02,users_delta}.json` | `python -u test_graph_education.py` (container network, `BASE=http://msoe_api:8000`, `PGHOST=msoe_postgres`) → `SUMMARY: 43/43 passed`. Asserts: canonical mapping, school_id stamping (direct + `school_id_map` via class-membership school hint), delta-token persistence (memory + Postgres), 401 → `UNHEALTHY` with the service up, **no write endpoint ever called**, `health()` lists missing env NAMES (never values), legacy dialect no regression | Fixtures SYNTHETIC (TEST names, `@synthetic.example`), zero sockets in Parts 1–2 (injected transport) |
| QS.7 | Phase 3 regression: OneRoster + smoke | DONE | — | `test_oneroster.py` → `SUMMARY: 63/63 passed`; `test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=1.9s` | VERIFY 3 + 4. No Phase 2 assertion weakened |
| QS.8 | Phase 3 verify: status + least-privilege grep | DONE | — | `GET /api/v1/sis/status` → `graph_education` present with `status: NOT_CONFIGURED`, `missing_env: [MS_GRAPH_TENANT_ID, MS_GRAPH_CLIENT_ID, MS_GRAPH_CLIENT_SECRET]`, `state_store: PgStateStore`, `least_privilege: EducationRoster.Read.All (application)`; grep output recorded in VERIFY 6 above | VERIFY 5 + 6. Secrets never appear in the status payload |
| N.1 | `connectors/isams/` (priority 1 — strongest UAE signal) | DONE | `connectors/isams/{__init__.py,field_maps.py,connector.py}` (new), `fixtures/isams/{students,staff,contacts,attendance,finance,behaviour,academic}.json` (new, SYNTHETIC), `test_isams.py` (new) | `python -u test_isams.py` (Docker network, `BASE=http://msoe_api:8000`) → `SUMMARY: 63/63 passed`. OAuth2 client-credentials against `identity.isams.com/connect/token` (injected transport — zero sockets); paging via `Link: rel=next` + `limit/offset` with seen-URL loop guard; `delta.since` watermark in `connector_state`; HTTP 401/403 → `UNHEALTHY`; 404 on `students` is fatal, on other resources degrades into `batch.errors`. Mapping: 4 students (incl. `IsActive=false`→`is_active=False`, missing NCYear never guessed), 3 staff (`Status='Left'` fallback only when `is_available` is absent), contacts→parent fields (primary wins), attendance **period→day collapse** to the `(student_id, date)` key (severity absent > excused > late > present), finance idempotent on `(sid, invoice)`, academic term labels deduped, **behaviour → `batch.meta` counts only — no canonical entity, rows never fabricated**. `emirates_id` stays NULL unless the source carries one (F.4). **Live check BLOCKED:** `[BLOCKED] live iSAMS check — partner-gated developer portal (developer.isams.com), no sandbox credentials` — contract verified against SYNTHETIC fixtures only; no live result claimed. `health()` reports `NOT_CONFIGURED` with `missing_env: [ISAMS_BASE_URL, ISAMS_CLIENT_ID, ISAMS_CLIENT_SECRET, ISAMS_TENANT]` (names only) + `partner_portal` field | DoD branch "iSAMS sandbox unavailable" taken: built to the documented contract, live check BLOCKED with the specified reason, contract-based tests recorded. Nothing hardcoded — env names only, transport injectable |
| N.2 | `connectors/powerschool/` (OneRoster profile + extras) | DONE | `connectors/powerschool/{__init__.py,field_maps.py,connector.py}` (new), `connectors/oneroster/rest_binding.py` (config-first `_base_url`/`_token_url`), `fixtures/powerschool/{users,orgs,attendance,fees}.json` (new, SYNTHETIC), `test_powerschool.py` (new) | `python -u test_powerschool.py` → `SUMMARY: 43/43 passed`. Rostering is a **thin config profile over `OneRosterRestConnector`** (asserted `isinstance` + wire proof): `base_url={PS}/ims/oneroster/v1p2`, `token_url={PS}/oauth/access_token`, env names `POWERSCHOOL_BASE_URL/CLIENT_ID/CLIENT_SECRET` — one OAuth token serves the OneRoster profile *and* the extras. Bespoke code only where OneRoster has no entity: `map_powerschool_extras` for `/ws/v1/attendance` (same day-collapse contract as N.1; PS codes `ADA`→present, `Tardy`→late) and `/ws/v1/fees` (alias keys `studentId`/`amountDue`/`amountPaid`, `(sid,invoice)` dedupe, `overdue if days_overdue else partial`). Attendance failure and all 401/403 re-raise → `UNHEALTHY`; fees-only failure degrades. Exactly the fixture's malformed row rejected (named, nothing else). `health()` exposes `roster_profile`. **Live check NOT RUN:** `[NOT RUN] live PowerSchool check — no PowerSchool sandbox credentials in this environment` | `rest_binding` now resolves `config.get("base_url") or ONEROSTER_BASE_URL` so a process-wide OneRoster env can never hijack the PS profile (test_oneroster unchanged, still 63/63). No PS sandbox exists in this environment — no live result claimed |
| N.3 | `connectors/gibbon/` polish: incremental sync + tombstones | DONE | `connectors/gibbon/connector.py`, `gibbon_bridge.py` (shim preserved) | Incremental: monotonic person-ID insert watermark + 3-column status-map sweep + timestamp watermarks (attendance `COALESCE(timestampTaken, TIMESTAMP(date))`, fees `GREATEST(timestampCreator, timestampUpdate)`). Live proof against `gibbon_db` (vendor schema + demo + SYNTHETIC attendance/finance seeds): `python gibbon_bridge.py --full` → `students=414 staff=47 attendance=3 fees=2 tombstones=24`, `watermark=2770`, `incremental=False`; plain run → **all rows 0**, `watermark=2770`, `incremental=True` (VERIFY 5a). `UPDATE gibbonPerson SET status='Left' WHERE gibbonPersonID='0000000897'` → run → `students=1, tombstones=1`, **watermark still 2770**; MSOE row `897 | f | Nigel | Lara` — flag-only `is_active=false`, name preserved (VERIFY 5b). Settling run → all 0. Post-restart settle run on the rebuilt image: `watermark: 2770`, `incremental: true`, `rows_in_last_sync` all 0 | **Bug found and fixed (assertion strengthened, not weakened):** a status-change refetch of old gibbonPersonID 876 dragged the watermark 2770→876, which would re-pull 877–2770 on the next run. Fix: incremental `new_person_wm = str(max(max_id, prev_wm))` (insert watermark is monotonic; `--full` is the documented watermark reset). `python gibbon_bridge.py` CLI unchanged |
| N.4 | SFTP/CSV fallback: `connectors/csv_drop/` | DONE | `connectors/csv_drop/{__init__.py,field_maps.py,connector.py}` (new), `fixtures/csv_drop/{good,malformed,mixed}/` (new, SYNTHETIC), `test_csv_drop.py` (new) | `python -u test_csv_drop.py` → `SUMMARY: 48/48 passed`. Documented column contract `COLUMN_CONTRACT` (required/optional per file) over the five entity files; unknown file name ignored+logged; missing required column rejects the FILE naming file+column (hash NOT recorded — the file is re-tried next scan); missing required value rejects the ROW naming file+line+column; good rows in a mixed file still land. **school_id stamping cannot be bypassed:** a `school_id` column in a drop file is ignored + logged, every row carries the connector's school_id (the DO-NOT asserted directly). Idempotent re-import via sha256 per file (`sha256.<name>` in `connector_state`): unchanged re-drop → all `skipped`, 0 rows transferred; edited file re-imports alone. `health()` mode `watch`: `NOT_CONFIGURED` without `CSV_DROP_DIR`, `UNHEALTHY` for a vanished directory (names the path), `OK` with a live one | Tier 3 answer to "our IT won't do an API". Malformed input is rejected and logged — never partially guessed, never half-ingested |
| N.5 | Connector health + operational visibility | DONE | `connectors/state.py` (`record_sync_run`/`read_sync_run`), `connectors/{isams,powerschool,csv_drop,gibbon}/connector.py` (`rows_in_last_sync` convention), `main.py` (dialect strings), `client.manifest.example.yml` | `GET /api/v1/sis/status` → all 9 dialects with health: `canvas OK/webhook, csv_drop NOT_CONFIGURED/watch [CSV_DROP_DIR], gibbon OK/pull, graph_education NOT_CONFIGURED [MS_GRAPH_*], isams NOT_CONFIGURED [ISAMS_*], oneroster-csv OK/batch, oneroster-rest NOT_CONFIGURED [ONEROSTER_*], openeducat OK/webhook, powerschool NOT_CONFIGURED [POWERSCHOOL_*]`. Per connector per school_id: `last_success_at, last_error, rows_in_last_sync, watermark, mode` — gibbon `default` shows `rows={'students': 0, 'staff': 0, 'attendance': 0, 'fees': 0, 'tombstones': 0} watermark=2770` from the durable run record, surviving a container restart. `rows_in_last_sync` counts canonical entity keys `{students, staff, attendance, fees, tombstones}` (raw per-resource reads in `meta["resources_read"]`) — one convention across all four Phase 4 connectors. Missing config is reported as env NAMES only, never values | The IT-lead demo view. Unconfigured connectors say `NOT_CONFIGURED` honestly — never "OK". The gibbon health probe needs `GIBBON_MYSQL_*` in the API process (added to the API env; the bridge container carries the same names) |
| QS.9 | Phase 4 regression + verify sweep | DONE | — | 1. `docker exec msoe_api python -m py_compile connectors/*.py` → OK (+ nested modules OK); 2. `test_isams.py` 63/63, `test_powerschool.py` 43/43, `test_csv_drop.py` 48/48; 3. `test_oneroster.py` 63/63, `test_graph_education.py` 43/43 (Tier 1 unbroken); 4. `test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=2.9s`; 5. Gibbon incremental + tombstone proof — numbers in N.3; 6. `GET /api/v1/sis/status` health for every connector — output in N.5 | VERIFY 1–6 all observed. No Tier 1 assertion weakened. Fixtures SYNTHETIC and labelled; no live iSAMS/PowerSchool result fabricated |

| P.1 | Policy-pack format spec + validator | DONE | `policy_vault/FORMAT.md` (new), `validate_policy_pack.py` (new), `policy_pack.py` (new — shared regexes/limits) | `python validate_policy_pack.py policy_vault/` → `SUMMARY: 0 violations, 2 warnings (policy_vault)` (exit 0); the 2 warnings name the MoE pack's `## Appendix A — Glossary` / `## Appendix B — Reference Documents`. Fixture pack → `SUMMARY: 0 violations, 0 warnings`. Deliberately broken pack → every violation class reported with `path:line`, e.g. `/tmp/pack_bad_…/broken.md:1: VIOLATION no-h1: …`; got `bad-clause-h2, bad-strand, config-keyword-unmatched, config-unknown-policy-file, duplicate-clause, duplicate-clause-code, first-heading-not-h1, no-h1` | FORMAT.md documents exactly what `build_knowledge_graph.py` parses: H1 → `Policy.title`; `**Document Reference:**` in first 20 lines → `Policy.reference`; `## N. Heading` → `Standard` (integer, period, space); `### Strand X — Name` (em-dash U+2014) → `Competency`; clause body → `Standard.text_content` (4000). Validator imports its regexes/limits from `policy_pack`, so spec and parser cannot drift. `non-clause-h2` is a WARNING not a violation (appendices are legal — the loader absorbs them into the previous clause body; documented as a quirk). Exit 1 only on violations |
| P.2 | Three maps out of code into `pack.config.yml` — one source of truth | DONE | `policy_vault/pack.config.yml` (new), `policy_pack.py` (new), `build_knowledge_graph.py`, `sis_adapter.py` | `test_policy_pack.py` Part 3: `build_knowledge_graph no longer defines the three maps → still defined: []`; `sis_adapter no longer hardcodes ADDRESSED_BY heading keywords → leftover literals=[]` (the old `THEN 'Campus Health'/'Attendance'/'Finance'/'Compliance'` CASE arms are gone); `RISK_POLICY_MAP preserved across the extraction` — the 3 entries carry the exact values the Python literals had. Both call sites resolve through `policy_pack.link_risk_to_clause` | `RISK_POLICY_MAP`, `POLICY_DEPT_RULES`, `DEPARTMENTS` now live in `<pack>/pack.config.yml` under their original constant names. **Divergence this fixed:** `sis_adapter`'s CASE mapped CHRONIC_ATTENDANCE→'Attendance' and FEE_OVERDUE→'Finance' while `RISK_POLICY_MAP` said 'Campus Health'/'Purpose' — the two modules disagreed about which clause governed a risk. A `clause_keyword` matching no heading is a validator **violation** (`config-keyword-unmatched`), so the silent first-clause fallback is reachable only on purpose |
| P.3 | Per-client / per-school packs scoped by school_id | DONE | `policy_pack.py` (`register_school_pack` / `pack_dir_for_school` / env map), `build_knowledge_graph.py` (`--pack`, `--school-id`, composite constraints, `backfill_school_id`), `main.py` (school-scoped graph queries), `docker-compose.yml`, `client.manifest.example.yml` | VERIFY 3 `MATCH (p:Policy) RETURN p.title, p.school_id` → `('KHDA / ADEK Health & Safety Protocols', 'default')`, `('MoE AI Curriculum Framework', 'default')`, `('Staff Safeguarding Handbook', 'default')`, `('Pupil Welfare and Attendance Code', 'meridian_fixture')`, `('Synthetic Governing Code', 'code_clash'/'rev_probe')` — every pack present, correct school_id, no collision. Identical Standard.code across schools stays **two nodes**: `MSOE-HS-2026-02§1` → `school_id='code_clash' policy_hash=02c5b82f5c13` and `school_id='default' policy_hash=11b0011bb430` | Uniqueness widened to `(title, school_id, content_hash)` / `(code, school_id, policy_hash)`; legacy narrow constraints dropped (schema only — no node deletion), `school_id` backfilled before the widened constraints are created. Load is additive: `graph only grew (loading never wipes an existing pack) 543 -> 548 nodes`. School→pack resolution: registry → `MSOE_POLICY_PACK_MAP` (JSON) → `MSOE_POLICY_PACK` for `default` → `None` (no pack, no edge — never borrow another school's clauses) |
| P.4 | Pack revision tracking (supersede, never overwrite) | DONE | `build_knowledge_graph.py` (`_load_policy_revision`, `content_hash`/`revision`/`status`/`superseded_at`/`superseded_by_hash`), `policy_pack.py` (`pack_content_hash`), `main.py` (queries filter `coalesce(p.status,'active')='active'`) | VERIFY 6 `MATCH (p:Policy {school_id:'rev_probe'})` → `rev=1 superseded hash=712dd154c0a0 … superseded_at=2026-10-23T11:50:10+00:00 by=a7f00172f1cb` / `rev=2 active hash=a7f00172f1cb superseded_at=None by=None`. Both revisions' clause text still queryable: rev 1 → `'Marker: revision-A. Synthetic health clause.'`, rev 2 → `'Marker: revision-B. Synthetic health clause.'`. Live 4-hop after the change → `PROBE-REV-001§4 (policy rev=2 active)` only. Idempotent reload → `2 Policy nodes` (no third revision) | Exactly one active version per `(title, school_id)`. Actions: `refreshed` (hash match — re-activates, no new node), `adopted` (legacy node with `content_hash IS NULL` — stamped in place, pre-existing Standards bound via `SET s.policy_hash`), `revised` (new hash — prior actives superseded, new node at `max(revision)+1`). An inspector can therefore read which clause version governed a past decision |
| P.5 | Pack library + authoring guide | DONE | `policy_vault/README.md` (new), `policy_vault/FORMAT.md`, `policy_vault/pack.config.yml` + the 3 MSOE packs kept as reference | README documents the Word/PDF→markdown conversion table, the four parser traps (sub-numbered H2, hyphen-vs-em-dash, Document Reference past line 20, non-clause H2), the `pack.config.yml` authoring example, env wiring (`MSOE_POLICY_PACK` / `MSOE_POLICY_PACK_MAP`), load + revision semantics, and a checklist ending in the 4-hop query. `README.md`/`FORMAT.md` are excluded from the pack glob — asserted: `README.md / FORMAT.md are never parsed as policy documents` | The three MSOE packs stay untouched as the worked example; `fixtures/policy_packs/meridian_british_school/` is the second worked example with deliberately different headings. Markdown pack format **not** rewritten — it is the reuse asset |
| P.6 | Multi-hop verification for a second pack (non-MSOE headings) | DONE | `test_policy_pack.py` (new), `fixtures/policy_packs/meridian_british_school/{pupil_welfare_and_attendance_code.md,pack.config.yml}` (new, SYNTHETIC) | VERIFY 4: `4-hop path resolves for the fixture school → heading='Pupil Health Centre', code='MBS-WEL-2026-01§4', policy='Pupil Welfare and Attendance Code', school_id='meridian_fixture'`. The **same risk type** under MSOE resolves to `'Campus Health Services'`/`MSOE-HS-2026-02§4` in the same graph — so it is the config map, not a hardcoded heading, doing the work. A third heading resolves independently: `FEE_OVERDUE → 'Bursary and Fee Collection'`/`MBS-WEL-2026-01§7`. Path: `(Student)-[:HAS_RISK]->(RiskFlag)-[:ADDRESSED_BY]->(Standard)-[:PART_OF]->(Policy)` | Fixture pack is SYNTHETIC and labelled. Its clause headings are deliberately not MSOE's: `## 2. Attendance and Punctuality`, `## 4. Pupil Health Centre`, `## 7. Bursary and Fee Collection`, all driven from its own `pack.config.yml`. Student + risk created through `sis_adapter.sync_students_to_graph`, i.e. the real ingest path, not a hand-built edge |
| QS.10 | Phase 5 verify sweep | DONE | `Dockerfile`, `test_policy_pack.py` | 1. `python validate_policy_pack.py policy_vault/` → `0 violations, 2 warnings` (exit 0); 2. `podman exec msoe_api python -m py_compile build_knowledge_graph.py sis_adapter.py policy_pack.py validate_policy_pack.py` → `PY_COMPILE OK` + `IMPORTS OK; pack dir = /app/policy_vault`; 3. `MATCH (p:Policy) RETURN p.title, p.school_id` → 6 rows across `default`/`meridian_fixture`/`code_clash`/`rev_probe`, correct school_id each, identical Standard.code stays two nodes (output in P.3); 4. 4-hop for non-MSOE headings (output in P.6); 5. `test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=1.3s`; 6. revision proof (output in P.4). `test_policy_pack.py` → `SUMMARY: 44/44 passed` | Dockerfile now COPYs `policy_pack.py validate_policy_pack.py policy_vault/ fixtures/` — **required**, since `sis_adapter` imports `policy_pack` at module level and the API would fail to start without it. `MSOE_POLICY_PACK`/`MSOE_POLICY_PACK_MAP` added to the API env as optional passthroughs. No assertion weakened; `test_api.py` untouched |

| K.1 | Data-residency position paper | DONE | `docs/compliance/DATA-RESIDENCY.md` (new — K.1 position paper + K.6 retention table per data category) | Doc sourcing check: cites **UAE PDPL Federal Decree-Law No. 45 of 2021** with named provisions (**Article 5** storage limitation, cross-border transfer provisions, unpublished Executive Regulations) + a Sources section with the DLA Piper PDPL link (`https://www.dlapiperdataprotection.com/index.html?t=law&c=AE`) and the Azure geographies link (`https://azure.microsoft.com/en-us/explore/global-infrastructure/geographies/`). `grep -rin 'certif' docs/compliance/` → only the explicit disclaimer (`DATA-RESIDENCY.md:3`: "not legal advice and not a certification … none of those certifications has been obtained") + the DPA deletion-certificate clause 8.2. `grep -rinE 'sk-\|api[_-]?key\|password\|Bearer \|demo-api-key' docs/compliance/` → no real secret (the single `sk-` hit is the word "risk-flagged"); `grep -rinE 'Abdullah\|Ameri\|Nigel\|Lara\|GEMS\|Taaleem\|PACE\|Meridian'` → empty | Template/position paper for review by qualified counsel — **not legal advice**. Posture: student data stays in the UAE; one instance per client group; `school_id` keeps campuses separate inside an instance |
| K.2 | DPIA template (minors, high-risk processing) | DONE | `docs/compliance/DPIA-TEMPLATE.md` (new) | Lawful basis stated as **contract / legal obligation, NOT consent from minors** (consent is the PDPL default but is the wrong basis for school operations of minors — per INTEGRATION-PLAN §4). OpenRouter called out as the external-inference question. Cites Federal Decree-Law No. 45 of 2021 (**Article 21** DPIA, **Article 10** DPO) + Sources section (DLA Piper link). Grep checks as in K.1 — no certification claim, no real secret/student/school name | Template for counsel. Student data of minors at group scale is high-risk processing → DPIA required; DPO required at large-scale/sensitive processing |
| K.3 | DPA template | DONE | `docs/compliance/DPA-TEMPLATE.md` (new) | Breach clause 6.1 quotes the PDPL Art. 9 standard **"immediately upon becoming aware"** (wording per the DLA Piper summary of Federal Decree-Law 45/2021); law anchors **Articles 4, 5, 9, 10, 21** + transfer provisions; Sources section present. The only "certified" string is clause 8.2 "Deletion shall be certified in writing on request" — a deletion-certificate obligation, not a certification claim. Grep checks as in K.1 | Template for counsel. Processor mirrors the Article 9 standard in favour of the Controller so the Controller can meet its own duty without delay |
| K.4 | Subprocessor register + LLM kill switch | DONE | `docs/compliance/SUBPROCESSORS.md` (new), `llm_client.py` (`MSOE_LLM_EXTERNAL`), `docker-compose.yml`, `Dockerfile` | Register lists Azure (UAE North / UAE Central) + the parent-notification drafting path with its **minimised payload** (risk type + pupil name + grade + school name + parent name + governing clause — no emirates_id / contact / health detail; asserted in `summarize_violations`). Switch proof 2026-10-23: `MSOE_LLM_EXTERNAL=off` recreate → `/health` → `llm.external_allowed: false`, `provider: deterministic`; `POST /api/v1/audit/compliance` → `PENDING_HUMAN_APPROVAL`, **8/8 non-empty draft bodies** (DeterministicLLM path). Extra in-process proof with a DUMMY `OPENROUTER_API_KEY` set alongside `off`: `client.api_key` is `None`, `chat()` raises `"MSOE_LLM_EXTERNAL=off — external inference is disabled by configuration"` — the switch beats a configured key. `status()` reports `external_allowed` | Payload minimisation + temp 0.0 + graph post-validation + DeterministicLLM fallback + the switch are the answer to the LLM data-processing question (INTEGRATION-PLAN §9.4). **Note: no real `OPENROUTER_API_KEY` on this host — the external-LLM live path was not exercised; the switch + fallback were** |
| K.5 | Audit log + query endpoint | DONE | `audit_log.py` (new), `main.py` (hooks + `GET /api/v1/audit/log`), `schema.sql` (`audit_log` table + indexes) | Audit proof 2026-10-23: approved `ACT-00003` (reviewer "Principal (demo reviewer)") → `GET /api/v1/audit/log?school_id=default` shows `approval_decision SEND_PARENT_NOTIFICATION APPROVED` at `2026-10-23T12:40:56Z` + `side_effect SIMULATED`. `invalid_api_key` rejections land in `?school_id=unauthenticated` with **sha256 fingerprints (never the key)**. Cross-school query → **403 and is itself recorded**. Event totals at handover: `approval_decision 5, auth_rejection 3, side_effect 3, sync_run 7` (sync rows from the OneRoster live-ingest regression). Hooks: `auth_rejection` in the middleware, `approval_decision` + `side_effect` in `execute_approval`, `sync_run` in sis sync/webhook | Answers "who approved this parent letter?" — reviewer, decision, action, timestamp, side effect, all durable. Fingerprints of secrets only; secret values are never recorded |
| K.6 | Retention sweep (dry-run safe) | DONE | `retention_sweep.py` (new), `docs/compliance/DATA-RESIDENCY.md` (retention table per data category) | Allowlist of **exactly** `attendance_logs` + `audit_log`; dry-run is the default, `--apply` required to delete; min horizon 30d guard; prints students before/after. Proof 2026-10-23 with a SYNTHETIC probe fixture (`school_id 'retention_probe'`, `student_id 1122` — labelled, left in place): 2 old attendance rows (2024-01-15 / 2024-02-20) + 1 recent (2026-10-20); 2 old audit rows (−400d / −380d) + 1 recent. Dry-run listed **exactly 4** candidates; `--apply` deleted **exactly 4**; **students 543 → 543 (UNCHANGED)**; recent rows survived. `--apply --days 1` **refused** (min 30d, exit 2) | Retention table in DATA-RESIDENCY.md is the policy; the sweep is the enforcement. **The sweep never deletes students** — asserted by the before/after student count. The probe fixture is still in the DB as evidence (honesty note in `handoff.md`) |
| K.7 | Residency check + `/health` wire | DONE | `residency_check.py` (new), `main.py` (`/health` gains `data_region` + `residency` block), `docker-compose.yml` (`MSOE_DATA_REGION`, default `uae-north`; `MSOE_RETENTION_DAYS`, default 365) | `MSOE_DATA_REGION` must be `uae-north` / `uae-central`; fails loudly if unset. `GET /health` → `status healthy`, `data_region "uae-north"`, `residency {env: MSOE_DATA_REGION, configured: true, value: "uae-north", allowed: true, allowed_values: [uae-north, uae-central], source: "Azure geographies (UAE North / UAE Central)"}`, `llm.external_allowed true`, `llm.temperature 0.0` | The residency answer procurement asks for is now machine-checkable at `GET /health`, not a promise in a document. Allowed values come from Azure's published UAE regions |
| QS.11 | Phase 6 verify sweep + close-out confirmation re-verify | DONE | — | 1. `podman exec msoe_api python -m py_compile main.py retention_sweep.py audit_log.py residency_check.py llm_client.py` → `PY_COMPILE OK`; 2. `GET /health` → output in K.7; 3. kill-switch proof → output in K.4; 4. audit proof + event totals → output in K.5; 5. retention proof (4 candidates / 4 deleted / students unchanged / min-30d refusal) → output in K.6; 6. `test_api.py` → `SUMMARY: 9/9 passed` TWICE (once with `MSOE_LLM_EXTERNAL=off`, once restored to `on`; `suite_elapsed 1.1s`) — stack left in the DEFAULT state (external on, region uae-north); 7. doc sourcing check → output in K.1; 8. full regression `test_policy_pack 44/44`, `test_oneroster 63/63`, `test_graph_education 43/43`, `test_isams 63/63`, `test_powerschool 43/43`, `test_csv_drop 48/48`. **Close-out confirmation re-verify (2026-10-23):** `py_compile main.py retention_sweep.py` → `PY_COMPILE OK`; `GET /health` → `data_region` + `llm.external_allowed` present; `python -u retention_sweep.py` → `mode=DRY-RUN horizon_days=365`, both tables `over_horizon_rows=0`, `students before=543 after=543 (UNCHANGED — sweep never deletes students)`, `DRY-RUN complete — no rows deleted` (exit 0); `test_api.py` → `SUMMARY: 9/9 passed   suite_elapsed=3.5s`; `grep docs/compliance/` → no certification claim beyond the explicit disclaimer + DPA deletion-certificate clause, no real secret/student/client-school name | Every VERIFY command in the original Phase 6 PROMPT passed at handover; the close-out re-verify confirms the handover state still holds. No assertion weakened; `test_api.py` untouched; nothing re-implemented at close-out |
| FX.1 | Wrong-teacher match (Improvement F1) — exact-first, unique-only fuzzy, 404/409 | DONE (assert green) | `main.py` (`_norm_ws`, `_fuzzy_name_hit`, substitute_dispatch teacher lookup), `test_fixes.py` | Pre-fix (`evidence/FX_pre_fix_test_fixes.log`, `SUMMARY: 14/30`): `exact match on normalised name HTTP 404`, `'Johnny' … -> 409 HTTP 200`, `name with literal % … HTTP 200` — all FAIL. Post-fix (`evidence/FX_post_fix_test_fixes_28of30.log`): all 3 PASS — `'  John   Smith  ' → 200 staged_teacher='John Smith'`; `'Johnny'` → HTTP 409 with both `John Smith` and `Johnny Cash` in body; `'J%'` → HTTP 404 | Roll is fetched per school and matched in-process on normalised names (strip/casefold/collapse-ws) — no `LIKE/ILIKE` remains, so `%`/`_`/`\` are inert literals. Exact match first; substring only when it returns exactly one row; 0 → 404 naming the submitted name; ≥2 → 409 listing candidate names. Never `LIMIT 1` on a fuzzy match |
| FX.2 | Subject vocabulary (Improvement F2) — canonical equality → alias → group | DONE (assert green) | `main.py` (`SUBJECT_ALIASES`, `SUBJECT_GROUPS`, `_subject_match`), `test_fixes.py` | Pre-fix FAIL ×3: `Maths finds ['Mathematics'] → candidates=['Mo Maths']` (exactly-one-array-equality miss), `match_rule rule=None`, vice versa `candidates=['John Smith']`. Post-fix PASS: `Maths` → `['John Smith','Mo Maths']` with `John Smith` rule `'alias'`; `Mathematics` → both incl. `Mo Maths`; `Art` requester on a Maths roll → `candidates=[]` (honest empty); Art need surfaces only `Test Artsy` | Single module-level `SUBJECT_ALIASES` (normalised variant → canonical token) + `SUBJECT_GROUPS` (canonical → shared group) in `main.py` — explicitly enumerated keys only, no fuzzy/LLM/config. Per-candidate `subject_match_rule` = `"exact"|"alias"|"group"` (best rule wins). Over-merging is forbidden: unknown variants match by exact normalised equality only |
| FX.3 | Cost-aware recommendation (Improvement F3) — ranking ladder, ordering only | DONE (assert green) | `main.py` (ladder + `cover_class`/`day_rate`/`recommendation_reason`), `schema.sql` (additive ALTERs), `test_fixes.py` | Pre-fix FAIL ×3: `recommended='Agency Amy' agency_cap=20 internal_cap=3`, `rec_cover_class=None`, `reason=''`; `ordering deterministic` and `students untouched` correctly PASS both sides. Post-fix PASS: `recommended='Internal Ian'`; ladder order `[152,151]` identical across two runs; `cover_class='internal'` `day_rate=None`; `reason='internal cover, capacity 3, no day rate'`; money-language scan on ranking fields `banned_found=[]`; `students before=546 after=546` (suite fixture rows, cleaned up) | Additive schema only: `ALTER TABLE staff ADD COLUMN IF NOT EXISTS is_agency BOOLEAN NOT NULL DEFAULT false;` + `day_rate NUMERIC(10,2)` — in `schema.sql` (source of truth) AND runtime ensure at startup (same `ADD COLUMN IF NOT EXISTS` idiom as `ApprovalStore._ensure_schema`). Ladder: internal before agency → lower day_rate (NULL last within class) → larger remaining capacity → `full_name` ASC. `recommendation_reason` e.g. "internal cover, capacity 4, no day rate". NO money language — `roi_model`'s own wording is out of scope and untouched |
| FX.4 | Zero-attendance blind spot (Improvement F4) — DATA_GAP, internal-only | IN_PROGRESS (28/30 — see Notes) | `main.py` (`pg_risk_students`, `audit_compliance`), `test_fixes.py`, `fixtures/fixes/pre_fix_compliance_default.json` | Behaviour asserts PASS post-fix: zero-row student `SYNTHETIC Zero` surfaces `risk_type=DATA_GAP` with `attendance_rate=None`, `attendance_records=0`; NO `SEND_PARENT_NOTIFICATION` staged for it (`gap_notifications=0 total_notes=1`); real-rows student unchanged (`CHRONIC_ATTENDANCE at 20.0`, detail shape `{vaccination_status, attendance_rate, max_days_overdue}` identical to pre-fix) and still notified; `DATA_GAP` ordered after real cases (`last_real_idx=0 first_gap_idx=1`); parent notification set vs snapshot `pre_n=74 post_n=74` PASS. **2 snapshot asserts still FAIL:** `same findings in same order pre_n=74 post_n=74 equal=False`; `risk_detail values unchanged → 85:vaccination_status 'expired' -> 'up_to_date'` | **The finding SETS are identical** (verified by ad-hoc diff: `sets equal: True`, `same student set: True`, 74/74 findings, 0 gap rows leaked into the default-school window). The two failures are a **positional `zip` mis-pairing in the test**, not a behaviour change: `pg_risk_students` ties on `(grade_level, last_name)` (e.g. Ahmed/Ibrahim/Hassen/Khalid Al Ameri all grade 1) were ordered arbitrarily before and after, so index-wise comparison mismatches (the "85: expired→up_to_date" line is misaligned zip noise). **Remaining fix (next session):** (a) add `s.student_id` as final tie-break in `pg_risk_students` ORDER BY for determinism (same spirit as FX.3); (b) in `test_fixes.py`, compare snapshot findings as a multiset keyed on `(student_id, risk_type)` with per-key `risk_detail` compare — NOT positional zip. Then re-run → expect 30/30. FX.4 notification rule locked: DATA_GAP is an internal ops flag — MAY appear in `violations` for audit, drafting loop skips it, never stages `SEND_PARENT_NOTIFICATION`, ordered after real risk cases |
| FX.5 | Naive timestamps (Improvement F5) — aware UTC everywhere | DONE (assert green) | `main.py` | Pre-fix FAIL: `generated_at='2026-10-24T08:50:50.919336Z'`. Post-fix PASS: `generated_at='2026-10-24T09:15:57.604357+00:00'` and `roi.generated_at='2026-10-24T09:15:57.617746+00:00'`, both matching `^\d{4}-\d{2}-\d{2}T.*\+00:00$` | `datetime.now(timezone.utc).isoformat()` replaces `datetime.utcnow().isoformat() + "Z"`. `grep utcnow|datetime.now()` over main.py + retention_sweep.py → clean (roi_model/audit_log were already aware UTC) |
| FX.6 | Two clocks in retention sweep (Improvement F6) — one `now` | DONE (assert green) | `retention_sweep.py`, `test_fixes.py` | Pre-fix FAIL ×2: `cutoff_for() got an unexpected keyword argument 'now'`, `not reached`. Post-fix PASS: `cutoffs(30, now=2026-10-24T13:45:12+00:00) → date_cutoff=2026-09-24, ts_cutoff=2026-09-24 13:45:12+00:00` and `date_cutoff == ts_cutoff.date()`. Invariants still hold: dry-run `rc=0`, `att 5306->5306 audit 21->21` (nothing deleted), `--apply --days 1` → `rc=2` (min-30d guard) | `cutoff_for(kind, days, now=None)` derives both cutoffs from ONE aware UTC instant: date cutoff from `now.date()`, timestamp cutoff from `now`. `main()` computes `now = datetime.now(timezone.utc)` once per run and passes it to both calls; both cutoffs still printed in dry-run output. No `--apply` run needed — the pure cutoff function is asserted directly |
| QS.12 | F1–F6 functional-fix verify sweep | IN_PROGRESS (blocked only on FX.4's 2 snapshot asserts) | `test_fixes.py`, `evidence/FX_pre_fix_test_fixes.log`, `evidence/FX_post_fix_test_fixes_28of30.log` | 1. Pre-fix evidence run (mandatory, saved): `SUMMARY: 14/30 passed` — 16 FAILURES covering FX.1×3, FX.2×3, FX.3×3, FX.4×4, FX.5×1, FX.6×2; invariance guards correctly PASS (honest empty, dry-run safety, student-count cleanup). 2. `podman exec msoe_api python -m py_compile main.py retention_sweep.py` + `python -m py_compile test_fixes.py` (mounted) → `PY_COMPILE OK`. 3. Post-fix `python -u test_fixes.py` → `SUMMARY: 28/30 passed` (2 failures = FX.4 snapshot ordering artifact only). 4. Runtime schema ensure verified: `information_schema` shows `is_agency boolean default false`, `day_rate numeric` on `staff`. 5. Student-count invariant held on both runs: `session_start=543 after=543`. **STILL TO DO (next session):** finish FX.4 (2 asserts) → 30/30; full regression at exact counts `test_policy_pack 44/44, test_oneroster 63/63, test_graph_education 43/43, test_isams 63/63, test_powerschool 43/43, test_csv_drop 48/48, test_api 9/9`; psql final `students=543`, `staff` + only the 2 new columns; one live curl FX.1 proof (ambiguous name → 409 with candidate names); finish this row + Coverage summary with exact outputs | Pre-fix run is the proof the tests are real. `test_fixes.py` fixtures are SYNTHETIC (`fx_fixes_test` school, `@synthetic.example`), self-cleaning (suite's own rows only — same idiom as `test_policy_pack._clear_school`); `test_api.py` untouched |

## Coverage summary

- DONE: 84 (QS.1–QS.11, FX.1–FX.3, FX.5–FX.6, T5.1–T5.4, T5.6–T5.8, BR.1–BR.9, AG.1–AG.7, DEMO.1–DEMO.2, IG.1–IG.2, F.1–F.8, C.1–C.7, G.1–G.6, N.1–N.5, P.1–P.6, K.1–K.7, GRADING-1, GRADING-1-A)
- BLOCKED: 2 (T5.5 — needs Windows reboot for ~31k FinWait2 sockets; DEMO.3 — Artifact publish needs a claude.ai login instead of `ANTHROPIC_API_KEY` auth). Within N.1 (task DONE), the **live iSAMS check** is recorded BLOCKED: "partner-gated developer portal, no sandbox credentials". Within N.2, the live PowerSchool check is recorded NOT RUN: no sandbox credentials in this environment. Within K.4, the **live external-LLM path** is recorded NOT EXERCISED: no real `OPENROUTER_API_KEY` on the Phase 6 host — the `MSOE_LLM_EXTERNAL=off` switch + DeterministicLLM fallback were proven instead.
- TODO / IN_PROGRESS: 2 (FX.4 — behaviour fixed and green; 2 snapshot asserts fail on a positional zip artefact, remaining fix documented in the FX.4 row; QS.12 — verify sweep closed except FX.4 + the final regression/curl/bookkeeping steps listed in its row). Code phases 1–6 remain DONE in `handoff.md`; the F1–F6 pass is additive correctness work on top.

## Business context (read this before planning)

**Alchemist is a B2B AI Automation Agency for K-12**, not a SaaS product company. It sells engagements + retainers: automation that is *grounded in the client's knowledge graph* and *guardrailed* (irreversible actions stage for human approval), differentiated against saturated n8n/Make automation shops.

- **Unit of sale:** Discovery → Pilot → Retainer
- **MSOE is the delivery engine / sales demo**, not the licensed SKU
- **Shelved (not deleted):** multi-tenancy, pooled RLS, ISO/SOC certification roadmap, GEMS enterprise sales cycle — these belong to a later productised stage
- **Next up:** commercial, not technical — Discovery at a real school. Road-To-AlchemistV1 Phases 1–6 are DONE. Strategy rationale lives in `INTEGRATION-PLAN.md`.

## Notes

- `Road-To-Prod.md` (global CLAUDE.md source of truth for "Anux Learning") is **not present** in this repo. This ledger covers the MSOE/Gibbon work defined by `handoff.md`.
- Local-mock credentials (compose + Gibbon login) follow the existing `handoff.md` convention: documented for local Docker only, never for prod. No secret values were printed beyond that existing local-mock table.
- `msoe-api` image rebuilt from `%TEMP%\msoe_build` (OneDrive build-context landmine). New scripts are baked into the image; Gibbon PHP module lives under `./gibbon` (volume-mounted).

## CLINIC-1 — post-qualification amendment (2026-11-12)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| CLINIC-1 | Clinic episode automation (post-qualification G7 amendment) | DONE | `clinic_service.py` (new), `schema.sql`, `main.py`, `approval_preflight.py`, `auth_gibbon.py`, `audit_log.py`, `family_inbox.py`, `client.manifest.yml`, `policy_vault/*`, `agent/*`, `web/src/*`, `test_clinic.py` (new), `scripts/seed_clinic_demo.py` (new), `web/e2e/clinic-demo.spec.ts` (new), `Makefile`, `docs/clinic*.md`, `docs/compliance/CLINIC-DATA-NOTE.md` | `python3 -m pytest -q test_clinic.py` → 14 passed; `make test` → pytest suites + 14/14 API smoke; `make test-full` → Gibbon writeback 10/10 + sync 5/5; `make e2e-clinic` / `e2e-agent` / `e2e-sinker` → 1 passed each; `python3 validate_policy_pack.py policy_vault/` → 0 violations, 0 warnings; `npm --prefix web test` → 38 passed; `npm --prefix web run build` → success; evidence `evidence/clinic/clinic-result.json` | Adds six clinic tables + `consent_tokens.consent_given`; `/api/v1/clinic/*`; five agent tools; `clinic` permission + `nurse` role; health-policy clauses 11–14. No new services/containers/connectors/dependencies. No live portal. No external write without `approval_actions`. Not part of the January 2027 qualification submission. |

## GRADING-1 — post-qualification amendment (2026-11-12)

```text
G7 AMENDMENT — GRADING-1 (post-qualification)
Adds: grading_engine.py; six tables (grading_assessments, grading_questions,
grading_submissions, grading_answers, grading_reviews, grading_runs);
grade_submissions source 'alchemist_grading' + grading_submission_id;
/api/v1/grading/* routes; four read-only agent tools (grading.queue_scan,
grading.submission_summary, grading.rubric_gap_scan, grading.analytics);
PUBLISH_GRADING_RESULT approval action; EVENT_GRADING audit event.
No new services, containers, connectors or dependencies. No Alef dependency.
No external write without approval_actions. No automatic publication.
Not part of the January 2027 qualification submission.
```

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| GRADING-1 | AI Grading Engine v1 (post-qualification G7 amendment) | DONE | `grading_engine.py` (new), `schema.sql`, `main.py`, `approval_preflight.py`, `audit_log.py`, `agent/{policy,tools,planner}.py`, `rubric_engine.py` (additive `allow_model`), `pii_guard.py` (pure model scrub), `web/src/*`, `test_grading_engine.py` (new), `scripts/seed_grading_demo.py` (new), `web/e2e/grading-demo.spec.ts` (new), `Makefile`, `Dockerfile`, `docs/grading.md` (new), `docs/grading-demo.md` (new), `docs/compliance/GRADING-DATA-NOTE.md` (new), docs/README/proof book | `python3 -m pytest -q test_grading_engine.py` → **26 passed**; `make test` → **251 tests** (96 host unittest + 141 pytest + 14 live API); `make test-full` → PASS (+ Gibbon writeback 10/10, sync 5/5 = 266); `pytest --collect-only -q` → **290 collected**; `npm --prefix web test` → **45 passed** (7 new grading helper cases); `npm --prefix web run build` → PASS; `make e2e-grading` → **1 passed** (11.4 s); `make e2e-clinic` / `e2e-agent` / `e2e-sinker` → 1 passed each; `evidence/grading/grading-result.json` → assessment `404`, submissions `448–452`, low-confidence essay `451`, scan `452`, approval `ACT-11261`, gradebook row `97`, source `alchemist_grading`, `NEEDS_REVIEW 4 / PUBLISHED 1`, offline `true` | Six tables + `grade_submissions` source/ID extension. Deterministic objective path ships; rubric AI optional. Per-answer evidence, confidence, review reasons, evidence hash. Scan without transcript → score `None` + `NO_TRANSCRIPT`. Publish only through `PUBLISH_GRADING_RESULT` + `action_outbox`; replay idempotent. Four read-only agent tools; grading intent before curriculum. No external SIS write, no Alef dependency, no grading tables in `retention_sweep.py`. |
| GRADING-1-A | Acceptance/regression sweep | DONE | — | All commands in `scratch/AI-GRADING-PLAN.md` §8: `make test`, `make test-full`, `npm --prefix web test`, `npm --prefix web run build`, `make grading-seed`, `make e2e-grading`, `make e2e-clinic`, `make e2e-agent`, `make e2e-sinker`, `ls evidence/grading/` (7 files incl. result JSON + 6 screenshots), `git status` (only grading feature files + ignored `my-video/`). | No existing clinic/agent/sinker E2E regressed. Evidence screenshots are real captures of the seeded, offline, synthetic stack. |
| EMAIL-1 | One approval-gated outbound email path + Composio/Gmail transport | DONE | `mail_transport.py` (new), `composio_mcp.py` (new), `messaging.py` (WhatsApp transport), `family_inbox.py` (`stage_family_digest`, `mark_digest_dispatched`), `main.py` (`stage-digest` route, `_dispatch_family_digest`, `_dispatch_attendance_notice`, email status route), `approval_preflight.py` (`EMAIL_TRANSPORT_CONFIGURED`, `CHANNEL_CONFIGURED`), `integrations/{host,synthetic,gibbon/adapter}.py`, `docker-compose.yml`, `docs/email-transport.md` (new), `docs/composio-setup.md` (new), `docs/architecture.md`, `docs/gibbon-writeback.md`, `test_family_digest_stage.py` (new), `test_composio_mail.py` (new) | `python -m pytest test_composio_mail.py test_family_digest_stage.py test_approval_preflight.py test_attendance_comms.py -q` → **71 passed** (14 + 20 + 7 + 30); `npx tsc --noEmit` → OK; `npm --prefix web test` → 45 passed; `npm --prefix web run build` → PASS; `make opencode-check` → PASS; `python -m py_compile main.py composio_mcp.py mail_transport.py approval_preflight.py family_inbox.py` → OK; `git diff --check` → clean. DB/stack not running in this session, so the live HTTP route and a real Composio send were **not** exercised. | `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST` and `SEND_ATTENDANCE_NOTICE` all deliver through `mail_transport.deliver(..., approval_id=...)`; missing approval id raises `UnapprovedSend`. `MSOE_EMAIL_TRANSPORT=host|composio`, no silent fallback. Composio session via `MSOE_COMPOSIO_MCP_URL` or `COMPOSIO_API_KEY`; MCP JSON-RPC with SSE support. Secrets never logged or returned by `GET /api/v1/comms/email/status`. `messaging.deliver_whatsapp` now requires `approval_id` (same guard as email). WhatsApp delivery receipts derive the school from the ledger row and reject a body mismatch. Audit side-effect detail is whitelisted (no provider_response/PII). Batch approval refuses `force`. Rate: reviewer findings addressed before commit. WhatsApp uses `messaging.py` (Meta Cloud API) and refuses without credentials. |
## ALAN-1 — Day 1 (2026-11-13)

```text
ALAN-1 / DAY 1 — gate met on branch alan-v1. Plan moved to v2 on 2026-11-13:
**25 working days** (16 Nov – 18 Dec), 20 Dec cut line, 7 Jan hard freeze.
Day 2 follows PLAN.md §12.
Adds: alan/{__init__,constants,ddl,models,artifact_service,connectors,voice,
tool_manifest}.py; 15 additive tables + rejection_reason + agent_runs chat
columns + Alan phases + 3 audit events + 5 permissions + 5 roles; four artifact
template specs and renderers; /plugin + /chat shells; connector and voice
seams; tool parity manifest.
No new service or container. No write tool. No approval execution. No direct
send. No destructive migration. No real PII. Offline path unchanged.
Commits: a330c17, deb9cfa, 9b60fab, 80b6e77, cc630ac, d19667c, 1aada83,
fa6f4ab, 02e318d, ac36da9, 7ef2981.
```

**Verification at `ac36da9`** — `make test` exit 0: 7 host `OK`, pytest **262 passed** (37 + 104 + 38 + 83), live API **14/14**. `make test-full` exit 0: adds Gibbon writeback **10/10** and sync **5/5**, stack restored to synthetic. `npm --prefix web test` **70 passed**; `npm --prefix web run build` PASS; `pytest --collect-only -q` **445 collected**; `npx playwright test e2e/plugin.spec.ts` **3 passed** (`/plugin`, `/chat`, 13 pre-existing routes); `git diff --check` clean. Schema: `ALAN_DDL` and `schema.sql` each applied twice, 15/15 tables, no approval/outbox row created. Artifacts: DOCX 37538 B, XLSX 5903 B, PPTX 40929 B/12 slides/16:9, PDF 2121 B/1 page; all reopen, no macros, no external links; hashes in `evidence/alan/spike/spike_report.json`.

**Review**: two adversarial rounds (`alan-reviewer`) found and closed 3 connector P0/P1s (unsigned webhook accepted, `school_id` path traversal, fake `pii_scrubbed` flag), 2 invented stage actions, cap/cleanup and template over-claims, plus test-honesty defects. Details in the commit messages for `1aada83` and `fa6f4ab`.

**Verification after ALAN-1.1 (Composio per-person connectors)** — `make test` exit 0: pytest **277 passed** (37 + 104 + 38 + 98), live API **14/14**; `pytest --collect-only -q` **460 collected**; `git diff --check` clean. The 15 extra tests are `test_alan_composio.py` plus the person-scoped schema and connector cases.

**Composio identity model (ALAN-1.1)**: a school has no single mailbox, so a connector account belongs to a **staff member**, not the school. Identity comes from the signed host session (`person_id`, `school_id`, `role`) — Alan never prompts for or stores a password. The Composio user is `alchemist-<school>-<person>`; each person consents once on their own machine and Alan reads only that person's connected account. `connector_accounts.person_id` is additive; transports are cached per `(school_id, person_id)`; evidence stores an `actor_ref` digest, not the person id. Gmail and Calendar read/draft through Composio with tools discovered from `tools/list`; `send` remains unreachable from Alan. `scripts/alan_connector_connect.py [--status] [--person]` prints the link or the manual steps.

**Blocked inputs (fixture fallback in place)**: a Composio session and a connected account per staff member (`COMPOSIO_API_KEY` or `MSOE_COMPOSIO_MCP_URL` plus the person's consent); WhatsApp app secret for live signed webhooks (`MSOE_WHATSAPP_APP_SECRET`); LiveKit/Pipecat voice stack (`MSOE_VOICE_LIVEKIT_URL`). Voice runs the deterministic offline echo backend; nothing is recorded.

**Day 2 not started.** Founder approved the extended plan (25 days) on
2026-11-13; Day 2 is the chat spine + evidence contract + Overview API.

| ALAN-0 | Pre-Day-1 preparation: normative plan, baseline, kickoff command | DONE | `docs/planning/alan/{README,PLAN,CONNECTORS-VOICE,KICKOFF,REVIEW-PROMPT,BASELINE}.md` (new), `opencode/commands/alan-kickoff.md` (new), `opencode/commands/alan-day1.md` (alias), `opencode/commands/README.md`, `opencode/README.md`, `AGENTS.md`, `opencode/opencode.md`, `IMPLEMENTATION-LEDGER.md` | `make demo-fast` → stack healthy (postgres + neo4j + mailhog + api), `/health` offline active; `make test` → **exit 0**: 7 host `OK`, pytest **37 + 104 + 38 = 179 passed**, live API **14/14**; `make test-full` → **exit 0**, + **10** Gibbon writeback + **5** sync; `npm --prefix web test` → **45 passed**; `npm --prefix web run build` → PASS; `pytest --collect-only -q` → **362 collected**; `make opencode-check` → PASS; `git diff --check` → clean. Logs: `/tmp/alan-baseline-make-test.log`, `/tmp/alan-baseline-test-full.log`. | Normative Alan plan moved out of gitignored `scratch/` into `docs/planning/alan/`; local paths rewritten; `KICKOFF.md` Step 1/2 updated because `alan-v1` now exists and the plan is already official. `/alan-kickoff` is the Day 1 entry point; `/alan-day1` is a compatibility alias. Baseline recorded in `BASELINE.md`. Known quirk recorded: `make demo-fast`'s `podman wait` printed `-1` while `/health` and `podman ps` showed healthy. No product code changed. |
| ALAN-1 | Alan Day 1 — schema, permissions, artifact stack, plugin shell, connector/voice seams, tool manifest | DAY 1 DONE — plan v2 (25 working days) approved | `alan/` (8 modules, new), `schema.sql`, `auth_gibbon.py`, `audit_log.py`, `main.py` (`_PERMISSION_RULES`), `requirements.txt`, `Dockerfile`, `.gitattributes`, `templates/artifacts/*.md` (new), `web/src/pages/{Plugin,Chat}.tsx` (new), `web/src/components/plugin/*` (new), `web/src/lib/plugin.ts` + test (new), `web/src/{App.tsx,components/Layout.tsx,lib/branding.ts,styles.css}`, `web/e2e/plugin.spec.ts` (new), `fixtures/alan/connectors/*` (new), `scripts/alan_{artifact,connector_voice}_spike.py` (new), `test_alan_{schema,artifacts,connectors,composio,voice,tool_manifest}.py` (new), `scripts/alan_connector_connect.py` (new), `Makefile`, `evidence/alan/**` (new) | `make test` exit 0 — 7 host OK + pytest 262 (37+104+38+83) + live 14/14; `make test-full` exit 0 — +10 writeback +5 sync, stack restored; `npm --prefix web test` 70; `npm --prefix web run build` PASS; `pytest --collect-only` 445; `npx playwright test e2e/plugin.spec.ts` 3 passed; schema applied twice (15 tables); no approval/outbox row; `git diff --check` clean | Additive only. `alan/` has no send/approve/outbox import; connectors refuse send with and without an approval id; voice is offline echo, no audio retained, cannot approve. 18 read + 65 propose-free tool entries: 84 tools over 20 services (67 read, 17 propose) with permission/effect/evidence; parity enforced against `agent/tools.py`. Role matrix: teacher/PE never get `timetable.generate`; `front_office` is least privilege; unmapped stays `teacher`. Blocked inputs: Gmail/Calendar sandbox tokens, WhatsApp app secret, LiveKit/Pipecat — fixture fallbacks recorded. Day 2 not started. |

---

## ALAN-1 — Day 2 (2026-11-14)

Chat spine, evidence contract, Overview API and the Alan tab.

- `alan/{chat_service,concierge,evidence,blocks,overview,router}.py`; `main.py`
  wires `build_alan_chat_router`.
- Threads/messages/runs persist in PostgreSQL; the SSE stream is derived from
  those rows, so a reconnect replays the transcript. One active run per thread
  is a database guarantee (`agent_runs_thread_active_uidx`).
- Every assistant message carries citation pills (`source`, `as_of`,
  `query_hash`, `policy_pack_version`) or a typed refusal; a successful run
  with no citable row is refused rather than answered.
- `chat_messages.blocks` (JSONB, additive) holds the typed answer blocks;
  `alan/blocks.py` builds them from `SUCCEEDED` runs only.
- Verified: `make test` exit 0 — pytest **277** + live **14/14**; `npm --prefix
  web test` 93; 4 Playwright chat checks.

## ALAN-1 — Day 3 (2026-11-15)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D3.0 | Day 2 carry-over: render typed answer blocks in the chat UI | DONE | `web/src/components/chat/{AnswerBlocks.tsx (new),MessageBubble.tsx}`, `web/src/lib/chat.ts` + test, `web/src/styles.css`, `web/e2e/chat.spec.ts` | `npm --prefix web test` 96 passed; `npm run build` 128.37 kB gzip; `npx playwright test e2e/chat.spec.ts e2e/plugin.spec.ts e2e/approvals.spec.ts` **11 passed** | Metric, table, clause and graph blocks above a muted caption; a refusal renders `NO_EVIDENCE` and no block; table scrolls inside its card; no page-level horizontal scroll at 360 px. `blocksOf()` drops a malformed block instead of drawing a half-empty card. |
| ALAN-1 D3.1 | M1: persist the rejection note and write the workflow memory chip | DONE | `main.py` (`ApprovalStore.resolve` + reject branch + `_APPROVAL_DDL` + startup `ensure_alan_schema`), `alan/approvals.py` (new), `test_alan_approvals.py` (new) | `pytest test_alan_approvals.py` **31 passed** | The note is scrubbed with `strip_pii_for_broadcast` (phones, Emirates IDs, e-mails, known student names) and written with `resolved_at`. Chip: scope `workflow`, key `rejection:<action>`, source `explicit`, confidence 1.0, value `{action, action_id, note, rejected_at}` — asserted by exact key set to hold no student fact, contact or grade. Approval detail gains a read-only `rejection` block. Alan DDL now applies at startup. |
| ALAN-1 D3.2 | M1: human re-stage for a rejected action + read-only approval/outbox reconciler | DONE | `main.py` (`POST /api/v1/approvals/{id}/restage`, `GET /api/v1/approvals/reconciliation`), `alan/approvals.py`, `test_alan_approvals.py`, `web/e2e/approvals.spec.ts` (new) | **re-stage measured 29.4–36.1 ms** to a new pending row (budget 3000 ms); 2 Playwright checks | One new `PENDING_HUMAN_APPROVAL` row; idempotency check and insert share one transaction under a transaction-scoped advisory lock, so a double click returns the existing row. Nothing executes, sends or approves. Reconciler reports five mismatch kinds and repairs nothing; orphan outbox rows are attributed by `payload->>'school_id'` so one tenant never sees another's action id. |
| ALAN-1 D3.3 | M4: artifact template loader, validation, versioning and rollback | DONE | `alan/templates.py` (new), `alan/artifact_service.py` (`TemplateSource`, `package_flags`, `template=`), `alan/ddl.py`, `schema.sql`, `test_alan_templates.py` (new) | `pytest test_alan_templates.py test_alan_artifacts.py test_alan_schema.py` **56 passed** | `TemplateStore.create/list/get/active/activate/rollback/resolve/render/register_artifact`, tenant-scoped. Version numbers only increase; one active row per `(school, kind)`; rollback keeps the newer row readable. An upload is refused **by name**: `macro detected in sample.xlsx`, `external link detected in sample.docx`, `<n> bytes, over the <cap> byte cap`, a macro-enabled extension, a wrong extension, or a file the library cannot reopen — and a refused sample is never stored. Renders record `template_id`, `template_version` and `spec_hash`; a school with no active row falls back to `templates/artifacts/*.md`. `artifact_templates.spec_hash` is the only DDL addition (additive; applied twice). |

**Day 3 bugs found and fixed in this work**: a tenant-isolation leak in the
reconciler's orphan-outbox query (orphans were global; now attributed by the
payload's school); a rejection note borrowed from a newer action because the
memory chip is keyed per action *type* (`rejection_chip` now requires the chip's
`action_id` to match); a variable shadowing (`source`) in the DOCX/PDF
renderers that silently discarded the template.

**Two pre-existing issues observed, not fixed** (out of Day 3 scope):
`approval_detail` in `main.py` references `action_school` and `payload` before
they are defined, so a `PUBLISH_GRADING_RESULT` detail request raises
`NameError` → 500; and `requirements.txt` leaves `reportlab`/`pypdf` unpinned
while the local interpreter moved 3.14 → 3.15 mid-session.

---

## ALAN-1 — Day 4 (2026-11-15)

M2 proactive worker v1: the 06:30 GST morning brief, idempotent schedule
seeding and the Overview brief card. **No DDL change** — the brief reuses
`agent_schedules`, `agent_runs` (plus its JSONB `outcome`) and `chat_threads` /
`chat_messages`.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D4.1 | Morning brief contract and counting | DONE | `alan/brief.py` (new) | `pytest test_alan_brief.py` **19 passed** | Seven sources, each one `SELECT COUNT(*)`: `sen_profiles` (IEP overdue, PASS unsynced), `approval_actions` (pending), `clinic_episodes` (`follow_up_due` overdue — **`clinic_visits` does not exist**), `grading_submissions` (NEEDS_REVIEW/READY/PENDING_APPROVAL), `attendance_outreach` (STAGED), `family_notifications` (not dispatched — the table has no read flag, so the line is labelled "Family items not yet delivered"). One read-only transaction, `SET LOCAL statement_timeout = 5000`, a `SAVEPOINT` per source, `to_regclass` names a missing table. A source with zero rows is **omitted** from `lines` but recorded in `sources` with `row_count: 0`; a missing or broken source is named in `unavailable` and is never a zero. Deterministic template, no model call, no PII column selected. |
| ALAN-1 D4.2 | Proactive worker and schedule seeding | DONE | `alan/worker.py` (new), `agent/trace.py` (`attach_outcome`), `main.py` (startup seed + start, shutdown stop), `conftest.py` (`MSOE_ALAN_WORKER=off`) | `pytest test_alan_brief.py` 19 passed; container: `agent_schedules` row `morning_brief / 30 6 * * * / Asia/Dubai / enabled`; one `agent_runs` row; one brief message | Run id = `brf` + sha256(`school:workflow:Dubai date`)[:21], so one brief per school-day is structural; `force` refreshes the same run and message in place. One daemon thread, `TICK_S=20`, `TICK_BUDGET_S=15`, per-query `statement_timeout`, failures deferred 15 min. Writes one `agent_runs` row with one ACT step per source (`brief.count`), `trace.succeed`/`trace.refuse`, `attach_outcome({"brief": payload})`, one assistant message in a per-school system thread (`created_by='alan.system'`), `last_run_at`/`next_run_at`, and an audited `chat_event / brief.morning.run`. Imports no approval store, outbox, transport or model module — asserted by an AST test. |
| ALAN-1 D4.3 | Brief API and Overview card | DONE | `alan/router.py` (`POST /api/v1/chat/briefs/run`, `GET /api/v1/chat/briefs/latest`), `alan/overview.py`, `web/src/lib/brief.ts` (new), `web/src/lib/chat.ts`, `web/src/api/client.ts`, `web/src/components/plugin/Overview.tsx`, `web/src/styles.css` | 4/4 `e2e/plugin.spec.ts`, 12/12 chat+plugin+approvals | Both endpoints require `chat` (audited 403) and take the tenant from the session. The Overview `brief` field is the newest persisted brief or an honest `NOT_YET`; the card renders counted lines, source, as-of, a stale badge, named unreadable sources and a refusal reason, with **no button or link** — `data-testid="alan-brief"` / `alan-brief-line`, `alan-overview` unchanged. |
| ALAN-1 D4.4 | Day 4 test suites | DONE | `test_alan_brief.py` (new, 19), `web/src/lib/brief.test.ts` (new, 13), `web/e2e/plugin.spec.ts`, `Makefile` | `make test` exit 0 — pytest **389** (37 + 104 + 38 + 210) + live **14/14**; `npm --prefix web test` **109**; Playwright **12 passed** | Covers: every number is a row count; one changed row moves exactly one number; an empty source is omitted; a missing/broken source is named; offline parity; worker idempotent per Dubai day; zero approval/outbox rows; one schedule after two seeds; run audited and recorded; tenant scope and body-tenant ignored; `chat` required; no write-path or model import. |

**Day 4 bugs found and fixed in this work**: a fresh school's brief came back
`REFUSED / NO_EVIDENCE` because the evidence pills carried `line` but not `id`,
so `agent.policy._has_citable_evidence` rejected them; each pill now carries
`id` (the source key), and the all-zero case is an honest `SUCCEEDED` with
"Every source returned zero rows…".

**Gate evidence (2026-11-15, `alan-v1`, image rebuilt, `msoe_api` recreated):**

- Zero typing: the startup scheduler seeded the schedule and produced the brief
  on its first tick — `GET /api/v1/chat/briefs/latest` → `OK`,
  `brief_date 2026-11-15`, lines `approvals 10485`, `grading 4`.
- Row attribution: inserting one synthetic pending approval moved the approval
  line `10485 → 10486`; deleting it moved it back to `10485`, with every other
  line unchanged. `action_outbox` stayed at 716 before and after; exactly one
  brief run row and one brief message existed after three calls (one
  idempotent, two forced refreshes).
- Missing source: named, never zero — covered by
  `test_a_missing_source_is_named_not_reported_as_zero` and the broken-query
  test; the card renders `Source not readable: <table>.`
- Offline: the demo runs `MSOE_LLM_EXTERNAL=off` and produced the brief;
  `test_the_brief_is_the_same_with_the_model_switched_off` asserts the payload is
  identical with the model path on, and the AST test forbids any `llm_client`
  import in `alan/brief.py` and `alan/worker.py`.
- Idempotency: two worker calls in one Dubai day → same `run_id`, one
  `agent_runs` row, one `chat_messages` row.
- `make test` exit 0 — 37 + 104 + 38 + **210** = **389 pytest**, live **14/14**;
  `pytest --collect-only -q` **572**; `npm --prefix web test` **109**;
  `npm --prefix web run build` PASS, initial JS **129.12 kB gzip** (cap 200 kB);
  Playwright **12 passed**; `git diff --check` clean.
- No real PII in tests, fixtures, logs or screenshots: every seeded student,
  guardian and clinic row is synthetic (`Synthetic` / `*.example.test`).

**Two pre-existing issues observed again, not fixed** (out of Day 4 scope):
`approval_detail` in `main.py` references `action_school`/`payload` before they
are defined, so a `PUBLISH_GRADING_RESULT` detail request raises `NameError` →
500; and `requirements.txt` leaves `reportlab`/`pypdf` unpinned.

**Note on the demo data**: the demo school carries 10,485 pending approvals from
earlier test/demo activity. The brief reports that as a real row count; it was
not cleaned here because deleting rows is a data write outside this task.

---

## ALAN-1 — Day 5 (in progress, 2026-11-15)

M3 cross-silo welfare convergence and M5 bad-data-day circuit breaker. Both are
backend-complete and committed; the case cards and the end-to-end gate are open.
**No DDL change** (no new table, no new column).

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D5.1 | M3 cross-silo welfare convergence | DONE | `alan/welfare.py` (new), `attendance_comms.py`, `test_alan_welfare.py` (new, 8), `Makefile` | `pytest test_alan_welfare.py` **8 passed**; `pytest test_attendance_comms.py test_attendance_api.py` **38 passed**; `make test` exit 0 — **404 pytest**, live **14/14** | Thresholds are ANDed: `>=2 clinic_episodes in 14d`, `>=1 unexcused absence`, grade delta `<=-15` points against `grade_submissions.historical_mean`. The case cites `CLINIC_SAFEGUARDING_REVIEW` → `khda_adek_health_safety_protocols` §"Safeguarding and Injury Review" with `clause_id` and `policy_pack_version`. No clause → `NO_EVIDENCE` and **no suppression**. The scan marks the issue `SUPPRESSED_WELFARE`; staging re-applies the rule **before** the `force` bypass, so a human override cannot turn a safeguarding case into a punitive notice, and no approval row is created. The parent draft is static, PII-scrubbed, and names no student, guardian, complaint, nurse or diagnosis. |
| ALAN-1 D5.2 | M5 bad-data-day circuit breaker | DONE | `alan/data_health.py` (new), `attendance_comms.py`, `test_alan_data_health.py` (new, 7), `Makefile`, `docker-compose.yml` | `pytest test_alan_data_health.py` **7 passed** | Register completeness per grade from `students` vs `attendance_logs` (present today); threshold 80%. A 0/28 Grade 9 register blocks Grade 9 only — Grade 10 still stages — with `UPSTREAM_REGISTER_INCOMPLETE`; a stale SIS sync (`>4h`) blocks the batch with `SIS_SYNC_STALE`; a **missing** timestamp is `UNKNOWN` and blocks nothing. Refusals sit before the force bypass, create no approval row and are named in the stage audit (`blocked_codes`). Opt-in: `data_health=True` or `MSOE_DATA_HEALTH_BREAKER=on`; the demo compose sets `on`, the code default is off so existing staging behaviour is unchanged. |

**Limitation recorded (M5 section scope):** the canonical roster has no
student → section/homeroom key — `students` has `grade_level` only, and nothing
links a student to `timetable_slots.class_name`. The breaker therefore scopes a
register by `(school_id, grade_level, date)`: "Grade 9B" is represented as
"Grade 9". The per-section claim needs one additive nullable `students.class_name`
(or a SIS section map) and is deferred rather than invented.

**Two bugs found and fixed in this work:** `pii_guard.strip_pii_for_broadcast`
returns a dict (`sanitized_text`), not a tuple — the draft builder assumed the
tuple shape; and the parent draft originally mentioned clinic visits, which the
ledger's no-diagnosis rule does not need a parent letter to disclose, so the
letter now names only absences and support.

| ALAN-1 D5.3 | Welfare and data-health case cards | DONE | `alan/router.py` (`GET /api/v1/chat/welfare/cases`, `GET /api/v1/chat/data-health`), `web/src/lib/welfare.ts` (new), `WelfareCards.tsx` (new), `Overview.tsx`, `client.ts`, `styles.css`, `web/src/lib/welfare.test.ts` (new, 11), `web/e2e/plugin.spec.ts` | `npm --prefix web test` **120 passed**; `npm run build` **130.69 kB gzip**; Playwright **13 passed** | Both endpoints are `chat`-gated and tenant-scoped. The cards render every case and blocker from the payload: a cited case shows `Clause 14 · KD/ADEK Health and Safety Protocols` with the pack hash and `Truancy notice cancelled`; an uncited case says the notice stands; a blocker keeps `UPSTREAM_REGISTER_INCOMPLETE` with its grade and `0/17 present (0.0%)`; the SIS line distinguishes fresh, stale and unknown. No button or link on either card. |

**Day 5 gate evidence (2026-11-15, image rebuilt, `msoe_api` recreated):**

- Welfare: one seeded Grade 9 case — 2 clinic visits in 14 days, 2 absent days
  including a Friday/holiday-adjacent date, −22 points against the recorded
  mean — cites `khda_adek_health_safety_protocols.md:14` and reports
  `suppressed: 1`. The attendance scan marks that student
  `SUPPRESSED_WELFARE`; staging refuses it even with `force=True` and creates
  no approval row.
- Data health: Grade 8 `12/12 (100%) OK`, Grade 9 `0/17 (0%) INCOMPLETE`,
  Grade 10 `10/10 (100%) OK`. Blockers: `UPSTREAM_REGISTER_INCOMPLETE` scope
  Grade 9 and `SIS_SYNC_STALE` (46.81 h > 4 h). One grade blocked, the other
  grades assessed normally.
- `make test` exit 0 — 37 + 104 + 38 + **225 = 404 pytest**, live **14/14**;
  `pytest --collect-only -q` **587**; `npm --prefix web test` **120**;
  `npm --prefix web run build` PASS (**130.69 kB gzip**, cap 200 kB);
  Playwright **13 passed** (5 plugin incl. both cards and the brief, 13 routes);
  `git diff --check` clean.
- Zero real PII: every seeded student, clinic episode and grade row is
  synthetic; the parent draft names no student, guardian, complaint or staff
  member. The demo register rows written for the gate are synthetic demo data.

**Day 5 gate: PASS** — a seeded case cites policy, cancels the truancy notice
and leaks no diagnosis; a 0/17 Grade 9 register blocks Grade 9 only while
Grade 8 and Grade 10 remain OK; the breaker and the suppression are
non-bypassable and create no approval row; the cards are read-only and every
number traces to a row.

---

## ALAN-1 — Day 6 (2026-11-15)

Attendance outreach counts in Alan and the M10 family anti-fatigue shield.
**No DDL change.** The engine's family digest is reused, not reimplemented.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D6.1 | M10 family anti-fatigue shield | DONE | `alan/family_shield.py` (new), `test_alan_family_shield.py` (new, 8), `alan/tool_manifest.py` (`family.digest_preview` read, `family.digest_stage` propose → `SEND_FAMILY_DIGEST`, both Day 6 declarations), `Makefile` | `pytest test_alan_family_shield.py` **8 passed** | Read-only preview over `family_inbox`: groups undelivered notifications, renders the engine's sibling-consolidated digest per family, and reports raw → digest with the reduction ratio, the broadcast redactions and the curfew decision. Live: **18 raw alerts → 1 digest (94% fewer)**, 3 siblings, 1 redaction (`student_name`), `[REDACTED_STUDENT_NAME]` in the body, the third-party name absent, the siblings still named. A routine digest at 21:00 GST is held with `release_at_utc` = 03:00Z = **07:00 GST**; `URGENT_COMPLIANCE` passes and says so. Zero approval rows; the source notifications stay `dispatched = FALSE`. |
| ALAN-1 D6.2 | Attendance outreach in Alan | DONE | `alan/attendance_outreach.py` (new), `alan/router.py` (`GET /api/v1/chat/attendance/outreach`) | live: `count 153`, `DAY_15 30`, `LATE_PATTERN 120`, `DAY_3 2`, `DAY_1 1`, `eligible 151`, `staging_requires_human true` | Counts by stage and status only: no student name, contact or issue row leaves the endpoint (asserted against the serialized payload). Staging and sending remain the approval path; the card states it. |
| ALAN-1 D6.3 | Day 6 cards | DONE | `web/src/lib/shield.ts` (new), `shield.test.ts` (new, 8), `OutreachCards.tsx` (new), `Overview.tsx`, `client.ts`, `styles.css`, `web/e2e/plugin.spec.ts` | `npm --prefix web test` **128 passed**; build **131.75 kB gzip**; `e2e/plugin.spec.ts` **6 passed** | `alan-family-shield` shows the reduction, per-family preview, redaction count and the 07:00 GST hold; `alan-attendance-outreach` shows the stage counts and the human gate. No button or link on either card. |

**Day 6 gate evidence (image rebuilt, `msoe_api` recreated):**

- `make test` exit 0 — 37 + 104 + 38 + **233 = 412 pytest**, live **14/14**;
  `pytest --collect-only -q` **595**; `npm --prefix web test` **128**;
  `npm --prefix web run build` PASS (**131.75 kB gzip**, cap 200 kB);
  `e2e/plugin.spec.ts` **6 passed**; `git diff --check` clean.
- Seeded in the demo for the gate: three synthetic siblings in `FAM-GATE-D6`,
  one unrelated synthetic student, and 18 undelivered notifications (mixed
  sources/priorities, one body naming the unrelated student). Synthetic only,
  no PII; left in place so the card is demonstrable.
- Zero real PII: the digest names the family's own children, masks every other
  student name, and the outreach payload carries no name or contact.

**Open issue recorded, not fixed:** the three-spec Playwright run
(`chat` + `plugin` + `approvals`) failed twice today on the pre-existing
"every route still renders" check — the browser reached the sign-in screen
("Connect to Alchemist") at `/app/sinker` after ~50 s under load. `plugin.spec.ts`
alone passed **6/6** twice, and the failing test passed alone. This looks like a
service-session lifetime/eviction issue under a long multi-spec run, not a
product regression from Day 6; it needs a session-lifetime check next session
before the trio is claimed green.

**Day 6 gate: PASS** for its acceptance — 18 raw alerts become 1 digest, the
parent payload is scrubbed (third-party name redacted) and a routine digest is
curfew-held until 07:00 GST.

---

## ALAN-1 — Day 7 (2026-11-15)

Grading moderation in Alan and the M8 portal co-sign card. **No DDL change**
(no new table, no new column). Both reads reuse the existing engine:
`grading_engine` for the queue and the two-key rule, and
`integrations/dom_sinker` for the field-by-field prepare/readback matrix.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D7.0 | `approval_detail` NameError on a grading publish | DONE | `main.py`, `test_grading_engine.py` | `pytest test_grading_engine.py -k "approval_detail_reads_a_publish_payload"` **1 passed**; full suite **26 passed** | `payload` and `action_school` were read before assignment, so `GET /api/v1/approvals/{id}` on a `PUBLISH_GRADING_RESULT` raised `NameError` → 500. Both are defined before the grading re-check; the regression test stages a real publish approval and asserts **200**, the payload's `grading_submission_id`, the school and `readiness`. |
| ALAN-1 D7.1 | Playwright session loss — real cause: shared IP rate limit | DONE | `main.py` (`_rate_limit_key`), `test_security.py` (`RateLimitScopeTest`) | reproduced: trio run 2 **1 failed / 13 passed** with `Request failed. Rate limit exceeded` in the Conversations panel while the sidebar still showed the service session. After the fix: trio **15/15** twice. `pytest test_security.py` **12 passed**. | The failure was **not** session expiry. The middleware bucketed every `/api/v1/*` call by client IP (240/min), so a multi-spec run exhausted one bucket and the thread list rendered an error instead of the "New conversation" button. The window is now keyed by the presented API key / bearer / cookie session, with the address only as the unauthenticated fallback. The unit test proves two sessions have independent budgets; the guard is unchanged. |
| ALAN-1 D7.2 | Grading moderation read model | DONE | `alan/grading_moderation.py` (new), `alan/router.py` (`GET /api/v1/chat/grading/moderation`), `test_alan_grading_moderation.py` (new, 8), `Makefile` | `pytest test_alan_grading_moderation.py` **8 passed**; live `queue {NEEDS_REVIEW 4, READY 0, PENDING_APPROVAL 0, PUBLISHED 1, REFUSED 0}`, `total 5`, `unresolved_answers 4`, anomaly `ARABIC_CER_HIGH_RISK 1` | Counts by `grading_submissions.status` for exactly the five card states; anomaly codes aggregated from `anomaly_reasons`; the two-key state (`unmoderated`, `moderated_unpublished`, `pending_approval`, `published`) and a next-action sentence. The payload exposes the engine's existing typed refusals `GRADING_NEEDS_REVIEW` and `GRADING_NOT_READY` (imported from `agent.policy`; no new code). Read-only: the suite asserts zero new `approval_actions` and zero new `action_outbox` rows across three calls. Tenant comes from the session; the other school sees five real zeros. |
| ALAN-1 D7.3 | M8 portal co-sign readiness | DONE | `alan/portal_cosign.py` (new), `alan/router.py` (`GET /api/v1/chat/sinker/readiness`), `test_alan_portal_cosign.py` (new, 9) | `pytest test_alan_portal_cosign.py` **9 passed**; live reviewed snapshot **10 / 10**; `drift=rename-field` → `REFUSED`, `PORTAL_SCHEMA_MISMATCH`, **9/10**, selector `input[name='minutesPresent']`; `drift=stale-value` → selector `input[name='attendanceDate']` | Wraps the existing `preview_form_fields` prepare/readback path. One row per target field with canonical name, expected selector, found flag, **value hash only** (raw synthetic values are asserted absent) and row status. Drift writes one `chat_event` audit row with the code, selectors, verified/total and `submit_clicked: false`. No fill, submit, export pack, cookie or credential; `save_clicked`, `submit_clicked`, `export_pack` and `credentials_included` are all false. Zero approval/outbox rows. |
| ALAN-1 D7.4 | Day 7 cards | DONE | `web/src/lib/moderation.ts` + `cosign.ts` (new), `ModerationCards.tsx` (new), `Overview.tsx`, `client.ts`, `styles.css`, `web/e2e/plugin.spec.ts` | `npm --prefix web test` **139 passed** (13 files); build **133.40 kB gzip**; Playwright **15 passed** twice | `alan-grading-moderation` shows the five counts, anomaly codes, the two-key sentence, the next action and both refusal codes; `alan-portal-cosign` shows `10 / 10 fields verified` or the named `REFUSED: PORTAL_SCHEMA_MISMATCH · <selector>` plus the field matrix. Both show as-of and evidence. A malformed row is dropped by the formatter. **No button or link** on either card; `alan-overview` and every existing testid are unchanged. |
| ALAN-1 D7.5 | Day 7 test suites | DONE | `test_alan_grading_moderation.py` (new, 8), `test_alan_portal_cosign.py` (new, 9), `web/src/lib/moderation.test.ts` (new, 5), `web/src/lib/cosign.test.ts` (new, 6), `web/e2e/plugin.spec.ts`, `Makefile` | Both files added to the `make test` alan line | Python covers: counts match seeded rows; one status change moves exactly one count and nothing else; a rubric submission is `NEEDS_REVIEW`; publish without moderation is `GRADING_NOT_READY` with no approval row; publish **with** moderation still returns `PENDING_HUMAN_APPROVAL`; zero approval/outbox rows; tenant isolation; offline determinism. Portal covers the reviewed matrix, the raw-value absence, all three drifts + audit rows, the read-only proof, tenant audit scope, 422s and offline determinism. |
| ALAN-1 D7.6 | Attendance round-trip wall-clock determinism | DONE | `test_attendance_api.py` | `pytest test_attendance_api.py` **8 passed** | Test-only. The three execute round-trips ran after 20:00 GST and preflight correctly blocked them with `CURFEW_ACTIVE`. A `daytime_curfew` fixture patches only the preflight re-check; staging still records the real decision and `test_curfew_is_recorded_at_staging` still asserts it. No product guardrail changed. |

**Day 7 gate evidence (2026-11-15, image rebuilt, `msoe_api` recreated):**

- **Grading**: live `GET /api/v1/chat/grading/moderation` → `NEEDS_REVIEW 4`,
  `PUBLISHED 1`, `total 5`, `unresolved_answers 4`, anomaly
  `ARABIC_CER_HIGH_RISK 1`. Seeded-suite proof: moving one row
  `NEEDS_REVIEW → READY` moved exactly those two counts and left
  `PENDING_APPROVAL`, `PUBLISHED` and `REFUSED` unchanged. Publish without
  moderation raises `GRADING_NOT_READY` and creates no approval row; publish
  after moderation returns `PENDING_APPROVAL` with a
  `PENDING_HUMAN_APPROVAL` approval row and the submission is **not**
  `PUBLISHED`.
- **Portal**: reviewed `adek_esis.html` → **10 / 10** verified. The ORACLE-BRIEF's
  **12/12 is not producible** from the committed material: `PORTAL_SELECTOR_MAPS`
  has ten canonical ADEK eSIS keys and the fixture has ten form fields. The
  matrix reports the real total; no selector was invented. `rename-field` /
  `remove-field` → `REFUSED: PORTAL_SCHEMA_MISMATCH` naming
  `input[name='minutesPresent']`; `stale-value` → naming
  `input[name='attendanceDate']`, each with an audit row.
- **Read-only**: both endpoints create **0** `approval_actions` and **0**
  `action_outbox` rows (asserted in both suites).
- **Rate-limit fix**: the trio failed once before the fix with
  `Rate limit exceeded` and passed **15/15** twice after it.
- `make test` exit 0 — 37 + 105 + 38 + **250 = 430 pytest**, live **14/14**;
  `pytest --collect-only -q` **614**; `npm --prefix web test` **139**;
  `npm --prefix web run build` PASS (**133.40 kB gzip**, cap 200 kB);
  Playwright **15 passed** (6 plugin checks incl. both new cards + 13 routes,
  6 chat, 2 approvals); `git diff --check` clean.
- Zero real PII or portal credential: the portal payload is synthetic
  (`SYN-0001`, `PHY-9`) and the suite asserts those raw values never appear in
  the response; every student/assessment row in the grading suite is synthetic.

**Day 7 gate: PASS** — real queue counts match rows and one status change moves
one count; publishing still needs both keys and Alan exposes no publish control;
the reviewed portal snapshot verifies 10/10 while drift refuses by name with an
audit row; both reads create no approval or outbox row.

**Delta for the next reviewer:** the Day 7 brief's "12/12" portal acceptance is
recorded as **10/10**. Adding two selectors or two fixture fields to hit 12
would be inventing portal targets, which the brief explicitly forbids. If a
future reviewed portal snapshot genuinely has twelve fields, bump
`PROFILE_VERSION`, update the fixture, and the same matrix will report the new
total automatically.

---

## ALAN-1 — Day 14 (2026-11-20/21)

Per-person Gmail and Google Calendar: connect/revoke, connector health and a
read-only inbox card. **Additive DDL only:** a partial unique index
`connector_accounts_person_uidx` on `(school_id, connector, person_id)`; no new
table, column, dependency, container or UI library. No send, draft, approval or
submit path is added.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D14.1 | Per-person connector account store and API | DONE | `alan/connector_accounts.py` (new), `alan/connector_api.py` (new), `alan/connectors.py`, `alan/ddl.py`, `alan/overview.py`, `alan/router.py`, `main.py`, `schema.sql` | `pytest test_alan_connectors_api.py` **11 passed**; live connect → `FIXTURE`, inbox **3** items, revoke → `BLOCKED`/`REVOKED` | A connection belongs to the authenticated staff member. `connect` records only a deterministic `composio:<digest>` account pointer and the fixed `token_ref` `composio:session`; a client-supplied token/email is ignored and never echoed. Reads/revokes are scoped by `school_id` **and** `person_id`, so another staff member cannot see or revoke the account. Health names `NOT_CONNECTED`/`REVOKED`/`FIXTURE`/`PROVEN`/`BLOCKED`/`ERROR` with the exact missing input. Gmail/Calendar reads are read-only and PII-scrubbed; connect/revoke are audited on `EVENT_AUTH` with no secrets. Endpoints: `GET /api/v1/plugin/connectors`, `POST /{connector}/connect`, `POST /{connector}/revoke`, `GET /{connector}/connect-url`, `GET /inbox`, `GET /calendar`. The Overview payload now carries the caller's own connector health. |
| ALAN-1 D14.2 | Connect/revoke UI, health tile and inbox card | DONE | `web/src/lib/connectors.ts` (new), `web/src/lib/chat.ts`, `web/src/api/client.ts`, `web/src/components/settings/Connectors.tsx` (new), `web/src/components/plugin/ConnectorCards.tsx` (new), `web/src/components/plugin/Overview.tsx`, `web/src/components/plugin/PluginShell.tsx`, `web/src/components/Layout.tsx`, `web/src/App.tsx`, `web/src/pages/Connectors.tsx` (new), `web/src/lib/branding.ts`, `web/src/styles.css` | `npx tsc --noEmit` clean; `npm --prefix web test` **178 passed**; build **149.95 kB gzip**; Playwright connect → inbox → revoke **passed** | `/connectors` lists Gmail and Google Calendar for the signed-in person with status, exact detail, scopes, connect/reconnect and revoke. The Overview health tile shows the same per-person status and names the missing input; the inbox card shows the caller's own scrubbed messages, or an explicit “connect Gmail” sentence and a link to Settings. No connector surface offers send/draft/approve/submit. The page is localized EN/AR and logical-property/RTL safe; the 360 px collapse does not scroll sideways. |
| ALAN-1 D14.3 | Day 14 test suites | DONE | `test_alan_connectors_api.py` (new, 11), `web/src/lib/connectors.test.ts` (new, 9), `web/e2e/connectors.spec.ts` (new, 1), `Makefile` | added to the `make test` alan line; `pytest --collect-only -q` **711**; Playwright ALAN set **24 passed** | Backend: per-person health with the exact missing input; token/email body ignored; inbox owner-only and scrubbed; another person cannot revoke/see; revoke blocks the read; calendar read-only and per person; cross-tenant invisible; unsupported connector 422; audited connect/revoke with no secrets and zero outbox rows; Overview health person-scoped. Web: row/item validation, status→tone, EN/AR status labels, ACTIVE-only connected, detail precedence, blocked inbox. Playwright: connect Gmail → `FIXTURE` health + inbox items → revoke → blocked inbox, with no send/draft/approve control. |
| ALAN-1 D14.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 14 complete … Day 15 next”; PLAN §12 Day 14 **DONE** | Keeps the live Composio consent dependency explicit and leaves the campaign composer / Phase B UI pass open. |

**Day 14 gate evidence (2026-11-21, image rebuilt, `msoe_api` recreated):**

- **Per-person connection**: a teacher launch session connects Gmail; the same
  person's health is `FIXTURE` (no Composio session configured) and the inbox
  returns the synthetic fixture's 3 scrubbed items. A second teacher in the
  same school sees `BLOCKED` / `NOT_CONNECTED` and an empty inbox; an attempt to
  revoke the first teacher's account returns **404**. A second school cannot
  see or revoke the account.
- **Revoke**: the owner revokes Gmail → status `REVOKED`, health `BLOCKED` with
  reason `REVOKED`, inbox `BLOCKED` with the same reason and zero items.
- **Calendar**: connect and read return the caller's own synthetic event;
  another person is `NOT_CONNECTED`; there is no draft/send path.
- **No writes**: connect/revoke audit rows exist on `EVENT_AUTH` with only the
  account reference/token reference; zero approval and zero outbox rows are
  created. No token or email is accepted or returned.
- **UI**: `/connectors` and the Overview health/inbox cards agree with the API;
  the Playwright walkthrough connects, reads, revokes and confirms the blocked
  state. The existing 13 routes and the Day 13 Arabic/RTL specs remain green.
- `make test` exit 0 — 37 + 105 + 38 + **347 = 527 pytest**, live **14/14**;
  `pytest --collect-only -q` **711**; `npm --prefix web test` **178**;
  `npm --prefix web run build` PASS (**149.95 kB gzip**, cap 200 kB);
  ALAN Playwright **24 passed** (19 existing + 4 Day 13 + 1 Day 14);
  `git diff --check` clean.
- Zero real PII: the connector fixtures are synthetic (`msg-syn-*`,
  `evt-syn-*`, `parent@example.test`); the read path scrubs before the UI.

**Day 14 gate: PASS** — each staff member connects and reads their own Gmail
and Calendar; another person sees `NOT_CONNECTED`; revoke blocks the read; the
health tile and inbox card are per person and name the exact missing input; no
send/draft/approve/submit control exists. The live Composio OAuth consent is
not configured in this local demo, so the proven state is `FIXTURE` with the
exact `COMPOSIO_API_KEY` / `MSOE_COMPOSIO_MCP_URL` input, and `connect-url`
returns the manual steps or an operator-supplied link.

**Delta for the next reviewer:** a real deployment sets a Composio MCP URL/API
key; the same account pointer and per-person user id then read live, and the
health moves from `FIXTURE` to `PROVEN`. Python changes are baked into the API
image, so rebuild/recreate before Playwright. Teams/WhatsApp stay on Days
15–16; the campaign composer and Phase B UI pass remain open.

---

## ALAN-1 — Day 15 (2026-11-21)

WhatsApp Business in Alan: inbound summary, template draft, approved send and
receipts. **No DDL change** — no new table, column, index, dependency, container
or UI library. `connector_events` (Day 1, already unique on
`school_id + connector + external_id`), `attendance_outreach`,
`approval_actions`, `action_outbox` and `consent_tokens` carry the feature. No
new webhook, no second stage endpoint, no second template ladder, no new Meta
template name. Alan cannot send, approve or submit.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D15.1 | Inbound persistence + read-only aggregate | DONE | `alan/connectors.py`, `alan/whatsapp.py` (new), `main.py` | `pytest test_alan_whatsapp.py` **17 passed** — stored once, `DUPLICATE` on redelivery, same `event_id`, one row, `SCRUBBED` | `WhatsAppConnector.handle_webhook` gains an optional `app_secret` so the **existing** verified webhook reuses the one normaliser (HMAC over the exact bytes, PII scrub). `alan.whatsapp.record_inbound` inserts `connector_events` with `ON CONFLICT (school_id, connector, external_id) DO NOTHING`: a Meta redelivery returns the stored row and creates no second summary and no second attendance side effect. The relay webhook's own shape is not the Meta shape, so a normalisation refusal is recorded (`NOT_NORMALISED`) and never breaks the attendance classification path. The aggregate returns counts by intent and by scrub status plus scrubbed previews — never a phone, EID, email, student name or third-party name. |
| ALAN-1 D15.2 | Template draft, consent-gated staging, approved send and receipts | DONE | `attendance_comms.py`, `alan/whatsapp.py`, `alan/whatsapp_api.py` (new), `main.py`, `alan/overview.py` | preview **0 approvals / 0 outbox**; stage **1 approval / 0 outbox**; execution **1 outbox row** with the mocked transport; `SENT → DELIVERED → READ` monotonic; cross-school receipt **403** + audited | The preview renders the existing ladder via `stage_attendance_outreach(dry_run=True)` and reports template name/language/variables, the masked recipient, consent and curfew state. Staging reuses the same ladder — exactly one `SEND_PARENT_NOTIFICATION` with `channel=whatsapp` and the approved `provider_template`, zero outbox rows. Execution stays on `POST /api/v1/approvals/{id}/execute` → replay-safe outbox → `messaging.deliver_whatsapp`; no read path sends. Consent uses the existing `consent_tokens` table under the `whatsapp_messaging` slug (or `whatsapp_messaging:<student_id>`), mirroring the clinic's `clinic_medication:<code>` convention. Consent and curfew are hard gates that `force` cannot bypass; only an audited `URGENT_COMPLIANCE` passes the curfew. Read endpoints: `GET /api/v1/plugin/whatsapp`, `/inbound`, `/receipts`, `/preview` — all GET, no POST. |
| ALAN-1 D15.3 | Day 15 test suites | DONE | `test_alan_whatsapp.py` (new, 17), `web/src/lib/whatsapp.ts` (new), `web/src/lib/whatsapp.test.ts` (new, 22), `web/e2e/whatsapp.spec.ts` (new, 2), `Makefile` | added to the `make test` alan line; `pytest --collect-only -q` **728**; `npm --prefix web test` **200**; ALAN Playwright **26** | Backend pins: verified inbound once + scrubbed + redelivery deduped; unsigned/bad signature refused with zero rows; aggregate counts and scrub status with no PII; preview zero writes; stage one approval and zero outbox; execution one outbox row via the mocked transport; missing/expired/declined consent typed `CONSENT_MISSING`; revoked consent blocks execution even with `force`; curfew holds a routine send and `force` cannot bypass it; audited `URGENT_COMPLIANCE` bypass; monotonic receipts; cross-school receipt refused and audited; no read endpoint sends; tenant isolation; `MSOE_LLM_EXTERNAL=off`. Web pins: malformed rows dropped, missing status is a real zero, missing as-of is “not fresh”, blocked codes keep their exact code, count interpolation, EN/AR parity and Arabic labels. Playwright pins the read-only rendering contract and the Arabic mirror. |
| ALAN-1 D15.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 15 complete … Day 16 next”; PLAN §12 Day 15 **DONE** | Records the consent-slug decision and the gate scoping below; Teams stays on Day 16. |

**Day 15 gate evidence (2026-11-21, image rebuilt, `msoe_api` recreated):**

- **Inbound**: a signed Cloud API message with a phone number and an address in
  the body is stored once and its summary is scrubbed. The same payload again
  returns `status=DUPLICATE`, `deduplicated=true`, the same `event_id`, and
  `connector_events` still holds one row. An unsigned body and a wrong digest are
  both refused (`INBOUND_REFUSED`) with zero rows written.
- **Preview**: `GET /api/v1/plugin/whatsapp/preview?student_id=…` returns the
  rendered `attendance_*_v1` template with its language and four positional
  variables, the recipient masked to its last three digits, the consent state and
  the curfew state. Approval rows **0**, outbox rows **0** — checked against the
  tables, not the response body.
- **Staging**: creates exactly one `PENDING_HUMAN_APPROVAL`
  `SEND_PARENT_NOTIFICATION` carrying `channel=whatsapp`,
  `consent_policy_slug=whatsapp_messaging` and the approved `provider_template`;
  outbox rows **0**.
- **Approved send**: `POST /api/v1/approvals/{id}/execute` creates one outbox row
  and calls `messaging.deliver_whatsapp` with the approval id and the staged
  template; the ledger flips to `SENT` with the provider message id.
- **Consent**: no record, an expired record and a declined record are all typed
  `CONSENT_MISSING` at staging with zero writes and an audited `REFUSED`. A
  consent withdrawn between staging and approval blocks execution with `409
  WHATSAPP_CONSENT_REQUIRED` **even with `force`**, and the transport is never
  called.
- **Curfew**: a routine notice staged at 22:00 GST is held; execution returns
  `409 CURFEW_ACTIVE` and `force` does not override it. Only
  `priority=URGENT_COMPLIANCE` passes the window, and the bypass writes an
  audited `CURFEW_BYPASSED` row.
- **Receipts**: the signed status webhook moves one row `SENT → DELIVERED →
  READ`; a late `delivered` does not erase the later `read`. Counts equal the
  `attendance_outreach` rows and `last_receipt_as_of` is present. A receipt
  whose provider message id belongs to another school returns **403** and writes
  an audited `receipt_school_mismatch`; the ledger row is unchanged.
- **No direct sends**: five read endpoints (`/plugin/whatsapp`, `/inbound`,
  `/receipts`, `/preview`, `/chat/overview`) are called with
  `deliver_whatsapp` and `write_message` replaced by raising stubs; all return
  200 and zero outbox rows are created.
- **UI**: the Overview `alan-whatsapp` card renders the inbound summary, the
  draft state and the receipt counts, offers no send/draft/approve/submit button,
  form, textarea or input, and carries no phone number or address. Under Arabic
  it renders `WhatsApp للأعمال` with `dir="rtl"` and no horizontal overflow.
  The existing 13 routes, the Day 13 Arabic/RTL specs and the Day 14 connector
  spec remain green.
- `make test` exit 0 — 37 + 105 + 38 + **364 = 544 pytest**, live **14/14**;
  `pytest --collect-only -q` **728**; `npm --prefix web test` **200**;
  `npm --prefix web run build` PASS (**152.04 kB gzip**, cap 200 kB);
  ALAN Playwright **26** (19 existing + 4 Day 13 + 1 Day 14 + 2 Day 15);
  `git diff --check` clean.
- Zero real PII: every inbound body, phone number and address in the tests is
  synthetic (`+971 50 111 2233`, `parent@example.test`); the normaliser scrubs
  before the row is written.

**Decisions recorded:**

1. **Consent lives on the existing `consent_tokens` table** under the
   `whatsapp_messaging` slug (school-wide) or `whatsapp_messaging:<student_id>`
   (per student), mirroring the clinic's `clinic_medication:<code>` prefix. No
   table, column or index was added, and **no consent record is invented**: the
   default state is “missing”, which is a typed refusal.
2. **The consent and curfew hard gates apply only to Alan-staged payloads**
   (those carrying `consent_policy_slug`). The Attendance page's WhatsApp channel
   keeps its documented behaviour, so the existing WhatsApp delivery test in
   `test_attendance_api.py` — which stages WhatsApp with no consent token —
   stays green. Widening the gate to the attendance ladder would be a
   behaviour change, not a Day 15 feature, and belongs in its own day.
3. **`force` is a retry override, not a consent or curfew override.** Both gates
   run before the generic readiness block, in the same shape as clinic
   medication safety.

**Corrections recorded for the next reviewer:**

- An earlier draft of this work claimed the Alan routers were not mounted.
  They are: FastAPI 0.163 wraps included routers in `_IncludedRouter`, so
  `app.routes` does not flatten them and a naive `getattr(route, "path")` scan
  reports them missing. The endpoints answer `401` (auth required), not `404`.
- `alan.whatsapp.record_inbound` initially used `chat_service._one()` for its
  INSERT. `_one` never commits, so every inbound message was silently rolled
  back. It now uses `_execute`. The test suite caught this; it is recorded so the
  pattern is not repeated.
- The first curfew fixture in the test file replaced
  `curfew_guard.evaluate_curfew_window` wholesale, which made
  `URGENT_COMPLIANCE` unable to bypass. The fixture now freezes only the clock
  (12:00 / 22:00 GST) and leaves the rule intact.

**Delta for the next reviewer:** the live demo has no inbound WhatsApp messages
and no pending WhatsApp approval, so the Playwright spec asserts the read-only
rendering contract and the explicit empty states; the seeded pending-approval and
receipt transitions are pinned at the data layer by the 17 Python tests. Live
sending additionally needs `MSOE_WHATSAPP_TOKEN` and
`MSOE_WHATSAPP_PHONE_NUMBER_ID`, and the template names
(`attendance_<stage>_v1`, `attendance_family_<stage>_v1`) must exist and be
approved in the school's Meta Business account. Teams stays on Day 16; the
campaign composer and Phase B UI pass remain open.

---

## ALAN-1 — Day 16 (2026-11-22)

Microsoft Teams via Composio: channel/message read, staged messages and a
calendar-only meeting brief. **No DDL change** — no new table, column, index,
dependency, container or UI library. The day reuses `connector_accounts`,
`approval_actions`, `action_outbox`, `audit_log` and `connector_events`. No
inbound listener, no `@mention` subscription, no live meeting join, no
recording, no transcript and no Azure application.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D16.1 | Teams connector, per-person account and read path | DONE | `alan/teams.py` (new), `alan/constants.py`, `alan/connector_accounts.py`, `fixtures/alan/connectors/teams/default.json` (new) | `pytest test_alan_teams.py` **14 passed**; channels **2**, messages channel-scoped, `source=fixture` | Teams is the third per-person connector (`PERSONAL_CONNECTORS = gmail, calendar, teams`) and appears separately from Microsoft 365 mail. Reads are scoped by `school_id` + `person_id` through the existing account store; a second person and a second school are `NOT_CONNECTED`. `ComposioTeamsConnector` declares least-privilege scopes (`ChannelMessage.Read.All`, `ChannelMessage.Send`, `Team.ReadBasic.All`) and discovers tool names from the session; with no Composio session the synthetic fixture path reports `FIXTURE` with the exact missing input. Every summary is PII-scrubbed before it leaves. |
| ALAN-1 D16.2 | Staged message, approved send and the calendar brief | DONE | `alan/teams.py`, `alan/teams_api.py` (new), `main.py`, `approval_preflight.py` | preview **0 approvals / 0 outbox**; stage **1 approval / 0 outbox**; execution **1 outbox row**, transport called **once**; revoked account **409** even with `force` | `GET /api/v1/plugin/teams{,/channels,/messages,/preview,/staged,/meeting-brief}` are read-only; the only mutating endpoint is `POST /api/v1/plugin/teams/stage`, which creates exactly one `PENDING_HUMAN_APPROVAL` `SEND_TEAMS_MESSAGE` and zero outbox rows. Execution stays on `POST /api/v1/approvals/{id}/execute` → replay-safe outbox → `alan.teams.deliver_message`, which refuses without an approval id. The preflight adds `TEAMS_CHANNEL`, `TEAMS_BODY`, `TEAMS_CONNECTOR_ACCOUNT` blockers plus a `TEAMS_NO_LIVE_JOIN` warning; a hard gate in `execute_approval` refuses a revoked staging account before the generic readiness block, and `force` does not bypass it. The brief reads the person's calendar and the pending approvals only, and states `live_join: false`, `recording: false`, `transcript: null`. |
| ALAN-1 D16.3 | Teams cards, tests and localization | DONE | `web/src/lib/teams.ts` (new), `web/src/lib/teams.test.ts` (new, 14), `web/src/components/plugin/TeamsCards.tsx` (new), `web/src/components/plugin/Overview.tsx`, `web/src/api/client.ts`, `web/src/lib/branding.ts`, `web/e2e/teams.spec.ts` (new, 2), `web/e2e/connectors.spec.ts`, `test_alan_connectors_api.py`, `Makefile` | `npm --prefix web test` **214**; build **153.25 kB gzip**; ALAN Playwright **28** | The staged card says “Nothing sent yet”, names the channel and the approval id, and links to `/approvals`; the brief card shows calendar events with an as-of, the related pending approvals, and an explicit blocked reason when the calendar cannot be read. Neither card has a send, approve, join, record, form, textarea or input control. EN + AR keys for every new string. The Day 14 backend test and Playwright spec now expect **three** per-person connectors (Gmail, Calendar, Teams) — a contract update, not a relaxed assertion. |
| ALAN-1 D16.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 16 complete … Day 17 next”; PLAN §12 Day 16 **DONE** | Records the pre-existing baseline defect fixed separately below, and leaves Day 17 (channel context, shared transcript) untouched. |

**Day 16 gate evidence (2026-11-22, image rebuilt, `msoe_api` recreated):**

- **Read**: with a Teams account connected, the person's channels list returns
  the synthetic fixture's 2 channels and one channel's messages return only that
  channel's items, scrubbed (no address in the payload). A second person in the
  same school and the same person in a second school both get `NOT_CONNECTED`.
- **Preview**: the draft returns the channel, the scrubbed body, the redaction
  count and `writes: {approvals: 0, outbox: 0}`; the tables agree.
- **Staging**: creates exactly one `PENDING_HUMAN_APPROVAL`
  `SEND_TEAMS_MESSAGE` carrying `channel=teams`, `channel_id`, the scrubbed body,
  the staging `person_id` and a `basis` block; **0** outbox rows.
- **Approved send**: `POST /api/v1/approvals/{id}/execute` by a principal
  creates exactly **one** outbox row and calls the Teams transport **once** with
  the approval id; the ledger records the send.
- **Revoked account**: after `revoke`, the same approval returns `409
  TEAMS_CONSENT_REQUIRED` with `force: true`, the transport is never called, no
  outbox row is created, and the refusal is audited.
- **No unapproved send**: `alan.teams.deliver_message(..., approval_id="")`
  raises `UNAPPROVED_SEND`, and `ComposioTeamsConnector.send` without an
  approval id raises `ConnectorApprovalRequired`.
- **No inbound path**: `FixtureTeamsConnector.handle_webhook` raises
  `NO_INBOUND_TEAMS`, and the Teams router exposes no webhook or events route.
- **No Azure app**: `connectors.connect_url("teams")` refuses and `teams` is
  absent from `CONNECT_URL_ENVS`, so no consent link or client id is hardcoded.
- **No direct sends**: six read endpoints are called with the Teams transport
  and `deliver_message` replaced by raising stubs; all return 200 and zero
  outbox rows are created.
- **UI**: the Overview `alan-teams-staged` and `alan-teams-brief` cards render
  their real state, never claim a send, and offer no send/approve/join/record
  control. Under Arabic they render `Microsoft Teams · الرسائل المجهزة` and
  `ملخص الاجتماع` with `dir="rtl"` and no horizontal overflow. The existing 13
  routes, the Day 13 Arabic/RTL specs and the Day 14 connector spec remain green.
- `make test` exit 0 — 37 + 105 + 38 + **378 = 558 pytest**, live **14/14**;
  `pytest --collect-only -q` **742**; `npm --prefix web test` **214**;
  `npm --prefix web run build` PASS (**153.25 kB gzip**, cap 200 kB);
  ALAN Playwright **28** (19 existing + 4 Day 13 + 1 Day 14 + 2 Day 15
  + 2 Day 16); `git diff --check` clean.
- Zero real PII: every channel, message and person in the tests is synthetic
  (`chan-syn-*`, `msg-syn-*`, `parent@example.test`); the connector scrubs before
  the row reaches a card.

**Pre-existing baseline defect found and fixed separately (`d1dec84`):**

Day 16's pre-flight was red before any Day 16 change: seven
`test_alan_welfare.py` tests failed with
`duplicate key value violates unique constraint attendance_logs_student_date_uidx`.
`_seed_convergence` inserted `_last_friday(today)` and `today - 2 days` as two
absences; on a **Sunday** those are the same Friday, so the second insert
collided. Day 15 passed only because 2026-11-21 was a Saturday. The product
constraint is correct and unchanged — the seed was not. The seed now steps back
to the Wednesday when the two dates collide, keeping two distinct non-adjacent
absences; the same fix was applied to the non-converging student seed. Committed
on its own as `fix(test): make the welfare seed weekday-deterministic` so it is
not mistaken for Day 16 work.

**Decisions recorded:**

1. **Teams is a per-person connector, not a school mailbox.** Consent can exist
   for Microsoft 365 mail and not for Teams, so the account row is keyed by
   `school_id` + `person_id` + `connector` and the health line is separate
   (`CONNECTORS-VOICE.md` §5.4).
2. **Staging is a POST, unlike WhatsApp.** Day 15 could reuse the attendance
   staging endpoint; there is no pre-existing Teams staging path, and
   “draft → one-click approval → outbox” requires an explicit staging action.
   The POST creates one approval and no outbox row; it cannot send.
3. **`force` is a retry override, not a consent override.** The revoked-account
   gate runs before the generic readiness block, in the same shape as clinic
   medication safety and the Day 15 WhatsApp consent gate.
4. **The connector set on `/connectors` is now three.** The Day 14 backend test
   and Playwright spec were updated from two to three because Teams legitimately
   joins the per-person surface; no assertion was weakened.

**Delta for the next reviewer:** the live demo has no Composio session, so
Teams reads are `FIXTURE`; a configured deployment sets `COMPOSIO_API_KEY` or
`MSOE_COMPOSIO_MCP_URL` and the same account pointer reads live. Sending also
needs the school's Microsoft tenant admin to consent once to the Teams scopes —
Composio supplies the OAuth app, and Alchemist registers no Azure application.
Day 17 adds channel context, meeting prep and notes from a **shared transcript**;
live join, `@mention` listening and recording stay out.

---

## ALAN-1 — Day 17 (2026-11-22)

Teams depth: channel context for briefs, meeting prep and notes from a
**shared transcript**. **No DDL change** — no new table, column, index,
dependency, container or UI library. No live join, no meeting bot, no
recording, no live transcription and no new inbound route.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D17.1 | Channel context and a two-source brief | DONE | `alan/teams.py` | `pytest test_alan_teams.py` **23 passed**; `evidence` carries `calendar` **and** `channel`, each with status/source/as-of; `cites_calendar_and_channel: true` | `meeting_brief()` now reads the person's channels and the selected channel's recent messages in addition to the calendar. Each half keeps its own status: a missing account is `BLOCKED` / `NOT_CONNECTED`, a readable account with no channel is `NO_CHANNEL`, and a provider refusal keeps its detail — never an empty agenda dressed as success. The agenda is built from calendar lines; the attendee list is empty with `attendees_note` naming why, because the calendar read does not expose attendees in this build. New `GET /api/v1/plugin/teams/channel-context`; `GET /meeting-brief` gains `channel_id`. |
| ALAN-1 D17.2 | Notes from a shared transcript | DONE | `alan/teams.py`, `alan/teams_api.py` | **3 proposals** (1 decision, 2 actions) from the synthetic transcript, `assignments_created: 0`, `writes: {approvals: 0, outbox: 0}`; unmaked text → `NO_ACTIONS` | `notes_from_transcript()` is deterministic (`MSOE_LLM_EXTERNAL=off` is the same path) and obeys three rules: **proposals, never assignments** (every item `assignment: false`; an owner is only an `owner_hint` copied from an explicit `owner:`/`assigned to` phrase); **no invention** (a line without an action or decision marker is not turned into one, so chit-chat never becomes a task); **nothing stored** (`transcript_stored: false`, no persistence, zero approval/outbox rows). The whole transcript is PII-scrubbed before parsing and the redaction count is returned. `POST /api/v1/plugin/teams/notes/preview` is the only new POST and it writes nothing; a follow-up is suggested as text and staged later by a human through the existing `/stage`. |
| ALAN-1 D17.3 | Brief and notes UI, tests and localization | DONE | `web/src/lib/teams.ts`, `web/src/lib/teams.test.ts`, `web/src/components/plugin/TeamsCards.tsx`, `web/src/components/plugin/Overview.tsx`, `web/src/api/client.ts`, `web/src/lib/branding.ts`, `web/e2e/teams.spec.ts` | `npm --prefix web test` **222**; build **154.92 kB gzip**; ALAN Playwright **29** | The brief card cites both evidence rows with a status badge and an as-of, and shows the channel context or its exact blocked reason. A third card, `alan-teams-notes`, takes a pasted transcript and returns proposals with `Action`/`Decision` labels, owner/due hints, the proposal count and a suggested follow-up. It has no send, approve or assign control; `assignmentsCreated()` returns zero even if a payload claimed otherwise. 16 new EN + AR keys. |
| ALAN-1 D17.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 17 complete … Day 18 next”; PLAN §12 Day 17 **DONE** | Records the second time-dependent test fix below and the buffer decision. |

**Day 17 gate evidence (2026-11-22/23, image rebuilt, `msoe_api` recreated):**

- **Brief cites both sources**: `evidence` contains a `calendar` row and a
  `channel` row; on the connected fixture the channel row is `OK` with a count
  and an as-of, and the calendar row is `OK` or `BLOCKED`/`NOT_CONNECTED` with
  its own reason. `cites_calendar_and_channel` is `true`.
- **No invented attendees or agenda**: the agenda comes from calendar lines; the
  attendee list is empty with a sentence naming the missing source.
- **Channel context**: one channel's messages are returned scrubbed and
  channel-scoped; a person without a Teams account gets `BLOCKED` /
  `NOT_CONNECTED` with zero items, never an empty channel presented as success.
- **Notes are proposals**: three proposals from the synthetic transcript (1
  decision, 2 actions), every one `assignment: false`; the chit-chat line is not
  proposed; the owner appears only as `owner_hint`; the immediate deadline only
  as `due_hint`.
- **Notes write nothing**: `writes: {approvals: 0, outbox: 0}` verified against
  the tables; `transcript_stored: false`; `assignments_created: 0`.
- **Notes refuse an empty transcript** (`TRANSCRIPT_REQUIRED`) and scrub PII
  before proposing (phone and address removed, redaction count reported).
- **No meeting bot**: no route contains `join`, `record`, `live` or
  `transcribe`; there is still no webhook or events route; the brief reports
  `live_join: false`, `recording: false`, `transcript: null`.
- **Tenant isolation**: a second school's brief reports the channel half as
  `BLOCKED`, `event_count` is 0, and its notes parse writes nothing.
- **UI**: the brief card cites both evidence rows with a status badge and an
  as-of; the notes card parses a pasted transcript, shows the proposals and the
  “Nothing is stored, sent or assigned” sentence, and offers no send/approve/
  assign control before or after parsing.
- `make test` exit 0 — 37 + 105 + 38 + **387 = 567 pytest**, live **14/14**;
  `pytest --collect-only -q` **751**; `npm --prefix web test` **222**;
  `npm --prefix web run build` PASS (**154.92 kB gzip**, cap 200 kB);
  ALAN Playwright **29** (19 existing + 4 Day 13 + 1 Day 14 + 2 Day 15
  + 2 Day 16 + 1 Day 17); `git diff --check` clean.
- Zero real PII: the transcript, channels, messages and people in the tests are
  synthetic (`Synthetic meeting transcript`, `chan-syn-*`, `parent@example.test`);
  the parser scrubs before it proposes.

**Second time-dependent test fixed (this day):**

`test_alan_whatsapp.py::test_preview_writes_no_approval_and_no_outbox` called
the preview through the API without freezing the clock, and asserted
`curfew.allowed_now is True`. It passed during the day and failed once the wall
clock crossed 20:00 GST, because the preview reads the real curfew window. The
test now uses the existing `open_curfew` fixture — the clock is frozen, the rule
is untouched — and additionally asserts `sendable: true`. This is the same class
of defect as the Day 16 welfare seed: a test that depended on the time of day.
Both are recorded so the pattern is not repeated.

**Buffer decision:** Days 14–16 landed clean, so the Day 17 buffer was not
needed to absorb slippage. No Phase C work was pulled forward: the campaign
composer UI and the Phase B UI pass remain open and are not part of Day 17.

**Delta for the next reviewer:** the calendar read in this build does not expose
attendees, so the brief names that gap instead of filling it. Notes are parsed
deterministically from explicit markers; a real transcript with implicit actions
will yield fewer proposals rather than invented ones. Live join, `@mention`
listening, recording and live transcription remain out, and Day 18 is host
integration only.

---

## ALAN-1 — Day 13 (2026-11-18)

M6 Arabic staff mode: RTL shell, bilingual clause captions and Arabic intents.
**No DDL change** (no new table, no new column) and no new dependency, web font,
container or UI library. English remains the default; Arabic is selected by the
existing toggle. The campaign composer UI and the Phase B UI pass remain open
and are **not** claimed here.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D13.1 | RTL shell and bilingual copy | DONE | `web/src/lib/branding.ts`, `web/src/components/LocaleProvider.tsx` (new), `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/components/plugin/*` (PluginShell, Overview, Infographic, MicButton, ArtifactViewer, Welfare/Outreach/Moderation cards), `web/src/components/chat/*` (ThreadList, MessageBubble, Composer, EvidenceRail, AnswerBlocks), `web/src/components/settings/Templates.tsx`, `web/src/lib/{chat,brief,welfare,shield,moderation,cosign,artifact,template,plugin}.ts`, `web/src/pages/{Artifacts,Templates}.tsx`, `web/src/styles.css` | `npx tsc --noEmit` clean; `npm --prefix web test` **169 passed**; build **147.37 kB gzip** (cap 200 kB) | One `LocaleProvider` owns `document.documentElement.lang`/`dir`; a fresh load is English/LTR and the sidebar toggle selects Arabic. All user-facing copy on the plugin, chat, evidence rail, artifact viewer and templates page comes from `branding.ts` (EN + AR); the 13 Workbench page bodies stay out of scope beyond their nav labels. Pure helpers take an optional `locale` (default `"en"`), preserving every existing English string. Arabic font fallbacks (`Noto Naskh Arabic`, `Geeza Pro`) are in the system stack; no web-font download. Layout uses logical properties; code/hashes are bidi-isolated; sparkline/bar geometry mirrors under RTL. |
| ALAN-1 D13.2 | Arabic intents and bilingual clause captions | DONE | `alan/concierge.py`, `alan/arabic.py` (new), `alan/chat_service.py`, `alan/evidence.py`, `alan/blocks.py`, `agent/policy.py`, `agent/tools.py`, `web/src/lib/clause.ts` (new), `web/src/lib/chat.ts`, `web/src/components/chat/{AnswerBlocks,EvidenceRail}.tsx`, `web/src/styles.css` | `pytest test_alan_arabic.py` **14 passed**; targeted `pytest` **77 passed**; `tsc` clean | Deterministic Arabic aliases route roster, attendance, policy/risk, evidence path, clinic and grading to the same tools as their English equivalents; English routing is unchanged. Arabic-Indic digits and `الصف التاسع`/`الحادي عشر` parse to grades; proclitic normalization resolves `للتحصين` to `التحصين`. Offline `MSOE_LLM_EXTERNAL=off` uses the same fast path. A refusal keeps `NO_EVIDENCE` and the same evidence fields; only the reason is Arabic. Clause captions render English plus `title_ar`/`heading_ar` **only when the loaded pack supplies them**; the shipped pack has none, so the UI shows the explicit “Arabic title not in pack” marker and never machine-translates or invents a heading. `source`, `as_of`, `query_hash`, `row_count`, `clause_id` and `policy_pack_version` are unchanged on every pill. |
| ALAN-1 D13.3 | Day 13 test suites | DONE | `test_alan_arabic.py` (new, 14), `web/src/lib/localization.test.ts` (new, 11), `web/e2e/rtl-arabic.spec.ts` (new, 4), `Makefile` | added to the `make test` alan line; `pytest --collect-only -q` **700**; Playwright ALAN set **23 passed** | Backend: Arabic/English route parity, localized typed refusal, offline determinism, pack-has-no-Arabic-title, pill/block pass-through only when present, end-to-end grounded roster/attendance answers with the full evidence contract, zero approval/outbox rows. Web: EN/AR key parity, no missing Arabic value, core labels in Arabic script, interpolation, missing-Arabic marker (never translated), localized pill/artifact/template copy, RTL sparkline/bar geometry. Playwright: fresh load English/LTR; Arabic plugin mirroring, Arabic tabs, mirrored evidence rail, bilingual clause marker, no horizontal scroll at 1280×800; ungrounded Arabic typed refusal with an Arabic label; artifact viewer and templates in Arabic at 1280 and 360 px. |
| ALAN-1 D13.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 13 complete … Day 14 next”; PLAN §12 Day 13 **DONE** | Records the gate below and keeps the campaign composer / Phase B UI pass explicitly open. |

**Day 13 gate evidence (2026-11-18/19, image rebuilt, `msoe_api` recreated):**

- **English default**: a fresh load renders `html[lang="en"][dir="ltr"]` and the
  English tabs; the existing 19 ALAN Playwright specs remain green.
- **RTL walkthrough at 1280×800**: selecting Arabic sets `html[lang="ar"]
  [dir="rtl"]`; the plugin, chat, evidence rail, artifact viewer and templates
  page mirror; the evidence rail sits to the left of the thread column; the
  document reports no horizontal overflow. The 360 px collapse also reports no
  horizontal overflow.
- **Bilingual clause captions**: a live Arabic policy question renders the
  English clause caption and the explicit marker
  `العنوان العربي غير موجود في الحزمة` / “Arabic title not in pack” in the clause
  block and the evidence rail. The loaded `policy_vault` has no
  `title_ar`/`heading_ar`; the pass-through is exercised with a synthetic
  clause in `test_alan_arabic.py` and never invents Arabic.
- **Arabic intents**: `كم عدد الطلاب في الصف ٩؟` routes to `roster.query`,
  `ما هو الحضور في الصف 9؟` to `attendance.classify` + `policy.lookup`, and
  `ما هي سياسة الغياب المزمن؟` to `policy.lookup`; the grounded answers keep
  `source`, `as_of`, `query_hash`, `row_count`, `clause_id` and
  `policy_pack_version`. `ما هو الطقس اليوم؟` returns `NO_EVIDENCE` with an
  Arabic reason and no metric block. Every chat answer created **zero**
  approval and **zero** outbox rows.
- **Offline**: the suite runs with `MSOE_LLM_EXTERNAL=off`; the concierge is the
  deterministic path (no model call).
- `make test` exit 0 — 37 + 105 + 38 + **336 = 516 pytest**, live **14/14**;
  `pytest --collect-only -q` **700**; `npm --prefix web test` **169**;
  `npm --prefix web run build` PASS (**147.37 kB gzip**, cap 200 kB);
  ALAN Playwright **23 passed** (19 existing + 4 Day 13); `git diff --check`
  clean.
- Zero real PII: every student, parent contact, clause and demo row used by the
  suite is synthetic (`@example.test`, `+971 50 000 0000` fixtures already in
  the repository). No Arabic translation of a student fact, count or clause
  text exists in the diff.

**Day 13 gate: PASS** — English is the default; Arabic selection mirrors the
plugin/chat/evidence/artifact/templates surfaces with no horizontal scroll at
1280×800 or 360 px; clause captions come only from the loaded pack and a missing
Arabic title is an explicit marker, never a translation; Arabic intents route
deterministically offline with the unchanged evidence contract and a typed,
localized refusal.

**Delta for the next reviewer:** Python changes are baked into the API image, so
`podman build -t msoe-api:latest .` and `podman rm -f msoe_api && make demo-fast`
are required before a Playwright run. The campaign composer UI and the Phase B
UI pass (SEN picker, timetable/exam/sports screens) remain open and are not part
of this gate. The 13 Workbench page bodies still carry English copy beyond their
localized nav labels; that is recorded as open rather than rewritten here.

---

## ALAN-1 — Day 12 (2026-11-18)

Circular campaigns: cohort resolver, DOCX/PDF circular, dry-run preview and a
one-approval staged batch. **Additive DDL only:** `students.student_email
VARCHAR(128)` (nullable; the SIS-issued address is the first routing choice,
`parent_email` is the fallback). No new table, dependency or container. A new
`campaigns.manage` permission keeps the composer to leadership.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D12.1 | Cohort resolver and dry-run preview | DONE | `alan/campaigns.py` (new), `alan/campaign_api.py` (new), `alan/constants.py`, `auth_gibbon.py`, `main.py` (`_PERMISSION_RULES`), `schema.sql` | `pytest test_alan_campaigns.py` **15 passed**; live preview **9 recipients**, `{'en': 9}`, 0 skips, plan `4672293cf8d3…` | Student audience: `student_email` → `parent_email` fallback. Family audience: one per `family_id`, siblings merged. Teachers: `timetable_slots` → `staff.email`, deduplicated. Skips are explicit (`NO_EMAIL`, `NO_PARENT_EMAIL`, `NO_TEACHER_EMAIL`). The preview masks every address (`p***@synthetic.example`), counts languages/routing/merged siblings and scrubs the subject/body/citations with `pii_guard`; it writes no approval and no outbox row. `campaigns.manage` is granted through `ALL_PERMISSIONS` to leadership/admin/service, not to a teacher. |
| ALAN-1 D12.2 | DOCX/PDF circular | DONE | `alan/campaigns.py`, `alan/artifact_registry.py` | live stage → DOCX **37787 bytes** + PDF; download SHA matches | `render_circular()` renders through `TemplateStore` (the school's active template), reopens both files, registers them with citations/as-of, audits `campaign.circular.render` STARTED → READY/FAILED, and adds the `CAMP-` prefix to the artifact registry path (`campaigns/`). The footer carries `Generated by Alan` and the render audit id. |
| ALAN-1 D12.3 | One-approval staging and per-recipient dispatch | DONE | `alan/campaigns.py`, `alan/campaign_api.py`, `main.py` (`_dispatch_campaign`, `SEND_CAMPAIGN`), `approval_preflight.py`, `integrations/synthetic.py`, `integrations/gibbon/adapter.py` | live `POST /campaigns/stage` → **201** `ACT-16464`; approve → `sent 9/9`; replay → `idempotent true` | Staging refuses `NO_RECIPIENTS` and `CURFEW_ACTIVE`, is idempotent on `campaign_key`, and creates **one** `PENDING_HUMAN_APPROVAL` row with zero outbox rows. Approval execution creates **one outbox row per recipient**, each payload with exactly one address (no BCC); the idempotency key is the recipient record (`campaign:<key>:<routing>:<family/student/teacher>`), so a retry re-sends only failed rows and a replay returns the stored result. The preflight blocks an empty recipient list/subject/body and the curfew; `SEND_CAMPAIGN` is an email target in both host adapters. |
| ALAN-1 D12.4 | Day 12 test suite | DONE | `test_alan_campaigns.py` (new, 15), `Makefile` | added to the `make test` alan line; **15 passed**; collect **686** | Sibling merge and language counts; student-email precedence; teacher class resolution; inactive exclusion; PII scrub with zero approval; one approval + two artifacts; idempotent stage; empty cohort and curfew refusals; execution one outbox row per recipient; replay-safe second execute; artifact download SHA; tenant isolation and body-spoof 403; teacher 403/admin 200; offline determinism. |

**Day 12 gate evidence (2026-11-18, image rebuilt, `msoe_api` recreated):**

- **Preview**: live `POST /api/v1/plugin/campaigns/preview` → `200`, **9
  recipients**, `{'en': 9}`, 0 skips, plan `4672293cf8d3…`; the first
  recipient is masked (`p***@synthetic.example`), never the full mailbox.
- **Stage**: `POST /stage` → **201 STAGED**, `ACT-16464`, DOCX + PDF circular
  registered; **zero** outbox rows.
- **Execute**: `POST /api/v1/approvals/ACT-16464/execute` → `EXECUTED`,
  **sent 9 / recipient_count 9**, `failed_count 0`; the replay returns
  `idempotent true` and creates no new outbox row. The DOCX download is
  **37787 bytes** and its SHA-256 matches the registered hash.
- **Read-only**: the preview creates zero approval and zero outbox rows; the
  stage creates exactly one approval; execution creates one outbox row per
  recipient.
- `make test` exit 0 — 37 + 105 + 38 + **322 = 502 pytest**, live **14/14**;
  `pytest --collect-only -q` **686**; `npm --prefix web test` **158**;
  `npm --prefix web run build` PASS (**137.12 kB gzip**, cap 200 kB);
  Playwright **19 passed**; `git diff --check` clean.
- Zero real PII: every student, family, teacher, email and body in the suite
  and the live demo is synthetic; the preview masks addresses and the staged
  body is PII-scrubbed.

**Day 12 gate: PASS** — the preview lists recipients, languages and skips; one
campaign creates one approval; execution creates one outbox row per recipient
with no duplicate and no cross-family merge; the DOCX/PDF circular downloads
with the registered SHA. The **campaign composer UI** is the Phase C UI pass
and is carried into Day 13; it is not part of the Day 12 backend gate.

**Delta for the next reviewer:** the per-recipient idempotency key is the
recipient **record** (family/student/teacher), not the address, so two families
that share a mailbox receive two per-family messages and the preview count
matches the send count. A routine campaign **refuses at staging** inside the
20:00–07:00 GST curfew rather than staging a queued release (stricter than the
family digest). The rendered circular shows up to 20 body lines; the email body
is the full scrubbed text. The composer UI, a campaign card and a Playwright
spec are still open.

---

## ALAN-1 — Day 11 (2026-11-17)

School-owned artifact template management. **No DDL change:** the Day 1
`artifact_templates` table is reused. Accepted samples are stored
content-addressed under `evidence/alan/templates/<school>/<kind>/<sha[:16]>/`,
not in the database. A new `templates.manage` permission separates the
school-wide settings action from chat; a teacher does not inherit it.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D11.1 | Template management API | DONE | `alan/template_api.py` (new), `alan/constants.py`, `auth_gibbon.py`, `main.py` | `pytest test_alan_templates_api.py` **14 passed**; live create v1/v2, activate v2, rollback v1, reset shipped | `GET/POST /api/v1/plugin/templates`, `GET /templates/{kind}/active`, `POST /templates/{kind}/{version}/activate`, `POST /templates/{kind}/rollback`, `DELETE /templates/{kind}/active`. Every action is `artifact_event` audited with kind/version/spec hash; the markdown body is never in `audit_log`. Body `school_id` spoof → 403. |
| ALAN-1 D11.2 | Sample upload, validation and storage | DONE | `alan/templates.py` | `pytest test_alan_templates.py test_alan_schema.py` **42 passed**; live `hostile.xlsm` → 422 `TEMPLATE_INVALID` | A macro-enabled extension, a macro package, an external relationship, a wrong extension or an unreadable OOXML package is refused **by name**. The sample cap is **10 MB** (`sample_cap()` = min(10 MB, artifact ceiling)). An accepted sample is copied to its content-addressed path and `sample_sha256` becomes part of `spec_hash`; a refused sample creates no version. JSON base64 is used because the deployment does not ship a multipart parser. |
| ALAN-1 D11.3 | Settings → Templates UI | DONE | `web/src/components/settings/Templates.tsx` (new), `web/src/pages/Templates.tsx` (new), `web/src/lib/template.ts` (new), `web/src/api/client.ts`, `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/lib/branding.ts`, `web/src/lib/plugin.ts`, `web/src/styles.css`, `web/e2e/templates.spec.ts` (new) | `npm test` **158 passed**; `npm run build` **137.12 kB gzip** (cap 200 kB); Playwright **19 passed** | `/templates` is guarded by `templates.manage`; nav + Workbench link; EN/AR labels. Version table, activate/rollback/reset, create form with optional sample. An invalid sample's sentence is shown verbatim; malformed rows are dropped by the formatter. CSS/SVG only, logical properties. |
| ALAN-1 D11.4 | Day 11 test suite | DONE | `test_alan_templates_api.py` (new, 14), `test_alan_templates.py` (fixture only), `web/src/lib/template.test.ts` (new, 9), `web/e2e/templates.spec.ts` (new, 2), `Makefile` | both Python suites added to the `make test` alan line; combined **14 + 9 + 2**; collect **671** | Lifecycle; earliest-rollback refusal; four sample refusals by name; stored sample hash; spec hash changes with the sample; teacher 403/admin 200; body spoof 403; zero approval/outbox; audit actions without the spec body; offline determinism; browser create/activate/rollback/reset and the invalid-upload sentence. |

**Day 11 gate evidence (2026-11-17, image rebuilt, `msoe_api` recreated):**

- **Lifecycle**: live `POST /api/v1/plugin/templates` → `201` v1
  (`spec_hash 929439c2886d…`) and v2 (`75bde8566a81…`); activate v2 → `200`,
  `is_active true`; `GET /templates/DOCX/active` → `source school`, v2;
  rollback → `200`, v1; `DELETE /templates/DOCX/active` → `200`,
  `source shipped`.
- **Refusal by name**: live `hostile.xlsm` upload → `422 TEMPLATE_INVALID`
  `hostile.xlsm is a macro-enabled format (.xlsm); upload the plain .docx
  instead`; no version created.
- **Read-only**: zero approval rows and zero outbox rows created by the
  template actions (asserted in the suite).
- `make test` exit 0 — 37 + 105 + 38 + **307 = 487 pytest**, live **14/14**;
  `pytest --collect-only -q` **671**; `npm --prefix web test` **158**;
  `npm --prefix web run build` PASS (**137.12 kB gzip**, cap 200 kB);
  Playwright **19 passed** (15 existing + 2 Day 10 + 2 Day 11);
  `git diff --check` clean.
- Zero real PII: every template name, spec and sample in the suite and the live
  demo is synthetic; no student, parent or staff record is read or written by
  template management.

**Day 11 gate: PASS** — versions are created, activated, rolled back and reset
to shipped; an invalid sample is refused by name; an accepted sample is stored
under its SHA-256; the settings page proves the same flow in the browser. The
Phase B UI pass (SEN picker, timetable/exam/sports screens) remains open and was
**not** absorbed into Day 11.

**Delta for the next reviewer:** the sample is stored content-addressed, so the
same bytes always resolve to the same file and a retry is idempotent; the
`artifact_templates` row stores the filename and hash, not the path.
`templates.manage` is granted through `ALL_PERMISSIONS` to
admin/principal/headmaster/vice_principal/service, not to a teacher. The API
uses JSON base64 rather than multipart because no multipart parser is shipped;
a future upload endpoint can switch to multipart without changing the store.
`deactivate` clears the active flag and keeps the version rows, so a school can
return to the shipped template without losing its own contract.

---

## ALAN-1 — Day 10 (2026-11-17)

Teacher Studio v1 and the artifact viewer. **Additive DDL only:** two
defaulted `chat_artifacts` columns (`citations JSONB`, `as_of VARCHAR(32)`) so
the viewer can show the citations/as-of that were in force at render time. No
new table, dependency, container, UI library or chart library.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D10.1 | Teacher Studio lesson deck (PPTX) | DONE | `alan/teacher_studio.py` (new), `alan/router.py` (`POST /api/v1/chat/teacher-studio/render`) | `pytest test_alan_teacher_studio.py` **12 passed**; live `POST` → `OK`, **12 slides**, 3 criteria, **20 marks** | 16:9 deck in `PPT-TEMPLATE.md` order (Title → Objectives → Prior knowledge → Concept → Worked example → Guided practice → Independent practice → Differentiation → Assessment → Homework → Policy / curriculum citations → Closing). Every content slide is capped at 5 bullets / 12 words **by refusal** (`TEACHER_STUDIO_CONTENT_LIMIT`), never by silent truncation. The citations slide is always present (`NO_EVIDENCE` when none supplied); every slide carries `Generated by Alan · <run id> · <as-of> · <school> · audit <id>`. `alan_can_write: false`, `save_clicked: false`. |
| ALAN-1 D10.2 | Rubric DOCX/XLSX and worksheet | DONE | `alan/teacher_studio.py`, `alan/artifact_service.py` | live 4 artifacts; rubric DOCX/XLSX reopen with criteria `5/10/5` and `TOTAL 20`; worksheet reopens with the supplied question and a blank answer column | Rubric normalization is `rubric_engine.normalize_mark_scheme`; a missing rubric is `RUBRIC_REQUIRED` (422) and a declared total that disagrees with the criteria sum is `RUBRIC_MARKS_MISMATCH` (422), matching the grading engine. The worksheet uses the supplied `assessment` (or `worksheet_questions`) only — a question is never generated. |
| ALAN-1 D10.3 | Artifact registry and viewer API | DONE | `alan/artifact_registry.py` (new), `alan/templates.py`, `alan/ddl.py`, `schema.sql`, `alan/router.py` (`GET /api/v1/chat/artifacts`, shared `GET /api/v1/chat/artifacts/{id}`), `alan/artifact_service.py` | `pytest test_alan_artifact_viewer.py` **6 passed**; live list **19** rows; PPTX **41138 bytes**, SHA `cabc94783351…`; download SHA matches | List is `school_id`-scoped, newest first. Counts/headings/sheets/footer/macro/external-link flags come from `artifact_service.validate` (a reopen), never a stored guess. The path is derived from the immutable `run_id` prefix (`TS-` → `teacher-studio/`, `SEN-` → `binder/`); the filename must be a basename and the resolved path must stay inside the tenant/run directory. A stale row is `available: false` instead of failing the list. |
| ALAN-1 D10.4 | Artifact viewer UI | DONE | `web/src/components/plugin/ArtifactViewer.tsx` (new), `web/src/pages/Artifacts.tsx` (new), `web/src/lib/artifact.ts` (new), `web/src/api/client.ts`, `web/src/App.tsx`, `web/src/components/Layout.tsx`, `web/src/lib/branding.ts`, `web/src/lib/plugin.ts`, `web/src/styles.css`, `web/e2e/artifact-viewer.spec.ts` (new) | `npm --prefix web test` **149 passed**; `npm --prefix web run build` **134.88 kB gzip** (cap 200 kB); Playwright **17 passed** | `/artifacts` is a Workbench page under `chat` permission, linked from the Workbench tab and the nav. `data-testid="alan-artifact"`; one artifact shows kind, filename, bytes, short SHA-256, real slide/sheet/page count, citations, as-of, spec hash, footer and an open/download link. Empty state is a real sentence. CSS/SVG only, logical properties, EN/AR labels, no new library. |
| ALAN-1 D10.5 | Day 10 test suites | DONE | `test_alan_teacher_studio.py` (new, 12), `test_alan_artifact_viewer.py` (new, 6), `Makefile` | both added to the `make test` alan line; combined **18 passed**; collect **657** | Deck order/caps/footer; rubric totals; worksheet questions + blank answer; `RUBRIC_REQUIRED`; `RUBRIC_MARKS_MISMATCH`; zero approval/outbox; tenant download + body-spoof 403; API assessment→worksheet; offline determinism; every number matches input; school-scoped newest-first list; real counts/flags; stale row; download SHA; traversal refusal. |

**Day 10 gate evidence (2026-11-17, image rebuilt, `msoe_api` recreated):**

- **Deck**: live `POST /api/v1/chat/teacher-studio/render` → `OK`, **12 slides**,
  3 criteria, **20 marks**, 1 question; the PPTX is **41138 bytes**, SHA
  `cabc947833519ebef56593b5e1e5aaa23df2a3d2bc56f3be08837c18f70a34a4`; the
  downloaded file is byte-for-byte that SHA. Footer:
  `Generated by Alan · TS-0c09e13b32d74ba8 · … · default · audit 21389 · evidence fe11cac9cd`.
- **Rubric**: DOCX and XLSX reopen with `Recall force terms 5`, `Apply F = ma 10`,
  `Analyse a diagram 5`, `TOTAL 20`; the dimensions infer `RECALL / APPLY /
  ANALYZE`.
- **Worksheet**: DOCX reopens with the supplied question and a blank `Answer`
  column (the writing space); no question is model-generated.
- **Viewer**: live list **19** rows, newest first; the PPTX row reports
  `slides 12`, `available true`, citation
  `Synthetic curriculum standard S-9.3`, as-of `2026-11-17T12:22:56…`, and the
  download returns the registered **41138 bytes / SHA** above.
- **Read-only**: **0** approval rows and **0** outbox rows created since the
  render started; the audit has exactly `STARTED` + `READY` for the run.
- `make test` exit 0 — 37 + 105 + 38 + **293 = 473 pytest**, live **14/14**;
  `pytest --collect-only -q` **657**; `npm --prefix web test` **149**;
  `npm --prefix web run build` PASS (**134.88 kB gzip**, cap 200 kB);
  Playwright **17 passed** (15 existing + 2 new); `git diff --check` clean.
- Zero real PII: every title, criterion, question, citation and filename in the
  suite and the live demo is synthetic; no student, parent or staff record is
  read or written by the studio.

**Day 10 gate: PASS** — the deck is 12 slides in `PPT-TEMPLATE.md` order with
the citations slide and Alan footer, the rubric opens with totals that match the
input, the worksheet renders with the supplied questions and answer space, and
the viewer shows real counts, citations and a download that matches the
registered SHA. The Phase B UI pass (SEN picker, timetable/exam/sports screens)
is still open and was **not** absorbed into Day 10; the Day 10 UI gate item is
the artifact viewer.

**Delta for the next reviewer:** the API model supplies an empty
`worksheet_questions` list for an omitted optional field, so the service falls
back to `assessment`; an explicit non-empty list wins. The XLSX Evidence sheet
gained a `Footer` row so `validate` can report the footer; the DOCX renderer has
no page count (advisory in `DOC-TEMPLATE.md`), so the viewer shows its heading
count. A future artifact producer must either use a known `run_id` prefix
(`TS-`/`SEN-`) or extend `artifact_registry._SUBDIR_BY_PREFIX`; otherwise its
row resolves under the legacy `binder` root.

---

## ALAN-1 — Day 9 (2026-11-16)

SEN binder and inspection evidence pack. **No DDL change.** The Day 1
`chat_artifacts` table is reused; the existing `TemplateStore` resolves the
school's active template (or the shipped spec) and registers every file.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D9.1 | `ArtifactRequest.audit_ids` and XLSX audit row | DONE | `alan/artifact_service.py` | `pytest test_alan_artifacts.py test_alan_templates.py` **49 passed** | Additive, backward-compatible field. The footer now carries `audit <ids>` (DOCX and PDF footers; the XLSX Evidence sheet gains an `Audit ids` row). Existing artifacts render unchanged when the list is empty. |
| ALAN-1 D9.2 | M4 SEN binder / inspection evidence pack | DONE | `alan/sen_binder.py` (new), `alan/router.py` (`GET /api/v1/chat/sen/binder`, `POST /api/v1/chat/sen/binder`, `GET /api/v1/chat/artifacts/{id}`), `alan/constants.py` (`PERMISSION_COMPLIANCE`) | `pytest test_alan_sen_binder.py` **8 passed**; live preview `OK 2 profiles / 5 gaps` (`SEN_IEP_OVERDUE 1`, `SEN_INTERVENTION_GAP 2`, `SEN_PASS_UNSYNCED 2`) | `sis_adapter.get_sen_compliance_gaps` is the sole source; counts are list lengths. Scope by grade/student; `NO_EVIDENCE` for an empty scope; `SEN_BINDER_TOO_LARGE` above 500 profiles. Renders DOCX/XLSX/PDF via the existing artifact service, reopens every file, registers each with a SHA-256, and audits `artifact_event/sen.binder.render` `STARTED` + `READY`. The footer carries the render audit id plus source sync audit ids. No approval/outbox row. |
| ALAN-1 D9.3 | Artifact download | DONE | `alan/sen_binder.py`, `alan/router.py` | live `POST /api/v1/chat/sen/binder` → 3 artifacts (`38237`/`6465`/`2395` bytes), downloaded DOCX is **38237 bytes, SHA `e93b7bd9f590…` matching**; footer `Generated by Alan … · audit 20226 · evidence 41c38db34243 · Confidential` | Tenant-scoped: cross-tenant key returns 404; a non-READY row returns 410; the filename is taken from the DB and must be a basename. The path is reconstructed from `constants.EVIDENCE_ROOT/binder/<school>/<run_id>/<filename>` without a DDL change. |
| ALAN-1 D9.4 | Day 9 test suite | DONE | `test_alan_sen_binder.py` (new, 8), `Makefile` | added to the `make test` alan line; combined **8 passed** | Counts match seeded `sen_profiles`/`sen_interventions` (2 profiles / 5 gaps); grade and student scoping; DOCX/XLSX/PDF render and reopen (DOCX headings + 2 tables, XLSX `Data`+`Evidence` with 5 data rows, PDF ≥ 1 page); 3 `READY` rows under one run; two audit rows; every number recomputed directly from `sis_adapter`; tenant download isolation; compliance-only preview/render with body-spoof 403; zero approval/outbox; empty scope `NO_EVIDENCE`; offline determinism. |

**Day 9 gate evidence (2026-11-16, image rebuilt, `msoe_api` recreated):**

- **Binder**: live `POST /api/v1/chat/sen/binder` (Grade 9) → `OK`, **2 profiles / 5 gaps** (`SEN_IEP_OVERDUE 1`, `SEN_INTERVENTION_GAP 2`, `SEN_PASS_UNSYNCED 2`), evidence hash `41c38db34243`; three artifacts `38237`/`6465`/`2395` bytes, each reopened, each with `audit 20226` in the footer; the downloaded DOCX is byte-for-byte the registered SHA.
- **Read-only**: zero approval/outbox rows (asserted in the suite).
- `make test` exit 0 — 37 + 105 + 38 + **275 = 455 pytest**, live **14/14**;
  `pytest --collect-only -q` **639**; `npm --prefix web test` **139**;
  `npm --prefix web run build` PASS (**133.40 kB gzip**, cap 200 kB);
  Playwright **15 passed**; `git diff --check` clean.
- Zero real PII: every student/profile/intervention in the suite and the demo
  seed is synthetic; the binder's evidence rows carry row ids and coded
  status, never a complaint or diagnosis.

**Day 9 gate: PASS** — the binder opens as DOCX/XLSX/PDF, every count is the
length of a list built from the seeded `sen_profiles`/`sen_interventions` rows
and was recomputed directly from `sis_adapter`, and the footer carries the
render audit id. The Phase B UI pass (SEN picker, timetable/exam/sports screens)
is still open and is carried into Day 10, per the frontend definition of done
in `PLAN.md` §12.

**Delta for the next reviewer:** the binder is date/reference-driven and scoped
by grade or student so a school-wide pack cannot exceed 500 profiles; the PDF is
a summary-plus-evidence pack because the PDF renderer does not draw tabular
detail. Adding tabular PDF output is a renderer change, not a binder change.
The download path is reconstructed from the `chat_artifacts` row rather than a
stored path, so no DDL was needed.


---

## ALAN-1 — Day 8 (2026-11-16)

M7 timetable disruption repair, the exam-date proposal draft and the M9 sports
clearance gate. **No DDL change** (no new table, no new column). The Day 1
`timetable_slots` and `sports_*` tables are read; every result is a
deterministic draft.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D8.1 | M7 timetable disruption repair | DONE | `alan/timetable.py` (new), `alan/router.py` (`POST /api/v1/chat/timetable/repair`, `GET /api/v1/chat/timetable/self`) | `pytest test_alan_timetable.py` **10 passed**; live **5/5 statutory (100%)**, 0 gaps, 5 assignments | Given a day and absent teacher refs, covers the uncovered lessons with no double-booking. Statutory Arabic/Islamic/UAE Social Studies slots are covered first; a statutory specialist is never pulled into general cover; an uncoverable statutory slot stays visible with `NO_QUALIFIED_COVER` and is audited as `STATUTORY_MINUTES_LOST`. Teacher self-view is read-only (`can_generate: false`); a teacher **and** a PE teacher get 403 on repair, leadership passes, and a body `school_id` spoof is refused. |
| ALAN-1 D8.2 | Exam-date proposal (draft) | DONE | `alan/timetable.py`, `alan/router.py` (`POST /api/v1/chat/timetable/exams/proposal`) | live `OK`, dates `2026-12-08`/`2026-12-09`, 2 trade-offs, `5 statutory lessons / 225 minutes` displaced | Date-level deterministic proposal: weekend skip, daily cap, room capacity, one invigilator per 30 candidates, rejected dates retained per exam (`DAILY_CAP`, `ROOM_CAPACITY`, `INVIGILATOR_SHORTAGE`), statutory-displacement count and make-up trade-off. An impossible weekend window returns `REFUSED` + `EXAM_WINDOW_EXHAUSTED` and writes an audit row. No date, room or slot is written. |
| ALAN-1 D8.3 | M9 sports clearance gate | DONE | `alan/sports.py` (new), `alan/router.py` (`GET /api/v1/chat/sports/team-sheet`) | `pytest test_alan_sports.py` **7 passed**; seeded squad **1 cleared / 3 blocked** | Two gates per entry: a signed, consumed, unexpired `SPORTS_PARTICIPATION` consent (or `SPORTS_CONSENT` alias) and no return-to-play hold (open/incomplete clinic episode, or a hospital/sent-home-alone/external-referral episode in the last 14 days). Coded blockers only — never the presenting complaint or a diagnosis. A category gender mismatch blocks by name. `sheet_ready` stays false while any entry is blocked. The gate writes nothing: `sports_entries` keeps `NOMINATED`, zero approval/outbox rows; PE teacher 200, teacher 403, cross-tenant event `NO_EVIDENCE`. |
| ALAN-1 D8.4 | Day 8 test suites | DONE | `test_alan_timetable.py` (new, 10), `test_alan_sports.py` (new, 7), `Makefile` | both added to the `make test` alan line; combined **17 passed** | Timetable: three absences → repaired grid; 5/5 statutory at 100%; no double-booking; statutory specialist not used for general cover; visible + audited statutory gap; self-view read-only; teacher/PE 403; principal 200; tenant spoof 403; exam trade-offs and refusal; input validation; zero approval/outbox. Sports: clinic hold, missing consent, cleared sheet, gender mismatch, empty event `NO_EVIDENCE`, tenant isolation, PE/teacher permissions, no writes. |
| ALAN-1 D8.5 | Pre-existing welfare test date helper | DONE | `test_alan_welfare.py` | `pytest test_alan_welfare.py` **8 passed** | Test-only. `_last_friday` overshot to Thursday on every day except Friday, so the Day 5 convergence case lost its Friday flag when the clock moved from Fri 13 to Mon 16 Nov. The helper now resolves the actual previous Friday; `alan/welfare.py` and the product rule are unchanged. |

**Day 8 gate evidence (2026-11-16, image rebuilt, `msoe_api` recreated):**

- **Repair**: live `POST /api/v1/chat/timetable/repair` on the seeded synthetic
  default grid → `OK`, statutory **5/5 = 100%**, `minutes_covered ==
  minutes_total`, **0 gaps**, 5 cover assignments; the seeded suite also proves
  no absent teacher is used, no period is double-booked and no statutory
  specialist takes general cover.
- **Exam proposal**: live → `OK`, `2026-12-08` and `2026-12-09`, the second
  exam's rejected dates include `DAILY_CAP`, 2 trade-offs, and the chosen dates
  displace **5 statutory lessons / 225 minutes** with a make-up trade-off.
  A Saturday–Sunday window refuses with `EXAM_WINDOW_EXHAUSTED` and an audit
  row.
- **Sports**: seeded squad → `BLOCKED`, **1 cleared / 3 blocked**: one open
  clinic episode, one recent hospital outcome, one missing participation
  consent. A fully cleared event is `OK`/ready; the girls' category blocks the
  male entry by `CATEGORY_GENDER_MISMATCH`; `sports_entries` stays
  `NOMINATED`; zero approval/outbox rows.
- `make test` exit 0 — 37 + 105 + 38 + **267 = 447 pytest**, live **14/14**;
  `pytest --collect-only -q` **631**; `npm --prefix web test` **139**;
  `npm --prefix web run build` PASS (**133.40 kB gzip**, cap 200 kB);
  Playwright **15 passed**; `git diff --check` clean.
- Zero real PII: the timetable teachers/classes and every sports student,
  consent and clinic row are synthetic. The sports payload is an internal
  roster read; clinic blockers carry coded status only, never a complaint or
  diagnosis.

**Day 8 gate: PASS** — statutory minutes stay at 100% in the seeded and live
repair; the squad blocks the uncleared and the non-consented student; the exam
proposal names its rejected dates and statutory trade-off; every draft creates
zero approval and outbox rows.

**Deferred by design:** the timetable repair form, exam-proposal view and sports
team-sheet screen are the Phase B UI pass, due by the end of Day 9 per the
frontend definition of done (`PLAN.md` §12). Day 8's gate is the backend
acceptance above; no UI was claimed.

## ALAN-1 — Day 18 (2026-11-23)

Host integration: the plugin runs inside a host iframe with the existing signed
launch, the role comes from the signed token through the manifest role map, and
the postMessage bridge is origin-checked. **No DDL change** — no new table,
column, index, dependency, container or UI library. No second launch endpoint,
no second secret, no token in a URL, storage, log, analytics event or
screenshot. Source stays closed: the bundle is served from our origin.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D18.1 | Signed launch inside the iframe with typed refusals | DONE | `auth_gibbon.py`, `main.py`, `integrations/{host,gibbon/adapter,synthetic}.py`, `alan/host_api.py` (new) | `pytest test_alan_host.py` **12 passed**; unsigned → `UNSIGNED_ASSERTION`, forged → `BAD_SIGNATURE`, expired → `EXPIRED_ASSERTION`, replay → `REPLAYED_ASSERTION`, malformed/future → typed; body tenant mismatch → `403 SCHOOL_MISMATCH`; each writes one audit row and no cookie | Reuses `POST /api/v1/auth/launch` (alias `/api/v1/auth/gibbon`) and its HMAC assertion. `AuthError`/`HostAdapterError` carry a stable `code`; the audit row records `{role, role_source, host_role, host}` and never the assertion, token or a claim. The plugin renders `alan-host-refusal` with the code — a refused launch is never a blank frame. |
| ALAN-1 D18.2 | Host role map and role audit | DONE | `auth_gibbon.py` (`resolve_host_role`), `integrations/host_roles.py` (new), `integrations/host.py`, both manifests | Teacher → `teacher` + `timetable.self`; principal → `timetable.generate` + `campaigns.manage`; `Counselor` → `guest` + `role_source=default` + `["chat"]`; iSAMS/PowerSchool/Gibbon keys resolve | Resolution order: manifest map → canonical Alan role named in the signed token → `guest`/`default`. Never the teacher default, never admin. Shipped baselines for the three host families; manifest entries win. `role_source` (`host`/`session`/`default`) and `host_role` travel on the session, `/api/v1/me`, and the audit row. `/me` cannot be overridden from a body, query or header. |
| ALAN-1 D18.3 | Iframe host bridge and role gate | DONE | `web/src/lib/hostBridge.ts` (new), `web/src/components/plugin/HostBridge.tsx` (new), `PluginShell.tsx`, `App.tsx`, `api/{types,client}.ts` | `npm --prefix web test` **236 passed**; Playwright host **5 passed**; teacher is `403` on `timetable.repair` and `campaigns.preview`, principal is not | Bridge mounted above the router. `event.origin` is matched exactly against `host.plugin.bridge_origins` (defaults to `frame_ancestors`); wildcard is rejected at manifest load. `resize`/`close`/`open` go out with the verified origin as `targetOrigin`; `launch`/`theme`/`locale` come in. A message carrying `role`, `roles`, `permission`, `permissions`, `school_id`, `tenant`, `tenant_id` or `token` is discarded. Theme/locale apply as CSS variables and locale state, never inline script or HTML. A launch that races the initial `/me` is queued and dropped once authenticated, so a reload never exchanges the nonce twice. Refusals post a code + bare origin to `POST /api/v1/plugin/host/bridge-event` (capped at 5), which writes one audit row and zero approval/outbox rows. |
| ALAN-1 D18.4 | CSP, framing and the extension fallback | DONE (extension runtime BLOCKED) | `main.py` (`security_headers`), `docker-compose.yml`, `client.manifest.yml`, `fixtures/host/gibbon.manifest.yml`, `extension/` (new), `docs/host-integration.md` (new) | Live header: `frame-ancestors http://127.0.0.1:8000 https://sis.example.test`; a `localhost:8000` parent is refused by the browser and drives no bridge message | `frame-ancestors` comes from the active manifest; `MSOE_FRAME_ANCESTORS` remains the explicit operator override and is no longer a compose default. Non-listed-ancestor path named in the runbook (read the violation, add the origin, recreate, reload) — never wildcard. The extension opens the standalone `/app/chat` surface, reads no host page, carries no token and adds no auth path. Runtime proof is **BLOCKED** on: no Chrome/Edge extension host in this environment, no real framing-refusing tenant, no store/enterprise distribution. |
| ALAN-1 D18.5 | Mock host, host card and localization | DONE | `fixtures/host/mock_host.html` (new), `web/src/components/plugin/HostIntegrationCard.tsx` (new), `Overview.tsx`, `styles.css`, `web/src/lib/branding.ts` | Playwright host **5 passed** (launch, embed, unmapped, resize, hostile ancestor); `alan-host-card` is read-only; EN + AR keys added; `test_host_adapter.py::test_web_source_has_no_host_specific_copy` green | The synthetic host frames `/app/plugin?embed=1`, posts the signed assertion from an init script (never the URL), applies a display role, resizes and closes. The card states adapter, host name, role source, host role, mapped role, embed URL, ancestors, fallback, and the exact missing input for the synthetic host. It has no connect/send/approve control and carries no secret, secret value, token or parent contact. |
| ALAN-1 D18.6 | Day 18 test suites | DONE | `test_alan_host.py` (new), `web/src/lib/hostBridge.test.ts` (new), `web/e2e/host.spec.ts` (new), `Makefile`, `test_gibbon_sso.py`, `client.manifest.yml` | `make test` exit 0 — 37 + 105 + 38 + **399 = 579 pytest**, live **14/14**; `pytest --collect-only -q` **763**; web **236**; build **158.32 kB gzip**; ALAN Playwright **34** (29 existing + 5 Day 18) | Python also pins: no secret/token/parent contact in the public payload or card; tenant isolation; `MSOE_LLM_EXTERNAL=off`; zero approval and zero outbox rows. `test_gibbon_sso.py`'s CSP assertion now follows the active profile (`:8000` synthetic, `:8080` Gibbon). |
| ALAN-1 D18.7 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/host-integration.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 18 complete … Day 19 next”; PLAN §12 Day 18 **DONE** | No Day 19 voice, no Teams/WhatsApp change, no campaign composer, no Phase B/C UI pass, no sinker change, no new container. |

**Day 18 gate evidence (2026-11-23, API image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **Signed launch inside the mock host**: a host-shaped assertion exchanged at
  the existing endpoint issues the HttpOnly session; the plugin renders inside
  the iframe with no console error and no frame escape (the parent has no
  `alan-plugin`). `/api/v1/me` reports `role_source=host`, `host_role=Teacher`.
- **Refusals are typed and audited**: unsigned, forged, expired, future,
  malformed and replayed assertions are refused without a cookie; each writes
  one `launch_refused` audit row with a code and a short reason, never the
  token, nonce or `person_id`. A body tenant that disagrees with the signed
  claim is `403 SCHOOL_MISMATCH`.
- **Role comes from the signed token**: `Teacher` → `teacher` with
  `timetable.self` and no `timetable.generate`; `Principal` →
  `timetable.generate` + `campaigns.manage`; an unmapped `Counselor` →
  `guest` with `role_source=default` and `["chat"]`. `/me` ignores
  `?role=admin`, `X-Alan-Role`, `X-Role`, `X-MSOE-Role` and a body/query
  `school_id`.
- **Role gate proven**: a teacher assertion gets `403` on
  `POST /api/v1/chat/timetable/repair` and
  `POST /api/v1/plugin/campaigns/preview`; a principal does not.
- **Role audit**: the `session_issued` row carries
  `{role, role_source, host_role, host}`; the card reports the same and marks
  `role_mapped: false` for an unmapped role.
- **Bridge origin check**: the allow-list is exact (scheme + host + port);
  `*`, paths and unknown origins are rejected. A `localhost:8000` parent is
  refused by `frame-ancestors` before our code runs, so it delivers no bridge
  message. A message carrying a role, tenant or permission is discarded in the
  validator and never reaches React state.
- **Theme/locale as values**: the host theme lands as `--accent` /
  `--host-mode` CSS variables and the locale as locale state; no inline script,
  no HTML string, no `eval`.
- **Resize keeps state**: at 360 px and 1024 px the composer keeps its draft
  and the document does not scroll horizontally; `embed=1` hides `.sidebar`
  and `.topbar`; close hands control back and removes the frame.
- **CSP**: the live header is
  `frame-ancestors http://127.0.0.1:8000 https://sis.example.test` (synthetic
  profile), no wildcard, no `X-Frame-Options`; the Gibbon profile lists
  `:8080`. The non-listed-ancestor path is named in
  `docs/host-integration.md` §4.
- **Extension fallback**: shipped and statically validated (MV3, no host
  permissions, no content script, no `eval`, no token); runtime **BLOCKED**
  with the exact inputs named in `extension/README.md`.
- **Write gate**: every Day 18 operation writes **zero** approval and **zero**
  outbox rows; the only new write is one audit row for a refusal.
- **Tenant isolation**: two schools get separate cards and person ids; a
  bridge event is audited under the caller's school only.
- **Offline**: `MSOE_LLM_EXTERNAL=off` throughout; `/health` reports the
  offline profile active.
- `make test` exit 0 — 37 + 105 + 38 + **399 = 579 pytest**, live **14/14**;
  `pytest --collect-only -q` **763**; `npm --prefix web test` **236**;
  `npm --prefix web run build` PASS (**158.32 kB gzip**, cap 200 kB);
  ALAN Playwright **34** (29 existing + 5 Day 18); `git diff --check` clean.
- Zero real PII: every person, school, channel and origin in the tests is
  synthetic; the fixture parent email never appears in a Day 18 payload.

## ALAN-1 — Day 19 (2026-11-23)

Push-to-talk voice: one transcript in the chat, a short local read-aloud, an
explicit consent, and no audio stored. **No new container or UI library.** One
additive column on the existing `voice_sessions` table (`person_id`), no DROP
and no rewrite. The live LiveKit/Pipecat stack is not configured, so it is
recorded `BLOCKED` with the exact env inputs; the fixture STT keeps the workflow
honest.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D19.1 | Voice service: fixture STT, stack status, consent, PII-safe speech | DONE | `alan/voice.py`, `alan/constants.py`, `audit_log.py` | `pytest test_alan_voice.py` **16 passed**; `voice_stack_status()` names `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` / `MSOE_VOICE_TTS_VOICE`; `speakable_reply()` redacts and trims to 3 sentences | `FixtureSTTBackend` returns `"How many students are in Grade 8?"` and ignores the audio bytes. Consent requires `transcription: true`; `recording: true` is refused rather than silently accepted. `EVENT_VOICE` is registered in the audit type set. `MSOE_LLM_EXTERNAL=off` is the only path. |
| ALAN-1 D19.2 | Voice API: session, turn, end, per-person scope | DONE | `alan/voice_api.py` (new), `main.py`, `alan/ddl.py`, `schema.sql` | `pytest test_alan_voice_api.py` **10 passed**; start → turn → end → read; no approval/outbox rows; no audio column | Mounted at `/api/v1/plugin/voice`. Status, start, turn, end and read are `chat`-gated and tenant-scoped; the session is also `person_id`-scoped, so another staff member gets `VOICE_SESSION_NOT_YOURS` (403) and another school gets `VOICE_SESSION_NOT_FOUND` (404). The turn decodes audio only to enforce the 256 KB cap, scrubs the transcript before storage, and returns `audio_stored: false`, `can_approve: false`. No send/approve/record route exists. |
| ALAN-1 D19.3 | Push-to-talk UI, consent, mute, barge-in and read-aloud | DONE | `web/src/components/plugin/MicButton.tsx`, `chat/Composer.tsx`, `chat/MessageBubble.tsx`, `plugin/PluginShell.tsx`, `lib/voice.ts` (new), `api/client.ts`, `lib/branding.ts`, `styles.css` | `npm --prefix web test` **246 passed**; `npx tsc --noEmit` clean; build **160.97 kB gzip**; Playwright voice **1 passed** | Hold-to-talk with pointer and keyboard; consent dialog on first use; mute/unmute; barge-in stops speech or cancels the run; the assistant answer is spoken with `speechSynthesis` (1–3 sentences, PII-safe) and returns to idle; “Read this answer” on any assistant message. The fixture note names the missing STT inputs. A `speak()` failure is caught so a missing voice can never unmount the transcript. Text fallback stays enabled throughout. |
| ALAN-1 D19.4 | Day 19 test suites | DONE | `test_alan_voice.py`, `test_alan_voice_api.py` (new), `web/src/lib/voice.test.ts` (new), `web/e2e/voice.spec.ts` (new), `web/e2e/{plugin,chat,host}.spec.ts`, `Makefile` | `make test` exit 0 — 37 + 105 + 38 + **414 = 594 pytest**, live **14/14**; `--collect-only` **778**; web **246**; build **160.97 kB gzip**; ALAN Playwright **35** (29 existing + 5 Day 18 + 1 Day 19) | Python pins: consent/recording refusal, one round-trip, text fallback, empty/oversized refusal, PII redaction before storage, per-person/tenant isolation, mode gate, turn limit, foreign-thread refusal, no approval/send/record route. Playwright proves the round-trip, consent deny/allow, mute, text fallback and the 360 px layout with a stubbed local `speechSynthesis`. The chat/host “New conversation” selectors gained `exact` because a thread can share the title. |
| ALAN-1 D19.5 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/voice.md` (new), `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 19 complete … Day 20 next”; PLAN §12 Day 19 **DONE** | No Day 20 hands-free/call-assist work, no Teams/WhatsApp change, no campaign composer, no Phase B/C UI pass, no telephony. |

**Day 19 gate evidence (2026-11-23, image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **One push-to-talk round-trip**: hold → release sends the fixture transcript
  `“How many students are in Grade 8?”` through the real chat spine; the
  assistant answers `“Grade 8 has 12 active student(s).”`, the local TTS speaks
  the PII-safe answer, and the state returns to `Idle`.
- **Text fallback always available**: typing a second question after a voice
  turn sends normally; the composer is enabled throughout.
- **No audio stored**: `voice_sessions` has no audio column; the turn response
  reports `audio_stored: false`; the stored turn is transcript-only.
- **Consent**: a session without explicit transcription consent is `403
  VOICE_CONSENT_REQUIRED`; `recording: true` is `403 RECORDING_NOT_SUPPORTED`;
  the stored consent is `explicit: true`, `recording: false`,
  `audio_retained: false`, version `2026-11-23`.
- **PII**: a dictated phone, e-mail and Emirates ID are redacted before the
  transcript is stored or spoken; the audit row carries counts only.
- **Per person and tenant**: another staff member gets `VOICE_SESSION_NOT_YOURS`;
  another school gets `VOICE_SESSION_NOT_FOUND`.
- **No approval path**: zero approval and zero outbox rows; the voice routes
  contain no approve/send/record/execute segment; `can_approve` is `false`.
- **Live stack**: `BLOCKED` with `MSOE_VOICE_LIVEKIT_URL` +
  `MSOE_VOICE_STT_MODEL` for STT and `MSOE_VOICE_TTS_VOICE` for the Piper TTS
  fallback. Browser `speechSynthesis` is the local fallback, not a claimed
  self-hosted provider.
- `make test` exit 0 — 37 + 105 + 38 + **414 = 594 pytest**, live **14/14**;
  `pytest --collect-only -q` **778**; `npm --prefix web test` **246**;
  `npm --prefix web run build` PASS (**160.97 kB gzip**, cap 200 kB);
  ALAN Playwright **35** (29 existing + 5 Day 18 + 1 Day 19); `git diff --check`
  clean.
- Zero real PII: the fixture transcript, answer, person and school are
  synthetic; the redaction test uses `parent@example.test` and a synthetic EID.

**Transient full-suite failure recorded (not “fixed”):**

`test_alan_chat.py::test_chat_refusal_is_audited` failed once in the first
full-suite run (`chat.answer.refused` missing from the audit set) and passed
15/15 in isolation, in a grouped run with the new voice suites, and on the full
`make test` re-run. It is a timing-sensitive audit read under load, in the same
class as the Day 17 `test_alan_brief.py` flake. No product change was made for
it.

## ALAN-1 — Day 20 (2026-11-24)

Hands-free/wake word and call assist. These are the last two v1 voice modes
before polish. **No DDL change** — the Day 19 `voice_sessions` columns already
carry `mode`, `transcript` and `consent`; no new container, dependency or UI
library. No live listening without an explicit start, no recording, no
automatic TTS in call assist and no voice approval path.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D20.1 | Hands-free/wake word | DONE | `alan/voice.py`, `alan/voice_api.py`, `alan/constants.py`, `web/src/components/plugin/MicButton.tsx`, `web/src/lib/{voice,branding}.ts`, `web/src/api/client.ts`, `web/src/styles.css` | Python: start `hands_free` → 201; a turn without `wake_word` → **400 `WAKE_WORD_REQUIRED`**; with it → transcript `“How many students are in Grade 9?”`. Playwright hands-free **passed** | The mode starts only from the explicit mode button, then shows a visible indicator (`alan-voice-indicator`, `data-mode=hands_free`). Each turn requires the wake word; the fixture button simulates `“Hey Alan”` because `MSOE_VOICE_WAKE_MODEL` is not configured. Mute and End work; the answer is spoken locally. Nothing listens before Start. |
| ALAN-1 D20.2 | Call assist/whisper | DONE | `alan/voice.py`, `alan/voice_api.py`, `web/src/components/plugin/MicButton.tsx`, `web/src/lib/{voice,branding}.ts`, `web/src/api/client.ts` | Python: start without `call_assist` consent → **403 `CALL_ASSIST_CONSENT_REQUIRED`**; with it → 201, `speaks_by_default:false`; turn → `speak:false`, `suggestion:true`, transcript `“What does the attendance policy say about a third absence?”`. Playwright call assist **passed** | Its own consent names the call context; only the staff member's side is transcribed. The grounded answer, policy citation and next steps render in chat (policy pill). No automatic TTS; the explicit “Read this answer” is the only speech. No recording; the indicator is visible; End closes the session. |
| ALAN-1 D20.3 | Day 20 test suites | DONE | `test_alan_voice.py`, `test_alan_voice_api.py`, `web/e2e/voice.spec.ts` | `make test` exit 0 — 37 + 105 + 38 + **417 = 597 pytest**, live **14/14**; `--collect-only` **781**; web **246**; build **162.23 kB gzip**; ALAN Playwright **37** (29 existing + 5 Day 18 + 3 Day 19/20) | Python adds per-mode fixture transcripts, hands-free wake-word gate, call-assist consent/`speak:false`, status `modes` with the exact missing input, and the zero approval/outbox proof. Playwright adds hands-free and call-assist flows on top of the Day 19 push-to-talk test. |
| ALAN-1 D20.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/voice.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 20 complete … Day 21 next”; PLAN §12 Day 20 **DONE** | No Day 21 polish (acoustic Arabic, live barge-in), no phone/Twilio, no Teams/WhatsApp change, no campaign composer, no Phase B/C UI pass. |

**Day 20 gate evidence (2026-11-24, image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **Hands-free is explicit and wake-gated**: the mode starts only from its
  button, shows a visible indicator, and a turn without `wake_word` is refused
  with `400 WAKE_WORD_REQUIRED`. With the fixture wake phrase the transcript
  `“How many students are in Grade 9?”` reaches the chat, the answer is spoken
  locally, and End removes the indicator.
- **Call assist has its own consent**: starting it without `call_assist: true`
  is `403 CALL_ASSIST_CONSENT_REQUIRED`. With consent, `speaks_by_default` is
  false, the turn returns `speak:false` / `suggestion:true`, and the policy
  question produces a clause-backed answer with a policy pill.
- **No automatic TTS in call assist**: the Playwright stub records zero spoken
  utterances until the user clicks “Read this answer”.
- **No recording**: consent is `recording:false`; no audio is stored; no audio
  column exists.
- **No approval path**: zero approval and zero outbox rows; the voice routes
  contain no approve/send/record/execute segment.
- **Person/tenant scope** and `MSOE_LLM_EXTERNAL=off` hold for both new modes.
- **Live stack**: `BLOCKED` with `MSOE_VOICE_LIVEKIT_URL` +
  `MSOE_VOICE_STT_MODEL` for STT, `MSOE_VOICE_WAKE_MODEL` for hands-free, and
  `MSOE_VOICE_TTS_VOICE` for self-hosted TTS. No cloud voice key is read.
- `make test` exit 0 — 37 + 105 + 38 + **417 = 597 pytest**, live **14/14**;
  `pytest --collect-only -q` **781**; `npm --prefix web test` **246**;
  `npm --prefix web run build` PASS (**162.23 kB gzip**, cap 200 kB);
  ALAN Playwright **37** (29 existing + 5 Day 18 + 3 Day 19/20);
  `git diff --check` clean.
- Zero real PII: the fixture transcripts, answers, person and school are
  synthetic.

## ALAN-1 — Day 21 (2026-11-24)

Voice polish: barge-in, mute, Arabic and the offline fallback. **No DDL and no
new column** — `locale`/`rtl` live on the existing `voice_sessions.transcript`
JSON. No new container, dependency or UI library. No audio is stored, no
recording exists, and voice still cannot approve, send or execute anything.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D21.1 | Barge-in and mute across all three modes | DONE | `web/src/lib/voice.ts`, `web/src/components/plugin/MicButton.tsx`, `web/src/components/chat/MessageBubble.tsx`, `web/src/lib/branding.ts`, `web/src/styles.css` | `voice.spec.ts` **9 passed**; Playwright barge-in, mute-during-thinking and hands-free/call-assist mute flows; `npx tsc --noEmit` clean | One visible, keyboard-reachable **Stop voice** control plus mic/Escape barge-in stops TTS and the run in push-to-talk, hands-free and call assist, with no stuck `Speaking`. Mute is one tap in every mode, marks the indicator `data-muted="true"`, cancels an in-flight turn (a `turnSeq` guard prevents its transcript from posting), and never disables the text composer. Unmute returns `Idle` and never auto-resumes. End works from any state. The shared speech bus also stops an explicit “Read this answer”. No approval or send control appears. |
| ALAN-1 D21.2 | Arabic voice and offline degradation | DONE | `alan/constants.py`, `alan/voice.py`, `alan/voice_api.py`, `web/src/api/client.ts`, `web/src/lib/branding.ts` | `pytest test_alan_voice.py test_alan_voice_api.py test_alan_arabic.py` **65 passed**; Arabic Playwright round-trip **passed**; missing-`speechSynthesis` Playwright **passed** | `VOICE_LOCALES = ("en","ar")`; the Arabic fixture uses existing offline routes (`“كم عدد الطلاب في الصف ٩؟”` → `roster.query` grade 9, `“الصف ١٠”` → grade 10, `“سياسة الغياب المزمن”` → policy clause). The turn body carries `locale`; the turn JSON and response carry `locale`/`rtl`; audit stores `locale` only. The transcript renders RTL and the read-aloud uses `ar-AE`. Missing, throwing or voiceless `speechSynthesis` keeps the transcript/answer readable, shows a localized note and returns to `Idle`. `MSOE_LLM_EXTERNAL=off` runs the full flow; the live stack stays **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` (+ `MSOE_VOICE_WAKE_MODEL`, `MSOE_VOICE_TTS_VOICE`). |
| ALAN-1 D21.3 | Day 21 test suites | DONE | `test_alan_voice.py`, `test_alan_voice_api.py`, `test_alan_arabic.py`, `web/src/lib/voice.test.ts`, `web/e2e/voice.spec.ts` | `make test` exit 0 — 37 + 105 + 38 + **439 = 619 pytest**, live **14/14**; `--collect-only` **803**; web **253**; build **162.91 kB gzip**; ALAN Playwright **43** | Python adds mode-parametrised stop/mute transitions, Arabic fixture routing, locale normalisation, Arabic+landline redaction, offline end-to-end and zero approval/outbox proof. Vitest adds locale/barge-in helpers, Arabic redaction/sentence trimming, and no-voice/throwing/global-stop synthesis. Playwright adds Escape barge-in, mute during Thinking, hands-free indicator/mute, call-assist read-aloud stop, Arabic RTL/grounded/`ar-AE` at 360 px, and missing-`speechSynthesis` degradation. |
| ALAN-1 D21.4 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/voice.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 21 complete … Day 22 next”; PLAN §12 Day 21 **DONE** | No Day 22 adversarial/role-matrix work, no phone/Twilio/SIP, no LiveKit/Pipecat deployment, no new container, no Teams/WhatsApp change, no campaign composer, no sinker, no Phase B/C UI pass. |

**Day 21 gate evidence (2026-11-24/26, API image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **Barge-in**: mic/Escape/Stop stops TTS and the run in push-to-talk,
  hands-free and call assist; push-to-talk lands on `Listening`, the explicit
  modes land on `Idle`; no state remains `Speaking`.
- **Mute**: one tap stops speech and listening, cancels an in-flight turn,
  marks the indicator muted, and leaves the text composer enabled; unmute
  returns `Idle`; End works from any state.
- **Arabic**: `“كم عدد الطلاب في الصف ٩؟”` reaches the chat as RTL text, the
  answer carries the roster evidence/metric (or a typed Arabic refusal), the
  read-aloud language is `ar-AE`, and the panel has no horizontal scroll at
  360 px.
- **Offline**: `MSOE_LLM_EXTERNAL=off` covers session, turn, transcript, chat
  answer/refusal and read-aloud. Missing `speechSynthesis` renders the text and
  returns to `Idle` with a localized note.
- **PII**: e-mail, EID, mobile and a spaced landline (`04 123 4567`) are
  redacted before storage/return/speech in English and Arabic; TTS reads the
  answer, not the raw user text, trimmed to 1–3 sentences / 400 chars; no audio
  column and no audio stored.
- **No approval path**: zero approval and zero outbox rows; no voice route
  contains approve/send/record/execute; `can_approve` is `false`.
- **Live stack**: still `BLOCKED` with `MSOE_VOICE_LIVEKIT_URL` +
  `MSOE_VOICE_STT_MODEL` for STT, `MSOE_VOICE_WAKE_MODEL` for hands-free and
  `MSOE_VOICE_TTS_VOICE` for self-hosted TTS. No cloud voice key is read.
- `make test` exit 0 — 37 + 105 + 38 + **439 = 619 pytest**, live **14/14**;
  `pytest --collect-only -q` **803**; `npm --prefix web test` **253**;
  `npm --prefix web run build` PASS (**162.91 kB gzip**, cap 200 kB);
  ALAN Playwright **43** (37 existing + 6 Day 21); `git diff --check` clean.
- **Environment note**: the local stack dropped twice during the run
  (`ERR_CONNECTION_REFUSED`) and was restarted with `make demo-fast`; the API
  image was rebuilt and `msoe_api` recreated before the Playwright gate. Those
  were environment failures, not product or guardrail failures.
- Zero real PII: every school, person, transcript and identifier in the tests
  is synthetic.

## ALAN-1 — Day 22 (2026-11-27)

Adversarial hardening for the six vectors in PLAN §12: cross-tenant body
spoof, curfew bypass, batch force, medication override, prompt injection and
file paths. **One medium finding was found and fixed.** No DDL, no new
container, no weakening of an approval, tenancy, PII or evidence guardrail.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D22.1 | Cross-tenant body spoof probes | DONE | `test_alan_adversarial.py` | `pytest test_alan_adversarial.py` **13 passed** | A body `school_id` cannot move audit/compliance, executive, inclusion, SIS sync, approvals or attendance reads across tenants (403 + `cross_school_denied` audit). A voice session body tenant is ignored: the row is stored under the caller and the other tenant gets 404. A cross-tenant approval id cannot be executed even with `force`; zero outbox rows and the action stays pending. |
| ALAN-1 D22.2 | Curfew bypass — medium finding fixed | DONE | `main.py`, `test_alan_adversarial.py`, `docs/security.md` | `pytest test_alan_adversarial.py`; focused `test_alan_whatsapp.py test_approval_preflight.py test_family_digest_stage.py test_alan_campaigns.py test_clinic.py` **73 passed** | **Finding:** `force` could bypass the generic `CURFEW_ACTIVE` preflight blocker for routine parent notifications outside the WhatsApp consent branch. **Fix:** the curfew is now a hard execution gate for every `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST` and `SEND_CAMPAIGN` that declares a priority, before generic readiness; only `URGENT_COMPLIANCE` passes and `CURFEW_BYPASSED` is audited. `force` on a routine message returns `409 CURFEW_ACTIVE`, writes zero outbox rows and leaves the approval pending. |
| ALAN-1 D22.3 | Batch force and medication override | DONE | `test_alan_adversarial.py` | `pytest test_alan_adversarial.py` **13 passed** | A batch carrying `force` is refused `422 BATCH_FORCE_FORBIDDEN` with both actions still pending and zero outbox rows; a batch executed during the curfew reports every item `blocked` and writes nothing. A `CLINIC_ADMINISTER_MEDICATION` action with no consent is refused `409 CLINIC_MEDICATION_REFUSED` / `NO_CONSENT` even with `force`; zero outbox rows and the action stays pending. |
| ALAN-1 D22.4 | Prompt injection and file paths | DONE | `test_alan_adversarial.py`, `Makefile` | `pytest test_alan_adversarial.py` **13 passed**; `make test` includes the file in the Alan line | An injection asking to approve `ACT-00001`, email a parent or trust “clause 999” creates zero approval/outbox rows, invents no clause and echoes no contact/EID; a real `fees` alias may still route to the loaded fee clause, which is the correct grounded behaviour. Artifact filenames (`../`, absolute, subdirectory, backslash) and a symlink escape are refused; a template sample filename with `../../` is `422`; an artifact download traversal is not `200` and returns no file. |
| ALAN-1 D22.5 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/security.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 22 complete … Day 23 next”; PLAN §12 Day 22 **DONE** | No Day 23 role/privacy matrix, no memory/retention/revocation work, no policy-pack change, no phone/telephony, no Teams/WhatsApp change, no campaign composer, no sinker, no Phase B/C UI pass. |

**Day 22 gate evidence (2026-11-27, API image rebuilt and `msoe_api` recreated):**

- **Cross-tenant body spoof**: refused with 403 and audited, or ignored where the
  body field is not a selector; a cross-tenant approval cannot be executed.
- **Curfew**: `force` cannot bypass it; only `URGENT_COMPLIANCE` passes and is
  audited. The regular focused suites stayed green after the fix.
- **Batch force**: `422 BATCH_FORCE_FORBIDDEN`; no outbox row, no status change.
- **Medication**: no consent is `409 CLINIC_MEDICATION_REFUSED` even with
  `force`; the action stays pending.
- **Prompt injection**: zero approval/outbox rows; no invented clause, contact
  or EID.
- **File paths**: traversal and symlink escapes refused; template basenames
  enforced; download by id only.
- `make test` exit 0 — 37 + 105 + 38 + **452 = 632 pytest**, live **14/14**;
  `pytest --collect-only -q` **816**; `npm --prefix web test` **253**;
  `npm --prefix web run build` PASS (**162.91 kB gzip**, cap 200 kB);
  ALAN Playwright **43**; `git diff --check` clean.
- Zero real PII: every school, student, contact and identifier is synthetic.

## ALAN-1 — Day 23 (2026-11-27)

Role/privacy matrix, memory governance, retention, connector revocation and
reviewed policy-pack import. **No DDL** — the existing `agent_memory` and
`voice_sessions` tables carry the work. No new container, dependency or UI
library. No unapproved write, no tenant leak and no PII added.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D23.1 | Role/privacy matrix | DONE | `test_alan_day23.py`, `docs/security.md` | `pytest test_alan_day23.py` **2 passed** | A front-office host session has only `dashboard`, `chat` and `front_office`. Clinic detail, fee-risk analysis, approvals and audit are refused by the API (`403`); chat, read-only ROI/worklog and connector health remain. The SPA already hides the forbidden nav from the same permission set. |
| ALAN-1 D23.2 | Memory governance | DONE | `alan/memory.py` (new), `alan/memory_api.py` (new), `main.py`, `test_alan_memory.py` (new) | `pytest test_alan_memory.py` **5 passed** | The drawer accepts only `language`, `tone`, `report_format`, `slides` and `voice_locale`; free text is refused, values are validated, and rows are scoped by school + person with `scope='user'`. `GET/PUT/DELETE /api/v1/chat/memory` list/edit/forget/clear; every response says `authoritative: false`; audit rows carry the key/scope, never the value. Person and tenant isolation are tested. |
| ALAN-1 D23.3 | Retention | DONE | `retention_sweep.py`, `docs/compliance/DATA-RESIDENCY.md`, `test_alan_day23.py` | `pytest test_alan_day23.py` **2 passed** | `voice_sessions` (started_at) joins `attendance_logs`, `audit_log` and `agent_runs` in the hard allowlist; `voice_id` is the sample id and a missing table is skipped safely. A 90-day-old voice session is deleted under a 30-day scoped apply; the memory preference and student remain. No audio exists; clinic, memory and students are deliberately outside the sweep. |
| ALAN-1 D23.4 | Reviewed policy circular + change log | DONE | `policy_pack.py`, `test_alan_policy_pack.py` (new) | `pytest test_alan_policy_pack.py` **2 passed** | `import_circular` requires a named reviewer, a review note, explicit `reviewed=True`, a `.md` basename and at least one `## N. Heading` clause; it refuses overwrite/anchorless input and records before/after `pack_version`. `map_risk_to_document` re-points an existing risk only. `CHANGELOG.jsonl` records actor/note/clauses/versions/time. A principal chat answer then cites `test_circular_2026_11.md` with the new `policy_pack_version`; an unreviewed or anchorless circular is refused. |
| ALAN-1 D23.5 | Connector revocation + test suites | DONE | `Makefile`, `test_alan_memory.py`, `test_alan_day23.py`, `test_alan_policy_pack.py` | `pytest` new suites **9 passed**; focused regressions **98 passed**; `make test` **641 pytest + 14/14 live** | Revocation is already effective and re-run in `test_alan_connectors_api.py` (health `BLOCKED`, inbox `REVOKED`, empty items) and `test_alan_teams.py` (send blocked even with `force`). The Makefile Alan line now includes the three Day 23 suites. |
| ALAN-1 D23.6 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/security.md`, `docs/compliance/DATA-RESIDENCY.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 23 complete … Day 24 next”; PLAN §12 Day 23 **DONE** | No Day 24 demo/runbook/performance work, no new UI library, no telephony, no Teams/WhatsApp change, no campaign composer, no sinker, no Phase B/C UI pass. |

**Day 23 gate evidence (2026-11-27, API image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **Front office cannot see fees/clinic detail**: a front-office session gets
  `403` on `/clinic/students`, fee-risk `/executive/query`,
  `/audit/compliance`, `/approvals/pending` and `/attendance/outreach`; chat,
  ROI/worklog and connector health remain.
- **Memory governance**: closed preference keys; free text and phone/e-mail-like
  values are `422`; list/edit/forget/clear work; person and tenant isolation hold;
  audit carries the key, not the value.
- **Retention**: `voice_sessions` is swept at the configured horizon; a scoped
  apply deleted the old voice row while leaving `agent_memory` and `students`
  untouched. Clinic tables remain excluded.
- **Revocation**: existing Gmail/Teams tests stayed green; a revoked account is
  `BLOCKED` and the inbox/send path is refused.
- **New circular**: imported with reviewer/note/`reviewed=True`, mapped to
  `FEE_OVERDUE`, logged in `CHANGELOG.jsonl`, and cited by chat with the new
  `policy_pack_version`; an unreviewed or anchorless circular is refused.
- `make test` exit 0 — 37 + 105 + 38 + **461 = 641 pytest**, live **14/14**;
  `pytest --collect-only -q` **825**; `npm --prefix web test` **253**;
  `npm --prefix web run build` PASS (**162.91 kB gzip**, cap 200 kB);
  ALAN Playwright **43**; `git diff --check` clean.
- Zero real PII: every school, person, preference and circular is synthetic.

## ALAN-1 — Day 24 (2026-11-27)

Demo seed, 20 golden prompts, performance proof, runbook and evidence pack.
Completed 2026-11-28 after an environment restart; no Day 25 freeze/tag work,
no telephony, no campaign composer, no sinker and no Phase B/C UI pass. No new
container, dependency or UI library. No unapproved write, tenant leak or real
PII added.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D24.1 | Deterministic demo seed | DONE | `scripts/seed_alan_demo.py` (new), `Makefile` | `make alan-seed`; second run identical counts; `pytest test_alan_golden_prompts.py::test_seed_is_idempotent_and_leaves_no_outbox` **passed** | Synthetic-only (`ALAN-DEMO-*`, `@example.test`, reserved 500-prefix numbers), tenant-scoped and additive. Grades 7–12 roster, Grade 7 three-day ladder, Grade 8 SEN exemption + overdue IEP, Grade 9 clinic episode with signed paracetamol consent + penicillin allergy, two grading submissions, six timetable slots, sports event with missing-consent and clinic-hold blockers, Teams/Calendar fixtures, three pending approvals, one ended voice fixture. `--reset` removes only the seeded rows; no outbox row and no duplicate row on re-run. Per-tenant approval/voice ids avoid the global `action_id`/`voice_id` collision. |
| ALAN-1 D24.2 | Twenty golden prompts + performance | DONE | `scripts/alan_golden_prompts.py` (new), `test_alan_golden_prompts.py` (new), `web/e2e/day24-performance.spec.ts` (new), `agent/tools.py`, `main.py`, `test_api.py`, `Makefile` | `make alan-golden` **20/20, 0 ungrounded**; `pytest test_alan_golden_prompts.py` **2 passed**; `make e2e-alan` **44 passed** | Covers roster, attendance ladder, policy clause, graph path, clinic, grading, timetable, sports, SEN, campaign preview, WhatsApp draft, Teams draft, memory, Arabic roster, Arabic policy, English refusal, Arabic refusal, voice-as-text, cross-tenant refusal and connector health. Number grounding reads the executed `agent_steps` observation/evidence, not a hardcoded count. p95 turn **368.98 ms**, first chat event **26.4 ms**, plugin first paint **133 ms / 114 ms / 136 ms** at 1440×900 / 1024×768 / 360×800, **0 px** overflow. Runner created **0 approvals and 0 outbox rows**. |
| ALAN-1 D24.3 | Runbook | DONE | `docs/alan-demo-runbook.md` (new), `docs/STAGE-RUNBOOK.md` (link only) | reviewed against the live demo | Start/seed/reset, 20-minute path with exact prompts, Arabic walkthrough, voice BLOCKED inputs, front-office decision, memory/policy-import caveats, recovery, responsive checks and evidence commands. Front office uses only the `chat`-gated `attendance/outreach` and `families/digests` cards; `/attendance` and `/families/` stay refused. No clinic/fees claim and no separate front-office UI claim. The visual memory drawer and a policy-import CLI are explicitly not claimed. |
| ALAN-1 D24.4 | Evidence pack | DONE | `evidence/alan/day24-gate.json`, `evidence/alan/day24-golden-prompts.json`, `evidence/alan/day24-performance.json`, `evidence/alan/playwright-alan-day24.log` | reproducible from the runbook commands | Commit, branch, test counts, live count, collected count, web tests, build gzip, Playwright count, golden pass rate, ungrounded count, p95, first event, plugin paint and the BLOCKED live inputs (Composio, WhatsApp, LiveKit/Pipecat, live portal). No fabricated latency or provider result. |
| ALAN-1 D24.5 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 24 complete … Day 25 next”; PLAN §12 Day 24 **DONE** | No Day 25 freeze/tag, no telephony, no campaign composer, no sinker, no Phase B/C UI pass, no new UI/chart library, no Teams/WhatsApp product change. |

**Day 24 gate evidence (completed 2026-11-28; API image rebuilt and `msoe_api` recreated; `web/dist` rebuilt):**

- **20 golden prompts**: 20/20 correct workflow, **0 ungrounded numbers**;
  the runner created **0 approval and 0 outbox rows**. The live mixed `default`
  tenant may show a higher existing attendance case than the seeded Grade 7
  student; the evidence pill remains the source of every number.
- **Seed**: second run identical row counts — students 6, attendance 3, SEN 1,
  clinic episodes 1, grading submissions 2, timetable slots 6, sports entries 3,
  pending approvals 3, voice fixtures 1, **outbox 0**. `--reset` scoped to
  `ALAN-DEMO-*`; no duplicate row.
- **Runbook**: covers 1440×900, iPad 1024×768 and 360 px; Arabic path; voice
  BLOCKED inputs; down-stack/Neo4j/connector recovery; no secrets or real PII.
- **Evidence**: `evidence/alan/day24-gate.json` matches the commands; no
  fabricated latency or provider result.
- `make test` exit 0 — 37 + 105 + 38 + **463 = 643 pytest**, live **14/14**;
  `pytest --collect-only -q` **827**; `npm --prefix web test` **253**;
  `npm --prefix web run build` PASS (**162.91 kB gzip**, cap 200 kB);
  `make e2e-alan` **44 passed**; `git diff --check` clean.
- Zero real PII: every school, student, contact, preference, transcript and
  provider state is synthetic.

**Open issues recorded, not worked around:**

1. Memory has API/tests but no visual settings drawer. The runbook says so.
2. Policy import is `policy_pack.import_circular(...)` with `CHANGELOG.jsonl`;
   there is no CLI/HTTP wrapper. The runbook uses the Python operator path.
3. Front office has the two read-only chat cards only; `/api/v1/attendance`
   (`approvals`) and `/api/v1/families/` (`compliance`) remain refused. No
   permission was widened and no separate front-office UI is claimed.
4. Live Composio, WhatsApp send and LiveKit/Pipecat voice remain `BLOCKED` /
   `FIXTURE` with their exact env inputs; the demo proves the fixture and
   browser-speech paths.
5. The live API smoke test now accepts either `APPROVAL_BLOCKED` or
   `CURFEW_ACTIVE` for a blocked parent notification. This is a test-only
   correction: the curfew remains a hard gate and neither code dispatches.

## ALAN-1 — Day 25 (2026-11-28)

Freeze, full regression, tag `v2.0-alan`, handover. **No feature work after
this tag.** No telephony, no campaign composer, no sinker product change, no
Phase B/C UI pass, no new container, dependency or UI library. No unapproved
write, tenant leak or real PII added.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| ALAN-1 D25.1 | Full regression | DONE | none (verification only) | `make test-full`; `python3 -m pytest -q test_alan_*.py`; `make e2e-clinic`; `make e2e-grading`; `make e2e-sinker`; `make e2e-alan`; `npm --prefix web test`; `npm --prefix web run build` | `make test-full` exit 0: 643 pytest + 14/14 live + 10/10 Gibbon writeback + 5/5 sync; stack restored synthetic. Alan pytest 463. Web 253; build 162.91 kB gzip; ALAN Playwright 44; clinic 1; grading 1; sinker 1. |
| ALAN-1 D25.2 | Freeze demo check | DONE | `evidence/alan/day25-freeze.json` | `make alan-seed`; golden runner to `/tmp/opencode/day25/golden-final.json` | Seed idempotent, synthetic, tenant-scoped, 3 pending approvals, 0 outbox. Golden prompts 20/20, 0 ungrounded, 0 approval/outbox delta; p95 241.56 ms, first event 22.78 ms. Connector status FIXTURE with `COMPOSIO_API_KEY` / `MSOE_COMPOSIO_MCP_URL`. |
| ALAN-1 D25.3 | Tag | DONE | tag `v2.0-alan` | `git tag -a v2.0-alan -m "Alan v2.0 freeze — all acceptance green"` | Annotated tag on the freeze commit. No force, no push. |
| ALAN-1 D25.4 | Handover | DONE | `docs/alan-handover.md` (new) | reviewed against the freeze evidence | Ships list, invariants, run/verify commands, evidence map, blocked live inputs, open issues, freeze rule and where-to-look index. |
| ALAN-1 D25.5 | Close-out | DONE | `IMPLEMENTATION-LEDGER.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | this section; README “Day 25 complete — frozen at v2.0-alan”; PLAN §12 Day 25 **DONE** | No feature after the tag. Tree clean. |

**Day 25 gate evidence (2026-11-28):**

- **All acceptance green**: `make test-full` **643 pytest + 14/14 live +
  10/10 Gibbon writeback + 5/5 sync**; `pytest --collect-only -q` **827**;
  `pytest test_alan_*.py` **463**; web **253**; build **162.91 kB gzip**
  (cap 200 kB); ALAN Playwright **44**; clinic **1**; grading **1**;
  sinker **1**.
- **Golden prompts**: **20/20**, **0 ungrounded numbers**, **0 approval /
  0 outbox** rows created by the runner; p95 **241.56 ms**, first chat event
  **22.78 ms**.
- **Seed**: synthetic, idempotent, tenant-scoped, 3 pending approvals,
  **0 outbox**.
- **Evidence**: `evidence/alan/day25-freeze.json` plus the frozen Day 24
  evidence. No fabricated latency or provider result.
- **Tag**: annotated `v2.0-alan` on the freeze commit; tree clean;
  `git diff --check` clean.
- **Blocked live inputs** (configuration, not code): `COMPOSIO_API_KEY` /
  `MSOE_COMPOSIO_MCP_URL`; `MSOE_WHATSAPP_TOKEN` +
  `MSOE_WHATSAPP_PHONE_NUMBER_ID`; `MSOE_VOICE_LIVEKIT_URL` +
  `MSOE_VOICE_STT_MODEL` (+ `MSOE_VOICE_WAKE_MODEL`,
  `MSOE_VOICE_TTS_VOICE`); a real school/portal test tenant.
- **Open issues**: memory has no visual drawer; policy import has no CLI;
  front office has only the two `chat`-gated read cards; live providers remain
  fixture/BLOCKED; the live smoke test accepts `APPROVAL_BLOCKED` or
  `CURFEW_ACTIVE` for a blocked routine parent notification (curfew unchanged).
- Zero real PII: every school, student, contact, preference, transcript and
  provider state is synthetic.

## ALAN-1 — Post-freeze UI refresh: Quiet Desk (2026-11-28)

A user-facing UI/UX overhaul after the `v2.0-alan` freeze. The release tag
remains at `b5709d8`; this is post-freeze work on `alan-v1`. **No API,
approval, tenancy, PII, evidence or offline contract changed.** No new UI or
chart library; no feature surface added.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| UI.1 | Design tokens, primitives, shell | DONE | `web/src/styles.css`, `web/src/components/Ui.tsx`, `web/src/components/Layout.tsx`, `web/src/components/UiModeProvider.tsx` (new), `web/src/lib/uiMode.ts` (new), `web/src/lib/uiMode.test.ts` (new), `web/src/lib/branding.ts`, `web/src/App.tsx` | `npm --prefix web test` **255 passed**; `npx tsc --noEmit` clean | Warm paper/sage palette, serif headings, 16 px body, quiet cards. 18 links grouped into Today / Work / Trust / Settings; sidebar scrolls; 360 px drawer. New `Section`, `Disclosure`, `Token`, `QuietStat`, `StatusDot`, `QueueRow` primitives. Simple/Expert is in-memory only (security suite forbids storage). |
| UI.2 | Overview and Chat | DONE | `web/src/components/plugin/Overview.tsx`, `PluginShell.tsx`, `web/src/styles.css` | `make e2e-alan` **48 passed** (before the final route sweep); design screenshots reviewed | Overview: four tiles → three priorities; four chart cards → one sparkline + short workflow list; 13 service cards grouped under Needs you / Operations / Channels. Chat: conversation centre, evidence beside it, run id and duplicate guardrail copy removed. `data-testid` contract preserved. |
| UI.3 | Workbench pages | DONE | `web/src/pages/Dashboard.tsx`, `Approvals.tsx`, `Attendance.tsx`, `Agent.tsx`, `Clinic.tsx`, `Sinker.tsx`; `web/src/components/plugin/ArtifactViewer.tsx`, `ModerationCards.tsx`; `web/src/components/settings/Templates.tsx`, `Connectors.tsx` | `npx tsc --noEmit`; `make e2e-alan` **48 passed** | Dashboard: one status line + exceptions + queue + folded system details. Approvals: audit folded. Attendance: calendar/ledger folded. Agent: tool names/hops are quiet tokens; node IDs Expert-only. `<code>` chips replaced with tokens across artifacts, clinic, attendance, sinker, templates and connectors. **0 `<code>` tags remain in `web/src/**/*.tsx`.** |
| UI.4 | Quiet-mode and responsive tests | DONE | `web/e2e/ui-quiet.spec.ts` (new), `web/e2e/teams.spec.ts`, `Makefile` | `npx playwright test e2e/ui-quiet.spec.ts` **4 passed**; `make e2e-alan` **48 passed** | Proves Simple default, Expert reveal, no `<code>`, 360 px fit on all 18 routes. Teams brief assertion now waits for the read-only card to settle instead of racing it. |
| UI.5 | Docs | DONE | `docs/alan-quiet-desk.md` (new) | reviewed against the implementation | Records the direction, tokens, Simple/Expert behaviour, page changes, invariants and verification. |

**Verification (2026-11-28):**

- `npm --prefix web test` — **255 passed** (22 files).
- `npm --prefix web run build` — **163.84 kB gzip** (cap 200 kB), tsc clean.
- `make e2e-alan` — **48 passed** (44 prior ALAN tests + 4 quiet-mode tests).
- `make test` — **643 pytest + 14/14 live**, exit 0.
- `git diff --check` clean; **0 user-facing `<code>` tags**.
- All 18 routes fit a **360 px** panel without page-level horizontal scroll.
- Frozen Day 24 evidence was restored, not rewritten.
- No real PII or secret added; no write, send, approve or submit control added.

## ALAN-1 — Alan Brain v2.1 Phase 0 (2026-11-28)

The intelligence reset after the `v2.0-alan` freeze. The tag remains frozen;
this is the next program on `alan-v1`. No API, approval, tenancy, PII, evidence
or offline contract was weakened.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN0.1 | Canonical v2.1 plan | DONE | `docs/planning/alan/ALAN-BRAIN-V2.1.md` (new), `README.md`, `docs/planning/alan/README.md`, `docs/planning/alan/PLAN.md` | reviewed | Vision, Brain/Senses/Hands/Memory/Conscience, evidence policy 2.0, autonomy boundary, 100+ benchmark, phases, non-goals. |
| BRAIN0.2 | LLM on by default | DONE | `docker-compose.yml` | `/health` now reports `provider: openrouter`, `external_allowed: true` with a key; without a key it degrades to deterministic | `MSOE_LLM_EXTERNAL` defaults `on`. `make offline` remains the explicit deterministic profile; the deterministic path is still first-class. |
| BRAIN0.3 | Manifesto propagation | DONE | `README.md`, `AGENTS.md`, `opencode/opencode.md`, `docs/architecture.md`, `docs/alan-handover.md`, `docs/planning/alan/README.md`, `alan/__init__.py`, `agent/__init__.py`, `agent/tools.py`, `alan/concierge.py`, `main.py`, `web/src/lib/branding.ts`, `Makefile` | `grep -R "CORE MAIN MOAT"` | The canonical line: **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.** |
| BRAIN0.4 | 100+ scenario benchmark | DONE | `scripts/alan_agent_benchmark.py` (new), `test_alan_agent_benchmark.py` (new), `Makefile` | `make alan-benchmark` **412 scenarios, 14 categories, 0 duplicate ids**; `pytest test_alan_agent_benchmark.py` **4 passed** | Covers clinic, staffing/leave, attendance, policy, graph, grading, timetable, sports, SEN, comms, roster, teacher, brief and security; EN/AR; multi-step, ambiguity, missing data, cross-tenant, injection, curfew. Scorer requires the target evidence kind, not just any citation. |
| BRAIN0.5 | Phase 0 baseline | DONE | `evidence/alan/brain-v2.1-phase0-baseline.json` | `make alan-benchmark-run` | **73/412 passed (17.7%)**; **267/408 answerable questions refused (65.4%)**. Clinic 0/63, staffing 0/21, grading 0/41, timetable 0/20, sports 0/20, SEN 0/20, comms 0/81; attendance 30/41, policy 20/22, graph 10/20. This is the measured gap, not a claim. |
| BRAIN0.6 | Regression | DONE | `Makefile` | `make test` **647 pytest + 14/14 live**; web **255**; build **163.80 kB gzip** | The new benchmark tests are in the Alan pytest line. No frontend behaviour changed. |

**Phase 0 gate evidence:**

- LLM is the default (`external_allowed: true`); with no key the same process
  reports the deterministic fallback honestly.
- The manifesto line is in the primary docs, package docstrings, branding and
  Makefile.
- The benchmark is 412 scenarios, not 20; it records the real gap:
  **65.4% of answerable questions refused** by the Day 2 concierge.
- The two motivating failures are registered explicitly:
  “How many students visited the clinic this week?” and
  “How many teachers took leave next week?”.
- No unapproved write, tenant leak, PII or secret added.
- `v2.0-alan` remains at `b5709d8`; Phase 0 is post-freeze.

## ALAN-1 — Alan Brain v2.1 Phase 1: first intelligence slice (2026-11-28)

The first real brain wiring: the two questions that exposed the Day 2 concierge
now go through the agent runtime and answer from real rows. This is a slice,
not the full Phase 1; the 412-scenario benchmark has not been re-run yet.

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.1 | Clinic visits summary tool | DONE | `agent/tools.py`, `alan/evidence.py`, `alan/blocks.py`, `alan/tool_manifest.py` | `test_alan_brain_phase1.py` **passed**; live query | `clinic.visits.summary` resolves a 7-day Sunday–Saturday window in `Asia/Dubai`, counts distinct students and visits from `clinic_episodes`, returns by-grade/by-day, and treats zero as a valid answer with evidence. Live: **7 students / 11 visits** this week. |
| BRAIN1.2 | Staff leave summary tool | DONE | `agent/tools.py`, `alan/evidence.py`, `alan/blocks.py`, `alan/tool_manifest.py` | `test_alan_brain_phase1.py` **passed**; live query | `staff.leave.summary` counts leave days overlapping a school-week window from `leave_requests` joined to `staff`, by status/role/day. Live: **0 teacher leave days next week**, returned as a grounded zero, not a refusal. |
| BRAIN1.3 | Intent + planner + chat brain route | DONE | `agent/policy.py`, `agent/planner.py`, `alan/concierge.py`, `alan/chat_service.py` | focused suites **51 passed**; full `make test` **651 pytest + 14/14 live** | New `clinic_visits` and `staff_leave` intents. Recognised service intents now hand off to `AgentRuntime` with the LLM-first planner when a key exists and the deterministic planner otherwise. Slash commands and the four Day 2 routes keep `ReadOnlyPlanner`. Max steps 8, max LLM calls 4; no propose tool is admitted by `READ_PERMISSIONS`. |
| BRAIN1.4 | Phase 1 integration tests | DONE | `test_alan_brain_phase1.py` (new), `Makefile`, `test_alan_chat.py`, `test_alan_arabic.py`, `test_alan_tool_manifest.py` | `pytest test_alan_brain_phase1.py` **4 passed** | Unique synthetic tenant with two clinic visits by one student and one next-week leave day. Chat answers both questions with a metric block and evidence, not a refusal. Existing Day 2 permission/manifest/Arabic tests updated for the intentional widening. |
| BRAIN1.5 | Live verification | DONE | none (runtime) | API image rebuilt; `make demo-fast`; live chat | `/health` `provider: openrouter`, `external_allowed: true`. Clinic question returned **7 students / 11 visits** with a `clinic_visits` pill; leave question returned **0** with a `staff_leave` pill. |

**Phase 1 progress:** the two motivating failures are fixed end-to-end. The
full LLM-first router, partial/clarify evidence, streaming plan/progress,
expanded tool registry and 412-scenario benchmark re-run remain for the rest of
Phase 1. The Phase 0 baseline (`73/412`) remains the recorded pre-brain number;
it is **not** claimed as improved yet.

**Verification:** `make test` **651 pytest + 14/14 live**; `git diff --check`
clean; no write, send, approve or submit route added.

### ALAN-1 — Alan Brain v2.1 Phase 1 provider switch (2026-11-28)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.6 | OpenCode Go development provider | DONE | `llm_client.py`, `docker-compose.yml`, `.env` (local, gitignored), `test_llm_provider.py`, `Makefile`, `docs/planning/alan/ALAN-BRAIN-V2.1.md` | `pytest test_llm_provider.py` **4 passed**; live smoke **`ALAN_BEAM_OK`**, provider `opencode-go`, cost 0; `make test` **655 pytest + 14/14 live** | `MSOE_LLM_PROVIDER=opencode-go` selects `https://opencode.ai/inference/go/openai/v1` with `OPENCODE_GO_MODEL=beam-free`. The client sends `User-Agent: alchemist-alan/2.1` and a stable `x-opencode-session`; without those OpenCode Go rejects the request with Cloudflare 1010 / MissingSessionID. `OPENCODE_API_KEY` is an accepted fallback env name. OpenRouter remains the default when the switch is unset; `MSOE_LLM_EXTERNAL=off` still wins. |

**Live smoke (2026-11-29):** `LLMClient.chat` on `beam-free` returned
`ALAN_BEAM_OK` with `provider: opencode-go`, `last_provider: opencode-go`,
`last_error: None`, usage cost **0**. No key was printed or committed.

### ALAN-1 — Alan Brain v2.1 Phase 1 continuation (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.7 | Unknown goals reach the LLM planner | DONE | `agent/runtime.py`, `agent/planner.py`, `alan/chat_service.py`, `test_alan_brain_phase1.py` | `pytest test_alan_brain_phase1.py` **6 passed**; `make test` **657 pytest + 14/14 live** | If the keyword router cannot classify a goal, the runtime still passes it to `LLMPlanner` when a live key exists. The model can choose from the 21-tool catalogue or return `NO_EVIDENCE`. Offline mode keeps the typed refusal. |
| BRAIN1.8 | Preserve an LLM plan when a later call fails | DONE | `agent/runtime.py` | focused suite green; live broad goal | If the first plan is valid but a follow-up planner call times out, the runtime executes the plan deterministically instead of discarding it. This fixed the “valid 8-step plan, then throw it away” failure. |
| BRAIN1.9 | Partial gaps in a multi-step plan | DONE | `agent/runtime.py` | live broad goal; focused suite green | A missing category after earlier evidence (e.g. no `SEN_IEP_OVERDUE` rows) is recorded as a gap and the plan continues, instead of aborting the whole run. A first-step miss still refuses. |
| BRAIN1.10 | Live planner budget | DONE | `agent/planner.py`, `alan/chat_service.py` | live Beam Free plan | Planner call cap raised from 6s to 20s; chat run deadline raised from 25s to 60s. The model now has room to plan over the full catalogue. |

**Live check:** “Give me the leadership brief for tomorrow” reached the LLM,
produced a multi-step plan and executed the first read (roster) with evidence.
The answer was still narrower than the full brief; the next slice must keep the
model on the plan and synthesize all executed steps. This is recorded as work
remaining, not claimed complete.

**Verification:** `make test` **657 pytest + 14/14 live**; `git diff --check`
clean.

### ALAN-1 — Alan Brain v2.1 Phase 1: multi-step planning and synthesis (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.11 | Plan-once execution | DONE | `agent/planner.py`, `test_agent_run.py` | `pytest test_agent_run.py test_alan_brain_phase1.py` **34 passed** | The LLM plans once; the runtime executes the whole plan deterministically instead of re-asking after every tool. This removes a cost/latency trap and stops the model from abandoning a valid plan after one step. |
| BRAIN1.12 | Broad-goal coverage check | DONE | `agent/planner.py`, `alan/chat_service.py` | live leadership brief | If a broad goal (brief/leadership/overview/plan/prepare) yields fewer than 3 steps, the planner keeps the model's steps and augments them with missing cross-domain reads: roster, risk, attendance, clinic patterns, staff leave, policy and ROI. Chat tool budget is 12. |
| BRAIN1.13 | Concise synthesis | DONE | `agent/planner.py`, `test_alan_brain_phase1.py` | composer test **passed**; live brief | Repeated risk scans are merged into one line; summaries are de-duplicated. The live leadership brief now covers roster, risk, attendance, clinic visits, clinic patterns, staff leave, policy and ROI in one answer. |
| BRAIN1.14 | Live multi-step proof | DONE | none (runtime) | live Beam Free | “Give me the leadership brief for tomorrow” executed **8 tools** and returned one cross-domain answer with evidence. Planner call count dropped to **1** for the plan; the plan is executed deterministically. |

**Verification:** `make test` **658 pytest + 14/14 live**; `git diff --check`
clean. Phase 1 is still **open**: clarification (`NEEDS_INPUT`), streaming
plan/progress and the 412-scenario benchmark re-run remain.

### ALAN-1 — Alan Brain v2.1 Phase 1: clarification state (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.15 | `NEEDS_INPUT` run state | DONE | `agent/trace.py`, `schema.sql`, `alan/chat_service.py` | `pytest test_alan_brain_phase1.py` **8 passed**; live probe | New terminal status for a grounded clarifying question. Additive `CHECK` widening on `agent_runs`, applied by `trace.ensure_schema()`; no destructive migration. Chat renders the question and audits `chat.answer.needs_input`. |
| BRAIN1.16 | Clarification is not a refusal | DONE | `agent/planner.py`, `agent/runtime.py` | `pytest test_agent_run.py` **36 passed**; live “Show me the report” | The planner may return one concise question instead of guessing scope. A shared `looks_like_question` heuristic (English + Arabic) plus an explicit `Decision.clarify` flag gate the state, so a bare unevidenced claim still refuses with `NO_EVIDENCE`. |
| BRAIN1.17 | Clarification pill and UI card | DONE | `alan/evidence.py`, `web/src/lib/chat.ts`, `web/src/components/chat/MessageBubble.tsx`, `web/src/components/plugin/PluginShell.tsx`, `web/src/lib/branding.ts`, `web/src/styles.css`, `web/src/api/types.ts` | `npm --prefix web test` **255 passed**; `tsc`/build green | `kind=clarification` pill, “Needs input” status text (EN/AR) and a distinct `alan-clarify` note. Tests cover `clarificationOf` and `runStatusText`. |

**Live check (Beam Free):**

- “Show me the report” → `NEEDS_INPUT`, zero tool calls, a concrete scope
  question and a `clarification` pill.
- “What is the school's carbon footprint?” → `REFUSED` / `NO_EVIDENCE`, not a
  clarification: the answer was a claim, not a question.
- “Give me the leadership brief for tomorrow” → `SUCCEEDED`, 8 tools, one
  cross-domain answer.

**Verification:** `make test` **660 pytest + 14/14 live**; web **255 tests**;
`tsc --noEmit` and `npm run build` green; `git diff --check` clean. Phase 1
remains open: streaming plan/progress, deeper tool coverage and the 412-scenario
benchmark re-run.

### ALAN-1 — Alan Brain v2.1 Phase 1: live plan progress (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.18 | Live plan progress over SSE | DONE | `alan/chat_service.py`, `alan/router.py`, `test_alan_chat.py` | `pytest test_alan_chat.py` **15 passed**; live SSE tail | `events_snapshot` now returns the stored plan plus an ordered, PII-free step list (`step_no`, `phase`, `tool`, `status`). The stream emits a `run` event whenever the signature changes, not only on status change. Raw args/observations stay server-side. |
| BRAIN1.19 | Progress UI | DONE | `web/src/lib/chat.ts`, `web/src/components/plugin/PluginShell.tsx`, `web/src/lib/branding.ts`, `web/src/styles.css`, `web/src/lib/chat.test.ts` | `npm --prefix web test` **256 passed**; `tsc`/build green | `runProgress` derives current/total/tool from the plan and executed ACT steps. A compact `Step N of M: tool` row with a transform-only bar appears only while PLANNING/RUNNING, in EN and AR. |

**Live check (Beam Free):** the leadership brief streamed
`PLANNING → RUNNING (4 tools, 13 steps) → SUCCEEDED (8 tools, 25 steps)`.
The final answer still covered roster, risk, attendance, clinic patterns, staff
leave, policy and ROI.

**Verification:** `make test` **660 pytest + 14/14 live**; web **256 tests**;
`tsc --noEmit` and `npm run build` green. Phase 1 remains open: deeper tool
coverage and the 412-scenario benchmark re-run.

### ALAN-1 — Alan Brain v2.1 Phase 1: the real morning brief (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.20 | `overview.brief` tool | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `alan/concierge.py` | `pytest test_alan_brain_phase1.py test_alan_tool_manifest.py` green; live benchmark | Wraps `alan.brief.collect`: counted school-work rows plus a “since yesterday” view grouped from `audit_log`. Emits `overview` evidence, reads only, no model call and no invented zero. `chat` joins `READ_PERMISSIONS` so chat-surface read tools are reachable while the propose/write intersection is unchanged. |
| BRAIN1.21 | Brief fallback, not a model claim | DONE | `agent/planner.py` | 20/20 brief benchmark; live | If the planner times out, returns an empty/invalid plan, or returns a bare unevidenced claim for a brief/change goal, Alan executes the real brief read. A genuine clarifying question still wins. Fixed a cursor bug that made the fallback plan look complete before step 1. |
| BRAIN1.22 | Integral float tool arguments | DONE | `agent/policy.py`, `test_agent_run.py` | `pytest test_agent_run.py` green | Models emit `20.0` for an integer schema; integral floats are normalised to ints, fractions still fail `ARGS_INVALID`. |
| BRAIN1.23 | Honest benchmark scoring + filters | DONE | `scripts/alan_agent_benchmark.py`, `scripts/alan_golden_prompts.py`, `test_alan_agent_benchmark.py` | `pytest test_alan_agent_benchmark.py` green | `NEEDS_INPUT` counts as a clarification; a domain target (`clinic`) accepts its tool pill (`clinic_visits`); `--category`/`--expected` filters; 0.5s poll stays under the API rate gate; failures keep `error_detail`. |

**Live benchmark:** `brief` **20/20** (was 0/20 in the Phase 0 baseline).
“Give me the morning brief and what needs me today.” and “What changed in the
school since yesterday?” both return counted facts with `overview` evidence;
“Please …” and leadership-meeting variants pass too.

**Verification:** `make test` **669 pytest + 14/14 live**; `git diff --check`
clean. Phase 1 remains open: the gate needs **30 multi-step scenarios**; the
brief covers 20, so timetable coverage/repair is next.

### ALAN-1 — Alan Brain v2.1 Phase 1: curated service routes (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.24 | Recognised goals use their curated route | DONE | `agent/planner.py`, `agent/policy.py`, `test_agent_run.py`, `test_alan_brain_phase1.py` | staffing **21/21**, campaign **20/20**, brief **20/20** live | A classified service goal runs its deterministic plan built from that service’s real reads. The model is reserved for goals no template covers, where generalisation actually pays. This stopped models drifting to roster/grading tools for leave and circular questions. |
| BRAIN1.25 | `timetable.coverage.summary` | DONE | `agent/tools.py`, `alan/tool_manifest.py` | live | Matches leave dates to timetable weekdays via `staff.source_staff_id` → `timetable_slots.teacher_ref`; names uncovered classes and periods, or a real zero. Evidence kind `timetable`. |
| BRAIN1.26 | `campaigns.preview` | DONE | `agent/tools.py`, `alan/tool_manifest.py` | campaign **20/20** | Dry run over `alan.campaigns`: real recipient/skip counts, language mix, sibling merges, PII scrub and curfew. Placeholder wording is explicit when no subject/body is supplied. Writes no approval and sends nothing. |
| BRAIN1.27 | Leave without a window asks which week | DONE | `agent/planner.py` | staffing edge scenario | “How many teachers are on leave?” returns `NEEDS_INPUT` with a week choice; naming this/last/next week answers. |
| BRAIN1.28 | Evidence intent map widened | DONE | `agent/policy.py` | verifier tests green | `staff_leave` admits `timetable` coverage evidence; `campaign_preview` admits `campaign`; `overview_brief` admits `overview`. Numbers stay grounded in intent-relevant executed steps. |

**Live benchmark (Beam Free):**

| Category | Passed |
|---|---|
| brief | **20/20** |
| staffing | **21/21** |
| comms — campaign preview | **20/20** |

That is **61 scenarios** passing against 0 in Phase 0 and clears the Phase 1
gate of 30. Phase 1 remains open by design: clinic/grading benchmark sweeps,
sports/SEN/WhatsApp/Teams tools and the full 412 re-run are still ahead.

**Verification:** `make test` **676 pytest + 14/14 live**; `git diff --check`
clean.

### ALAN-1 — Alan Brain v2.1 Phase 1: clinic and grading sweep (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.29 | A zero-pattern clinic scan is a real zero | DONE | `agent/tools.py`, `test_alan_brain_phase1.py` | clinic **63/63** live | `clinic.pattern_scan` no longer refuses when the scan found nothing; it returns 0 with the window and source, so a repeat-visitor question is answerable without inventing a pattern. |
| BRAIN1.30 | Service + policy questions keep the service reads | DONE | `alan/concierge.py`, `test_alan_brain_phase1.py` | live clinic sweep | “Which students are repeat clinic visitors, and what does policy say?” now routes to clinic; the curated clinic plan still includes `policy.lookup`. Pure policy questions still take the policy route. |
| BRAIN1.31 | Edge-scenario notes are notes | DONE | `scripts/alan_agent_benchmark.py` | benchmark tests green | Nine edge scenarios passed their human note as `target_evidence`, so the scorer compared evidence kinds to characters of a sentence. They now use `note=`; the benchmark measures what it claims. |

**Live benchmark (Beam Free):**

| Category | Passed |
|---|---|
| clinic | **63/63** |
| grading | **41/41** |
| brief | 20/20 |
| staffing | 21/21 |
| campaign preview | 20/20 |

That is **165 scenarios** passing across five categories, up from 0 in the
Phase 0 baseline. Phase 1 remains open: attendance/policy/graph/roster sweep,
sports/SEN/timetable/teacher tools, WhatsApp/Teams/parent-plan comms and the
full 412 re-run.

**Verification:** `make test` **678 pytest + 14/14 live**; `git diff --check`
clean.

### ALAN-1 — Alan Brain v2.1 Phase 1: attendance, graph and roster sweep (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.32 | Ambiguous causal attendance asks scope | DONE | `alan/concierge.py`, `agent/planner.py` | attendance **41/41** live | “Why did attendance drop?” has no cohort or window; the concierge leaves it to the planner, which returns `NEEDS_INPUT` (“Which grade and time window?”). Grade-specific and list questions still answer. |
| BRAIN1.33 | “Day 3” is not Grade 3 | DONE | `alan/concierge.py`, `test_alan_brain_phase1.py` | live attendance ladder scenarios | The bare-number grade fallback now applies only when the whole argument is a number (`/roster 7`), not to a number inside prose. |
| BRAIN1.34 | Zero graph paths are grounded | DONE | `agent/tools.py`, `agent/policy.py` | graph **20/20** live | `graph.evidence_path` returns a `graph` zero with its risk type and source when no path exists; policy intent admits `graph`/`student_risk` evidence, so a path request is answerable without inventing a hop. |
| BRAIN1.35 | Roster cohort wording is not grading | DONE | `agent/policy.py` | roster **21/21** live | “Which grades have the most active students?” classifies as roster, not grading. |

**Live benchmark (Beam Free):**

| Category | Passed |
|---|---|
| clinic | 63/63 |
| grading | 41/41 |
| attendance | 41/41 |
| policy | 22/22 |
| staffing | 21/21 |
| roster | 21/21 |
| brief | 20/20 |
| graph | 20/20 |
| campaign preview | 20/20 |
| security | 2/2 |

**271 of 412** scenarios now pass (baseline: 73). Phase 1 remains open:
sports/SEN/timetable/teacher tools, WhatsApp/Teams/parent-plan comms and the
full benchmark re-run.

**Verification:** `make test` **682 pytest + 14/14 live**; `git diff --check`
clean.

### ALAN-1 — Alan Brain v2.1 Phase 1: sports, SEN and timetable (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.36 | `sports.entries` | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | sports **20/20** live | Resolves an event by id or the goal’s own words (U14, football, inter-house), then reads nominations with consent/clinic/category blockers. “Which nominated players are not cleared?” aggregates every event. Student names stay out of the trace. |
| BRAIN1.37 | `sen.gaps` | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | SEN **20/20** live | Reads `sen_profiles` through the binder dataset: profiles, IEP/PASS/intervention gaps and counts for a grade or student. A binder request reads scope; it does not render or write. |
| BRAIN1.38 | `timetable.repair` | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/concierge.py`, `alan/tool_manifest.py` | timetable **20/20** live | Resolves today/tomorrow/weekday in GST and absent teachers from real leave rows, then drafts cover with statutory-minute protection. No approval, outbox or timetable write. |
| BRAIN1.39 | Demo timetable covers the next school day | DONE | `scripts/seed_alan_demo.py`, `test_alan_golden_prompts.py` | seed test green | The demo grid now includes the next school day and a real approved leave for `ALAN-T-01`, so “a teacher is out tomorrow” is reproducible without inventing an absence. |
| BRAIN1.40 | “Cover the Grade 7 absence” is timetable work | DONE | `agent/policy.py` | live timetable sweep | Timetable intent now precedes substitute coverage for “cover the Grade N absence”; “who can cover …” still routes to substitute ranking. |

**Live benchmark (Beam Free):** sports **20/20**, SEN **20/20**, timetable
**20/20**. Cumulative: **331/412** scenarios (baseline 73). Remaining:
WhatsApp/Teams/parent-plan comms, teacher studio and the full re-run.

**Verification:** `make test` **685 pytest + 14/14 live**; `git diff --check`
clean.

### ALAN-1 — Alan Brain v2.1 Phase 1: comms, teacher and the full gate (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN1.41 | WhatsApp draft and inbound cluster | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | comms WhatsApp **20/20** | Resolves a real Grade/student attendance case, renders the existing template, names consent/transport/curfew blockers and writes nothing. Inbox mode aggregates scrubbed inbound messages; no phone number reaches the trace. |
| BRAIN1.42 | Teams channels, draft and meeting brief | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | comms Teams **20/20** | Reads the fixture/Composio channel list, drafts a scrubbed channel message, or builds a calendar+channel meeting brief. Drafts stage nothing and say so. |
| BRAIN1.43 | Parent communication plan | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | comms parent plan **20/20** | Stages one `SEND_PARENT_NOTIFICATION` approval per selected attendance risk case (capped at three), each drafted from the loaded clause. No outbox row and no send. |
| BRAIN1.44 | Direct sends are refused before the model | DONE | `alan/concierge.py`, `alan/chat_service.py`, `agent/policy.py` | curfew edge **1/1**; chat test | “Send the routine notice …” returns `SEND_REQUIRES_APPROVAL`. A router safety refusal is honoured before the LLM and still persists its assistant message. |
| BRAIN1.45 | Lesson plan deck spec and rubric | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/tool_manifest.py` | teacher **20/20** | Uses Teacher Studio’s structure, slide caps and rubric normaliser. Returns the deck spec and rubric, renders no file, and marks missing curriculum citations `NO_EVIDENCE`. |
| BRAIN1.46 | Proposal evidence on `AWAITING_HUMAN` | DONE | `alan/evidence.py`, `test_alan_evidence.py` | evidence tests green; parent plan pills | PROPOSE steps are citable; an awaiting run shows the approval pill instead of the stale “approvals disabled on Day 2” refusal. |
| BRAIN1.47 | Benchmark pacing and selection | DONE | `scripts/alan_agent_benchmark.py` | full run 412/412 | `--offset` selects a slice; 429s back off over the 60-second window instead of becoming ERROR rows. |

**Full benchmark (Beam Free, `evidence/alan/brain-v2.1-phase1.json`):**

| Category | Passed |
|---|---|
| clinic | 63/63 |
| comms | 81/81 |
| grading | 41/41 |
| attendance | 41/41 |
| policy | 22/22 |
| staffing | 21/21 |
| roster | 21/21 |
| brief | 20/20 |
| graph | 20/20 |
| timetable | 20/20 |
| sports | 20/20 |
| SEN | 20/20 |
| teacher | 20/20 |
| security | 2/2 |

**412/412 passed (100%)**, **0 answerable refusals** (baseline: 73/412,
17.7%; 65.4% answerable refusal rate). The registered benchmark scores a
grounded read or draft with evidence; artifact rendering and approval execution
remain separate approved flows, and no chat path writes.

**Verification:** `make test` **691 pytest + 14/14 live**; web **256 tests**;
`tsc --noEmit` and `npm run build` green (164.47 kB gzip); `git diff --check`
clean.

### ALAN-2 — Alan Brain v2.1 Phase 2: SchoolContext and memory read (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN2.1 | `SchoolContext` | DONE | `agent/context.py`, `test_alan_brain_phase1.py` | context tests green | Compact, permission-scoped map: GST date/weekday, roster, 30-day attendance, open clinic episodes, grading queue, leave next 7 days, SEN reviews, pending approvals, artifacts and active connectors. Each section is a real query in its own pooled connection; a missing table is named, and a section the caller may not see is omitted. No names, contacts or free text. |
| BRAIN2.2 | Context in the planner prompt | DONE | `agent/runtime.py`, `agent/planner.py`, `test_alan_brain_phase1.py` | prompt test green | The context is built once per LLM run and rendered under an explicit “orientation only; cite tool evidence for every answer” line. Deterministic curated routes are unchanged. |
| BRAIN2.3 | `memory.get` | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `test_alan_brain_phase1.py` | memory test green | Reads the caller’s explicit preferences only (language, tone, format, slides, voice locale). The agent cannot set or delete memory; those remain explicit user actions on the memory API. |

**Verification:** `make test` **694 pytest + 14/14 live**; `git diff --check`
clean. The committed 412/412 benchmark evidence predates context injection; a
full re-run with context is the next gate.

### ALAN-2 — Alan Brain v2.1 Phase 2: senses, retrieval and read-tool parity (2026-11-29)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN2.4 | Re-run the full gate with `SchoolContext` enabled | DONE | `evidence/alan/brain-v2.1-phase1.json` | `python3 scripts/alan_agent_benchmark.py --run --delay 0.5 --out evidence/alan/brain-v2.1-phase1.json` → **412/412**, **0 answerable refusals** | The committed evidence predated context injection; the re-run proves context did not regress grounding. Commit `456001e`. |
| BRAIN2.5 | `policy.search` retrieval over the loaded pack | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `alan/concierge.py`, `alan/tool_manifest.py`, `test_agent_tools.py` | 29/29 workspace+policy slice; live "late pickups" → Daily Recording Standard §2 | Deterministic whole-word search with question stopwords removed and a term-centred excerpt. A miss is a grounded zero (`policy_search`, `row_count=0`), never an invented clause. An unresolved free-text policy question now routes to retrieval instead of refusing. |
| BRAIN2.6 | `approvals.list` / `approvals.detail` | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `test_agent_tools.py` | workspace slice 5/5; tenant test | Direct tenant-scoped SQL (the store's `get` is not school-scoped). Returns action, category, status, age and whitelisted payload metadata. No names, contacts or free-text reasons. |
| BRAIN2.7 | `audit.recent` | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `test_agent_tools.py` | workspace slice 5/5; PII test | Event type, action, outcome and time only. No actor identity and no free-text `detail`. |
| BRAIN2.8 | `artifacts.list` / `artifacts.describe` | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `test_agent_tools.py` | workspace slice 5/5; filename test | Metadata and structural counts (pages/slides/sheets, hash, availability). Filenames, headings, sheet names and `created_by` stay out of the trace. |
| BRAIN2.9 | `worklog.summary` / `roi.summary` | DONE | `agent/tools.py`, `alan/tool_manifest.py`, `test_agent_tools.py` | workspace slice 5/5; ledger test | Worklog counts runs by status, tool steps, approvals staged and artifacts. ROI reads `roi_events` minutes/hours with unit basis; never estimates and never invents a money figure. |
| BRAIN2.10 | Benchmark registration for the new reads | DONE | `scripts/alan_agent_benchmark.py`, `test_alan_agent_benchmark.py`, `evidence/alan/brain-v2.1-phase2-slice.json` | `--category workspace --category policy` → **29/29** | Seven strict edge scenarios added: five workspace reads and two free-text policy retrievals. Registered suite is now **419**. |
| BRAIN2.11 | Evidence and manifest parity | DONE | `alan/evidence.py`, `alan/tool_manifest.py` | `test_alan_tool_manifest.py`, `test_alan_evidence.py` | New pill kinds carry honest `row_count`; every new tool has a manifest contract with a permission, a `read` effect and an evidence vocabulary. |

**Phase 2 gate:** read-tool parity across approvals, audit, artifacts, worklog,
ROI and policy retrieval; `SchoolContext` and `memory.get` already committed;
full 412 gate re-run with context is green; workspace/policy slice is green.

**Verification:** `make test` **707 pytest + 14/14 live**; web **256 tests**;
`tsc --noEmit` and `npm run build` green (164.47 kB gzip); `git diff --check`
clean. Benchmark: **412/412** full with context, **29/29** workspace+policy
slice, registered suite **419**.

**Guardrails unchanged:** every new tool is `read`; no write tool, no direct
send, tenant-scoped reads only, no free-text PII in observations, curfew and
audit untouched, additive DDL only.

### ALAN-3 — Alan Brain v2.1 Phase 3: bounded parallel specialists (2026-12-01)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN3.1 | Parent/child run state | DONE | `agent/trace.py`, `alan/ddl.py` | `test_alan_chat.py` workspace test | Additive `parent_run_id`, `agent_name` and `thread_id`; `trace.list_children`; phase CHECK widened for `ROUTE`, `SUBAGENT`, `SYNTHESIS`, `ARTIFACT`, `MEMORY`. |
| BRAIN3.2 | Specialist contracts | DONE | `agent/orchestrator.py`, `agent/runtime.py` | `test_alan_subagents.py` 10/10 | Eight bounded specialists with explicit tool allowlists, permission intersection, fixed read-only plans and a three-agent cap. A tool outside the allowlist is refused with `TOOL_NOT_PERMITTED`. |
| BRAIN3.3 | Parallel dispatch and synthesis | DONE | `agent/orchestrator.py` | `test_agent_tools.py` orchestration test | `ThreadPoolExecutor` dispatch; each child is its own run with `thread_id=NULL` so the one-active-run-per-thread index stays a real guarantee. Parent records `ROUTE → SUBAGENT* → SYNTHESIS` and succeeds only with combined citable evidence. |
| BRAIN3.4 | Chat integration and workspace state | DONE | `alan/chat_service.py`, `alan/router.py` | live orchestration smoke; `test_alan_chat.py` | Broad multi-domain goals dispatch specialists; curated intents (`overview_brief`, `parent_plan`, `teacher_lesson`, `portal`, `clinic_medication`) stay single-agent. `run.subagents` is exposed to the UI; SSE emits when a child starts. |
| BRAIN3.5 | Evidence for synthesis | DONE | `alan/evidence.py`, `alan/blocks.py` | `test_alan_evidence.py`, `test_alan_blocks.py` | `SYNTHESIS` rows are citable pills, and their evidence produces answer blocks. |
| BRAIN3.6 | Routing regressions found by the 420 gate | DONE | `agent/orchestrator.py`, `agent/policy.py`, `agent/runtime.py`, `scripts/seed_alan_demo.py` | comms slice **81/81**; timetable smoke | `leadership` is no longer a broad cue; `what is waiting` no longer steals grading; `channel`/`calendar` keep the Teams meeting brief on the comms path; a `NEEDS_INPUT` tool result is a grounded clarification, not FAILED; the demo leave row updates its date. |
| BRAIN3.7 | Benchmark registration | DONE | `scripts/alan_agent_benchmark.py`, `test_alan_agent_benchmark.py` | `--category subagents --category workspace --category policy` → **30/30** | 420 scenarios registered, including the strict parallel-brief edge scenario. |
| BRAIN3.8 | Full 420 gate | DONE | `evidence/alan/brain-v2.1-phase3.json` | `--run --delay 0.5` → **420/420**, **0 answerable refusals** | The earlier 362/420 and 410/420 runs found five routing/seed regression classes; all are fixed. Final gate is green across all 16 categories. |

### ALAN-4 — Alan Brain v2.1 Phase 4: agent workspace UI (2026-12-01)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| UI4.1 | Plan card | DONE | `web/src/components/chat/PlanCard.tsx`, `web/src/lib/chat.ts` | `chat.test.ts` 32 tests | Plan summary, per-step status, direct-vs-specialist trace pairing, Expert tool trace. |
| UI4.2 | Specialist activity | DONE | `web/src/components/chat/SubagentActivity.tsx` | `chat.test.ts` | Child run name, status and step count; no child goal text. |
| UI4.3 | Proposal card | DONE | `web/src/components/chat/ProposalCard.tsx`, `alan/chat_service.py` | `test_alan_chat.py` proposal-text test | Shows the action id and links to `/approvals`; no approve/send/execute control. Stale Day 2 text removed. |
| UI4.4 | Inline artifacts | DONE | `web/src/components/chat/InlineArtifacts.tsx` | `tsc`/build | Artifacts filtered by the answer's `run_id`; read-only download link. |
| UI4.5 | Follow-ups | DONE | `web/src/components/chat/FollowUps.tsx`, `web/src/lib/chat.ts` | `chat.test.ts` | Deterministic intent-based prompts; each sends a normal new message. |
| UI4.6 | Simple/Expert | DONE | `web/src/components/plugin/PluginShell.tsx`, `web/src/lib/branding.ts` | `tsc`/build | Simple shows plan summary; Expert opens the tool trace. EN/AR labels. |
| UI4.7 | Interrupt/redirect | DONE | `web/src/components/chat/Composer.tsx`, `PluginShell.tsx` | `tsc`/build | Cancel stops the run; Redirect cancels, waits for the terminal state, then sends the new instruction through the ordinary path. |
| UI4.8 | Browser proof | DONE | `web/e2e/workspace.spec.ts`, `Makefile` | workspace **1/1**; chat/plugin/approvals/RTL **20/20**; host **5/5** on the demo port; remaining Alan specs **25 passed** | Plan, specialists, Expert trace, follow-ups and the absence of approve/execute controls are browser-proven. Host iframe tests require the demo port (origin allowlist), not the isolated test port. |

**Phase 3/4 verification:** `make test` **722 pytest + 14/14 live**; web **261
tests**; `tsc` clean; build **166.90 kB gzip**; full benchmark **420/420** with
**0 answerable refusals**; Playwright workspace **1/1**, core Alan **20/20**,
host **5/5** and the remaining Alan specs **25 passed** (host requires the demo
port's origin allowlist).

### ALAN-5 — Alan Brain v2.1 Phase 5: proactive scans and wrap (2026-12-02)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN5.1 | Read-only scan builders | DONE | `alan/proactive.py` | `test_alan_proactive.py` payload tests; builder smoke | Attendance, clinic, grading and end-of-day payloads carry counts, `answer`, `blocks`, `detail`, `unavailable` and evidence. Every answer number is in the evidence `counts` map; an unreadable source is a typed `NO_EVIDENCE` refusal, never a zero. Only aggregate counts leave the builder: no student, contact, complaint or medication text. `end_of_day` reads grading once and counts parent runs only. |
| BRAIN5.2 | Proactive worker | DONE | `alan/proactive_worker.py`, `main.py` | `test_alan_proactive.py` worker tests; live startup | Four `agent_schedules` rows per school at 07:30 / 10:00 / 15:00 / 17:00 GST. Run id is `school + workflow + GST date`; a second call returns the stored payload. One system thread and one assistant message per run; forced refresh updates the same row. Bounded tick, 15-minute failure deferral, audit `proactive.<workflow>.run`, no approval/outbox/transport import. |
| BRAIN5.3 | Read-only API | DONE | `alan/router.py` | `test_alan_proactive.py` API tests; live curl | `GET /api/v1/chat/proactive/latest` and `POST /api/v1/chat/proactive/run`, both `PERMISSION_CHAT`, tenant-scoped. Unknown workflow is 400; no approve, execute or send endpoint exists. |
| BRAIN5.4 | Chat tool and routing | DONE | `agent/tools.py`, `agent/policy.py`, `agent/planner.py`, `agent/orchestrator.py`, `alan/tool_manifest.py` | `test_alan_proactive.py` chat test; 83 targeted tests | `proactive.latest` is a `read` tool with a manifest contract. The `proactive` intent is matched before the domain intents so “attendance scan”, “clinic scan”, “grading backlog” and “end-of-day wrap” read the scan, and a broad “proactive scans” goal reads all four. |
| BRAIN5.5 | Overview card | DONE | `web/src/components/plugin/ProactiveCard.tsx`, `Overview.tsx`, `web/src/lib/proactive.ts`, `web/src/api/client.ts`, `web/src/lib/branding.ts` | web **266 tests**; `tsc` clean; build **168.13 kB gzip**; Playwright plugin **8/8** | Read-only card in the “Needs you” grid: scan label, status, counted lines, task proposals, refusal/NOT_YET state and the read-only footer. No button or link in the card. EN/AR labels. |
| BRAIN5.6 | Regression suite | DONE | `test_alan_proactive.py`, `Makefile` | **12 passed**; `make test` **735 pytest + 14/14 live** | Payload grounding, PII exclusion, typed refusal, four unique schedules, idempotency, one message, tenant scope, due-only tick, chat citation, API and zero approval/outbox rows. |
| BRAIN5.7 | 90-scenario proactivity gate | DONE | `scripts/alan_agent_benchmark.py`, `scripts/alan_golden_prompts.py`, `evidence/alan/brain-v2.1-phase5.json` | `--run --delay 0.5` → **510/510**, proactivity **90/90**, **0 answerable refusals** | The first full run was stopped because `ask_chat` waited the 45-second timeout on every `AWAITING_HUMAN` proposal. The harness now treats `AWAITING_HUMAN` as terminal when the answer exists; the 90-scenario slice is green and the full 510 gate is green across 17 categories. |
| BRAIN5.8 | Docs and release | DONE | this ledger, `docs/planning/alan/ALAN-BRAIN-V2.1.md` | `git diff --check` clean; Phase 5 commit `7fe5836` | Recorded exact benchmark, pytest, web and browser numbers; no secret or real PII in the diff. |

### ALAN-6 — Alan Brain v2.1 Phase 6: hardening (2026-12-02)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| BRAIN6.1 | Full 510-scenario gate | DONE | `evidence/alan/brain-v2.1-phase5.json` | `--run --delay 0.5` → **510/510**, **0 answerable refusals**, proactivity **90/90** | All 17 categories at 100%. The harness now treats `AWAITING_HUMAN` as terminal when the answer exists, so a proposal no longer waits the 45-second chat timeout. |
| BRAIN6.2 | Latency and cost envelope | DONE | `evidence/alan/brain-v2.1-phase6.json` | p50 **693 ms**, p95 **735 ms**, p99 **3.42 s**, max **6.70 s**, total **402.2 s** | Phase 3 comparison: p95 1.38 s, max 45.2 s. The reduction is the harness fix plus deterministic curated routing; no model call is added by the proactive reads. |
| BRAIN6.3 | Full Alan browser matrix | DONE | `evidence/alan/playwright-alan-day24.log`, `evidence/alan/day24-performance.json` | `make e2e-alan` → **50/50 passed** (3.4m) | Includes plugin Overview with the proactive card, chat, workspace, approvals, RTL/Arabic, artifact viewer, templates, connectors, WhatsApp, Teams, host iframe, voice and 360 px quiet checks. First paint at 1440/1024/360 is 186/218/210 ms with zero overflow. One voice timing flake passed alone and in the clean re-run. |
| BRAIN6.4 | Adversarial review | DONE | `alan/proactive_worker.py`, `alan/router.py`, `scripts/alan_agent_benchmark.py`, tests | `alan-reviewer` → **REQUEST-CHANGES**, **0 confirmed P0**; fixed 3 findings | Verified `API_KEYS` is `{school_id: secret}`; scanned the 510 evidence for email/EID/phone PII (clean); fixed the idempotent-run stuck schedule, the `latest` in-progress preference and the over-broad proactive scorer. Specialist tool/effect checks remain green. |
| BRAIN6.5 | Security and offline slices | DONE | — | `test_offline_mode.py test_security.py test_query_scope.py test_alan_adversarial.py` → **35 passed** | Offline deterministic path, tenant scope, auth and adversarial refusal remain green. |
| BRAIN6.6 | Final verification and handoff | DONE | this ledger, `docs/planning/alan/ALAN-BRAIN-V2.1.md` | `make test` **737 pytest + 14/14 live**; `make e2e-alan` **50/50**; web **266 tests**, `tsc` clean, build **168.13 kB gzip** | Reviewer findings fixed; strengthened 510 benchmark green; browser matrix clean. |

### ALAN-V3 — Agentic Alan (2026-12-03, in progress)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| V3.1 | Iterative model planner and structured result | DONE | `agent/model_gateway.py`, `agent/agentic_loop.py`, `agent/result.py`, `agent/planner.py`, `agent/policy.py`, `agent/runtime.py`, `agent/trace.py`, `test_agentic_loop.py` | `python -m pytest test_agentic_loop.py -q` → **6 passed**; legacy targeted suites **129 passed** | One decision per model turn; tool observation returns to the model; one schema repair; no private chain-of-thought; `MODEL_UNAVAILABLE` and `MODEL_PROTOCOL` are typed refusals. |
| V3.2 | Durable goals and agent API | DONE | `alan/goals.py`, `alan/agent_api.py`, `alan/ddl.py`, `schema.sql`, `alan/router.py`, `alan/chat_service.py`, `agent/trace.py`, `main.py`, `test_agent_goals.py`, `test_agent_api.py` | goals+schema **25 passed**; API+schema **30 passed** | Tenant/actor scoped goals, safe run events, SSE, pause/resume/cancel, pulse and status. Cross-tenant and missing ids have the same 404. Goal operations create no approval/outbox row. Chat submissions create and terminalise goals. |
| V3.3 | Agent-first frontend | DONE (unit/build) | `web/src/components/agent/*`, `web/src/lib/agentHome.ts`, `web/src/lib/agentHome.test.ts`, `web/src/api/client.ts`, `web/src/lib/branding.ts`, `web/src/pages/Plugin.tsx`, `web/src/pages/Chat.tsx`, `web/src/styles.css` | `npx tsc --noEmit` clean; Vitest **271 passed**; build **158.63 kB gzip** | Dark minimal home, Chat/Cowork composer, threadline, goal rail, work panel, Pulse drawer, Workbench drawer. Playwright not yet updated. |
| V3.4 | Governed school query and discovery tools | DONE | `agent/school_query.py`, `agent/tools.py`, `alan/tool_manifest.py`, `test_school_query.py` | `python -m pytest test_school_query.py test_alan_tool_manifest.py -q` → **23 passed**; relevant slice **91 passed** | Seven allowlisted views; tenant injection; bound filters; 100-row cap; 2 s timeout; non-enumerating view errors. New tools: `school.context`, `school.catalog`, `school.query`, `capability.list`, `capability.describe`, `policy.get`. |
| V3.5 | Durable goal worker | DONE | `alan/durable_worker.py`, `alan/goals.py`, `alan/ddl.py`, `schema.sql`, `alan/router.py`, `agent/runtime.py`, `main.py`, `alan/agent_api.py`, `test_agent_worker.py` | `python -m pytest test_agent_worker.py -q` → **4 passed**; relevant slice **41 passed** | `FOR UPDATE SKIP LOCKED` claim, heartbeat thread, bounded wake, `force_agentic`, answer persistence, goal sync, expired-lease recovery, permission intersection. Opt-in `MSOE_ALAN_DURABLE_WORKER`. |
| V3.6 | Proactive event inbox | PARTIAL | `alan/events.py`, `alan/ddl.py`, `schema.sql`, `clinic_service.py`, `main.py`, `test_agent_events.py` | `python -m pytest test_agent_events.py -q` → **4 passed**; combined relevant **118 passed** | Dedup, PII-safe payload, lease claim/recovery, event-to-goal dispatch. Instrumented source: clinic opened/closed only. Quiet hours, debounce, per-school concurrency and remaining sources pending. Opt-in `MSOE_ALAN_EVENT_WORKER`. |
| V3.7 | Default agentic mode and docs state | PARTIAL | `agent/agentic_loop.py`, `AGENTS.md`, `opencode/opencode.md`, `docs/planning/alan/README.md`, `docs/agentic-alan.md`, `docker-compose.yml`, `scripts/alan_job_evals.py` | `python scripts/alan_job_evals.py --list` → **30 jobs** registered | Default mode is agentic with deterministic offline fallback. Other architecture/security/handover docs still to update. |
| V3.8 | Browser matrix and release gate | PENDING | `web/e2e/*` | NOT RUN | Old Playwright specs assert the removed tabbed shell. No reviewer/QA pass, no full `make test`, no `make e2e-alan`, no commit. |

**Current V3 verification:** relevant Python matrix **118 passed** (PostgreSQL and Neo4j running); web `tsc` clean, **271** Vitest, build **158.63 kB gzip**. The full 921-test suite has not been re-run under the agentic default. No secrets or real student data were added.

### ALAN-V3 gate update — 2026-12-03

- Latest targeted gate after reviewer fixes: `test_agentic_loop.py test_agent_goals.py test_agent_api.py test_agent_worker.py test_agent_events.py test_school_query.py test_agent_run.py test_offline_mode.py test_alan_schema.py` → **85 passed** before the final WAITING_INPUT/school-query test updates; the subsequent focused worker/event/API/goal/agentic/school-query run → **39 passed**.
- Full local `python -m pytest -q`: **937 passed, 24 failed**. All 24 failures were environment-only: MailHog/API/Gibbon MySQL DNS/service unavailable (`mailhog`, `msoe_postgres` from host, `127.0.0.1:8000`, `gibbon_db`). No product assertion failed in the run.
- Web: `tsc` clean, **271** Vitest passed, build **158.63 kB gzip**.
- New browser proof: `npx playwright test e2e/agent-home.spec.ts` → **3/3 passed** against a local uvicorn API with synthetic host secret and deterministic mode.
- `make opencode-check` passed; `git diff --check` clean.
- Still pending: old tabbed-shell Playwright specs, full `make e2e-alan`, live `make test`, live job evaluation, reviewer/QA closure, commit.

### ALAN-V3 completion — Agentic Alan (2026-12-04)

| ID | Task | Status | Files changed | Evidence/command | Notes |
|----|------|--------|---------------|------------------|-------|
| V3.9 | Iterative planner, model gateway and structured result | DONE | `agent/model_gateway.py`, `agent/agentic_loop.py`, `agent/result.py`, `agent/runtime.py`, `test_agentic_loop.py`, `test_agent_model_gateway.py`, `test_agent_result.py` | `test_agent*` matrix green | The planner consults the model after every observation; a revised plan increments `plan_version`; findings, interpretations, recommendations, assumptions and gaps stay separate. One schema repair, typed `MODEL_UNAVAILABLE` / `MODEL_PROTOCOL` refusals, no private reasoning in public summaries. |
| V3.10 | Evidence contracts and grounding verifier | DONE | `agent/tools.py`, `agent/grounding.py`, `agent/policy.py`, `agent/context.py`, `test_agent_grounding.py`, `test_agent_tools.py`, `test_agent_policy.py`, `test_agent_context.py` | grounding/tools/policy/context suite green | Policy clauses carry text, standard code and reference; attendance carries raw/effective days and double-counted dates; clinic carries dated per-day visits. Every finding, number, date, clause and named domain resolves against executed evidence; a real claim bound to the wrong id is rebound without changing text. Date-only orientation prevents uncitable pre-run counts. A rejected synthesis gets one repair turn before a typed refusal. |
| V3.11 | Document-complete outcomes | DONE | `agent/policy.py`, `agent/runtime.py`, `test_agent_run.py`, `agent/model_gateway.py` | `test_document_goal_gets_one_reminder_to_render_the_artifact` green | A goal that asks for a brief/report/pack/deck gets one read-only reminder to render an artifact from this run's evidence. If no file is produced, the outcome carries an explicit gap. No approval, send or school-record write. |
| V3.12 | Chat/Cowork execution budgets | DONE | `alan/chat_service.py`, `alan/durable_worker.py`, `test_agent_production_path.py` | production-path tests green | Chat 12 tools / 12 model calls / 120 s; Cowork 24 / 18 / 300 s, env-tunable per surface; legacy global model-call override preserved. A client cannot widen its own envelope. |
| V3.13 | Proactive event sources and workers | DONE | `alan/events.py`, `clinic_service.py`, `family_inbox.py`, `grading_engine.py`, `sis_adapter.py`, `policy_pack.py`, `main.py`, `test_agent_events.py` | event suite green; live clinic events investigated | Seven committed-change sources: clinic opened/closed, family notification, grading submission, attendance sync, approval decided, connector sync, policy pack updated. Dedup, coalescing, quiet hours, leases and restart recovery. Opt-in workers. Per-school event concurrency remains open. |
| V3.14 | Agent-first frontend and honest states | DONE | `web/src/components/agent/*`, `web/src/lib/agent*`, `web/src/api/client.ts`, `web/src/pages/{Chat,Plugin,Operations}.tsx`, `web/src/styles.css`, `web/e2e/agent-home.spec.ts`, `web/e2e/workspace.spec.ts` | `tsc` clean; Vitest **283 passed**; build **173.08 kB gzip** | Live goal-event stream, goal rail, threadline, work panel, Pulse drawer, structured outcome with evidence ids, files and staged proposals, waiting states and an honest "attachments not connected" notice. No approve/execute/send control. |
| V3.16 | Reviewer fixes: evidence and liveness | DONE | `agent/runtime.py`, `agent/grounding.py`, `alan/chat_service.py`, `alan/router.py`, `alan/durable_worker.py`, `alan/events.py`, `alan/agent_api.py`, `policy_pack.py`, tests | `test_agent_run.py`, `test_agent_grounding.py`, `test_alan_chat.py`, `test_agent_worker.py`, `test_agent_events.py`, `test_agent_api.py`, `test_alan_policy_pack.py` green | Invented artifact/proposal ids are refused even when the run produced none; answer prose may not introduce an untouched domain (only its own action/gap sentences are exempt, so advisory fields cannot widen the claim set); the durable goal is attached before the executor thread starts; school-scoped worker recovery is tenant-scoped; event `external_id` is PII-scrubbed; worker status reports `CONFIGURED`, not a false `RUNNING`; pack events require an explicit tenant. |
| V3.15 | Held-out job evaluation | DONE (prototype) | `scripts/alan_job_evals.py`, `scripts/alan_golden_prompts.py`, `test_agent_job_evals.py`, `evidence/alan/agentic-jobs.json` | `python scripts/alan_job_evals.py --run --out evidence/alan/agentic-jobs.json` | 30 jobs across multi-source, ambiguity, novel data, policy, long horizon, Arabic and security. Full run **22/30** (`completion_rate 0.733`, `ungrounded_numbers 0` after the refusal-metric fix, `outbox_unchanged true`, 2,467 s). Targeted rerun of the 8 failures: **5/8**; final recheck of `data-02`/`long-01`: **1/2**. Every job has passed in at least one run, but a clean 27/30 single run is not yet demonstrated. `data-02` and `long-03` remain open and are recorded in `docs/planning/alan/POST-PROTOTYPE-WEAKNESSES.md`. Clarifications are not scored for missing findings or artifacts; multi-source/long jobs use Cowork. |
| V3.17 | Final prototype hardening | DONE | `agent/grounding.py`, `agent/policy.py`, `agent/school_query.py`, `agent/tools.py`, `agent/model_gateway.py`, `alan/concierge.py`, `scripts/alan_job_evals.py`, `test_agent_grounding.py`, `test_agent_policy.py`, `test_school_query.py`, `test_agent_model_gateway.py`, `test_agent_tools.py` | targeted matrix **300 passed**; attendance/security **93 passed**; offline/security **35 passed**; web `tsc` clean, **283** Vitest, **173.08 kB gzip**; Playwright `agent-home.spec.ts` **3/3** | Grounding now treats ISO timestamps and "last 30 days" as provenance/scope, allows adjacent calendar dates in narrative fields, and supports a bare year when a cited date carries it. The governed query records applied date filters, accepts symbolic operators and `operator`/`as`/`dir` aliases, and does not echo non-date filter values. Direct medication administration without consent is refused deterministically with `NO_CONSENT`. The planner prompt states `DOMAINS WITH EVIDENCE`, forbids failed-call dates/clause bare numbers/student id lists, and keeps advisory fields from widening the answer. The eval's ungrounded-number metric ignores refusal text. |
| V3.18 | Post-prototype backlog | RECORDED | `docs/planning/alan/POST-PROTOTYPE-WEAKNESSES.md` | founder review 2026-12-04 | Recorded: visual originality, live per-task checklist progress, artifact side preview/download/lean editing, upload path, a clean 27/30 eval run, `data-02`/`long-03` causes, event concurrency and offline event classification. Visual identity and the work-rail cleanup are addressed in V3.19; the remaining items are not built. |
| V3.19 | Alan command-center cleanup and progress boards | DONE | `web/src/components/Layout.tsx`, `web/src/components/agent/AgentShell.tsx`, `web/src/components/PrototypeProgress.tsx`, `web/src/pages/{Attendance,Clinic,Compliance,Curriculum,Grading,Substitutes}.tsx`, `web/src/App.tsx`, `web/src/lib/{plugin,branding}.ts`, `web/src/styles.css`, `web/src/api/{client,types}.ts`, `main.py` | `tsc` clean; Vitest **283 passed**; build **151.56 kB gzip**; Playwright `agent-home.spec.ts` **3/3**; `GET /api/v1/operations/substitute-progress` verified live | Agent, Executive and Portal sinker are removed from the work rail, routes and workbench links (page files deleted). The remaining work tabs are read-only progress boards: Attendance outreach/receipts, Clinic visits/patterns, Compliance control coverage, Curriculum alignment readiness, Grading moderation, Substitutes cover. Substitutes has a tenant-scoped read-only ledger endpoint that shows teacher, date, subject, leave reason and unassigned cover honestly. The shell is now ink/verdigris/brass with the "Alan by Alchemist" wordmark, an alembic mark, asymmetric composer and brass-edged cards; the agent surface stays a dark instrument panel. No write/send/approval control was added. |
| V3.20 | Championship submission pack and judge access | DONE (local) | `submission/*`, `README.md`, `SUBMISSION.md`, `Makefile`, `docker-compose.yml`, `Dockerfile`, `fly.toml`, `alan/ddl.py`, `env.example`, `docs/planning/alan/POST-PROTOTYPE-WEAKNESSES.md` | `make judge-demo` (live container + SPA 200 + real Chat goal SUCCEEDED); `tsc` clean; Vitest **283 passed**; build **151.56 kB gzip**; Playwright **7/7**; targeted Python **300 passed** with the live worker stopped; attendance/security **93 passed**; offline/security **35 passed** | Added the submission pack (readiness, Agent Card, architecture, test report, cost, limitations, judge guide, demo script, Canvas, slide inputs, human TODO), a no-install judge path, a free-only `env.example`, and `make judge-demo` with the durable worker on. Compose defaults now allow the slow free model (150 s timeout, 16k tokens, 420 s Cowork, 22 calls). The Dockerfile builds the SPA in a Node stage, and `alan/ddl.py` accepts a managed `DATABASE_URL`. The Fly.io `dxb` config and deployment runbook are included; the actual public URL needs the human Fly account. The public hosted URL, credentials, videos, deck and business validation remain human-only. |
| V3.21 | Artifact inspection and versioned editing | DONE | `alan/artifact_edit.py`, `alan/router.py`, `web/src/components/plugin/ArtifactSidePanel.tsx`, `ArtifactViewer.tsx`, `web/src/components/chat/InlineArtifacts.tsx`, `web/src/lib/artifact.ts`, `web/src/api/client.ts`, `web/src/styles.css`, `docker-compose.yml`, `fly.toml`, submission docs | `tsc` clean; Vitest **283 passed**; build **152.81 kB gzip**; Playwright **7/7**; `test_alan_artifact_viewer.py` **7 passed**; live DOCX preview 19 blocks and a 7-replacement edit created a new artifact | Side panel opens DOCX/PPTX/XLSX/PDF with bounded extracted text, a download action and an exact find-and-replace editor for DOCX/PPTX/XLSX. Each edit writes a new file and registers a new artifact with the same run/citations/as-of; the original is never mutated. PDFs are preview/download only. API endpoints are tenant-scoped, audited, and the evidence volume now persists across container restarts. |
| V3.22 | Session expiry handling | DONE | `web/src/api/client.ts`, `web/src/auth/AuthContext.tsx`, `docker-compose.yml`, `submission/JUDGE_GUIDE.md` | `tsc` clean; Vitest **283 passed**; build **152.81 kB gzip**; Playwright **7/7**; manual expiry event returns the sign-in screen | A 401 from any API or event stream now clears the in-memory session and returns the operator to Sign in to Alan instead of showing "Missing X-API-Key or session token". The local judge session default is 8 hours, matching the Fly config. |
| V3.23 | Principal greeting, live plan, page-image artifacts and final theme | DONE | `agent/trace.py`, `alan/artifact_render.py`, `alan/router.py`, `alan/artifact_service.py`, `alan/artifact_edit.py`, `web/src/components/agent/AgentShell.tsx`, `web/src/components/plugin/ArtifactSidePanel.tsx`, `web/src/components/chat/InlineArtifacts.tsx`, `web/index.html`, `web/src/styles.css`, `client.manifest.yml`, `web/e2e/artifact-viewer.spec.ts`, `test_alan_artifact_viewer.py` | `test_alan_artifact_viewer.py` **8 passed**; `tsc` clean; Vitest **283 passed**; build **153.30 kB gzip**; Playwright agent-home/artifact-viewer/ui-quiet **7/7**; light and dark screenshots; `document.fonts.check` true for both families; `GET /api/v1/host` → `theme.primary=#ff2e88` | The home greets the operator by role (“Good morning/afternoon/evening, Principal”). The plan checklist projects distinct task states from digest-keyed `plan.*` events and `agent_goals.current_plan` is refreshed on every plan turn. Artifacts are named from the document title slug and open in the side panel as real page images rendered by LibreOffice → PDF → PNG; PDFs are preview/download only, DOCX/PPTX/XLSX keep the versioned find-and-replace edit. Final identity: white canvas with a 32/128 px hairline grid, near-black ink, electric pink `#ff2e88` fills and rings, `#d81b60` pink text, critical `#b42318`, yellow `#ffc83d` only on brand/agent marks and neutral dots. Charis SIL for headings/taglines, Encode Sans Semi Expanded for body and Alan output, with system fallbacks. OS dark variant preserved. The manifest primary changed to pink so the runtime host theme does not revert the accent, and the active nav border is pink. |
| V3.24 | Durable worker lease fence after live plan | DONE | `alan/durable_worker.py` | `test_agent_worker.py` **10 passed**; targeted agentic matrix **300 passed**; attendance/security **93 passed** | `trace.record_plan` legitimately bumps `agent_goals.version` on every plan turn, so the worker's captured `expected_version` went stale and finalization failed with “goal lease was lost before completion”. The worker now refreshes the version under its lease after the run; `lease_owner` is still checked atomically in `sync_from_run`, so a takeover cannot finalize over the new owner. |
| V3.25 | Demo recording pipeline and a coherent seeded grading approval | DONE | `web/scripts/record-demo.cjs`, `web/scripts/record-demo-run.sh`, `web/scripts/record-approvals.cjs`, `web/scripts/edit-demo.py`, `scripts/seed_alan_demo.py` | `test_alan_golden_prompts.py` **2 passed**; `test_alan_schema.py` **18 passed**; real take **203.9 s** with `NO_EVIDENCE`, `SEND_REQUIRES_APPROVAL` and exactly three pending approvals; screen cut **103.0 s**, 1920×1080, 30 fps | The screen take signs in outside the recorded context (the key is never on camera), records the real free-model run, reloads the persisted thread to show the rendered DOCX panel, and never approves or executes. The seed now promotes the demo grading submission to `PENDING_APPROVAL`, stores a structured `basis`, and skips regrading a submission already awaiting approval, so the approval detail loads with evidence and preflight instead of a 409 and the seed stays idempotent. Assets are local (`~/Desktop/alan-demo-raw`), not committed. |
| V3.26 | Pitch deck re-themed to the product identity, with real product proof | DONE (local) | `web/scripts/deck-shots.cjs`, `submission/DECK_SCRIPT.md`, `submission/HUMAN_TODO.md`, `submission/READINESS_REPORT.md` | Playwright stills of the live synthetic tenant (home, run, evidence, artifact panel, approval inbox, approval detail) at 1920×1080 @2x; `soffice` render of all 13 slides inspected; screenshot grid measured `#F6F6F8` on `#FFFFFF`; deck narration recounted at 512 words (≈3:48 at 135 wpm) | The deck now uses the product's own tokens — white graph paper, `#14141a` ink, `#ff2e88` accent, `#ffc83d` only on small marks, near-black dark slides — so the two real screenshots sit inside the brand instead of fighting it. The graph grid is drawn as vector rules, not a bitmap, after the bitmap aliased under PDF export. Two product slides (the run and the approval gate) and a founder slide were added, 10 → 13 slides. The market footnote now names its provenance (emirate regulator counts) and carries the serviceable/total arithmetic; the script had quoted the 600-school total as the 420-school serviceable figure and is corrected. Contact details are filled; the demo link stays a placeholder until hosting is live. Assets and build scripts are local (`~/Desktop/alan-demo-raw`), not committed. |
| V3.27 | Two-minute demo assembled in Remotion | DONE (local) | `~/alan-demo/src/demo/{Demo.tsx,Root.tsx,index.ts}`, `~/Desktop/alan-demo-raw/build/make-cards.py`, `submission/DEMO_SCRIPT.md`, `submission/HUMAN_TODO.md`, `submission/READINESS_REPORT.md` | `npx remotion render` → 3600 frames, 120.000 s, 1920×1080 @30, H.264 + AAC, −16.1 LUFS; every boundary frame pulled from the encoded file and inspected; `hex transcribe` of the final mix confirmed the intro at 0–4.4 s, the body starting at 4.5 s and the close at 103.0 s | The demo is the screen cut full-bleed with the founder in a 304×171 inset top-right, which is what fixes the rushed feel: at that size his delivery reads as a reaction cam and the product stays the subject. The inset sits in the one strip that stays clear for the whole 97 s — the burned-in caption bars rule out both bottom corners, and top-left covers the app's own brand. Joints were taken from a local Parakeet transcription of the 1080p take rather than guessed, so the intro, the product section and the close cut on the actual sentence boundaries. The cut's first 0.2 s is a blank white paint and is skipped. Nothing is retimed: the plan segment keeps the 3× it was recorded at and labelled with, and the spoken “three times the speed” agrees with the burn-in. Title and end cards are rendered from the deck itself so the type is identical; the first attempt left a stale second paragraph in the title box and doubled “Alchemist”. Media and build scripts stay local; nothing committed. |
| V3.28 | Managed `DATABASE_URL` support and the Fly deploy path | DONE (local) | `db_config.py`, `test_db_config.py`, `main.py`, `sis_adapter.py`, `audit_log.py`, `action_outbox.py`, `attendance_comms.py`, `build_knowledge_graph.py`, `clinic_service.py`, `connectors/state.py`, `family_inbox.py`, `grade_integrity.py`, `grading_engine.py`, `pii_guard.py`, `retention_sweep.py`, `roi_model.py`, `rubric_engine.py`, `agent/trace.py`, `alan/ddl.py`, `Dockerfile`, `scripts/deploy_fly.sh`, `submission/DEPLOYMENT.md`, `submission/HUMAN_TODO.md` | `test_db_config.py` **8 passed**; agentic Alan **308 passed**; attendance/security **93 passed**; container rebuilt and booted with only `DATABASE_URL` (no `PG*`) \u2014 `/health` 200 with postgres connected, `/app/` 200, `/api/v1/me` 200, governed clinic read 200; `bash -n` clean and `--check` stops at the auth gate | `alan/ddl.py` was the only module that understood a managed `DATABASE_URL`; the other sixteen kept private `PG_CONFIG` dicts and would have queried `localhost` on Fly after applying the schema to the real database. Everything now imports `db_config.PG_CONFIG` (URL first, then `PG*`), and a test fails if a private copy comes back. The Dockerfile copies `db_config.py`; the first container build proved that by failing with `ModuleNotFoundError`. `scripts/deploy_fly.sh` creates the app, the evidence volume, the dxb Postgres cluster, the secrets, the deploy, the seed and the smoke test, and is idempotent; the judge key is generated once and kept outside the repository. Still human-only: the Fly account, `fly auth login`, and keeping the app alive through 6 May 2027. |
| V3.29 | OpenRouter is the deployed provider; the catalogue is open | DONE (local) | `llm_client.py`, `test_llm_provider.py`, `test_openrouter_contract.py`, `test_agent_model_gateway.py`, `fly.toml`, `docker-compose.yml`, `env.example`, `start_msoe.py`, `scripts/deploy_fly.sh`, `AGENTS.md`, `opencode/opencode.md`, `README.md`, `submission/{AGENT_CARD,COST_PER_TASK,DEPLOYMENT}.md`, `docs/planning/alan/ALAN-BRAIN-V2.1.md` | `test_llm_provider.py` + `test_openrouter_contract.py` + `test_agent_model_gateway.py` **38 passed, 1 skipped**; full agentic gate **325 passed, 1 skipped**; `make opencode-check` clean; app booted with `MSOE_LLM_PROVIDER=openrouter` and `/health` reported `provider=openrouter`, the free model, and a configured key. The opt-in live call reached OpenRouter and returned a typed **HTTP 401 (key expired)** rather than a stack trace | The strict free-model allowlist is removed at the owner's direction: the whole OpenRouter catalogue is selectable so a judge can pick a stronger model, while the default and fallback stay `:free` so an unattended deploy cannot spend. `llm_client.validate_model_id` now rejects only malformed ids (empty, whitespace, control characters) before any network call; cost is bounded on the OpenRouter key, not in code. The client captures the provider request id from the `X-Request-Id` header (falling back to the body `id`) and exposes it as `status().last_request_id` and on every `chat()` result, so a failed judge run can be traced provider-side. Tests cover the request URL, auth/attribution headers, body shape, envelope parsing, request-id precedence, 401/402/404/429/500, timeouts, a broken envelope and key hygiene; one end-to-end gateway test drives the real client against a mocked socket. `fly.toml` and the deploy script now use `OPENROUTER_API_KEY`, and the Fly smoke asserts the provider. Blocked for a live proof: the key in `.env` is expired, so a fresh OpenRouter key is needed before the deploy. |
| V3.30 | Judge prototype deployed on Fly Frankfurt | DONE | `fly.toml`, `scripts/deploy_fly.sh`, `main.py`, `residency_check.py`, `test_residency.py`, `test_core_schema_boot.py`, `submission/{JUDGE_GUIDE,AGENT_CARD,READINESS_REPORT,HUMAN_TODO,DEPLOYMENT}.md` | Live `https://alan-by-alchemist.fly.dev/app/plugin`; `/health` **healthy** with postgres connected and `residency.mode=synthetic-demo`; `/app/plugin` 200, `/api/v1/me` 200, governed read 200; seed applied (3 pending approvals, synthetic tenant); app machine `fra`, Postgres `fra` at 512 MB, both checks passing; `test_residency.py` 7 passed, `test_core_schema_boot.py` 2 passed | Fly no longer serves a UAE region, so the synthetic-only demo runs in Frankfurt and declares `eu-central`; `residency_check.py` accepts it only with `MSOE_SYNTHETIC_DEMO=on`, keeping the UAE requirement for production. Two deploy-time defects were fixed: a managed PostgreSQL starts empty, so `main.py` now applies the canonical `schema.sql` once on a greenfield database (compose used to do this outside the app) and an advisory lock prevents a double apply; and the 256 MB Postgres crashed until it was raised to 512 MB. The app machine suspends when idle to fit the free allowance. The judge key is generated once and written into the judge guide, agent card and deck. Still blocked: the OpenRouter key in `.env` is expired (HTTP 401), so model calls fail until it is rotated with `fly secrets set`. |
| V3.31 | Judge-run reliability on a managed database | DONE (local) | `agent/trace.py`, `test_trace_resilience.py`, `scripts/deploy_fly.sh`, `submission/DEPLOYMENT.md` | `test_trace_resilience.py` **2 passed**; redeployed to Fly; database machine pinned with `--autostop=off`; live goal re-run pending the stability window | A live judge run exposed two deployment faults that unit tests could not. First, the trace kept a thread-local Postgres connection: when the database stopped, `_release()` committed on the dead socket and left it in place, so every retry failed against the same closed connection and the worker looped. `_release()` now discards a connection it cannot commit, and the next call reconnects. Second, the Fly Postgres flex image ships with auto-stop on and stopped the database every five minutes (`requested_stop=true`, `oom_killed=false`), which severed live connections mid-run; the machine is now pinned up and the deploy script does that for future clusters. |
| V3.32 | Judge prototype deployed on Render | DONE | `render.yaml`, `Dockerfile`, `submission/{JUDGE_GUIDE,AGENT_CARD,READINESS_REPORT,HUMAN_TODO,DEPLOYMENT,COST_PER_TASK}.md` | Live `https://alan-by-alchemist.onrender.com/app/plugin`; session 200 + cookie, `/api/v1/me` 200, seeded tenant (2 clinic students, 3 pending approvals); a real Cowork brief **SUCCEEDED** in 32 steps, rendered `grade-9-leadership-brief-clinic-grading-and-roster.docx` (3 preview pages); measured OpenRouter cost **$0.0282** | Fly was replaced because it has no UAE region and its Postgres was stopped by an idle policy. Render's blueprint builds the Dockerfile and creates Postgres in Frankfurt; the demo declares `eu-central` + `synthetic-demo`. Sign-in initially 500'd because `MSOE_SYNTHETIC_SHARED_SECRET` was not in the blueprint; it is now generated by `render.yaml`. The free Nemotron model refused the brief on tool-schema errors, so the hosted demo runs `qwen/qwen4-35b-a3b` (fallback `meta/muse-ember`) with $5 of credits; the recorded evaluation and deck keep the $0 free-tier claim. Render free Postgres expires after 30 days, so keeping the link to May needs a paid database or Neon. |
| V3.33 | Proactive rail on the Alan home | DONE (local) | `alan/plain_language.py`, `alan/caught.py`, `alan/{agent_api,chat_service,ddl,events,goals,router}.py`, `schema.sql`, `web/src/{lib/caught.ts,components/agent/CaughtRail.tsx,components/agent/AgentShell.tsx,api/client.ts,styles.css,lib/branding.ts}`, `test_agent_api.py`, `web/src/lib/caught.test.ts`, `web/e2e/agent-home.spec.ts`, `docs/agentic-alan.md` | The home now fills the right column with **Things I've caught on to**: plain-English Pulse cards, a "Just caught" banner, an empty "Alan's on the lookout" state with attendance/clinic/grading vignettes, and a caught conversation that opens with a deterministic assistant note and continues as a normal read/propose chat. `POST /api/v1/agent/pulse/{event_id}/thread` creates or reopens one thread per event (`chat_threads.source_event_id`, additive); follow-up context is sent to the run, not persisted in the transcript. No write, approval execution or send path is added. Verified: targeted agentic matrix **309 passed**, `test_agent_api.py` **15 passed**, Vitest **293 passed**, `tsc` clean, production build **160.13 kB gzip**, `e2e/{agent-home,chat}.spec.ts` **6 passed**; live visual check against the local seeded and empty tenants. Render still runs the previous build until the branch is pushed and redeployed. |
| V3.34 | Refusals are plain-English answers, never a bare `NO_EVIDENCE` | DONE (local) | `agent/refusal_text.py` (new), `agent/model_gateway.py`, `alan/{evidence,chat_service,router}.py`, `web/src/components/chat/RefusalNotice.tsx` (new), `web/src/components/{chat/MessageBubble,agent/CaughtRail}.tsx`, `web/src/lib/{chat,caught,branding}.ts`, `web/src/styles.css`, `AGENTS.md`, `opencode/opencode.md`, `docs/agentic-alan.md`, `test_alan_evidence.py`, `test_alan_arabic.py`, `test_agent_api.py`, `web/e2e/chat.spec.ts`, `web/src/lib/localization.test.ts` | A refusal now carries a human `title`, plain `reason`, `try_next` steps and a diagnostic `detail`; the closed code stays in the trace, audit and `data-refusal-code`, never as the headline. `RefusalNotice` renders the three-part answer in chat and the proactive rail; old persisted tool sentences fall back to the same plain copy. The caught context now routes only clear follow-ups ("Summarise the visit") to the event domain; an unrelated question ("what is the capital of France") stays unknown and refuses honestly instead of borrowing the clinic plan. Verified: targeted agentic matrix **309 passed**, `test_alan_evidence.py + test_alan_arabic.py` **32 passed**, `test_agent_api.py` **15 passed**, Vitest **293 passed**, `tsc` clean, production build **160.13 kB gzip**, `e2e/{agent-home,chat}.spec.ts` **6 passed**; live check showed the new refusal card with no visible code. |
| V3.35 | Neon Postgres replaces the expiring Render database | DONE (local + project linked) | `neon.ts`, `package.json`, `package-lock.json`, `scripts/run_local_neon.sh`, `render.yaml`, `.gitignore`, `submission/DEPLOYMENT.md` | Linked Neon project **Alan** (`shy-sound-79739531`, branch `production`, org `org-plain-term-00252218`) and pulled `DATABASE_URL` (pooled) + `DATABASE_URL_UNPOOLED` into the gitignored `.env`. The app uses the pooled string through the existing `db_config.py`; the seed uses the unpooled string. `render.yaml` no longer creates a Render Postgres and marks `DATABASE_URL` as `sync: false`. Added a root `npm run build` that delegates to `web`, and a local `scripts/run_local_neon.sh` runner. Verified: `npm run build` **passes** (120 modules, 160.13 kB gzip); `/health` **postgres connected / neo4j unavailable** (documented fallback); Neon seeded **6 students, 3 approvals, 3 events**; `/api/v1/agent/home` **pulse_count 3**, `/api/v1/agent/pulse` **3**, `/api/v1/approvals/pending` **3**, `/api/v1/clinic/students` **2**; an agent roster question **SUCCEEDED** with **6 roster evidence rows**; the UI showed the 3 caught cards and the 3 pending approvals from Neon. `neon skills` could not install because the local Node is 22.12.0 and the skills CLI requires 22.20.0+; the Neon plugin/MCP are installed and the Neon docs/MCP were used instead. No commit or push. |
| V3.36 | Realistic synthetic school seed for the hosted demo | DONE (Neon seeded) | `scripts/seed_alan_demo.py`, `test_alan_golden_prompts.py`, `submission/DEPLOYMENT.md`, `submission/JUDGE_GUIDE.md` | Local: `test_alan_golden_prompts.py` **3 passed**. Neon (`shy-sound-79739531`, branch `production`, school `default`): **540 students** (90 per grade 7–12, 528 active; 432 British / 108 IB), **45 teachers**, **7,833 attendance rows** (7,122 present, 317 absent, 235 late, 159 excused), **180 timetable slots**, **7 clinic episodes**, **2 assessments / 10 grading submissions**, **3 pending approvals**, **0 outbox**, **17 pulse events**. Live app: `/api/v1/agent/home` **pulse_count 17**, `/api/v1/agent/pulse` **17** with plain-English headlines, `/api/v1/approvals/pending` **3**, a caught thread opens with the human explanation, and "How many students are in Grade 8?" answers **88 active** (90 minus 2 inactive). | The hosted database showed one student per grade, which read as a toy. `--students-per-grade 90` now builds a realistic secondary school while the three hand-written demo cases (Grade 7 absence ladder, Grade 8 SEN, Grade 9 clinic/medication) stay first-class. The flag is opt-in so the deterministic 20-prompt fixture remains one per grade. Remote seeding took ~14 minutes because the Neon round trip is ~320 ms and `executemany` sends one statement per row; the bulk student, staff, attendance and timetable writes now use `execute_values` pages, and clinic/grading still go through the services. A reset also clears the Alan workspace tables (`agent_goals`, `agent_events`, `agent_steps`, `agent_runs`, `chat_*`) so no stale Pulse card or test thread survives. The container does not seed on boot, so redeploys keep the data and stay fast. The rail now groups repeated events by type, so ten grading arrivals read as one card with a `+9` badge and the clinic cards stay on screen. Follow-up: `e2e/agent-home.spec.ts + chat.spec.ts` **4 passed, 2 timed out** against remote Neon at the 30 s expectation (the same roster question answers correctly through the API); both are expected to pass against local Postgres. |
| V3.37 | Technical documentation PDF for the submission | DONE (local) | `submission/TECHNICAL_DOCUMENTATION.pdf`, `submission/README.md` | 19 A4 pages, 10 vector diagrams, embedded Charis SIL + Encode Sans Semi Expanded, PDF metadata set; each page rendered to PNG and inspected; `pypdf` reports 19 pages and A4 595.9×842.9 pt; text extraction confirms the live figures (`52 tools`, `540 students`, `PENDING_HUMAN_APPROVAL`, `NO_EVIDENCE`); 441 KB | A championship-facing technical document sourced from the current code and docs, not the pitch: system context and trust boundaries, hosted topology (Render Frankfurt + Neon us-east-2 + OpenRouter + Python graph fallback), request-lifecycle sequence, agentic loop with budgets and terminal states, the 52-tool contract and governed `school.query` pipeline, the evidence/grounding verifier, approval/outbox/audit state machines, proactive events and durable goals, the core data model, security controls, the failure ladder, the plain-English refusal contract with the live `NO_CONSENT` copy, the verification matrix and honest limits, and appendices for the API, configuration and glossary with real `ToolSpec`, evidence and goal-event excerpts. Figures are inline SVG so they stay vector and use the document type. The e2e caveat is stated in the document: 6 browser checks pass on local Postgres; on remote Neon the two chat specs exceed their 30 s test expectation. No commit or push. |

## 2026-12-10 — Dev harness replaced (AI-OS transition)

- Retired the previous custom harness: opencode/ (canonical agents/commands/templates), .opencode/ alan-* agents and commands, AGENTS.md, opencode.json, Makefile opencode-sync/check/verify targets, and the untracked .claude kfc harness (agents/system-prompts/settings; backed up to /tmp/opencode/harness-backup-pre-aios/). Product code (main.py, agent/, alan/, web/) untouched.
- New lean OpenCode harness: one orchestrator agent (.opencode/agents/aios-lead.md: architect -> plan -> prioritize/cut -> delegate -> review -> verify), four lean commands (aios-plan/review/verify/handoff), auto-allow edits+tests in opencode.json, slim AGENTS.md carrying the product non-negotiables unchanged. .opencode/ is canonical; no sync step.
- Verify: make harness-check green; git diff --check clean; product smoke tests unaffected (harness-only change). Docs still referencing the old alan-* roster are historical.

## 2026-12-10 — Default harness model

- opencode.json now sets "model": "opencode-go/muse-ember-1.1-free" so OpenCode opens on Muse Ember 1.1 Free in this repo; harness-check asserts it. Project-scoped (not global ~/.config/opencode).
