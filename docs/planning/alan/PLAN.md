# ALAN — Final Feature Plan (ALCHEMIST-CHAT-1, production slice)

**Status:** final planning. Implementation starts on approval.
**Saved:** 2026-11-12.
**Owner:** founder.
**Product:** **Alan** — the Alchemist school operations agent.
**Company:** Alchemist.
**Branch:** `alan-v1`, cut after `grading-v1`.
**Ship target:** 10 working days. Hard freeze 7 January 2027 if the 10-day
production slice slips.
**Supersedes:** the earlier local chat plan (not committed) for decisions and scope.
**Normative addendum:** `docs/planning/alan/CONNECTORS-VOICE.md`.
It adds the sovereign-agent definition, Gmail/WhatsApp/Microsoft/Calendar/Drive
connectors, push-to-talk + call-assist voice, and the revised Day 1/2/7 plan.
Where this file and the addendum differ, the addendum wins.
**Companions:** `agent/`, `main.py`, `web/src/`. Additional local
planning notes may exist under the founder's gitignored `scratch/`; they are
not normative and must not be assumed present.

---

## 0. Final decision

Alan is **not a separate website**. Alan is a **plugin inside the school's
existing system** — Gibbon, PowerSchool, iSAMS, Canvas, Moodle, or any web-based
SIS/LMS. The same Alchemist codebase serves:

1. **Embedded plugin** (primary): an iframe/JS panel launched from the school
   system with a signed host session token.
2. **Browser extension / content script** (fallback): injects the Alan panel
   into a web-based school system and uses a host bridge for scoped page control.
3. **Native module** where the host supports it (Gibbon module, PowerSchool
   plugin, iSAMS extension).

The plugin opens on an **Overview** tab — the bot's work, proactive reports,
infographics, approvals, files and ROI — and an **Alan** tab with the actual
chat. `/chat` is the default route in standalone Alchemist; `/plugin` is the
embedded shell. Both use the same components.

**Closing line:** “The Agent who handles your school’s most repetitive tasks,
backed by your database so it doesn’t hallucinate, and grounded in real Ministry
of Education policies.”

---

## 1. Locked decisions

| # | Decision | Final answer |
|---|---|---|
| 1 | Product shape | Plugin inside the school system, not a separate app/site. `/chat` default in standalone; `/plugin` embedded. |
| 2 | Agent name | **Alan**. Company remains **Alchemist**. |
| 3 | Default screen | Overview dashboard + Alan chat in one plugin shell. |
| 4 | Proactive | Morning Brief, weekly ROI, event briefs, work-done infographics. |
| 5 | All services | Every automation service is a native Alan tool; no orphan service. |
| 6 | PPT template | Persistent `PPT-TEMPLATE.md` + optional sample `.pptx` upload. Followed by every generation. |
| 7 | DOCX/XLSX/PDF templates | Same pattern: `DOC-TEMPLATE.md`, `XLSX-TEMPLATE.md`, `PDF-TEMPLATE.md` + optional sample files. |
| 8 | Timetable | Generate only for Headmaster, Principal, VP, admin. Teachers get self-view only. Front office restricted. |
| 9 | Sports | **Team sheets only.** No certificates, fixtures or brackets in v1. |
| 10 | Timeline | 10 working days production slice; 20 Dec cut line; 7 Jan hard freeze. |
| 11 | Formats | DOCX, XLSX, PPTX, **PDF**. |
| 12 | Front office | Separate `front_office` permission/route. Least privilege. |
| 13 | Portal | Live 1Password login **or** manual login via a browser harness; Alan automates and stages; no submit without approval. |
| 14 | Host role | Read from the host's current session via signed launch assertion / OIDC / host introspection; never trust a client-supplied role. |
| 15 | Write rule | Alan reads, explains, renders and proposes. A human approval is the only write gate. |
| 16 | Alan's nature | Alan is the sovereign agent runtime + plugin persona, not a thin client proxy. Alchemist domain services are the authoritative engine for school facts, policy, evidence and writes. |
| 17 | Connectors | Gmail, Microsoft 365, WhatsApp Business Cloud, Calendar and Drive are native Alan connectors; read/draft by default, send only via approval. No unofficial WhatsApp bridge. |
| 18 | Voice | Push-to-talk is in the 2-week slice; hands-free and call-assist are thin; inbound phone/telephony is cut. Voice can stage, never approve. |

---

## 2. Plugin delivery model

### 2.1 Embedded plugin (primary)

The school system embeds:

```html
<iframe
  src="https://alchemist.example/plugin?host=gibbon&token=<signed-launch>"
  title="Alan — Alchemist"
  allow="clipboard-write"
></iframe>
```

- The host backend signs a short-lived launch assertion:
  `person_id, role, roles[], school_id, host, ts, nonce`.
- Alchemist exchanges it at `POST /api/v1/auth/launch` for an HttpOnly session.
- CSP `frame-ancestors` is set per host manifest.
- The plugin posts `alchemist:resize`, `alchemist:close`, `alchemist:open`
  messages to the host; the host controls height and navigation.
- No third-party cookies. No `localStorage` secrets.
- The host theme/branding is passed as CSS variables from the manifest.

### 2.2 Browser extension (fallback)

For schools that cannot embed an iframe:

- Chrome/Edge extension injects a floating **Alan** button and side panel.
- Content script reads a host-injected signed session meta tag or calls the
  host's session bridge; it never reads the role from visible text.
- The extension forwards the launch token to Alan; Alan returns the session.
- A **host bridge** exposes a scoped action API for the current page:
  `readDom`, `highlight`, `fill`, `click` — only on host-approved selectors.
- No raw browser control from the extension. For external portals, the
  server-side browser harness is used.

### 2.3 Native modules

- **Gibbon**: extend `gibbon/modules/MSOE Dashboard` to embed `/plugin`.
- **PowerSchool / iSAMS**: plugin/iframe + SSO; no fork of their code.
- **Canvas / Moodle**: LTI 1.3 launch as an optional adapter.
- **Any web SIS**: iframe + signed launch or extension.

### 2.4 Plugin layout

```text
┌────────────────────────────────────────────────────────────────────┐
│  Alchemist · Alan                         School · Role · Theme   │
│  [ Overview ]  [ Alan ]  [ Workbench ▾ ]                           │
├────────────────────────────────────────────────────────────────────┤
│  Overview tab: greeting, brief, infographics, worklog, approvals,  │
│  artifacts, ROI.                                                   │
│  Alan tab: thread list + conversation + evidence rail.             │
│  Workbench: existing Alchemist pages in a drawer/iframe.           │
└────────────────────────────────────────────────────────────────────┘
```

- Overview is the landing tab.
- Alan is always one click away; the composer is always available.
- Workbench is for power users; it is not the product center.

---

## 3. Host session and role identification

### 3.1 Role sources

1. **Signed launch assertion** from the host plugin (preferred).
2. **OIDC/SAML claims** if the host uses SSO directly.
3. **Host introspection** server-to-server: Alchemist calls the host's
   `/session/whoami` with a shared secret and receives `role`, `school_id`.
4. **Extension host bridge** returns a signed short-lived role assertion.
5. **Unknown** → `role_unmapped`; Alan grants public policy + chat only, and the
   admin must map the role.

Never trust `role` from the browser request body.

### 3.2 Host role map

`client.manifest.yml`:

```yaml
host:
  id: gibbon
  plugin:
    embed_url: /plugin
    frame_ancestors: ["https://sis.school.example"]
  role_map:
    "Head of School": principal
    "Headmaster": headmaster
    "Deputy Head": vice_principal
    "Principal": principal
    "Vice Principal": vice_principal
    "Front Office": front_office
    "Registrar": front_office
    "Teacher": teacher
    "PE Teacher": pe_teacher
    "School Nurse": nurse
    "Compliance Officer": compliance
    "Administrator": admin
```

### 3.3 Roles and permissions

Add roles: `headmaster`, `vice_principal`, `pe_teacher`, `front_office`,
`registrar` (maps to front office), `guest` (unmapped).

| Capability | Headmaster | Principal | VP | Admin | Front office | Teacher | PE | Nurse | Compliance |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Chat / Alan | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Overview / worklog | school | school | school | school | own | own | own | own | school |
| Timetable **generate** | yes | yes | yes | yes | no | no | no | no | no |
| Timetable **self-view** | yes | yes | yes | yes | no | yes | yes | no | no |
| SEN binder | yes | yes | yes | yes | no | no | no | no | yes |
| Risk cases / policy | yes | yes | yes | yes | limited | no | no | no | yes |
| Clinic detail | yes | yes | yes | yes | no | no | no | yes | yes |
| Fees amounts | yes | yes | yes | yes | no | no | no | no | no |
| Grading moderation | yes | yes | yes | yes | no | own subject | no | no | no |
| Sports team sheets | yes | yes | yes | yes | no | no | yes | no | no |
| Approvals | yes | yes | yes | yes | no | no | no | no | yes |
| Portal prepare | yes | yes | yes | yes | no | no | no | no | yes |
| Memory (own) | yes | yes | yes | yes | yes | yes | yes | yes | yes |

Timetable generation is a **separate permission** (`timetable.generate`) so it
cannot be inherited accidentally. Teachers only get `timetable.self`.

### 3.4 Role audit

- `auth_log`/`audit_log` records `role_source` (`launch_token`, `oidc`,
  `host_introspection`, `extension_bridge`, `fallback`) and `host_role`.
- If a role cannot be mapped, the UI says “Your school role is not mapped yet.
  Ask your administrator.” Alan does not silently promote.

---

## 4. Alan architecture

```text
Plugin Overview tab ──► /api/v1/chat/overview  (work, briefs, infographics, ROI)
Plugin Alan tab     ──► /api/v1/chat/threads/* (conversation, SSE work log)
                          │
                          ▼
                 Concierge (Alan)
                 route → subagents → synthesize
                          │
     ┌────────────────────┼────────────────────┐
     ▼                    ▼                    ▼
 Data/Analyst      Compliance/SEN       TeacherStudio
 Timetable         Sports/PE            Clinic
 Grading           Comms                Portal
 Artifacts         Worklog/ROI
                          │
                          ▼
        native tools = every existing Alchemist service
                          │
                          ▼
        evidence + files + approval cards + work summary
```

### 4.1 Subagents

| Subagent | Native tools | Ships |
|---|---|---|
| **DataAnalyst** | roster, attendance, fees, executive Q&A, policy summary, ROI | must |
| **Compliance/SEN** | risk scan, policy lookup, SEN profiles/gaps, binder, PASS staging | must |
| **TeacherStudio** | curriculum harmonize, rubric engine, lesson plan, PPTX | must |
| **Artifacts** | DOCX, XLSX, PPTX, PDF, template specs, validation | must |
| **Worklog/ROI** | agent runs, approvals, artifacts, `roi_model` | must |
| **Timetable** | timetable_slots, conflict solver, XLSX | thin |
| **Sports/PE** | houses, categories, entries, team sheets | thin |
| **Clinic** | timeline, patterns, follow-ups, medication check | thin |
| **Grading** | queue, submission summary, rubric gaps, analytics | thin |
| **Comms** | WhatsApp cluster, family inbox, email draft | thin |
| **Portal** | portal prepare, readback, staged approval, harness | thin |

All subagents are in-process classes over `AgentRuntime` with filtered tools,
permission intersection, max 4 steps and a deadline. They cannot call each
other; the Concierge re-dispatches.

### 4.2 Concierge behavior

1. **Deterministic fast path** for slash commands and known phrases.
2. **LLM router** for free language, max 3 subagents.
3. **Entity resolution**: student names/IDs, grade/class, date range, portal,
   template, workflow.
4. **Parallel dispatch** when independent (e.g., risk + clinic + WhatsApp + ROI).
5. **Synthesis**: merge evidence, dedupe citations, order blocks.
6. **Work Summary**: deterministic from trace (automations, files, approvals,
   seconds saved).
7. **No writes**: proposals only; approvals are a separate human action.

### 4.3 Native tool registry

Every service is a typed tool, not a hidden code path. A **tool parity test**
fails if a service module has no tool.

| Service | Tools |
|---|---|
| Roster/SIS | `roster.query`, `sis.status`, `sis.sync_health`, `student.search` |
| Compliance | `risk.scan`, `policy.lookup`, `graph.evidence_path`, `notification.draft` |
| Curriculum | `curriculum.harmonize`, `lesson.plan`, `rubric.generate`, `assessment.create` |
| Substitutes | `substitute.rank`, `leave.request`, `cover.assign` |
| Executive | `executive.ask`, `executive.catalog`, `roi.report` |
| Clinic | `clinic.timeline`, `clinic.pattern_scan`, `clinic.medication_check`, `clinic.followup`, `clinic.notification_draft` |
| Grading | `grading.queue_scan`, `grading.submission_summary`, `grading.rubric_gap_scan`, `grading.analytics`, `grading.publish` |
| SEN/Inclusion | `sen.profile`, `sen.gaps`, `sen.binder`, `sen.pass_sync` |
| Portal | `portal.prepare`, `portal.status`, `portal.evidence`, `portal.submit` |
| Comms | `comms.whatsapp_cluster`, `comms.family_inbox`, `comms.email_draft` |
| Approvals/Audit | `approvals.list`, `approvals.detail`, `audit.recent` |
| Timetable | `timetable.read`, `timetable.self`, `timetable.generate`, `timetable.conflicts` |
| Sports | `sports.houses`, `sports.categories`, `sports.entries`, `sports.team_sheet` |
| Connectors | `connector.gmail.*`, `connector.m365.*`, `connector.whatsapp.*`, `connector.calendar.*`, `connector.drive.*`, `connector.health` |
| Voice | `voice.start`, `voice.stop`, `voice.status`, `voice.transcript`, `voice.call_assist` |
| Artifacts | `artifact.docx`, `artifact.xlsx`, `artifact.pptx`, `artifact.pdf`, `artifact.list` |
| Memory | `memory.get`, `memory.set`, `memory.delete` |
| Worklog/ROI | `worklog.report`, `roi.report`, `roi.record` |
| Dashboard | `overview.summary`, `overview.infographics`, `overview.brief` |

Every tool returns `evidence` with source, as-of, query hash and row counts.
Every propose tool stages `approval_actions`; every write tool is unreachable
from Alan.

---

## 5. Overview dashboard + infographics

The Overview tab answers “what has Alan done, what needs me, and what did it
save?” without opening a chat.

### 5.1 Tiles

```text
┌──────────────┬──────────────┬──────────────┬──────────────┐
│ Work today   │ Needs you    │ Files        │ Hours returned│
│ 14 actions   │ 3 approvals  │ 6 artifacts  │ 3.4 h         │
└──────────────┴──────────────┴──────────────┴──────────────┘
┌──────────────────────────────┬──────────────────────────────┐
│ Automations by workflow      │ Risk cases by domain         │
│ ▇▇▇▇▇▇  brief                │ attendance ▇▇▇▇              │
│ ▇▇▇▇    SEN                  │ fees       ▇▇                │
│ ▇▇      grading              │ clinic     ▇                 │
├──────────────────────────────┼──────────────────────────────┤
│ Work done (7-day sparkline)  │ Approval outcomes            │
│      ╱╲    ╱╲                │ approved 18 · rejected 2     │
└──────────────────────────────┴──────────────────────────────┘
┌─────────────────────────────────────────────────────────────┐
│ Morning Brief · 06:30 GST                                    │
│ 4 risk cases · 2 overdue IEPs · 3 clinic follow-ups          │
│ 12 grading submissions · 1 SIS warning                       │
│ [Open brief] [View evidence] [Stage emails]                 │
└─────────────────────────────────────────────────────────────┘
```

- CSS/SVG only: sparkline, bar, donut, heatmap, timeline.
- Accessible labels and table fallbacks.
- No chart library, no canvas, no external assets.
- Data from `overview.summary` / `overview.infographics`.
- Every number has an evidence link to the run/artifact.

### 5.2 Worklog

- Recent runs with subagent, goal, status, duration, files, approvals.
- “What I did not do” line: no writes, no sends.
- Filter by date/workflow/status.
- Export worklog DOCX/PDF.

### 5.3 ROI

- Hours returned by workflow (use `roi_model` assumptions).
- Event counts, per-service breakdown.
- “Assumptions” drawer; never “cost avoided”.
- Weekly ROI DOCX/XLSX/PDF.

### 5.4 Proactive briefs

- Morning Brief at 06:30 GST.
- Weekly ROI Monday 07:00 GST.
- Event briefs: pending approvals, SIS failure, clinic outbreak, grading
  backlog.
- In-app only in v1; no auto-send.
- Brief is read-only; staging requires a click.

---

## 6. Artifact system + templates

### 6.1 Formats

| Format | Library | Use |
|---|---|---|
| DOCX | `python-docx` | SEN binder, briefs, lesson plans, reports |
| XLSX | `openpyxl` | indexes, timetables, team sheets, ROI ledger |
| PPTX | `python-pptx` | lesson decks, briefs, assembly slides |
| PDF | `reportlab` | inspection-ready copies of DOCX/PPT content |

Add to `requirements.txt`:

```text
python-docx>=1.1
python-pptx>=1.0
openpyxl>=3.1
Pillow>=10.0
reportlab>=4.0
pypdf>=4.0        # validation/tests
```

No LibreOffice, no Pandoc, no headless browser for files.

### 6.2 Persistent template specs

These are the “CLAUDE.md for documents” — read by every generation:

```text
templates/artifacts/PPT-TEMPLATE.md
templates/artifacts/DOC-TEMPLATE.md
templates/artifacts/XLSX-TEMPLATE.md
templates/artifacts/PDF-TEMPLATE.md
```

Example `PPT-TEMPLATE.md`:

```markdown
# Alchemist Presentation Template

## Deck contract
- 16:9, max 14 slides.
- Slide order: Title → Objectives → Prior knowledge → Concept → Example →
  Guided practice → Independent practice → Differentiation → Assessment →
  Homework → Policy/curriculum citations → Closing.
- Every content slide: one idea, max 5 bullets, max 12 words per bullet.
- Every deck ends with a citations slide; no citation, no claim.
- No web images. No external links. No generated faces.
- Title slide: school name, subject, grade, teacher, date.
- Footer: “Generated by Alan · <run id> · <as-of>”.

## Visual system
- 16:9, 13.333 × 7.5 in.
- Title 30–34 pt serif; body 18–22 pt sans.
- Palette: paper #F7F4EE, ink #1E2420, sage #5E7A68,
  terracotta #B8674B, gold #C6A15B.
- Margins: 0.7 in. One hairline rule per slide.
- Data slides use simple bar/line charts from the supplied data only.

## Content rules
- Use only the evidence/curriculum block provided by TeacherStudio.
- No invented standards, dates or numbers.
- Arabic decks mirror the layout (RTL) and use the Arabic font.
```

- A school can upload a sample `.pptx`; Alan uses its theme/layouts and the
  markdown rules.
- Same pattern for DOCX/XLSX/PDF.
- Store templates in `artifact_templates` + volume, versioned and reviewed.
- UI: Settings → Templates → edit markdown / upload sample / set active.
- Sample upload validation: `.pptx/.docx/.xlsx` only; no macro-enabled formats;
  max 10 MB; parse with the library; reject external links/OLE; keep the
  original hash.
- Every generation records `template_id`, `template_version`, `spec_hash` in
  `chat_artifacts`.

### 6.3 Artifact service

- `artifact_service.py` renders from structured data, not free-form HTML.
- Every file has a footer: school, “Generated by Alan”, run ID, as-of,
  evidence hash, confidentiality.
- File name: `<kind>-<slug>-<YYYYMMDD-HHMM>-<short-run>.<ext>`.
- Store `evidence/artifacts/<school>/<thread>/`.
- `chat_artifacts`: id, kind, filename, MIME, bytes, SHA-256, template info,
  status, expires_at.
- Download by artifact ID, school-scoped; never a path.
- Caps: 25 MB, 60 pages, 40 slides.
- Validate by reopening; PDF with `pypdf`; PPTX slide count; XLSX sheet names;
  DOCX headings/tables.
- Generation runs in a bounded thread pool; chat receives `artifact.ready`.

---

## 7. Persistent memory

- Table `agent_memory`: school, actor, scope (`user|school|workflow`), key,
  JSONB value, source (`explicit|inferred|system`), confidence, timestamps.
- Explicit: “Remember: Arabic reports, formal tone, 12 slides.”
- Inferred: after 3 consistent choices, ask before saving.
- Memory block in prompts is **non-authoritative**; safety/evidence rules win.
- Never store student names, parent contacts, clinic detail, grades, secrets.
- Settings drawer: list/edit/forget/clear.
- Thread summary after 20 messages; no PII.
- Cross-tenant isolation by `school_id`; user scope by actor.

---

## 8. Timetable, sports, and role restrictions

### 8.1 Timetable

- Persist `timetable_slots` (school, class, subject, teacher, room, day, period,
  term) from SIS/synthetic fixture.
- Draft generator: constraints (teacher conflict, room conflict, subject
  periods/week, max periods/day, locked slots); greedy + backtracking.
- Output XLSX (master + teacher views), PDF/DOCX conflict report.
- **Generate permission:** `timetable.generate` — headmaster, principal,
  vice_principal, admin only.
- Teachers get `timetable.self` view only.
- Front office gets no timetable generation.
- No SIS write; draft artifact only.

### 8.2 Sports

- Tables: `sports_houses`, `sports_categories`, `sports_events`,
  `sports_entries`.
- **Team sheets only** in v1. No certificates, fixtures or brackets.
- PE teacher role `pe_teacher` with `sports` permission.
- Validate age/gender/category, duplicate entries, house balance.
- Output XLSX team sheet + PDF print copy.
- No federation/board write.

---

## 9. Browser harness + 1Password + portal

### 9.1 The harness names

For external portals and web-based school systems, the production harness is:

- **Playwright** — deterministic browser automation, self-hosted.
- **Stagehand** — AI-native wrapper over Playwright (`act`, `extract`,
  `observe`) for resilient field mapping when selectors drift.
- **Browser Use** — optional open-source LLM browser agent for exploratory
  flows; not the submit path.
- **Browserbase / Steel.dev / Hyperbrowser / Anchor Browser** — hosted browser
  infrastructure with **Live View** for manual login/MFA handoff.
- **Playwright MCP / Browserbase MCP** — MCP integration for tool calls.
- **Chrome/Edge extension content script + host bridge** — in-page harness for
  the school system itself.
- **Selenium/WebDriver** — legacy fallback only.
- **noVNC** — self-hosted manual-login window if not using Browserbase/Steel.

The final abstraction is `BrowserHarness`:

```text
BrowserHarness
  ├─ PlaywrightStagehandHarness   (self-hosted, production)
  ├─ HostedLiveViewHarness        (Browserbase/Steel/Hyperbrowser/Anchor)
  ├─ HostBridgeHarness            (plugin/content script, scoped)
  └─ MockPortalHarness            (tests)
```

### 9.2 Login flow

1. **Live 1Password** where the portal supports password + TOTP: Credential
   Broker reads from a read-only 1Password service account; current OTP only.
2. **Manual login** where MFA is SMS/push/passkey/CAPTCHA: Alan opens the
   portal in a Live View/noVNC window; staff logs in; Alan takes over the
   authenticated session.
3. **Host bridge** for the school system itself: the plugin has scoped control
   of host-approved actions, not raw browser control.

### 9.3 Portal workflow

- Prepare: open, navigate, snapshot, map fields, readback, screenshot, stage
  `SUBMIT_*`.
- No submit from chat.
- Approval → re-login or re-use the approved session → fingerprint recheck →
  fill → readback → submit once → receipt.
- Drift refuses; no model-invented selectors.

The saved `PORTAL-AGENT-PRODUCTION-PLAN.md` is the detailed implementation; Alan
just calls `portal.prepare` / `portal.status` / `portal.evidence`.

---

## 10. Plugin API and data model

### 10.1 Chat API

```text
POST /api/v1/chat/threads
GET  /api/v1/chat/threads
GET  /api/v1/chat/threads/{id}
POST /api/v1/chat/threads/{id}/messages
GET  /api/v1/chat/threads/{id}/events       (SSE)
POST /api/v1/chat/threads/{id}/cancel
GET  /api/v1/chat/overview
GET  /api/v1/chat/worklog
GET  /api/v1/chat/roi
GET  /api/v1/chat/briefs/latest
GET  /api/v1/chat/artifacts/{id}
GET/PUT/DELETE /api/v1/chat/memory
GET  /api/v1/chat/agents
GET  /api/v1/plugin/session
POST /api/v1/plugin/launch
POST /api/v1/plugin/host-bridge
GET/PUT /api/v1/plugin/templates
```

### 10.2 Tables

- `chat_threads`, `chat_messages`, `chat_artifacts`, `chat_thread_reads`.
- `agent_memory`.
- `artifact_templates`.
- `agent_schedules`.
- `timetable_slots`.
- `sports_houses`, `sports_categories`, `sports_events`, `sports_entries`.
- Extend `agent_runs`: `thread_id`, `parent_run_id`, `agent_name`.
- Extend `agent_steps.phase`: `ROUTE`, `SUBAGENT`, `SYNTHESIS`, `ARTIFACT`,
  `MEMORY`.
- Add `EVENT_CHAT`, `EVENT_ARTIFACT`, `EVENT_MEMORY`.

### 10.3 Plugin session

```json
{
  "host": "gibbon",
  "school_id": "default",
  "person_id": "P-1042",
  "host_role": "Deputy Head",
  "role": "vice_principal",
  "permissions": ["chat","dashboard","executive","approvals","timetable.generate"],
  "role_source": "launch_token",
  "theme": {...},
  "locale": "en"
}
```

The plugin uses only the returned permissions; it never derives a role from the
UI.

---

## 11. UI: final plugin

### 11.1 Routes

- `/plugin` — embedded shell, default Overview.
- `/chat` — standalone default; same components, no host chrome.
- `/dashboard` — existing dashboard (Workbench).
- Existing pages under Workbench.

### 11.2 Components

```text
web/src/pages/Plugin.tsx
web/src/pages/Chat.tsx
web/src/components/plugin/PluginShell.tsx
web/src/components/plugin/Overview.tsx
web/src/components/plugin/Infographic.tsx
web/src/components/chat/ThreadList.tsx
web/src/components/chat/MessageBubble.tsx
web/src/components/chat/WorkLog.tsx
web/src/components/chat/ArtifactCard.tsx
web/src/components/chat/ApprovalCard.tsx
web/src/components/chat/EvidenceRail.tsx
web/src/components/chat/MemoryDrawer.tsx
web/src/components/chat/BriefCard.tsx
web/src/components/chat/Composer.tsx
web/src/components/chat/RoiCard.tsx
web/src/components/settings/Templates.tsx
web/src/lib/chat.ts + chat.test.ts
web/src/lib/plugin.ts + plugin.test.ts
web/e2e/plugin.spec.ts
```

### 11.3 Design

- Warm parchment, sage, terracotta, gold; serif headings, system sans body.
- Three columns on desktop; Overview/Alan tabs in plugin; context rail.
- Hairline borders, 12px radius, generous padding, no heavy shadows.
- Motion 160–220ms; reduced-motion support.
- Light/dark; EN/AR RTL; offline-safe fonts.
- Status by dot + text, not color floods.
- Artifact cards: file type, size, pages/slides, citations, Open/Download.
- Approval cards: action, reason, evidence, Approve (only with permission),
  “Nothing sent yet”.
- Work Summary: automations, files, approvals, seconds saved.
- Empty state: “Good morning. Here is what needs you today.”

### 11.4 Data-testids

`alan-plugin`, `alan-overview`, `alan-chat`, `alan-message`, `alan-worklog`,
`alan-artifact`, `alan-approval`, `alan-evidence`, `alan-memory`,
`alan-brief`, `alan-infographic`, `alan-composer`, `alan-template`.

---

## 12. Two-week production slice

**10 working days. Parallel tracks. Cut line at end of Day 9.**

> The addendum `ALAN-SOVEREIGN-CONNECTORS-VOICE.md` §6 revises Day 1, Day 2 and
> Day 7 to include the connector layer and push-to-talk voice. Read both
> sections together; the addendum is normative for those days.

### Day 1 — Lock and scaffold

- Freeze this plan; branch `alan-v1`.
- Add schema: chat, memory, artifacts, templates, timetable, sports, schedules,
  `connector_accounts`, `connector_events`, `voice_sessions`.
- Add `chat`/`front_office`/`timetable.generate`/`sports` permissions.
- Add `AlanConnector` protocol + Gmail/WhatsApp/Calendar stubs; LiveKit/Pipecat
  push-to-talk spike.
- Scaffold `/plugin` and `/chat` shells; design tokens.
- Add artifact libs and one DOCX/XLSX/PPTX/PDF spike.
- Write `PPT-TEMPLATE.md`, `DOC-TEMPLATE.md`, `XLSX-TEMPLATE.md`,
  `PDF-TEMPLATE.md`.
- Tool registry parity manifest.

**Gate:** all four files open; plugin shell renders; no test regressions.

### Day 2 — Chat spine + Overview API

- Threads/messages/SSE/cancel; one active run.
- Concierge skeleton + deterministic router.
- Gmail read/search/draft, WhatsApp inbound summary/draft, Calendar read;
  connector health + inbox tile; no sends.
- Overview API: work, approvals, files, ROI, infographics, brief.
- Infographic components (SVG bar/sparkline/donut).
- Memory v1: user prefs, chips, delete.
- Plugin host session stub (`/plugin/session`).

**Gate:** ask a roster question in Alan; Overview shows live work.

### Day 3 — Artifacts + SEN binder

- Artifact service: DOCX/XLSX/PPTX/PDF; template loader; validation.
- SEN binder one student + Grade 9 index.
- Artifact card UI; evidence footer; download.
- Worklog/ROI card; `roi_model` units for new workflows.
- Morning Brief v1.

**Gate:** real SEN DOCX/XLSX/PDF; brief card; no writes.

### Day 4 — Teacher Studio + templates

- Lesson plan → PPTX; rubric DOCX/XLSX; worksheet.
- `PPT-TEMPLATE.md` + sample upload settings.
- Template versioning and `spec_hash`.
- Artifact preview (page/slide counts).

**Gate:** 10–14 slide lesson deck follows the md spec; rubric opens.

### Day 5 — Timetable + sports + roles

- `timetable_slots`; draft generator; conflict XLSX/PDF.
- Timetable permission gate (headmaster/principal/VP/admin).
- Sports tables + team sheet XLSX/PDF; PE role.
- Host role map; `vice_principal`, `headmaster`, `front_office`, `pe_teacher`.
- Front-office route and least-privilege checks.

**Gate:** teacher cannot generate timetable; VP can; PE team sheet opens.

### Day 6 — All services wired

- Clinic, Grading, Comms, Portal, DataAnalyst, Compliance subagents.
- Tool parity test: every service has a native tool.
- Parallel dispatch + synthesis.
- Approval cards for proposals.
- Work summary from trace.
- Morning Brief full.

**Gate:** every service has at least one chat workflow; no orphan service.

### Day 7 — Plugin host + harness

- Embedded iframe launch + postMessage resize/close.
- Extension content script/host bridge spike.
- Host role introspection / OIDC adapter.
- Browser harness abstraction: Playwright/Stagehand, manual Live View, host
  bridge, mock.
- 1Password broker optional; manual login path.
- Portal prepare card.

**Gate:** plugin runs inside a mock host iframe; role comes from signed token;
portal prepare works without submit.

### Day 8 — UI polish + RTL + offline

- Overview/Alan visual pass; calm typography/spacing.
- RTL/Arabic; reduced motion; keyboard.
- Artifact/approval/evidence drawers.
- Offline `MSOE_LLM_EXTERNAL=off` deterministic path.
- Performance: first event <1s, p95 turn <30s.

**Gate:** founder walkthrough on 1440×900 and iPad; all must workflows green.

### Day 9 — Hardening + cut line

- PII/cross-tenant/prompt-injection/file-path/memory tests.
- Artifact validity; template upload security.
- Budgets, cancellation, stale data, error states.
- Full regression: `make test`, `make test-full`, all E2Es.
- **Cut line:** hide any non-green thin subagent behind a flag.

**Gate:** zero unapproved writes, zero cross-tenant, zero secret/PII leaks.

### Day 10 — Evidence + demo + freeze

- Evidence: chat transcript, overview screenshot, infographics, SEN binder,
  lesson PPTX, timetable XLSX, team sheet XLSX, ROI PDF.
- Docs: `docs/alan.md`, `docs/alan-plugin.md`,
  `docs/alan-runbook.md`, `docs/compliance/ALAN-DATA-NOTE.md`.
- Update README, architecture, QA, submission, proof book, ledger.
- Demo video and stage runthrough.
- Tag `v2.0-alan`.

**Gate:** all acceptance commands green; no feature after this day.

---

## 13. What ships in the 2-week slice

### Must

- Plugin shell with Overview + Alan chat + Workbench.
- Dashboard work-done, proactive brief, infographics, approvals, files, ROI.
- Concierge + all native tools (thin depth for some).
- SEN binder (student + grade) DOCX/XLSX/PDF.
- Morning Brief DOCX/PDF + in-chat cards.
- Teacher Studio PPTX/DOCX/XLSX; PPT-TEMPLATE.md + sample upload.
- Timetable draft with role gate XLSX/PDF.
- Sports team sheets XLSX/PDF.
- Clinic/Grading/Comms/Portal workflows.
- Memory (language, tone, format, workflow).
- Host session/role bridge.
- Connectors: Gmail read/draft, WhatsApp inbound summary/draft, Calendar read.
- Push-to-talk voice with streaming STT/TTS and transcript.
- Four formats.
- Tests + evidence.

### Thin

- Timetable generator (draft only).
- Sports (team sheets only).
- Portal (prepare + approval; no live submit in demo).
- Comms (summary + draft; no send).
- Hands-free/wake-word voice; call-assist/whisper mode.
- Microsoft 365/Teams/Drive; Gmail/WhatsApp send via approval.
- Artifact previews.

### Not in the slice

- Certificates/fixtures/brackets.
- Full timetable optimisation.
- Autonomous external sends.
- Inbound phone/telephony; always-on recording; voice-only approvals.
- Mobile native app.
- Multi-school switch inside a thread.
- Full PDF fidelity from DOCX; PDF is generated from structured data.

---

## 14. Acceptance

```bash
make test
make test-full
npm --prefix web test
npm --prefix web run build
make e2e-alan
make e2e-clinic
make e2e-grading
make e2e-sinker
```

Metrics:

- 20 golden Alan prompts: ≥95% correct workflow, 0 ungrounded numbers.
- Overview tiles match trace/ROI.
- All four artifact formats open and validate.
- `PPT-TEMPLATE.md` spec is followed (slide order, count, footer).
- Memory survives restart; delete works.
- Role gate: teacher cannot generate timetable; VP can.
- Front office cannot see fees/clinic detail.
- 0 unapproved writes; 0 cross-tenant; 0 PII in logs.
- Plugin loads in iframe; host role comes from signed session.
- Offline deterministic path green.
- Existing release gate green.

Evidence:

- `evidence/alan/alan-result.json`
- `evidence/alan/alan-overview.png`
- `evidence/alan/alan-sen-binder.docx`
- `evidence/alan/alan-sen-index.xlsx`
- `evidence/alan/alan-sen-binder.pdf`
- `evidence/alan/alan-lesson.pptx`
- `evidence/alan/alan-morning-brief.pdf`
- `evidence/alan/alan-team-sheet.xlsx`
- `evidence/alan/alan-roi.xlsx`
- `evidence/alan/playwright-alan.log`

---

## 15. Risks and controls

| Risk | Control |
|---|---|
| 2-week scope | Must/thin/cut; cut line Day 9; no new features Day 10. |
| Plugin integration delays | Iframe + signed launch is the must; extension/native module is a fallback. |
| Role mapping wrong | Signed host token; role map; `role_source` audit; unmapped role = least privilege. |
| LLM hallucination | Native tools + evidence + austere narrator + validator; no raw SQL. |
| File quality | Template markdown + sample PPTX; reopen validation; 4-format tests. |
| PPT sample upload risk | No macros, size cap, parse, no external links. |
| Timetable complexity | Draft only; conflict-free, not optimal. |
| Sports scope | Team sheets only; no brackets/certs. |
| PII | Role scopes, redaction, artifact access, memory restrictions. |
| Cross-tenant | Thread/artifact/memory/approval scoping. |
| Portal credentials | 1Password service account or manual Live View; no secret in API/DB. |
| Model cost | Cheap tier, max 3 subagents, budgets, caching. |
| Proactive noise | Read-only briefs, one per day, kill switch. |
| UI beauty vs speed | CSS/SVG only; one design pass; no new UI library. |
| Existing tests | Additive schema/routes; weekly full regression. |

---

## 16. Final demo (10 beats)

1. Open the school system; the **Alan plugin** appears. Overview shows work done,
   brief, infographics, approvals, ROI.
2. Ask “Give me the SEN binder for Layla Al Noor.” → DOCX/PDF card, citations.
3. Ask “SEN binder for all Grade 9.” → DOCX + XLSX index + PDF.
4. Ask “Why did Grade 7 attendance drop?” → evidence, no invented cause.
5. Ask “Make a 12-slide Grade 9 forces lesson.” → PPTX follows
   `PPT-TEMPLATE.md`; rubric DOCX.
6. Ask “Draft a Grade 9 timetable.” → VP role works; teacher role is denied.
7. Ask “U14 inter-house football team sheet.” → PE role, XLSX/PDF.
8. Ask “What can we do about student Y’s clinic visits?” → timeline, policy,
   follow-up; no diagnosis.
9. Ask “Stage parent emails for risk cases.” → approval cards; no send.
10. Ask “Show me all work done and the ROI.” → worklog + infographics + ROI
    PDF. Set memory “Arabic reports, formal tone.” → chip.
11. Tap the mic and ask “Summarize the unread parent emails and the WhatsApp
    cluster.” → connector inbox cards; drafts only, no send.
12. Keep the mic in push-to-talk while the principal is on a headset call; ask
    “Open the SEN binder for Layla.” → voice answer + file in chat. Voice cannot
    approve; the approval card is a click.

Then turn `MSOE_LLM_EXTERNAL=off`; repeat a common ask; deterministic path.

**The line:** “The Agent who handles your school’s most repetitive tasks,
backed by your database so it doesn’t hallucinate, and grounded in real Ministry
of Education policies.”

---

## 17. No open product questions

The only inputs needed on Day 1:

1. One school system for the plugin demo (Gibbon is already the reference).
2. Its role names for the role map.
3. A sample PPTX or approval to use the Alchemist template.
4. Whether the portal demo uses 1Password TOTP or manual Live View.
5. A test tenant/test student for any live portal path.
6. Gmail/WhatsApp/Calendar sandbox credentials or fixtures for the connector
   demo.
7. Voice provider choice: self-hosted LiveKit/Pipecat/faster-whisper/Piper or an
   approved cloud voice provider.

Everything else is decided in this document plus the normative addendum.
