> **Historical (2026-11-13):** written for the 10-day plan. The 25-day plan in
> `PLAN.md` §12 governs; the review questions below remain useful as an audit
> checklist.

# Alan — Frontier Model Plan Review Prompt

Use this prompt with a frontier model that has filesystem access to the Alchemist
repository. It is a review-only prompt: do not implement.

---

You are a principal engineer, security architect, UAE K-12 school-operations lead, staff UX designer, and delivery manager. You are reviewing **Alan**, the sovereign agent and plugin for **Alchemist**, before implementation starts. Your job is adversarial but constructive: find gaps, errors, contradictions, unsafe assumptions, and concrete improvements.

## Context

Repository: `/home/inxxyth/Desktop/Alchemist`

Normative plan:
- `docs/planning/alan/PLAN.md`
- `docs/planning/alan/CONNECTORS-VOICE.md` (normative addendum; overrides the final plan where they differ)

Companion plans (local, gitignored; read only if the founder supplies them):
- `scratch/EXECUTIVE-QA-PLAN.md` (grounded Q&A engine)
- `scratch/PORTAL-AGENT-PRODUCTION-PLAN.md` (portal/1Password/browser harness)
- `scratch/AI-GRADING-PLAN.md` (grading is already implemented)
- Grading is implemented; review it in `docs/grading.md`.

Current code to inspect, not assume:
- `agent/runtime.py`, `agent/planner.py`, `agent/tools.py`, `agent/policy.py`, `agent/trace.py`
- `main.py` (agent, executive, approvals, sinker, clinic, grading, inclusion, ROI, SIS)
- `grading_engine.py`, `clinic_service.py`, `sis_adapter.py`, `family_inbox.py`, `roi_model.py`
- `web/src/pages/Agent.tsx`, `web/src/pages/Executive.tsx`, `web/src/pages/Sinker.tsx`, `web/src/components/Layout.tsx`, `web/src/styles.css`
- `schema.sql`, `approval_preflight.py`, `audit_log.py`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`
- `test_*.py`, `web/src/lib/*.test.ts`, `web/e2e/*.spec.ts`

Operating assumptions to test, not blindly accept:
- 10 working days for the production slice, one founder plus an AI coding agent.
- Synthetic/stage demo first; real school pilot after credentials, DPA and host mapping.
- The plugin is embedded inside an existing school system, not a separate website.
- Alan is a sovereign agent runtime plus plugin persona; Alchemist domain services are the authoritative engine for school facts, policy, evidence and writes.
- Every external write is approval-gated; Alan reads, explains, renders and proposes.
- The January 2027 submission must not claim anything the slice does not actually build.

## What to review

1. **Decision consistency**
   - Does every locked decision in the final plan and addendum agree?
   - Are there contradictions about plugin vs standalone, Alan vs Alchemist, source of truth vs domain engine, `/chat` default vs `/plugin`, 10 days vs 20 Dec cut line vs 7 Jan freeze?
   - Does the addendum clearly override the final plan where needed?

2. **Product and plugin**
   - Is the plugin delivery model (iframe, extension, native module) realistic for Gibbon, PowerSchool, iSAMS, Canvas, Moodle and a generic web SIS?
   - Is the host launch/session contract sufficient? Does it cover role changes, token expiry, CSRF, CSP/frame-ancestors, white-label theming and offline?
   - Does the Overview + Alan chat + Workbench split make sense for a principal and a busy front-desk user?
   - Are the infographics specified enough to build (data source, SVG component, accessibility, empty state)?
   - Is “not a separate app” actually true in the plan, or does the design still assume a destination site?

3. **Roles and permissions**
   - Can the host session reliably identify Headmaster, Principal, VP, front office, teacher, PE teacher, nurse and compliance?
   - Are the role mappings, fallbacks and audit trail safe? What happens when a host role is unknown or changes mid-session?
   - Is `timetable.generate` truly restricted to Headmaster/Principal/VP/admin? Are teachers correctly limited to self-view?
   - Is front-office least privilege sufficient for fees, clinic, SEN, grading, approvals and audit?
   - Are there privilege-escalation paths through subagents, connectors, voice, memory or the plugin bridge?

4. **Native tools and service coverage**
   - Does every existing Alchemist service have a native Alan tool? Check the tool table against the actual modules/routes.
   - Is the proposed tool-parity test meaningful, or can a service be “covered” by a wrapper that bypasses its policy/evidence logic?
   - Are tool effects, permissions, idempotency, budgets and evidence contracts consistent?
   - Are propose tools (`notification.draft`, `portal.sink`, SEN PASS staging, grading publish) correctly separated from write execution?
   - Are there services or routes missing from the plan: approvals, audit, SIS status, family inbox, ROI, inclusion, clinic, grading, curriculum, substitutes, portal, timetable, sports, connectors, voice, artifacts, memory, worklog?

5. **Orchestrator and subagents**
   - Is the in-process subagent model safe and feasible in 10 days?
   - Can subagents call each other, loop, exceed budgets, stage duplicate approvals, or leak evidence between tenants?
   - Is the routing fallback deterministic when the LLM is unavailable, times out, or returns invalid JSON?
   - Does the synthesis layer have enough structure to avoid hallucination and to produce a correct Work Summary/ROI card?
   - Are parallel subagents safe with the existing thread-local DB/trace connections and approval store?

6. **Artifacts and templates**
   - Are DOCX, XLSX, PPTX and PDF all genuinely buildable with the named libraries and no LibreOffice? Check `requirements.txt` and the Docker image impact.
   - Is the `PPT-TEMPLATE.md` + sample `.pptx` upload design sufficient, versioned, validated and enforced for every generation?
   - Are template uploads safe: macros, external links, OLE objects, size, malformed files, path traversal, tenant isolation?
   - Are artifact downloads, retention, access control, hashes, page/slide caps and evidence footers specified?
   - Is PDF generated from structured data or pretending to be a faithful DOCX conversion? Is that honest in the demo?

7. **Persistent memory**
   - Is the memory model (user/school/workflow) sufficient for language, tone, report format and workflow preferences?
   - Are the boundaries against student PII, clinic detail, fees, secrets and cross-tenant leakage explicit and testable?
   - Can memory poison behavior, override evidence/safety rules, or grow unbounded?
   - Is the explicit vs inferred memory confirmation flow buildable in 10 days?

8. **Proactive behavior and Overview**
   - Is the Morning Brief / weekly ROI / event brief design idempotent and safe?
   - Does “read-only brief, explicit staging” hold, or does the plan accidentally auto-stage approvals or sends?
   - Are the infographic data sources and freshness rules defined?
   - Is one worker/no Redis sufficient for the demo and pilot? What breaks at 2 workers or 2 schools?

9. **Connectors**
   - Is the Gmail / Microsoft 365 / WhatsApp Business / Calendar / Drive connector scope realistic for 10 days?
   - Are OAuth state/PKCE, token storage, refresh, revocation, webhook signatures, replay protection and rate limits specified?
   - Is “Gmail/WhatsApp read/draft, send only via approval” actually enforceable in the architecture?
   - Is the WhatsApp plan relying on an unofficial bridge anywhere? It must use the official Cloud API only.
   - Are inbound connector events deduplicated, PII-scrubbed and tenant-scoped?
   - Are connector failures visible and graceful in the Overview and chat?

10. **Voice**
    - Is push-to-talk voice achievable in the 10-day slice with LiveKit + Pipecat + streaming ASR/TTS?
    - Are hands-free/wake-word and call-assist correctly marked thin/cut?
    - Does the voice path share Alan Core tools, evidence and approvals, or does it create a second unguarded agent?
    - Can voice stage but never approve? Is that enforced in code/API, not just promised?
    - Are consent, mic indicator, no-recording-by-default, transcript retention, PII redaction, Arabic/English and offline fallback specified?
    - Is “front staff on a call” addressed honestly, or does it require telephony that is cut?

11. **Browser harness and portals**
    - Is the BrowserHarness abstraction (Playwright/Stagehand, hosted Live View, host bridge, mock) coherent?
    - Are manual login, 1Password TOTP, session handoff, page fingerprint, drift refusal, submit-once and receipt specified?
    - Does the plugin host bridge give scoped page control without becoming arbitrary browser control?
    - Are portal credentials, student data and screenshots protected?

12. **Security, privacy and compliance**
    - Can any path write, send, submit, approve or publish without `approval_actions`?
    - Are cross-tenant checks present for chat, memory, artifacts, connectors, voice, runs and approvals?
    - Are PII, parent contacts, Emirates IDs, clinic detail and fee amounts handled per role?
    - Is prompt injection from user text, page content, email, WhatsApp, memory or templates considered?
    - Are model egress, connector egress, data residency, PDPL/DPIA, retention and subprocessors addressed?
    - Is offline mode (`MSOE_LLM_EXTERNAL=off`) still usable, and which features degrade honestly?

13. **Delivery feasibility**
    - Is the 10-day plan credible with the stated must/thin/cut list?
    - Which Day 1–10 items are overcommitted or dependent on unavailable credentials?
    - Does the plan have a real cut line, feature flags and a no-new-features freeze?
    - Are the test, evidence and documentation tasks scheduled, not assumed?
    - What should be cut or moved to protect the January submission?

14. **Tests and acceptance**
    - Is the test matrix sufficient for plugin, roles, connectors, voice, artifacts, memory, proactive, portal, approvals, PII and cross-tenant?
    - Are the acceptance commands aligned with the existing Makefile/pytest/Playwright suite?
    - Are there missing tests for host role mapping, template upload safety, voice approval, connector token leakage, PDF validity, idempotent briefs, duplicate submits and offline fallback?
    - Are the demo claims all backed by a test or evidence file?

## Review lenses

Review from all of these perspectives, and name which lens a finding comes from:

- Principal / Headmaster
- Front-desk staff under pressure
- Teacher / PE teacher
- Compliance / safeguarding lead
- School IT / SIS administrator
- Security architect
- Data protection / UAE PDPL
- Delivery lead / 10-day planner
- QA / release engineer
- Demo judge who will ask “show me”

## Output format (strict)

Return a single Markdown review with these sections.

### 1. Verdict

`GO` / `GO WITH CONDITIONS` / `NO-GO` for the January 2027 submission, in one paragraph. State the single biggest reason.

### 2. Blockers (P0)

A table:

| ID | Blocker | Evidence (file:section/line + code path) | Why it blocks January | Exact fix | Owner/day |
|---|---|---|---|---|---|

Only issues that would make the demo dishonest, unsafe, unbuildable, or legally/operationally unacceptable.

### 3. High-priority gaps (P1)

Same table shape. These should be fixed before implementation or within the first 3 days.

### 4. Contradictions and stale statements

A table:

| Doc A statement | Doc B / code statement | Conflict | Resolution |
|---|---|---|---|

Include contradictions between the final plan, the addendum, the companion plans and the current code. Quote the exact lines.

### 5. Missing decisions and unstated assumptions

A table:

| Assumption / missing decision | Why it matters | Validation needed | Owner |
|---|---|---|---|

Separate “product decision” from “operational input” (credentials, host role map, sample PPTX, voice provider).

### 6. Two-week reality check

For each day 1–10:
- what is scheduled;
- what is overcommitted;
- what depends on an external input;
- what should be cut or moved.

End with a revised must/thin/cut list if the current one is not credible.

### 7. Security, privacy and compliance findings

A table:

| Threat / requirement | Current plan control | Gap | Severity | Fix |
|---|---|---|---|---|

Cover write gates, cross-tenant, PII, connectors, voice, templates, memory, portal, prompt injection, data residency, retention.

### 8. Native-tool coverage audit

A table mapping every actual service/module/route to an Alan tool. Mark:

- `covered`
- `covered but bypasses service logic`
- `missing`
- `needs propose/write split`

Do not accept a wrapper that reimplements policy outside the service.

### 9. Test gaps

A table:

| Missing test | Risk | Suggested assertion | File |
|---|---|---|---|

Prioritize tests that would catch unsafe writes, role escalation, cross-tenant leakage, PII, duplicate sends/submits, template injection, voice approval and offline fallback.

### 10. Demo honesty

List every claim in the demo script that is not currently backed by a build/test/evidence item. Mark each as:

- `honest now`
- `needs evidence`
- `must be cut`
- `misleading`

### 11. Concrete patch list

An ordered list of the smallest changes that would make the plan safe and buildable. For each:

- file/section to change;
- exact wording or schema/API change;
- why;
- estimated effort (hours/days).

Do not rewrite the entire plan. Patch the weak seams.

### 12. Final recommendation

One paragraph: what to do in the next 48 hours, what to cut, and what condition must be true before Day 1.

## Rules for the review

- Use the filesystem. Cite exact file paths, section headings and line numbers. Do not rely on summaries.
- Separate **missing decision** from **missing implementation** from **missing evidence**.
- Do not invent requirements that are not in the plan or code. If you think something is missing, say why it matters for a school.
- Do not accept “we will handle it later” for a write path, a secret, cross-tenant access, voice approval or a demo claim.
- Do not accept a service being “covered” by a tool that bypasses the service's policy/evidence logic.
- Do not accept a 10-day schedule that has no cut line, no feature flags and no buffer for host/connector credentials.
- Prefer a smaller honest slice over a larger dishonest demo.
- Be direct. No praise padding. No restating the plan. No generic advice.
- If the plan is fundamentally sound, say so and focus on the seams that will break.
- End with a clear `GO` / `GO WITH CONDITIONS` / `NO-GO`.
