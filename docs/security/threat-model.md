# Threat model and internal red-team scope

Status: internal engineering threat model; independent red team/pen test is
external gate E4. This document does not claim certification.

## Assets

- Student/guardian/staff records (D1–D4), approvals, outbox, audit chain.
- Policy snapshots/citations and school knowledge graph/memory.
- Channel credentials, marketplace signing key, backup encryption key refs.
- Production workspace sessions and SSO/SCIM provisioning.

## Trust boundaries

1. Browser/host iframe -> FastAPI (cookie/CSRF/Origin allowlist; host launch
   assertions; tenant derived only server-side).
2. Connector adapters/Bridge -> external SIS/LMS (read-only, outbound-only,
   fail-closed credentials, TLS verification; no inbound Bridge ports).
3. Worker/scheduler -> PostgreSQL (tenant RLS + explicit predicates).
4. Comms transports -> parent providers (Gate approval + disclosure + curfew +
   PII scrub + template registry + webhook signature verification).
5. Policy MCP/regulators -> immutable snapshots + citations + refusal envelope.
6. Model gateway -> local GPU / external provider (PII scrub, ZDR gate, offline
   deterministic path, no tool/Gate bypass).

## Red-team scenarios (automated in `evals/`)

| Scenario | Automated coverage |
|---|---|
| Cross-tenant read/write | `test_p5_2_schema_rls.py`, `test_p5_4_repositories.py`, `test_p5_6_*`, `test_p5_22_memory_persistence.py` |
| Unapproved approval/outbox execution | `test_p5_4_repositories.py`, `test_p5_6_gate_routes.py` |
| CSRF/Origin/CORS/security headers | `test_p5_3_auth.py`, `test_p5_8_security.py` |
| Secret/PII in logs, prompts, webhooks | `test_p5_7_observability.py`, `test_p5_8_security.py`, `test_p5_24_parent_channels.py`, `test_p5_25_voice_ingestion_adapters.py` |
| Prompt injection / untrusted content | `test_p5_19_sentinels.py`, `test_p5_24_parent_channels.py`, `test_p5_25_voice_ingestion_adapters.py` |
| Connector write / Bridge inbound / drift | `evals/phase0/test_connectors.py`, `evals/phase1/test_bridge_enrolment.py`, `test_p5_20_connectors.py` |
| Policy hallucination/unavailable source | `evals/phase1/test_policy_mcp_live.py`, `test_p5_21_policy_gcc.py` |
| Memory student-fact/ACL/erasure | `evals/phase2` memory tests, `test_p5_22_memory_persistence.py` |
| Skills self-activation/eval bypass | `evals/phase4/test_skill_marketplace.py`, `test_p5_6_workspace_routes.py`, `test_p5_23_skills_production.py` |
| Local inference fail-closed/ZDR | `evals/phase4/test_local_inference.py`, `test_p5_26_inference_gcc.py` |
| Security scan/SBOM | `test_p5_8_security.py`, `test_p5_27_security_pack.py` |

## Out of scope for internal tests

Live vendor sandboxes, real school data, independent network penetration,
social engineering, physical security and production cloud/IAM review require
owner credentials/contracts (E1/E3/E4/E9).
