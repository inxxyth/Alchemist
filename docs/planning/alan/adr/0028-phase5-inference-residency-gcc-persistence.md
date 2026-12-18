# ADR 0028 — Inference runtime, GCC persistence and local GPU contract (P5.26)

- **Status:** Accepted (2026-12-18)
- **Context:** P5.26 needs env-name inference runtime configuration, residency
  fail-closed routing, route evaluation persistence and GCC configuration
  persistence without committing infrastructure or credentials.
- **Decision:**
  - `agent_core/inference_runtime.py` exposes runtime status from env names
    only, a fail-closed residency gateway, a persistent route-evaluation store
    and residency profile export. `MSOE_LLM_EXTERNAL=off` remains the offline
    deterministic path with zero network calls.
  - `alan_platform/gcc_runtime.py` plus export/import on regional config and
    group benchmark services persists GCC configuration and deterministic
    metrics atomically; benchmark small-cell suppression is preserved.
  - `infra/local-gpu/compose.yaml` is an optional contract for a local GPU
    inference node, explicitly not provisioned.
- **Consequences:** GPU procurement/residency update (E5) and live model serving
  remain external gates; `local-inference` reports `not-provisioned` honestly.
