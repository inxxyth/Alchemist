# ADR 0008 — Model gateway configuration and privacy boundary

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
`agent_core/model_gateway.py` provides a provider-agnostic `ModelTransport` interface.

- `validate_model_id` rejects only malformed IDs (empty, whitespace/control chars, bad
  slash placement, invalid characters, over-length). The whole catalogue remains
  selectable for explicit requests.
- `ModelGateway` enforces that its configured **default** and **fallback** models end with
  `:free`, so an unattended deploy cannot spend; an explicit request may select any valid
  catalogue model. Malformed IDs and invalid configuration raise `LLMConfigError` before
  any transport call or budget charge.
- Every external prompt is strictly PII-scrubbed before the transport call; telemetry and
  audit record only counts, hashes, model IDs and outcomes, never raw prompts.
- Timeouts are passed to the transport; primary failure falls back to the fallback model
  once and preserves the causal error chain. Per-tenant, per-user and per-task call
  budgets fail before transport attempts.
- `MSOE_LLM_EXTERNAL=off` returns a deterministic template response with zero transport
  calls. No new environment/config keys are introduced in Phase 0; the gateway uses the
  existing `MSOE_LLM_EXTERNAL`, `OPENROUTER_API_KEY` and `OPENROUTER_BASE_URL` names in
  its optional `OpenRouterTransport`.
- Later local UAE-hosted GPU inference is expected to implement the same transport
  interface without changing product APIs.
