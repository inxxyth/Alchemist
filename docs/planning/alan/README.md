# Alan — planning home

> **Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.**

**Phase status (2026-12-16):**
- **Phase 0 — Contract freeze & synthetic vertical spike: CLOSED.** Evidence and
  exit-gate checklist: [`evidence/phase-0.md`](evidence/phase-0.md).
- **Phase 1 — Foundation: SYNTHETIC SCOPE COMPLETE.** Execution plan:
  [`ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md`](ENTERPRISE-K12-AGENT-EXECUTION-PLAN.md);
  evidence: [`evidence/phase-1.md`](evidence/phase-1.md) (P1.1–P1.11 delivered;
  live provider, Postgres/RLS application, connector, Policy MCP credential and
  queue-UI external gates remain listed in the evidence file).
- **Phase 2 — Intelligence compounding: SYNTHETIC SCOPE COMPLETE.** Evidence:
  [`evidence/phase-2.md`](evidence/phase-2.md) (P2.1–P2.8 delivered: proactive
  engine + 5 sentinels, investigation v1 + persistence, memory/KG v1, skills
  engine + 10 P0 skills + ladder, approval channels + standing rules, eval
  harness/observability/ROI, AR/EN RTL QA, shadow→L3 promotion + pilot
  scorecard; 167 Phase 0+1+2 tests pass normal and offline; commercial exit
  criteria remain owner-reported and synthetic data only). Ask/Work slash
  commands for skills: `/skills`, `/skill info <id>`, `/skill activate <id>`,
  `/skill <id> [request]`, `/<id> [request]`, `/create skill <name>`.
- Synthetic/sandbox data only until the adult/entity/DPA/security gate is signed.

**Enterprise implementation contracts (2026-12-16):**
[`ANSWER-PRESENTATION.md`](ANSWER-PRESENTATION.md) — shared answer-first response style
(`web/src/enterprise/answer/AnswerView.tsx` + test); every new answer surface must reuse it.
[`AI-INVESTIGATION-PLANNER.md`](AI-INVESTIGATION-PLANNER.md) — OpenRouter Qwen 4 35B A3B
agentic investigation planner (tool loop, scope validation, guardrails, preview API).

**Enterprise K-12 proactive agent blueprint (2026-12-14, PLAN ONLY):**
[`ENTERPRISE-K12-AGENT-BLUEPRINT.md`](ENTERPRISE-K12-AGENT-BLUEPRINT.md) —
Claude Duet + Hermes Agent research, UAE SIS/LMS market analysis, product and
platform architecture (CSDM, connector fabric, memory/skills, proactive and
investigation engines, RBAC matrix, Gate), commercial model (AED 70k floor) and
roadmap. Not implemented.

**Alan Brain v2.1 plan:** [`ALAN-BRAIN-V2.1.md`](ALAN-BRAIN-V2.1.md) — the post-`v2.0-alan` intelligence program: LLM-first planning, school context, full tool registry, subagents, memory and a 100+ scenario benchmark.

**Status:** plan v2 — **25 working days**. Branch `alan-v1`.
**Day 4 complete** (2026-11-15); evidence in
`IMPLEMENTATION-LEDGER.md` (ALAN-1 Day 4).
**Day 5 complete** (2026-11-15) — M3 welfare convergence, M5 data-health
breaker and both case cards; gate passed (ALAN-1 Day 5).
**Day 6 complete** (2026-11-15) — attendance outreach counts + M10 family
anti-fatigue shield; gate passed (ALAN-1 Day 6).
**Day 7 complete** (2026-11-15) — grading moderation in chat + M8 portal
co-sign card; gate passed (ALAN-1 Day 7).
**Day 8 complete** (2026-11-16) — M7 timetable disruption repair + exam-date
proposal + M9 sports clearance; gate passed (ALAN-1 Day 8).
**Day 9 complete** (2026-11-16) — SEN binder + inspection evidence pack
(DOCX/XLSX/PDF); gate passed (ALAN-1 Day 9).
**Day 10 complete** (2026-11-17) — Teacher Studio v1 (lesson deck → PPTX,
rubric DOCX/XLSX, worksheet) + the artifact viewer; gate passed (ALAN-1 Day 10).
**Day 11 complete** (2026-11-17) — template management (sample upload,
validation, version, spec hash, activate/rollback/reset) + the settings page;
gate passed (ALAN-1 Day 11).
**Day 12 complete** (2026-11-18) — circular campaigns: cohort resolver,
DOCX/PDF circular, dry-run preview and one-approval staged batch; gate passed
(ALAN-1 Day 12). The campaign composer UI remains the Phase C UI pass and is
still open.
**Day 13 complete** (2026-11-18/19) — M6 Arabic staff mode: RTL shell,
bilingual clause captions and Arabic intents; gate passed (ALAN-1 Day 13).
English remains the default; the loaded pack has no Arabic clause title, so the
UI shows the explicit “Arabic title not in pack” marker rather than a
translation. The campaign composer UI and the Phase B UI pass remain open.
**Day 14 complete** (2026-11-20/21) — per-person Gmail + Google Calendar:
connect/revoke, connector health tile and read-only inbox card; gate passed
(ALAN-1 Day 14). A connection belongs to the authenticated staff member; a
second teacher sees `NOT_CONNECTED` and cannot read or revoke the first
person's account. The local demo has no Composio session, so health is
`FIXTURE` with the exact missing input and `connect-url` returns the manual
steps; a configured deployment moves to `PROVEN`. Teams/WhatsApp stay on Days
15–16.
**Day 15 complete** (2026-11-21) — WhatsApp Business in Alan: inbound summary,
template draft, approved send and receipts; gate passed (ALAN-1 Day 15). A
verified inbound message is normalised by the existing HMAC-checked webhook and
stored once in `connector_events` (deduped on school + connector + external id);
a redelivery returns the same row. The template preview is read-only and writes
zero approval and zero outbox rows; staging reuses the existing attendance
ladder and creates exactly one `SEND_PARENT_NOTIFICATION` with
`channel=whatsapp` and the approved `provider_template`. Execution stays on
`POST /api/v1/approvals/{id}/execute` → the replay-safe outbox →
`messaging.deliver_whatsapp`. Consent and the 20:00–07:00 GST curfew are hard
gates that `force` cannot bypass; only an audited `URGENT_COMPLIANCE` priority
passes the curfew. Receipts move `SENT → DELIVERED → READ` monotonically and a
cross-school receipt is refused. WhatsApp consent is recorded on the existing
`consent_tokens` table under the `whatsapp_messaging` slug; no new table.
Teams stays on Day 16.
**Day 16 complete** (2026-11-22) — Microsoft Teams via Composio: channel and
message read, staged messages and a calendar-only meeting brief; gate passed
(ALAN-1 Day 16). Teams is a third per-person connector beside Gmail and
Calendar, and is shown separately from Microsoft 365 mail because consent can
exist for one and not the other. A staged message creates exactly one
`SEND_TEAMS_MESSAGE` approval and zero outbox rows; the human click on the
approvals page is the only path to the replay-safe outbox, and a revoked
account blocks the send even with `force`. The brief reports `live_join: false`,
`recording: false` and `transcript: null`. There is no inbound listener, no
`@mention` subscription and no Azure application: Composio supplies the OAuth
app and the school's tenant admin consents once.
**Day 17 complete** (2026-11-22) — Teams depth: the meeting brief now cites
calendar **and** channel evidence with a status and an as-of for each, and notes
are parsed from a transcript the organiser pastes; gate passed (ALAN-1 Day 17).
The notes parser returns **proposals only** (every item `assignment: false`,
owners only as an explicit hint), turns no unmaked line into a task, writes zero
approval and zero outbox rows, and stores no transcript. There is no join,
record, live-transcription or webhook route; the digest stays deterministic
under `MSOE_LLM_EXTERNAL=off`. Days 14–16 landed clean, so the buffer was not
needed for slippage and no Phase C work was pulled forward.
**Day 18 complete** (2026-11-23) — host integration: the plugin runs inside a
mock host iframe using the existing signed launch; gate passed (ALAN-1 Day 18).
Unsigned, forged, expired, replayed and cross-school assertions are typed,
audited refusals. The role comes from the signed token through the manifest map
for Gibbon, iSAMS and PowerSchool; an unmapped role is `guest` with
`role_source=default`, never teacher and never admin. The postMessage bridge
checks the exact origin, never carries a role/tenant/permission, applies theme
and locale as CSS variables, and keeps the composer through a resize.
`frame-ancestors` follows the manifest and a non-listed ancestor is refused.
The extension fallback ships but its runtime is **BLOCKED** on a Chrome/Edge
extension host, a real framing-refusing tenant and a store/enterprise
distribution; the exact inputs are in `extension/README.md`. Days 1–17 were
not re-planned; Day 19 (voice) was not started.
**Day 19 complete** (2026-11-23) — push-to-talk voice: one transcript in the
chat, a short local read-aloud and an explicit consent; gate passed (ALAN-1
Day 19). The fixture STT sends `“How many students are in Grade 8?”` through the
real chat spine and the answer is spoken locally, with the live LiveKit/Pipecat
stack **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` (and
`MSOE_VOICE_TTS_VOICE` for self-hosted TTS). No audio is stored: the turn
discards the clip after the 256 KB check, `voice_sessions` has no audio column,
and the transcript is PII-scrubbed before storage or speech. Consent is explicit
and recording is refused; mute, barge-in and “Read this answer” work, and the
text fallback is always available. A session belongs to one person in one
tenant; there is no voice approval path and zero approval/outbox rows. Days 1–18
were not re-planned; Day 20 (hands-free/call assist) was not started.
**Day 20 complete** (2026-11-24) — hands-free/wake word and call assist; gate
passed (ALAN-1 Day 20). Hands-free starts only from its explicit mode button,
shows a visible indicator, and every turn requires the wake word
(`WAKE_WORD_REQUIRED` otherwise); the fixture wake phrase sends
`“How many students are in Grade 9?”` and the answer is spoken locally.
Call assist has its own consent, transcribes only the staff member's side,
returns a grounded policy answer with citations and next steps, **never speaks
by default**, never records, and offers the explicit “Read this answer” for
speech. Both modes are person/tenant-scoped, write zero approval/outbox rows,
and report the live stack **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` +
`MSOE_VOICE_STT_MODEL` (+ `MSOE_VOICE_WAKE_MODEL` for hands-free,
`MSOE_VOICE_TTS_VOICE` for self-hosted TTS). Days 1–19 were not re-planned;
Day 21 (voice polish) was not started.
**Day 21 complete** (2026-11-24/26) — voice polish: barge-in, mute, Arabic and
the offline fallback; gate passed (ALAN-1 Day 21). One visible Stop control and
Escape/mic barge-in stop TTS and the run in all three modes; mute is one tap in
every mode, lands the indicator on a muted state, cancels an in-flight turn and
never disables the text composer. The Arabic fixture uses the existing offline
router (`“كم عدد الطلاب في الصف ٩؟”` → roster grade 9), the transcript renders
RTL, the answer keeps its citation/refusal contract, and the read-aloud uses
`ar-AE`. A missing or voiceless `speechSynthesis` degrades to readable text and
Idle with a localized note. Transcripts are scrubbed for e-mail, EID, mobile and
a spaced UAE landline in English and Arabic; no audio is stored and zero
approval/outbox rows are written. The live stack stays **BLOCKED** on the same
`MSOE_VOICE_*` inputs. Days 1–20 were not re-planned; Day 22 (adversarial/role
matrix) was not started.
**Day 22 complete** (2026-11-27) — adversarial hardening across cross-tenant
body spoof, curfew bypass, batch force, medication override, prompt injection
and file paths; gate passed (ALAN-1 Day 22) with **zero high/medium findings**.
One medium was found and fixed: `force` could bypass the 20:00–07:00 GST curfew
for a routine parent message outside the WhatsApp branch. The curfew is now a
hard execution gate for every `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST`
and `SEND_CAMPAIGN` that declares a priority; only `URGENT_COMPLIANCE` passes,
and the bypass is audited. Batch force is refused, medication consent remains a
hard gate, prompt injection creates no approval/outbox row and invents no
clause, and artifact/template filenames cannot escape their directories.
`make test` **632 pytest + 14/14 live**; **816 collected**; **253 web**; build
**162.91 kB gzip**; **43 ALAN Playwright**. Days 1–21 were not re-planned;
Day 23 (role/privacy matrix, memory, retention, revocation, policy-pack review)
was not started.
**Day 23 complete** (2026-11-27) — role/privacy matrix, memory governance,
retention, connector revocation and reviewed policy-pack import; gate passed
(ALAN-1 Day 23). The front-office role has only `dashboard`, `chat` and
`front_office`: clinic detail, fee-risk analysis, approvals, audit and the
executive co-pilot are refused by the API, while chat and the read-only
ROI/worklog surface remain. Memory is an explicit, closed preference drawer
(`language`, `tone`, `report_format`, `slides`, `voice_locale`) scoped by
school + person; free text is refused, values are validated, and list/edit/
forget/clear are audited without storing the value. Retention now covers
`voice_sessions` (transcripts are PII-scrubbed; no audio) alongside attendance,
audit and runs; memory, clinic records and students are deliberately not
auto-swept. Connector revocation remains effective (health `BLOCKED`, inbox
`REVOKED`, send blocked). A reviewed circular can be imported into a local pack,
re-mapped to an existing risk, recorded in `CHANGELOG.jsonl` with reviewer/note/
before-after versions, and the next chat answer cites the new clause with the
new `policy_pack_version`. 641 pytest + 14/14 live; 825 collected; 253 web;
build 162.91 kB gzip; 43 ALAN Playwright. Days 1–22 were not re-planned.
**Day 24 complete** (2026-11-28; milestone dated 2026-11-27) — deterministic
synthetic demo seed, 20 golden prompts, runbook and evidence pack. The seed is
tenant-scoped, additive and idempotent (`ALAN-DEMO-*`; second run adds no row,
three pending approvals, zero outbox rows) and covers the roster ladder, SEN
exemption, clinic consent/allergy, grading queue, timetable/sports surfaces,
connector fixtures and a voice transcript. The 20 prompts cover roster,
attendance, policy, graph, clinic, grading, timetable, sports, SEN, campaign
preview, WhatsApp draft, Teams draft, memory, Arabic roster/policy, typed EN/AR
refusals, voice-as-text, cross-tenant refusal and connector health; every prose
number is traced to the executed tool observation/evidence. **20/20 correct,
0 ungrounded numbers, 0 approval/outbox rows**; p95 turn 368.98 ms, first chat
event 26.4 ms, plugin first paint 133/114/136 ms at 1440×900/1024×768/360×800
with 0 px overflow. `make test` **643 pytest + 14/14 live**; **827 collected**;
**253 web**; build **162.91 kB gzip**; **44 ALAN Playwright**. Front office keeps
only the two `chat`-gated attendance/family read cards; memory remains API-only
and policy import remains the operator Python path. Days 1–23 were not
re-planned.
**Day 25 complete — frozen at `v2.0-alan`** (2026-11-28) — full regression,
tag and handover. `make test-full` **643 pytest + 14/14 live + 10/10 Gibbon
writeback + 5/5 sync**; `pytest --collect-only -q` **827**;
`pytest test_alan_*.py` **463**; web **253**; build **162.91 kB gzip**;
ALAN Playwright **44**; clinic **1**; grading **1**; sinker **1**. The final
golden run was **20/20 with 0 ungrounded numbers and 0 approval/outbox delta**;
p95 turn **241.56 ms**, first chat event **22.78 ms**. `docs/alan-handover.md`
records the ships list, invariants, blocked live inputs, open issues and freeze
rule. **No feature work after the tag**; only a security/data-loss/release
blocker with a fresh review and QA pass. See `PLAN.md` §12.
**Owner:** founder.

**Current program (2026-12-04):** Agentic Alan v3 is implemented in the
`alan-v1` working tree and is not yet a release commit. The normative v3 plan
is [`AGENTIC-ALAN-FINAL-PLAN.md`](AGENTIC-ALAN-FINAL-PLAN.md). It replaces the
plan-once planner in the live path with an iterative model loop, adds durable
goals and workers, governed school reads, grounded structured outcomes, an
artifact/proposal handoff, an agent-first frontend and an event-driven proactive
inbox across seven committed-change sources. The frozen `v2.0-alan` tag and the
25-day build remain historical.

Alan is the **sovereign agent** for a school; Alchemist is the authoritative
engine for school facts, policy, evidence, approvals and writes. Alan reads,
explains, renders and proposes. It never writes, sends, submits or approves.

---

## What Alan is (frozen product definition)

> **Alchemist is the school's operations engine** — roster, attendance, clinic,
> grading, SEN, timetable, fees, policy, approvals and audit. **Alan is the
> agent on top:** he reads that data, grounds every answer in the school's
> policy pack, renders the document, and stages every external action for a
> named human. **Channels are read/draft surfaces; they are never autonomous
> senders.**

| Layer | Owns | Never |
|---|---|---|
| **Engine** | canonical roster and records; policy pack and graph; approvals, outbox, audit; every domain check | never invents a fact, clause or count; never writes without approval |
| **Alan** | conversation, routing, memory, artifacts, proactive briefs, evidence, proposals | never a source of school facts; never sends, approves or submits |
| **Channels** | Gmail, Calendar, WhatsApp Business, Teams (via Composio), voice | never a destination product; never an autonomous sender |

A school has **no single mailbox**. Identity comes from the signed host session
(`person_id`, `school_id`, `role`); every staff member connects their own apps,
and a connection belongs to that person — not to the school.

**Timeline:** 25 working days (16 Nov – 18 Dec 2026); 20 Dec cut line;
7 Jan hard freeze retained.

---

## Documents in this folder

| File | Role |
|---|---|
| `README.md` | This index, locked decisions, gates and open inputs |
| `PLAN.md` | Product plan: plugin shape, roles, artifacts, memory, APIs, **25-day plan (§12)** |
| `CONNECTORS-VOICE.md` | **Normative addendum.** Sovereign-agent definition, Gmail/Microsoft/WhatsApp/Calendar/Drive connectors, push-to-talk. **Wins on conflict with `PLAN.md`.** |
| `KICKOFF.md` | Historical Day 1 instruction (executed 2026-11-13). [x] |
| `REVIEW-PROMPT.md` | Adversarial review prompt for a frontier model before Day 1 |
| `BASELINE.md` | Recorded pre-Day-1 baseline: exact commands, counts, environment state |
| `REPO-CONTEXT-PACK.md` | Ground-truth repo context for a model that cannot see the code |
| `ORACLE-PROMPT.md` | Copy-paste review prompt for a chat-only frontier model |
| `ORACLE-BRIEF.md` | Corrected brief from the oracle review. The ten moves stand; its 10-day sequence is superseded by `PLAN.md` §12. |
| `AGENTIC-ALAN-FINAL-PLAN.md` | **Normative for Agentic Alan v3** — iterative loop, governed school query, durable goals/workers, proactive events and agent-first UI. |
| `AGENTIC-V3-PLAN.md` | Historical v3 draft. Superseded by `AGENTIC-ALAN-FINAL-PLAN.md`; kept for context only. |

Local plans under the founder's gitignored `scratch/` are **not normative** and
must not be assumed present.

---

## Locked decisions (do not reopen)

1. **Plugin, not a website.** Embedded iframe/panel launched from the school
   system with a signed host assertion. `/chat` is the standalone default;
   `/plugin` is the embedded shell. Both share components.
2. **Name:** product **Alan**, company **Alchemist**.
3. **Default screen:** Overview (work done, briefs, infographics, approvals,
   files, ROI) plus an Alan chat tab.
4. **Every service is a native Alan tool.** No orphan service without a tool
   entry, permission, effect and evidence contract.
5. **Artifacts:** DOCX, XLSX, PPTX, PDF, each driven by a persistent
   `TEMPLATE.md` plus an optional sample file.
6. **Timetable:** generate only for Headmaster/Principal/VP/admin. Teachers get
   self-view. Front office is restricted.
7. **Sports:** team sheets only in v1. No certificates, fixtures or brackets.
8. **Front office** is a separate `front_office` permission and route; least
   privilege.
9. **Portal:** live 1Password login or manual login via the browser harness.
   Alan automates and stages; no submit without approval.
10. **Host role** comes from the host's signed launch assertion / OIDC /
    introspection — never from a client-supplied role or `school_id`.
11. **Write rule:** Alan reads, explains, renders and proposes. A named human
    approval is the only write gate.
12. **Connectors:** Gmail, **Microsoft Teams**, Microsoft 365, WhatsApp Business
    Cloud, Calendar and Drive through **Composio**. Read/draft by default; send
    only through the existing approval gate. Composio supplies the OAuth app;
    the school tenant admin consents once. No unofficial WhatsApp bridge.
13. **Voice:** push-to-talk, hands-free and call assist are all in the
    25-day slice; inbound telephony is out. Voice can stage, never approve.
14. **Timeline:** **25 working days** (16 Nov – 18 Dec), **20 Dec cut line**,
    **7 Jan hard freeze**. Scope expanded; the date did not slip.
15. **Connector ownership:** a connection belongs to a staff member, not a
    school mailbox (`alchemist-<school>-<person>`); a service session keeps the
    school-level user for shared send paths.
16. **Policy pack:** versioned and effective-dated; every citation carries
    `policy_pack_version`; reviewed monthly and on a new MoE/KHDA/ADEK circular;
    no runtime web fetch. Claim boundary: 100% of the loaded pack.
17. **UI contract:** one React SPA, no new UI or chart library, CSS/SVG only.
    WCAG 2.2 AA, keyboard-first, EN/AR RTL, responsive down to a 360px embedded
    panel, initial JS ≤ 200 KB gzip. `/plugin` and `/chat` share every component.

---

## Day 1 gate (historical — completed 2026-11-13)

Alan exists as a working seam when all of these are true:

- [x] normative plan committed (ALAN-0)
- [x] baseline green (`BASELINE.md`) and re-verified on Day 1 — 179 pytest, 14/14 live
- [x] `alan/` schema + API skeleton, additive DDL, applied twice (15 tables)
- [x] artifact stack renders DOCX, XLSX, PPTX, PDF and reopens each
- [x] plugin shell renders `/plugin` with Overview + Alan tabs; 13 existing routes intact
- [x] connector/voice seams proven; bridge built, account connection is the remaining input
- [x] `alan/tool_manifest.py` lists every service with permission/effect/evidence (84 tools)
- [x] no new approval or outbox row created by Day 1 work

Day 1 evidence: `evidence/alan/day1-gate.json`. `make test` 277 pytest,
14/14 live, `make test-full` 10 writeback + 5 sync, web 70 tests, 3 Playwright
checks. **Day 2 may start.**

---

## Non-negotiables for every Alan commit

- No write tool in `alan/` or `agent/`; tools are `read` or `propose`.
- No direct email/WhatsApp/portal send; use `mail_transport.deliver(...,
  approval_id=...)` or the approved WhatsApp dispatch.
- No approval execution from Alan.
- No invented student fact, policy clause, count or graph path → `NO_EVIDENCE`.
- Tenant isolation from the authenticated session, never from the body.
- PII scrub and curfew on every outbound message.
- Additive DDL only. No `DROP`.
- `MSOE_LLM_EXTERNAL=off` must keep working.
- Audit every decision and side effect.
- No new microservice or container on Day 1.
- Never commit `my-video/`, `scratch/`, `.env*`, secrets or real student data.

---

## Open inputs (needed before the relevant day, not before Day 1)

| Input | Needed for | If missing |
|---|---|---|
| Composio session (`COMPOSIO_API_KEY` or `MSOE_COMPOSIO_MCP_URL`) | Gmail/Calendar/Teams connectors | fixture fallback (already wired) |
| One connected account per staff member | per-person Gmail/Calendar/Teams | fixture until the person consents |
| M365 **tenant admin consent** for Teams/Graph scopes | Teams read/draft | fixture + recorded `BLOCKED` |
| Teams live meeting join (deferred 2026-11-13) | post-freeze only | meeting brief + notes from a shared transcript |
| WhatsApp template names approved in Meta | live templates | code sends staged name; demo uses fixture |
| LiveKit/Pipecat local stack | voice (Days 19–21) | offline echo + text fallback |
| Host launch secret for the demo SIS | embedded plugin | signed synthetic launch fixture |
| 1Password service account | portal harness | manual login path |
| Portal snapshots | sinker | existing `fixtures/portals/*.html` |
| Policy pack owner + review cadence (MoE/KHDA/ADEK updates) | the 100% grounding claim | the loaded pack stays at its last reviewed version and is labelled as such |

---

## Start

```bash
git status                 # must be clean
git branch --show-current  # alan-v1
```

Day 25 is complete. The tree is frozen at annotated tag `v2.0-alan`; do not add
feature work after the tag. Only a security, data-loss or release-blocking
defect may be fixed, with a fresh `alan-reviewer` and `alan-qa` pass and a new
patch tag. `/alan-kickoff` remains the historical Day 1 entry point; it is not
re-run.
