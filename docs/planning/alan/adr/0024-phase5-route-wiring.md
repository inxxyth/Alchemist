# ADR 0024 — Phase 5 P5.6 surface API route wiring

- Status: accepted for P5.6 route wiring (2026-12-18)
- Branch: `phase-1-foundation`
- Normative source: `ENTERPRISE-K12-AGENT-BLUEPRINT.md` (blueprint wins)

## Context

P5.1–P5.5 and P5.7–P5.9 provided config, auth, schema/RLS, repositories, workers,
security, observability and the shell, but only `meta`, `auth`, `host`, `scim`
and `observability` routes were mounted. P5.6 wires the seven-surface domain
contracts onto `/api/enterprise/v1/*` behind the existing auth/CSRF/tenant
middleware.

## Decisions

1. **Four disjoint route modules** with factory functions
   `build_*_router(settings, *, clock=None) -> APIRouter`:
   - `app/routes_gate.py`: Today (flagged `enterprise.today.v1`), approvals
     (stage/read/approve/reject/request-changes/execute/retry through existing
     Gate content-hash/token/dual-control/outbox contracts; no direct send;
     unknown handlers fail visibly), work queue tasks/handoffs/decisions,
     in-app-only notifications, tenant-scoped artifact metadata/preview.
   - `app/routes_workspace.py`: Ask/Work threads + finite deterministic SSE with
     `Last-Event-ID` and offline-only `ask_with_ai`/`work_with_ai` (no network),
     internal Work tasks/handoffs, Investigation Canvas
     (`enterprise.investigation_canvas.v1`; dataset must be injected on
     `app.state.workspace_dataset`, never generated in production code; missing
     data yields plain `NO_EVIDENCE`), Skills/Studio/Marketplace
     (`enterprise.skills.v1`; draft-only creation, evals required before
     promotion, protected-core/two-key rules, signature/quarantine/draft-only
     installs; marketplace verification fails closed with no injected signer;
     no embedded signing key).
   - `app/routes_knowledge.py`: Policy MCP lookup/citations (no live network;
     unconfigured/missing yields plain `POLICY_MCP_UNAVAILABLE` /
     `POLICY_NOT_FOUND`, never invented clauses), ACL-filtered
     memory/graph/search/summary (no student-fact memorization; staff profile
     self-only), forget staged as `data_deletion` L5 dual approval with no
     direct delete, Proactive signals/feedback/cases/decisions through the P5.19
     pipeline (human-led, no automated high-stakes action), Comms staging with
     consent/curfew/verified-recipient/approved-template/PII-disclosure checks
     and inbound reply drafts staged only (zero transport calls).
   - `app/routes_enterprise.py`: Admin reads and Gate-staged dual-control admin
     mutations (never applied directly; secrets rejected), group console with
     director/scope checks and aggregate-only small-cell-suppressed benchmarks,
     advisory coordination/workload, advisory/evidence-backed analytics and
     mock inspection, offline voice/transcript/document ingestion with
     upload validation/quarantine and uploader≠verifier Gate-staged import,
     GCC/regional/regulator/partner/residency routes with honest
     `not-provisioned` labels and env-name-only credential handling,
     local-inference status/evaluation fail-closed, read-only feature flags.
2. **Auth and tenancy at the boundary.** Every handler derives the actor solely
   from `current_actor(request)` set by `AuthMiddleware`; missing actor returns
   plain `AUTH_REQUIRED` 401; tenant/role/group scope comes only from the actor;
   client-supplied tenant/role headers/query/body are rejected or never read;
   cookie mutations require CSRF + Origin via existing middleware. Plain-English
   `ApiError`/refusal envelopes are used; no bare machine-code headlines.
3. **No direct writes/sends.** Mutations either stage `PENDING_HUMAN_APPROVAL`
   Gate actions (with L5 dual-control where required) or update internal
   in-memory state; no external email/WhatsApp/portal/Teams dispatch, no
   approval bypass, no record write from read paths, no fabricated policy/numbers.
4. **State scope and honesty.** For deterministic P5.6 contract tests, each
   router instance holds in-memory domain services; optional `app.state`
   injection seams exist for host/tests (policy cache, workspace dataset,
   marketplace signer, memory/proactive/comms stacks). These routes are not yet
   wired to Postgres repositories for every domain; persistence integration
   remains per-surface/P5.30 work. No production fixture/demo content is
   embedded; absent data returns honest empty/unavailable/refusal states.
5. **Mounting and test-only seams.** All four routers plus observability/auth/
   host/SCIM are mounted in `app/api.py` behind auth; a test-only integration
   suite confirms anonymous 401, launched-cookie reads, CSRF enforcement on
   cookie mutations, and policy refusal with no invented clause.

## Consequences

- `python3 -m pytest evals -q` → 365 passed normal and with
  `MSOE_LLM_EXTERNAL=off` (existing warning only); web remains 16 files/70 tests
  and both entries build.
- Surface UI packages P5.10–P5.18 can now call typed API routes; they must still
  handle honest empty/unavailable/refusal/flag-off states and never assume
  Postgres persistence for every route yet.
- Open limits: route state in-memory for most surfaces; full persistence wiring,
  managed marketplace signer, live Policy MCP/providers/channels, P5.10–P5.18
  surface content, P5.20–P5.26 adapters, P5.27–P5.30 docs/deployment/acceptance
  and E1–E10 remain.
