# Production Readiness Plan — Layer 2

**Status:** DELIVERED in working tree (uncommitted; nothing committed yet) — Waves 1–4 implemented and verified by lead-run suites; strict RLS ready but not yet flipped (ops decision, see runbook below).
**Depends on:** `docs/RBAC-PLAN.md` (Phase A done; Phase B partially done; Phase C done-permissive / strict-ready).
**Rule:** every item below maps to AGENTS.md non-negotiables — approval-only writes,
no direct send, PII/curfew, tenant isolation, additive DDL, offline path, audited
refusals. Nothing here weakens those.

---

## Status update — delivered vs deferred

The reality-check table in §0 below is the pre-implementation snapshot; this
section supersedes it for status purposes. All DONE items were verified by
lead-run suites.

**DONE:**

- RBAC A1/A2/A2.1 — scopes authoritative, execution domain checks, assignment
  overlay + `perm_version` freshness, service keys scoped, sinker provenance.
- Frontend role houses — scope-driven nav/routes/homes, denial page.
- OIDC core + routes — Google/Entra, pre-provisioned identities, tenant allowlist.
- PII central choke + tenant-context pass.
- Curfew queue-and-release worker; atomic execution claim; `OUTCOME_UNCERTAIN`
  guard.
- Absence E2E exactly-once.
- Integrations: WhatsApp template registry + consent/channel P0 fixes; Gmail
  draft endpoint (+ route gate); Outlook fail-closed seam (503, no real toolkit
  exists); Classroom read routes + OAuth + AES-GCM token vault
  (`MSOE_TOKEN_ENCRYPTION_KEY`); Graph assignments read; Teams read/send split.
- Provisioner + schools registry + sandbox (dispatch simulation + LLM block).
- RLS C1–C5 + strict `system_connect` conversions; `MSOE_RLS_MODE` default
  permissive, strict ready with `MSOE_PG_APP_*`; DB policy-pack resolution.

**DEFERRED (honest limits):**

- Outlook real toolkit — Composio has none; Graph delegated tokens via vault is
  the path.
- Provider idempotency keys — Meta/Gmail have none; uncertain rows need human
  reconciliation.
- Classroom key rotation (no dual-key decrypt); token-refresh race across
  workers (needs CAS/lock).
- Strict RLS flipping is an ops decision (set env + restart; runtime role
  grants at deploy); cross-school discovery/claim runs on documented system
  connections.
- Policy-pack/sandbox changes propagate ≤60s/30s (cache TTLs).
- Cold-machine <5-min provisioning unmeasured; warm path only.
- Nothing committed yet (working tree).

### Strict RLS runbook (env)

```bash
MSOE_RLS_MODE=strict            # default: permissive; flipping = set env + restart
MSOE_PG_APP_USER=...
MSOE_PG_APP_PASSWORD=...
MSOE_PG_APP_HOST=...
MSOE_TOKEN_ENCRYPTION_KEY=...   # Classroom OAuth token vault (AES-GCM)
MSOE_GOOGLE_CLASSROOM_CLIENT_ID=...
MSOE_GOOGLE_CLASSROOM_CLIENT_SECRET=...
MSOE_GOOGLE_CLASSROOM_REDIRECT_URI=...
MSOE_OIDC_*=...                 # Google/Entra provider config
MSOE_OUTBOX_OUTCOME_UNCERTAIN_AFTER_S=...
```

Runtime role grants are applied at deploy; cross-school discovery/claim uses
the documented system connections, not the strict runtime role.

---

## 0. Reality check (what the checklist assumes vs what exists)

| Checklist item | Current reality | Verdict |
|---|---|---|
| OIDC/SSO (Google + Entra) → RBAC roles + RLS | **No OIDC code at all.** Auth = signed host assertion → stateless session + API keys. No schools table, no identity-link table. RLS unbuilt. | Build |
| Classroom/Teams read-only roster/classes/assignments | **Classroom absent.** Teams reads messages only (and holds a send scope). Graph Education reads roster/classes, **excludes assignments**, uses shared app-only credentials. | Large gap |
| Gmail/Outlook draft-only | Gmail send real; a draft connector exists but **no route wires it**. **Outlook absent.** | Partial |
| WhatsApp templates through outbox | Mature approved-send path, HMAC inbound, dedupe, ledger. **No Meta template registry/approval-state check.** Some staged WhatsApp falls back to email; generic attendance endpoint skips consent gate. | Partial + bugs |
| Curfew queue until 07:00 | Curfew is a hard **409 reject** at execute. `release_at` is written but **nothing reads it**; no release worker. | Build queue |
| PII scrub on external LLM | Scrub runs at outbound staging and in grading; `llm_client.chat/chat_json` send **raw prompts**. | Central choke needed |
| `MSOE_LLM_EXTERNAL=off` | Genuinely solid, tested. | Keep |
| Exactly-once on duplicate click | Sequential re-click safe; **concurrent first clicks can double-send**; crash-after-send can resend; no provider idempotency keys. | Harden |
| Tenant provisioning < 5 min | **Nothing exists.** No tenant registry/provisioner; bootstrap chicken-and-egg (assign-role needs a principal). No sandbox flag. Cold-machine <5 min is not supportable (image + npm build). | Build; correct the target |

Related P0 bugs found while mapping (fix regardless of workstream):
1. Generic `/attendance/stage-outreach` omits `consent_policy_slug` → WhatsApp staged there skips the execute-time consent gate.
2. `SEND_PARENT_NOTIFICATION` staged with `channel="whatsapp"` can dispatch as **email** (channel derived only for `outreach_kind=ATTENDANCE_ESCALATION`).
3. WhatsApp template variables carry student names/dates to Meta — template payloads must use opaque refs or approved placeholders.
4. `action_outbox` has no `school_id`; outbox tenant identity is implicit via approval join.
5. `default`-caller loophole in tenant enforcement unless `MSOE_STRICT_DEFAULT_TENANT=1`.

---

## 1. Auth & SSO (OIDC/OAuth2)

**Goal:** Google Workspace + Microsoft Entra ID login; server-side tenant mapping;
roles join `role_assignments`; sessions reuse existing cookie/Bearer/CSRF machinery.

**Phase S1 — OIDC core**
- New `integrations/oidc.py`: discovery, authorization-code + PKCE, signed state
  cookie (multi-worker safe), nonce, ID-token verification (RS256/ES256, JWKS cache),
  redirect-URI allowlist, provider config (issuer, client id/secret per provider).
- `main.py`: `/api/v1/auth/oidc/start`, `/auth/oidc/callback` added to exchange paths;
  reuse `_session_payload`; issue session with `role_source="oidc"`.
- `auth_gibbon.py`: extend `role_source` acceptance (`host|session|oidc|default`);
  today an `"oidc"` source silently degrades to guest — fix before wiring.
- New dependency: `PyJWT[crypto]` only (JWKS client included). No HTTP library —
  stdlib `urllib`, matching the existing Entra connector pattern.
- `requirements.txt` + `Dockerfile` install; `env.example` provider keys.

**Phase S2 — tenant mapping + identity link**
- Additive always-run DDL: `oidc_identities(issuer, subject, school_id, person_id,
  email, created_at, updated_at, PK(issuer, subject))` and `school_sso_map(issuer,
  tenant_hint, school_id)` (server-side allowlist).
- Tenant resolution: verified `iss` + Entra `tid` / Google `hd` + `email_verified`
  → allowlist row. **Never** from user-supplied email/domain.
- First login policy (recommended): **pre-provisioned only** — no JIT role creation.
  An unknown identity gets a plain-English “not provisioned” refusal + audit.
- Role source: existing `role_assignments` row is authoritative; host claim remains
  for host-launch path. Session claims/`/me` unchanged.

**Phase S3 — hardening + verification**
- Fake IdP/JWKS fixture; tests: valid login → session; wrong tenant → 403 +
  `EVENT_AUTH`; missing scope on approval → 403 + audit; state/nonce replay refused;
  `role_source="oidc"` honored; host-launch and API-key paths still pass.
- RLS Phase C is what makes “query another tenant” structurally impossible; the
  app-level 403+audit verification works before RLS.

**Decisions:** dependency approval; pre-provisioned-only vs IdP-group→role mapping;
SSO client secrets storage; whether host-launch remains the primary path (keep).

---

## 2. Integration trio (read/draft scopes only)

**Phase I1 — read-only connectors**
- New `connectors/classroom/` — Google Classroom read-only: courses, roster,
  coursework (**no submissions write**), per-tenant OAuth.
- `connectors/graph_education/connector.py`: add assignments read (currently
  deliberately excluded), keep app-only for roster or move per-tenant OAuth
  (decision); document scope split.
- Teams: split read path from send path. Keep `ChannelMessage.Send` **only** inside
  the approved-dispatch branch; expose a read-only connector surface without it.
- All reads tenant-scoped and cache-safe; no writes from connectors.

**Phase I2 — draft-only dispatch**
- Wire the existing Gmail `draft()` through `alan/connector_api.py` + tool manifest;
  draft creation is a proposal-stage side effect (never direct send). Human sends
  from Gmail itself; Alchemist records the draft id.
- Outlook provider in `mail_transport.py` (Microsoft Graph draft/send behind the
  same approval gate) — or explicitly defer Outlook with a documented gap.
- WhatsApp: per-tenant template registry with approval state; refuse staging when
  template unapproved; opaque template variables (no student names); fix channel
  mismatch and consent bypass (P0s above).
- Enforce read/draft-only posture in connector scope config and tests.

**Phase I3 — absence → proposal → exactly once**
- Trigger: scheduled scan of `attendance_logs.status='absent'` (proactive worker
  already read-only) → stage **one** proposal per absence via the existing ledger
  claim; no direct send.
- Atomic claim: `PENDING → EXECUTING` transition before dispatch (DB compare-and-set
  or advisory lock), shared with Guardrails C3. Outbox `start()` must not re-claim
  `RUNNING` rows; crash-after-send requires provider idempotency key or a
  sent-state reconciliation.
- E2E test (fake transports, no live creds): absence → pending proposal → human
  approve → exactly one provider call; concurrent double-click → one send;
  re-click after success → replay stored result; restart mid-dispatch → no
  duplicate.

**Decisions:** draft-then-human-sends vs approved-send for email (recommend:
approved-send stays canonical; drafts only where the client explicitly wants them);
Graph shared app-only vs per-tenant OAuth; Outlook now vs deferred; template
registry scope (per tenant × language × stage).

---

## 3. Operational guardrails

**Phase G1 — curfew queue + release**
- Additive `approval_actions` columns: `release_at TIMESTAMPTZ`, `deferred_reason`.
- Execute inside 20:00–07:00 GST: if policy allows, transition to a deferred state
  (not a dispatched action) and return a plain-English “queued for 07:00” response;
  keep `URGENT_COMPLIANCE` bypass.
- New release worker (`alan/curfew_release_worker.py` or scheduler tick): claim due
  rows, verify still approved/valid, dispatch via the same idempotent outbox path,
  audit release and failure. No duplicate sends.
- Decision: auto-release pre-approved rows (recommended) vs require fresh click.
- Timezone: per-school timezone column (recommended) with GST fallback; holiday/
  weekend calendar source decided explicitly; unmodeled calendar must not silently
  release on holidays.

**Phase G2 — PII choke point**
- Central scrub in `llm_client.chat/chat_json` (and any direct model call) before
  egress, with school-scoped roster names; no caller-supplied bypass. Keep
  `pii_guard` as the implementation. Close raw paths in `agent/planner.py`,
  `model_gateway.py`, grading.
- Test: every external LLM entry point asserts scrubbed payload; offline mode
  unaffected (`MSOE_LLM_EXTERNAL=off`).

**Phase G3 — idempotency hardening** (shared with I3; implement once in core)
- Atomic approval claim + outbox claim semantics + concurrency test
  (`test_execute_idempotency.py`).

**Phase G4 — verification suite**
- `test_curfew_release.py`: approved during curfew → held; release tick at 07:00 →
  exactly one send; holiday behavior.
- `test_pii_llm.py`: raw PII never leaves the process in prompts.
- NO_EVIDENCE missing-record execute flow test.
- Duplicate/concurrent click test.

---

## 4. One-click onboarding + sandbox

**Phase O1 — tenant registry**
- Additive always-run DDL: `schools(school_id PK, name, timezone, policy_pack,
  sandbox BOOLEAN, created_at, updated_at)` (recommended over env-only: needed for
  policy binding, SSO mapping, sandbox, timezone).
- `default` caller behavior tightened: `MSOE_STRICT_DEFAULT_TENANT=1` in production;
  unregistered school_id refused.

**Phase O2 — provisioner**
- `scripts/provision_school.py` + `make provision-school NAME=…`:
  create school row; apply policy pack (persisted mapping, no restart); assign
  Principal + IT Admin via direct, validated, audited inserts (reuse
  `auth_gibbon.canonical_role`; the API cannot bootstrap its own principal);
  optionally build the school-scoped Neo4j pack; idempotent re-runs.
- One-person-two-roles constraint: current PK allows one role per person. Recommended:
  provisioner creates the Principal identity; IT Admin is a separate identity. If a
  single person must hold both, add multi-role support as an explicit additive change.
- Secrets: generate per-tenant API keys; never commit; print once.

**Phase O3 — sandbox mode**
- Per-tenant `sandbox` flag (recommended): synthetic host data, seeded demo rows,
  **outbound hard-disabled** (no mail/WhatsApp/Teams), external LLM blocked or
  offline-only; principal-only toggle, audited. Never share one global synthetic
  host across tenants.
- Toggle endpoint + UI badge; reset/destroy script fenced to sandbox tenants only.

**Phase O4 — verification**
- `test_provision_school.py`: fresh DB → provision → Principal/IT `/me` scopes
  correct → policy pack resolves → second run idempotent → sandbox outbound refused.
- Honest performance target: **warm environment < 5 min**; cold install measured
  and documented separately (image + npm build exceed 5 min by construction).

---

## 5. Sequencing (main.py is the serialization point)

1. **RBAC A2** (in flight) → review + gates. Nothing else edits `main.py` until done.
2. **Wave 1 (parallel, disjoint files):** SSO core (`main.py` + new `integrations/oidc.py`);
   PII choke (`llm_client.py`, `agent/*`, tests — no `main.py`); DDL/registry prep
   (additive boot block — coordinate with SSO’s `main.py` hunk).
3. **Wave 2:** SSO tenant mapping + tests; curfew queue/release (`main.py` execute path
   + worker) after SSO touches land; idempotency claim in core.
4. **Wave 3:** integration trio — new connector modules in parallel
   (`connectors/classroom/`, mail provider, template registry), then wire routes in
   `main.py` once free; E2E absence→approve→once.
5. **Wave 4:** provisioner + sandbox (`scripts/`, boot DDL, toggle endpoint); final
   cross-tenant/403/RLS verification with Phase C.
6. **RLS Phase C** from the RBAC plan runs alongside Wave 2/3 (touches DB modules,
   not `main.py`’s route bodies) and closes the structural tenancy gap.

Every wave is independently revertible; no destructive DDL; sessions and host-launch
stay backward compatible.

## 6. Decisions — LOCKED (approved)

1. `PyJWT[crypto]` is the only new dependency for OIDC. ✅
2. SSO first login: pre-provisioned only (no JIT role creation). ✅
3. Tenant registry: additive `schools` table via always-run boot DDL. ✅
4. Bootstrap: CLI provisioner; one role per person stays; IT Admin is a separate
   identity unless multi-role support is explicitly added later. ✅
5. Curfew: auto-release pre-approved rows at 07:00 school time, idempotently. ✅
6. Integrations: approved-send stays canonical; Gmail/Outlook drafts only where
   requested; Outlook deferred (documented gap); Graph shared app-only for now. ✅
7. Sandbox: per-tenant flag; outbound hard-disabled; principal-only audited toggle. ✅

**Cut list:** no new queue service (reuse approval/outbox + worker); no Redis unless
multi-instance SSO demands it; no separate schools microservice; no live-credential
E2E in CI; no cold-machine <5-min claim.
