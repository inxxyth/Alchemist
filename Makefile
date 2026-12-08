.PHONY: build build-api up up-gibbon down bootstrap restore-db writeback-grants bridge probe sync demo demo-fast judge-demo demo-gibbon offline coldstart test test-gibbon test-full test-attendance web e2e e2e-agent e2e-alan e2e-sinker e2e-clinic e2e-grading clinic-seed grading-seed alan-seed alan-golden alan-jobs alan-benchmark alan-benchmark-run evidence first-run opencode-sync opencode-check opencode-verify

COMPOSE ?= podman compose
SCHOOL_ID ?= default
MSOE_API_KEY ?= demo-api-key-2026

# Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

build:
	podman build -t msoe-api:latest .
	podman build -t gibbon-app:latest -f gibbon_build/Dockerfile gibbon_build

# API-only image, including the built SPA. Used by the judge path.
build-api:
	@test -f web/dist/index.html || $(MAKE) web
	podman build -t msoe-api:latest .

up:
	$(COMPOSE) up -d

# Full Gibbon profile (the explicit, non-default host).
up-gibbon:
	MSOE_HOST_MANIFEST=fixtures/host/gibbon.manifest.yml $(COMPOSE) --profile gibbon up -d

down:
	$(COMPOSE) down

bootstrap:
	bash scripts/gibbon/bootstrap.sh

restore-db:
	bash scripts/gibbon/restore-db.sh

writeback-grants:
	bash scripts/gibbon/apply-writeback-grants.sh

bridge:
	podman exec msoe_api python gibbon_bridge.py --full

# One operational sync cycle (also retries due outbox failures).
sync:
	podman exec msoe_sync python scripts/gibbon/sync_loop.py --once

# Q-HOST (DECIDED): the demo default is synthetic. Bring up Postgres, Neo4j,
# the API and MailHog only — no PHP/MySQL/Apache to install or break — without
# recreating already-running containers (a demo must not depend on a rebuild).
demo:
	@test -f web/dist/index.html || $(MAKE) web
	@curl -sf http://127.0.0.1:8000/api/v1/host | grep -q '"adapter":"synthetic"' || podman rm -f msoe_api >/dev/null 2>&1 || true
	@podman stop gibbon_db gibbon_app msoe_sync >/dev/null 2>&1 || true
	$(COMPOSE) up -d --no-recreate
	timeout 180 podman wait --condition=healthy msoe_api

# Alias for the fast, synthetic demo (kept for the stage runbook).
demo-fast: demo

# Championship judge path: one command, synthetic data, durable worker on so a
# Cowork investigation survives longer than the interactive surface.
judge-demo:
	@test -f web/dist/index.html || $(MAKE) web
	@podman image exists msoe-api:latest || $(MAKE) build-api
	@podman rm -f msoe_api >/dev/null 2>&1 || true
	MSOE_ALAN_DURABLE_WORKER=on MSOE_ALAN_EVENT_WORKER=off $(COMPOSE) up -d --no-recreate
	@for i in $$(seq 1 180); do \
		curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1 && break; \
		sleep 1; \
	done
	@curl -sf http://127.0.0.1:8000/health >/dev/null
	@echo ""
	@echo "Alan is ready: http://127.0.0.1:8000/app/plugin"
	@echo "Service key:  $(MSOE_API_KEY)  (synthetic demo only)"
	@echo "Sample goal:  Investigate Grade 9 across attendance, clinic and grading over the last month."
	@echo "No real student data is used. See submission/JUDGE_GUIDE.md."

# M7.3 — the offline/hotspot switch. One profile: external inference off,
# synthetic host, local graph (Neo4j or the python fallback). Recreates the
# API so the environment is actually applied, then asserts the claim /health
# derives. Nothing on the stage laptop should need a network after this.
offline:
	@test -f web/dist/index.html || $(MAKE) web
	podman rm -f msoe_api >/dev/null 2>&1 || true
	MSOE_LLM_EXTERNAL=off MSOE_HOST_MANIFEST= $(COMPOSE) up -d --no-recreate
	timeout 180 podman wait --condition=healthy msoe_api >/dev/null || true
	@curl -sf http://127.0.0.1:8000/health | python3 -c 'import json,sys; o=json.load(sys.stdin)["offline"]; assert o["active"], o["egress"]; print("OFFLINE OK:", o["label"], "|", o["components"])'

# The full Gibbon stack stays selectable, just not on the default path.
demo-gibbon:
	@test -f web/dist/index.html || $(MAKE) web
	@curl -sf http://127.0.0.1:8000/api/v1/host | grep -q '"adapter":"gibbon"' || podman rm -f msoe_api >/dev/null 2>&1 || true
	MSOE_HOST_MANIFEST=fixtures/host/gibbon.manifest.yml $(COMPOSE) --profile gibbon up -d --no-recreate
	timeout 180 podman wait --condition=healthy msoe_api
	podman exec msoe_sync python scripts/gibbon/sync_loop.py --once

probe:
	timeout 120 python3 probe_dashboard.py

# Default-stack suite: everything that is valid with `make demo-fast`
# (synthetic host, offline). The two live Gibbon integration suites are in
# `test-gibbon`; `test-full` is the release gate and switches profiles itself.
test:
	python3 -u test_synthetic_dataset.py
	python3 -u test_gibbon_mapping.py
	python3 -u test_gibbon_sso.py
	python3 -u test_host_adapter.py
	python3 -u test_approval_preflight.py
	python3 -u test_query_scope.py
	python3 -u test_security.py
	python3 -m pytest -q test_dom_sinker.py test_policy_pack.py test_rubric_engine.py
	python3 -m pytest -q test_agent_policy.py test_agent_tools.py test_agent_run.py test_graph_fallback.py test_offline_mode.py test_clinic.py test_grading_engine.py
	python3 -m pytest -q test_attendance_comms.py test_attendance_api.py
	python3 -m pytest -q test_alan_schema.py test_alan_artifacts.py test_alan_templates.py test_alan_tool_manifest.py test_alan_connectors.py test_alan_composio.py test_alan_voice.py test_alan_evidence.py test_alan_blocks.py test_alan_chat.py test_alan_approvals.py test_alan_brief.py test_alan_welfare.py test_alan_data_health.py test_alan_family_shield.py test_alan_grading_moderation.py test_alan_portal_cosign.py test_alan_timetable.py test_alan_sports.py test_alan_sen_binder.py test_alan_teacher_studio.py test_alan_artifact_viewer.py test_alan_templates_api.py test_alan_campaigns.py test_alan_arabic.py test_alan_connectors_api.py test_alan_whatsapp.py test_alan_teams.py test_alan_host.py test_alan_voice_api.py test_alan_adversarial.py test_alan_memory.py test_alan_day23.py test_alan_policy_pack.py test_alan_golden_prompts.py test_alan_agent_benchmark.py test_alan_brain_phase1.py test_alan_subagents.py test_alan_proactive.py test_llm_provider.py
	podman exec -e BASE=http://127.0.0.1:8000 msoe_api python -u test_api.py

# Attendance outreach: scanner + approval-gated staging + batch execution.
test-attendance:
	python3 -m pytest -q test_attendance_comms.py test_attendance_api.py

# Live Gibbon writeback + sync integration. Requires the Gibbon profile and
# the Gibbon host manifest: `make demo-gibbon` first (or use `make test-full`).
test-gibbon:
	podman exec msoe_api python -u test_gibbon_writeback.py
	podman exec msoe_api python -u test_sync_operational.py

# Release gate: default suite + Gibbon integration. Switches the API to the
# Gibbon profile, runs everything, and always restores the synthetic demo
# stack afterwards (even on failure) so `make demo-fast` stays the default.
test-full:
	bash -c 'set -Eeuo pipefail; \
	  cleanup() { \
	    podman rm -f msoe_api >/dev/null 2>&1 || true; \
	    $(COMPOSE) up -d --no-recreate >/dev/null 2>&1 || true; \
	    podman stop gibbon_db gibbon_app msoe_sync >/dev/null 2>&1 || true; \
	  }; \
	  trap cleanup EXIT; \
	  podman rm -f msoe_api >/dev/null 2>&1 || true; \
	  MSOE_HOST_MANIFEST=fixtures/host/gibbon.manifest.yml $(COMPOSE) --profile gibbon up -d --no-recreate; \
	  timeout 180 podman wait --condition=healthy msoe_api; \
	  make test; \
	  make test-gibbon'

# Browser E2E against the running stack (requires `npx playwright install chromium`).
# The full G6 suite needs the gibbon profile: `make demo-gibbon`.
e2e:
	mkdir -p evidence/g6
	bash -c 'set -Eeuo pipefail; timeout 600 npm --prefix web run e2e 2>&1 | tee evidence/g6/playwright.log'

# Agent-first browser gate: home, composer, drawers, no external action control,
# and the narrow/RTL constraints.
e2e-agent:
	mkdir -p evidence/g6
	bash -c 'set -Eeuo pipefail; cd web && timeout 600 npx playwright test e2e/agent-home.spec.ts 2>&1 | tee ../evidence/g6/playwright-agent.log'

# ALAN-1 Day 24 — the full ALAN browser set (plugin, chat, approvals,
# artifact viewer, templates, RTL/Arabic, connectors, WhatsApp, Teams, host,
# voice) plus the Day 24 first-paint proof.
e2e-alan:
	mkdir -p evidence/alan
	bash -c 'set -Eeuo pipefail; cd web && timeout 1200 npx playwright test \
	  e2e/plugin.spec.ts e2e/chat.spec.ts e2e/workspace.spec.ts \
	  e2e/agent-home.spec.ts e2e/approvals.spec.ts \
	  e2e/artifact-viewer.spec.ts e2e/templates.spec.ts e2e/rtl-arabic.spec.ts \
	  e2e/connectors.spec.ts e2e/whatsapp.spec.ts e2e/teams.spec.ts \
	  e2e/host.spec.ts e2e/voice.spec.ts e2e/day24-performance.spec.ts \
	  e2e/ui-quiet.spec.ts \
	  2>&1 | tee ../evidence/alan/playwright-alan-day24.log'

# ALAN-1 Day 24 — deterministic synthetic demo seed and 20 golden prompts.
alan-seed:
	python3 scripts/seed_alan_demo.py --school-id $(SCHOOL_ID) --reset

alan-golden:
	python3 scripts/alan_golden_prompts.py --school-id $(SCHOOL_ID) \
	  --api-key $(MSOE_API_KEY)

# Agentic Alan — 30 held-out jobs, structural trace/evidence scoring.
alan-jobs:
	python3 scripts/alan_job_evals.py --run \
	  --api-key $(MSOE_API_KEY) --out evidence/alan/agentic-jobs.json

# ALAN-1 Brain v2.1 — the 100+ scenario generality benchmark.
alan-benchmark:
	python3 scripts/alan_agent_benchmark.py --list

alan-benchmark-run:
	python3 scripts/alan_agent_benchmark.py --run --out evidence/alan/brain-v2.1-phase0-baseline.json

# M7 split-screen sinker E2E (synthetic stage, offline): a real portal
# goal stages an approval, the mock form fills field by field, save stays
# disabled and the outbox is untouched.
e2e-sinker:
	mkdir -p evidence/g7
	bash -c 'set -Eeuo pipefail; cd web && timeout 600 npx playwright test e2e/sinker-demo.spec.ts 2>&1 | tee ../evidence/g7/playwright-sinker.log'

# CLINIC-1 — synthetic clinic demo data. Runs inside the API container so
# it uses the same Postgres credentials as the service.
clinic-seed:
	podman exec msoe_api python scripts/seed_clinic_demo.py --school-id default --reset

# CLINIC-1 browser demo: real episode -> refusal -> consent -> approvals ->
# attendance -> evidence -> patterns. Requires `make demo-fast` first.
e2e-clinic:
	mkdir -p evidence/clinic
	bash -c 'set -Eeuo pipefail; $(MAKE) clinic-seed; cd web && timeout 600 npx playwright test e2e/clinic-demo.spec.ts 2>&1 | tee ../evidence/clinic/playwright-clinic.log'

# GRADING-1 — synthetic grading demo data. Runs inside the API container so
# it uses the same Postgres credentials as the service.
grading-seed:
	podman exec msoe_api python scripts/seed_grading_demo.py --school-id default --reset

# GRADING-1 browser demo: create/select assessment, grade, moderate, stage
# publish, approve, assert the aggregate grade row and the analytics panel.
e2e-grading:
	mkdir -p evidence/grading
	bash -c 'set -Eeuo pipefail; $(MAKE) grading-seed; cd web && timeout 600 npx playwright test e2e/grading-demo.spec.ts 2>&1 | tee ../evidence/grading/playwright-grading.log'

# M7.4 — measured cold-start proof: stops the stack, restarts it, runs the
# read-only roster goal 20 times, writes evidence/g7/coldstart.{json,log}.
coldstart:
	bash scripts/coldstart_bench.sh

# Regenerate the committed G6 proof bundle: screenshots, JSON counts, logs.
evidence: e2e
	bash -c 'set -Eeuo pipefail; timeout 120 python3 probe_dashboard.py 2>&1 | tee evidence/g6/probe.log'

web:
	npm --prefix web install --no-audit --no-fund
	npm --prefix web run build
	npm --prefix web test

first-run: web build up-gibbon restore-db writeback-grants bootstrap bridge probe test-full

# ---------------------------------------------------------------------------
# OpenCode project setup
# ---------------------------------------------------------------------------
opencode-sync:
	bash opencode/sync-opencode.sh

opencode-check:
	bash opencode/check-opencode.sh

opencode-verify: opencode-sync opencode-check
