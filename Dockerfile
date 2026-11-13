FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py llm_client.py sis_adapter.py gibbon_bridge.py start_msoe.py \
     gibbon_bootstrap_settings.py gibbon_seed_demo_ops.py gibbon_install_msoe_module.py \
     roi_model.py build_knowledge_graph.py schema.sql \
     policy_pack.py validate_policy_pack.py graph_fallback.py \
     audit_log.py retention_sweep.py residency_check.py auth_gibbon.py \
     action_outbox.py security.py approval_preflight.py clinic_service.py \
     attendance_policy.py family_inbox.py grade_integrity.py pii_guard.py \
     rubric_engine.py scan_triage.py grading_engine.py curfew_guard.py \
     substitute_ranking.py attendance_comms.py messaging.py mail_transport.py \
     composio_mcp.py \
     probe_dashboard.py test_api.py test_gibbon_mapping.py test_gibbon_sso.py \
     test_gibbon_writeback.py test_sync_operational.py \
     test_host_adapter.py ./
COPY client.manifest.yml ./client.manifest.yml
# Operational sync loop (Phase G5) — one-shot and sidecar entrypoint.
COPY scripts/gibbon/sync_loop.py ./scripts/gibbon/
# CLINIC-1 — synthetic clinic demo seed (run inside the container).
COPY scripts/seed_clinic_demo.py scripts/seed_grading_demo.py ./scripts/
# Connector framework (Phase 2) — per-dialect field maps + registry.
COPY connectors/ ./connectors/
# Host-system write-back adapters (Phase G4).
COPY integrations/ ./integrations/
# AgentRun loop (M3) — planner, tools, trace and policy.
COPY agent/ ./agent/
# ALAN-1 — Alan runtime seams (schema, models, artifacts, connectors, tools).
COPY alan/ ./alan/
# ALAN-1 — persistent artifact template specs read by artifact_service.
COPY templates/ ./templates/
# Policy-pack library (Phase 5) — the reference pack + format spec, and the
# synthetic fixture packs used by test_policy_pack.py.  policy_pack.py is
# required at import time by sis_adapter; policy_vault/ is the default pack
# resolved by MSOE_POLICY_PACK.
COPY policy_vault/ ./policy_vault/
COPY fixtures/ ./fixtures/
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
