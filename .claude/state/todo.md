# Audit fixes — approvals, curriculum, executive RAG
Goal: (1) inline approval context + preflight blockers instead of approved-then-failed writes; (2) structured lesson-plan output and data-driven stats; (3) roster SQL + graph evidence for executive questions; (4) future NL analytics plan.
Files: main.py; integrations/{host.py,gibbon/adapter.py,gibbon/write.py,synthetic.py}; approval_preflight.py; llm_client.py; test_{approval_preflight,query_scope}.py; test_api.py; Dockerfile; Makefile; web/src/{api/{client.ts,types.ts},components/{Ui.tsx,ApprovalList.tsx,GraphView.tsx},pages/{Curriculum.tsx,Executive.tsx},lib/lessonPlan.ts,lib/lessonPlan.test.ts,styles.css}; docs/nl-analytics-layer.md; .claude/state/{todo.md,ledger.md}.
Proving tests: `python3 test_approval_preflight.py`; `python3 test_query_scope.py`; `npm --prefix web test`; `npm --prefix web run build`; `podman exec -e BASE=http://127.0.0.1:8000 msoe_api python -u test_api.py`; `make test`; `bash .claude/validate.cmd`; Playwright.
Rollback ref: baseline `9c2778a`; helper `$HOME/.claude/bin/git-save.sh` absent (no snapshot created).
Blast radius: additive approval detail endpoint + preflight 409/force; additive `sql_evidence`/`evidence_sources`; structured response fields only; no schema change.
Status: GREEN (2026-11-01) — all audit fixes implemented and verified.
Proof: test_approval_preflight 4/4; test_query_scope 6/6; test_api 14/14; writeback 10/10; sync 5/5; full `make test` exit 0; web 14/14; Playwright 1/1; `bash .claude/validate.cmd` ALL GATES GREEN.
Residual: 4,228 historical pending rows remain (not cleaned); historical ACT-00006/outbox #111 remains, recurrence blocked by preflight 409. Touch count exceeds 20-file warning threshold.
Rollback: no snapshot helper; baseline 9c2778a.

## Config task — free LLM
Goal: persist the existing OpenRouter key in `.env` and use free Nemotron variants.
Files: `.env` (ignored secret); `docker-compose.yml`.
Proof: `/health` shows model `nvidia/nemotron-3.5-lightning:free` with fallback `nvidia/nemotron-3.5-super-vl:free`; `.env` mode 600 and ignored; curriculum produced a model-authored plan. Free tier hit its 50-request daily cap during verification; resets 2026-11-02 04:00 +04. Executive still falls back on correlation questions because the free model refuses when graph rows (20) exceed unique students (10).
