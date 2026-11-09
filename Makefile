.PHONY: build up down bootstrap restore-db writeback-grants bridge probe sync demo demo-fast demo-gibbon test web e2e e2e-agent evidence first-run

COMPOSE ?= podman compose

build:
	podman build -t msoe-api:latest .
	podman build -t gibbon-app:latest -f gibbon_build/Dockerfile gibbon_build

up:
	$(COMPOSE) up -d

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
	$(COMPOSE) up -d --no-recreate
	timeout 180 podman wait --condition=healthy msoe_api

# Alias for the fast, synthetic demo (kept for the stage runbook).
demo-fast: demo

# The full Gibbon stack stays selectable, just not on the default path.
demo-gibbon:
	@test -f web/dist/index.html || $(MAKE) web
	MSOE_HOST_MANIFEST=fixtures/host/gibbon.manifest.yml $(COMPOSE) --profile gibbon up -d --no-recreate
	timeout 180 podman wait --condition=healthy msoe_api
	podman exec msoe_sync python scripts/gibbon/sync_loop.py --once

probe:
	timeout 120 python3 probe_dashboard.py

# Full suite. The live Gibbon writeback/sync integration tests require the
# `gibbon` profile (`make demo-gibbon` with the Gibbon host manifest). The
# synthetic demo path is verified by `make demo-fast` + `make e2e-agent`.
test:
	python3 -u test_synthetic_dataset.py
	python3 -u test_gibbon_mapping.py
	python3 -u test_gibbon_sso.py
	python3 -u test_host_adapter.py
	python3 -u test_approval_preflight.py
	python3 -u test_query_scope.py
	python3 -u test_security.py
	python3 -m pytest -q test_dom_sinker.py test_policy_pack.py test_rubric_engine.py
	python3 -m pytest -q test_agent_policy.py test_agent_tools.py test_agent_run.py test_graph_fallback.py
	podman exec -e BASE=http://127.0.0.1:8000 msoe_api python -u test_api.py
	podman exec msoe_api python -u test_gibbon_writeback.py
	podman exec msoe_api python -u test_sync_operational.py

# Browser E2E against the running stack (requires `npx playwright install chromium`).
# The full G6 suite needs the gibbon profile: `make demo-gibbon`.
e2e:
	mkdir -p evidence/g6
	bash -c 'set -Eeuo pipefail; timeout 600 npm --prefix web run e2e 2>&1 | tee evidence/g6/playwright.log'

# Synthetic-stage E2E (Q-HOST default): Agent trace → refusal → approval →
# EVENT_SIDE_EFFECT, with no PHP/MySQL/Apache in the path.
e2e-agent:
	mkdir -p evidence/g6
	bash -c 'set -Eeuo pipefail; cd web && timeout 600 npx playwright test e2e/agent-demo.spec.ts 2>&1 | tee ../evidence/g6/playwright-agent.log'

# Regenerate the committed G6 proof bundle: screenshots, JSON counts, logs.
evidence: e2e
	bash -c 'set -Eeuo pipefail; timeout 120 python3 probe_dashboard.py 2>&1 | tee evidence/g6/probe.log'

web:
	npm --prefix web install --no-audit --no-fund
	npm --prefix web run build
	npm --prefix web test

first-run: web build up restore-db writeback-grants bootstrap bridge probe test
