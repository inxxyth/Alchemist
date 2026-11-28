# ALAN — Final Feature Plan (ALCHEMIST-CHAT-1, production slice)

**Status:** final planning. Implementation starts on approval.
**Saved:** 2026-11-12.
**Owner:** founder.
**Product:** **Alan** — the Alchemist school operations agent.
**Company:** Alchemist.
**Branch:** `alan-v1`, cut after `grading-v1`.
**Ship target:** **25 working days** (16 Nov – 18 Dec 2026). 20 Dec cut line
retained. Hard freeze **7 January 2027** retained. The original 10-day
estimate was superseded on 2026-11-13: Day 1 landed early, so scope expands
rather than the date.
**Supersedes:** the earlier local chat plan (not committed) for decisions and
scope, and the 10-day sequence in §12 (replaced by the 25-day plan).
**Normative addendum:** `docs/planning/alan/CONNECTORS-VOICE.md`.
It adds the sovereign-agent definition, Gmail/WhatsApp/Microsoft/Calendar/Drive
connectors, push-to-talk + call-assist voice, and the revised Day 1/2/7 plan.
Where this file and the addendum differ, the addendum wins.
**Next program:** [`ALAN-BRAIN-V2.1.md`](ALAN-BRAIN-V2.1.md) — the LLM-first Alan Brain after the `v2.0-alan` engine freeze.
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
| 10 | Timeline | **25 working days** (16 Nov – 18 Dec); 20 Dec cut line; 7 Jan hard freeze. |
| 11 | Formats | DOCX, XLSX, PPTX, **PDF**. |
| 12 | Front office | Separate `front_office` permission/route. Least privilege. |
| 13 | Portal | Live 1Password login **or** manual login via a browser harness; Alan automates and stages; no submit without approval. |
| 14 | Host role | Read from the host's current session via signed launch assertion / OIDC / host introspection; never trust a client-supplied role. |
| 15 | Write rule | Alan reads, explains, renders and proposes. A human approval is the only write gate. |
| 16 | Alan's nature | Alan is the sovereign agent runtime + plugin persona, not a thin client proxy. Alchemist domain services are the authoritative engine for school facts, policy, evidence and writes. |
| 17 | Connectors | Gmail, **Microsoft Teams**, Microsoft 365, WhatsApp Business Cloud, Calendar and Drive are native Alan connectors through **Composio**; read/draft by default, send only via approval. Composio supplies the OAuth app; the school's tenant admin consents once. No unofficial WhatsApp bridge. |
| 18 | Voice | Push-to-talk, hands-free and **call assist are all in the 25-day slice**; inbound telephony stays out. Voice can stage, never approve. |
| 19 | Integration & source | Alchemist stays **closed source**. Schools integrate by embedding the plugin (iframe + signed launch), installing the browser-extension fallback, or using a native module/LTI where the host supports it. We never fork a school's SIS and never ship our source to the host. |
| 20 | Connector ownership | A connection belongs to a **staff member**, not a school mailbox. Identity comes from the signed host session; the Composio user is `alchemist-<school>-<person>`; a service session keeps the school-level user for shared send paths. |
| 21 | Policy pack | The MoE/emirate pack is **versioned and effective-dated**. Every answer, artifact footer and evidence row carries `policy_pack_version` and a clause id. No runtime web fetch; updates are an operator import plus review. |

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
    "IT Administrator": admin
    "IT Support": admin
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

### 3.5 Who uses Alan

Alan is present to **every staff member**, each with their own connection and
their own thread scope. The role decides what is visible; the person decides
whose mailbox/apps are read.

| Role | What Alan does for them |
|---|---|
| Principal | School-wide brief, risk queue, exam-date proposal, circular campaigns, approvals |
| Headmaster | Meeting scheduling + staged messages to staff, cover, approvals |
| Vice principal | Timetable disruption repair, cover, approvals |
| Front office | Attendance outreach, family inbox; least privilege, no fees/clinic detail |
| Teacher | Lesson decks, rubrics, worksheets, own timetable, class context |
| PE teacher | Team sheets with clearance checks |
| School nurse | Clinic timeline and follow-ups from coded facts; never a diagnosis |
| Compliance | Risk scan, SEN evidence, policy lookup |
| IT | Connector health, sync status, audit; **not** device or network administration |
| Admin | Full surface |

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
| **Timetable** | timetable_slots, disruption repair, XLSX | Day 8 |
| **Sports/PE** | houses, categories, entries, clearance-checked team sheets | Day 8 |
| **Clinic** | timeline, patterns, follow-ups, medication check | Day 5 |
| **Grading** | queue, submission summary, rubric gaps, analytics | Day 7 |
| **Comms** | WhatsApp cluster, family inbox, email draft, circular campaigns | Day 12/15 |
| **Portal** | portal prepare, readback, staged approval, harness | Day 7 |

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

### 4.5 Policy pack and grounding

Grounding is a **data contract**, not a prompt.

- The pack is versioned (`pack_version`), effective-dated and clause-addressed:
  `clause_id`, `title_en`, `title_ar`, `effective_from`, `source_ref`.
- Every answer, artifact footer and evidence row carries
  `policy_pack_version` + the clause id. A citation without a pack version is a
  defect, not a style issue.
- No clause match → `NO_EVIDENCE`. The model never supplies a clause.
- The pack is reviewed **monthly** and on publication of a new MoE/KHDA/ADEK
  circular; a change log records who changed what, when, and which clauses were
  superseded. Old pack versions stay readable so an old decision can be
  explained.
- The instance never fetches policy from the web at runtime. An update is an
  operator action (import + review + re-index), which keeps the offline path and
  the audit trail intact.
- Claim boundary: **100% of the loaded pack** — every answer traces to a loaded
  clause version. We do not claim 100% of all UAE education law until that corpus
  is ingested and reviewed, and the UI says which pack version is loaded.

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

### 6.4 Recipient routing for campaigns

A campaign has an audience and a routing policy; it never has a free-text
recipient list.

| Audience | First choice | Fallback | Merge rule |
|---|---|---|---|
| Student-facing circular | `students.student_email` (school-issued) | `parent_email` | one per student |
| Family-facing notice | `parent_email` | — (skip, counted) | one per `family_id` (siblings merged) |
| Class teachers | `staff.email` for the class's teachers | — (skip, counted) | one per teacher |

- The SIS address is the source of truth. A school email pattern
  (`ADMN@school.domain`) is an **opt-in, preview-only** derivation; a guessed
  address is never sent silently.
- The dry-run preview states: recipients, per-language counts, merged siblings,
  skipped rows with the reason, and the exact plan version.
- One approval per campaign, one outbox row per recipient, idempotent per
  recipient. Routine campaigns obey the 20:00–07:00 curfew.
- No BCC and no visible recipient list: every message is addressed one-to-one.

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
- **Exam-date proposal** (same constraint engine): rooms, invigilators,
  assessment windows, statutory minutes and clashes. This is a *proposal with
  trade-offs*, not a full exam scheduler; a human owns the dates.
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

## 11. Frontend: final plugin

The SPA is the product surface. Day 1 shipped the shell; the 25-day plan fills
it. The frontend is **not** a separate app: `/plugin` and `/chat` share every
component, and the existing pages stay reachable as the Workbench.

### 11.0 Constraints (do not reopen)

- React 19 + TypeScript + Vite; no new UI library, no chart library, no CSS
  framework, no state library.
- Reuse `web/src/components/Ui.tsx`; CSS/SVG only; system fonts only.
- Route-based code splitting for the Workbench pages; the plugin shell stays in
  the initial bundle.
- No secret in `localStorage`/`sessionStorage`; session is an HttpOnly cookie or
  an in-memory key.
- No `dangerouslySetInnerHTML`; no HTML string from the server is rendered.
- A role or `school_id` is never read from the URL, storage or a form field.

### 11.1 Surfaces and routes

| Route | Surface | Notes |
|---|---|---|
| `/plugin` | Embedded shell | Default Overview; host chrome absent when `?embed=1` |
| `/chat` | Standalone | Same components, no Workbench tab |
| `/` and the other 13 routes | Workbench | Unchanged; linked from the Workbench tab |

Host bridge (Day 18): `postMessage` `alchemist:resize`, `alchemist:close`,
`alchemist:open`; origin checked against the manifest allowlist; theme and
locale passed as CSS variables, never as inline script.

### 11.2 Screen inventory

| Screen | Primary user | Ships |
|---|---|---|
| Overview | everyone | tiles, brief, infographics, approvals, files, ROI |
| Alan chat | everyone | threads, transcript, evidence rail, composer, voice |
| Approval inbox | approvers | queued actions, evidence, approve/reject, batch |
| Artifact viewer | everyone | page/slide/sheet counts, citations, open/download |
| Worklog / ROI | leadership | runs, files, approvals, hours, assumptions |
| Campaign composer | principal, headmaster | cohort, language, preview, stage |
| Teacher Studio | teachers | lesson deck, rubric, worksheet |
| Timetable | leadership / teacher | repair draft, self-view, exam proposal |
| Sports | PE | team sheet, clearance blockers |
| SEN binder | compliance / leadership | student/grade picker, packs |
| Clinic / Grading / Attendance / Portal | their roles | existing pages, wired into chat |
| Settings | admin | templates, connectors, voice, memory |
| Front office | front_office | attendance + family inbox only; no fees/clinic detail |

### 11.3 Component inventory

```text
components/plugin/{PluginShell,Overview,Infographic,MicButton}.tsx   (exists)
components/chat/{ThreadList,MessageBubble,Composer,EvidenceRail,
                 ArtifactCard,ApprovalCard,BriefCard,WorkLog,RoiCard}.tsx
components/settings/{Templates,Connectors,Voice,Memory}.tsx
components/common/{Drawer,Dialog,Tabs,Toast,Skeleton,StaleBadge,
                  StatusDot,FileCard,CohortPicker,PreviewTable}.tsx
lib/{chat,plugin,branding,format,flags}.ts + tests
e2e/{plugin,chat,approvals,rtl}.spec.ts
```

### 11.4 Design system

- Palette: paper `#F7F4EE`, ink `#1E2420`, sage `#5E7A68`, terracotta
  `#B8674B`, gold `#C6A15B`; light + dark; system serif headings, system sans
  body.
- Hairline borders, 12px radius, generous spacing, no heavy shadows.
- Status is **dot + text**, never colour alone.
- Motion 160–220ms; `prefers-reduced-motion` disables transitions.
- Charts are inline SVG with a table fallback; no canvas, no external asset.
- Every number shows its as-of date; a stale number wears a `StaleBadge`.

### 11.5 Accessibility (WCAG 2.2 AA)

- Full keyboard path: tabs, thread list, composer, approval dialog, artifact
  download; visible focus; focus trap and restore in dialogs.
- `aria-live` for new messages, run status and voice state; `role="log"` for the
  transcript.
- Charts: `<title>` + `aria-label` + table fallback (already in the Day 1 code).
- 200% zoom and 320px width without horizontal scroll.
- Contrast ≥ 4.5:1 for body text, ≥ 3:1 for large text and UI borders.
- No meaning conveyed by colour alone; no time-limited interaction.
- Playwright checks the critical labels; Lighthouse accessibility ≥ 95 on
  `/plugin` and `/chat`.

### 11.6 RTL and Arabic

- Layout uses logical properties (`margin-inline`, `inset-inline-start`);
  `dir` follows the locale; charts and the evidence rail mirror.
- Every user-facing string lives in `lib/branding.ts` (EN + AR); no hardcoded
  copy in components.
- Clause captions are bilingual; numbers and dates keep their source format and
  are labelled.
- Arabic walkthrough is a Day 13 gate, not a Day 25 polish item.

### 11.7 Responsive and performance budgets

- Targets: 1440×900, 1024×768 (iPad), 768 collapse; embedded panel minimum
  360px; no horizontal scroll at any of them.
- Initial JS ≤ 200 KB gzip (today ~122 KB); lazy-load Workbench pages and the
  artifact viewer.
- First paint < 1s on the stage laptop; chat first event < 1s; p95 turn < 30s.
- No layout shift from late-loading cards; skeletons reserve space.
- The plugin must survive an iframe resize without losing composer state.

### 11.8 States every screen must handle

Loading (skeleton) · empty (a real sentence, not a spinner forever) · error with
retry · stale (`as-of` + badge) · offline (banner, no fake data) · permission
denied (role-scoped, never a blank page) · role unmapped (“ask your
administrator”, least privilege).

### 11.9 Frontend security

- Artifacts download by **id**, never by path; `Content-Disposition` set by the
  API; no filename from the client is trusted.
- `postMessage` handlers check `event.origin`; the iframe is allowed only for
  manifest-listed ancestors (CSP `frame-ancestors`).
- CSRF header on mutations when the session is cookie-based.
- No token, API key, parent phone, EID or student name in a URL, log, analytics
  event or screenshot.
- Approval and send actions exist only for users with the permission; the UI
  hides them and the API refuses them independently.

### 11.10 Frontend testing

- Vitest (node env) for every pure helper: SSE reducer, evidence formatting,
  refusal rendering, cohort preview, flags.
- Playwright for the critical flows: plugin renders, ask a roster question
  (citation or refusal), approval card, artifact download, RTL, keyboard-only.
- No snapshot-only tests for behaviour; assert on text, role and data-testid.

### 11.11 Data layer

- `web/src/api/client.ts` stays the only fetch boundary; add typed methods and
  `api/types.ts` shapes.
- Chat uses `EventSource` on the same origin (HttpOnly cookie) — if the caller
  authenticates with an API key, use a `fetch` stream instead, since
  `EventSource` cannot send headers.
- SSE state is a pure reducer in `lib/chat.ts` so reconnect/replay is testable.
- `useAsync` remains the loading/error primitive; no data-fetching library.
- The client never derives a role or permission; it renders what `/api/v1/me`
  returns.

### 11.12 Data-testids

Stable hooks for Playwright; renaming one is a contract change.

```text
alan-plugin, alan-chat, alan-overview, alan-tabpanel
alan-thread, alan-message, alan-composer, alan-evidence, alan-refusal
alan-approval, alan-artifact, alan-brief, alan-infographic
alan-worklog, alan-memory, alan-template, alan-connector, alan-campaign
alan-voice, alan-status
```

### 11.13 Feature flags and the cut line

- `lib/flags.ts` holds build-time flags (`VITE_ALAN_*`), default off for
  non-green surfaces.
- A cut feature is hidden from nav and tabs, not left as a dead link.
- No hidden write path: a flag may hide a read surface only.

## 12. Twenty-five working days (16 Nov – 18 Dec 2026)

**25 working days. 20 Dec cut line retained. 7 Jan hard freeze retained.**
Higher velocity than the original 10-day estimate is why scope expands
(Teams, meetings, voice, integration) rather than the date moving.

### Phase A — Foundation (Days 1–4)

| Day | Work | Gate |
|---|---|---|
| 1 | Schema, permissions, artifact spike, plugin shell, connector/voice seams, tool manifest | **DONE** — `evidence/alan/day1-gate.json`; 277 pytest, 14/14 live |
| 2 | Chat spine (threads, messages, SSE, cancel), evidence contract (citation pills + `policy_pack_version` or `NO_EVIDENCE`), Overview API, **Alan tab wired to it** | A roster question answers in the plugin with citations or refuses; every citation carries a clause id and pack version |
| 3 | M1 rejection/outbox reconciler; M4 artifact service v1 (template loader, validation) | Reject with a note → memory chip → re-stage in <3 s; four formats reopen |
| 4 | M2 proactive worker v1: `agent_schedules`, 06:30 GST morning brief, Overview cards | **DONE** — brief exists with zero typing (scheduler's first tick), every number a row count (one row moved `10485 → 10486 → 10485`), missing source named; `make test` 389 pytest + 14/14 live; 12 Playwright |

### Phase B — Domain depth (Days 5–9)

| Day | Work | Gate |
|---|---|---|
| 5 | M3 welfare convergence + M5 data-health breaker | **DONE** — seeded Grade 9 case cites `khda_adek_health_safety_protocols.md:14` and cancels the truancy notice with no diagnosis in the parent draft; 0/17 Grade 9 register blocks Grade 9 only (Grade 8/10 OK); 404 pytest + 14/14 live; 13 Playwright |
| 6 | Attendance outreach in Alan + M10 family anti-fatigue shield | **DONE** — 18 raw alerts → 1 digest (94% fewer); third-party name redacted; routine digest held until 07:00 GST; 412 pytest + 14/14 live; 6 plugin Playwright |
| 7 | Grading moderation in chat + M8 portal co-sign card | **DONE** — queue counts match rows (one status change moves one count); publish stays two-key and Alan exposes no publish control; reviewed `adek_esis` snapshot **10/10** (the committed profile and fixture have ten fields, not twelve) and drift → `REFUSED: PORTAL_SCHEMA_MISMATCH` with the selector named and audited; 430 pytest + 14/14 live; 139 web; 15 Playwright |
| 8 | M7 timetable disruption repair + exam-date proposal (draft) + M9 sports clearance | **DONE** — repair covers 5/5 statutory at 100% with no double-booking and no statutory specialist in general cover; the exam draft names its rejected dates and 225 displaced statutory minutes; the squad blocks the open clinic case and the missing consent; 447 pytest + 14/14 live; 139 web; 15 Playwright. Day 9 owns the Phase B UI pass |
| 9 | SEN binder + inspection evidence pack (DOCX/XLSX/PDF) | **DONE** — DOCX/XLSX/PDF render, reopen and register with SHA-256; the footer carries `audit <id>`; counts match the seeded rows and were recomputed from `sis_adapter`; 455 pytest + 14/14 live; 139 web; 15 Playwright. The Phase B UI pass (SEN picker, timetable/exam/sports screens) carries into Day 10 |

### Phase C — Teacher Studio + artifacts (Days 10–13)

| Day | Work | Gate |
|---|---|---|
| 10 | Teacher Studio v1: lesson plan → PPTX (template), rubric DOCX/XLSX, worksheet | **DONE** — 12-slide deck in `PPT-TEMPLATE.md` order with the citations slide and Alan footer; rubric DOCX/XLSX reopen with the input totals; worksheet renders with the supplied questions and a blank answer column; the artifact viewer shows real slide/sheet/page counts, citations and a download that matches the registered SHA; 473 pytest + 14/14 live; 149 web; 17 Playwright |
| 11 | Template management: sample upload, validation (no macros/links, size cap), version, spec hash | **DONE** — `POST /api/v1/plugin/templates` creates a version from markdown plus an optional base64 sample; a macro extension, macro package, external link, wrong extension or >10 MB file is refused by name; an accepted sample is stored under its SHA-256; `activate`, `rollback` and `reset to shipped` work and are audited; 487 pytest + 14/14 live; 158 web; 19 Playwright |
| 12 | Document packs for every service + **circular campaigns**: cohort resolver, DOCX/PDF circular, dry-run preview, staged batch | **DONE** — the preview lists masked recipients, per-language counts, merged siblings and every skip with its reason; staging renders DOCX/PDF, creates exactly one `SEND_CAMPAIGN` approval and zero outbox rows; approval execution creates one outbox row per recipient, one address per message, idempotent per recipient and replay-safe; 502 pytest + 14/14 live; 158 web; 19 Playwright. The campaign composer UI is the Phase C UI pass, carried into Day 13 |
| 13 | M6 Arabic staff mode: RTL, bilingual clause captions, Arabic intents | **DONE** — English is the default and a fresh load is LTR; selecting Arabic sets `lang="ar"`/`dir="rtl"` across plugin, chat, evidence rail, artifact viewer and templates, with the evidence rail mirrored and no horizontal scroll at 1280×800 or 360 px; clause captions render English plus `title_ar`/`heading_ar` only when the loaded pack supplies them (the shipped pack has none, so the explicit “Arabic title not in pack” marker is shown — no translation); Arabic roster/attendance/policy/risk intents route deterministically offline with the unchanged evidence contract and a typed, localized refusal; 516 pytest + 14/14 live; 169 web; build 147.37 kB; 23 Playwright. The campaign composer UI and the Phase B UI pass remain open |

### Phase D — Channels + integration (Days 14–18)

| Day | Work | Gate |
|---|---|---|
| 14 | Composio per-person Gmail + Calendar: connect/revoke UI, connector health tile, inbox card | **DONE** — each staff member connects their own account; the store is scoped by `school_id` + `person_id`, `token_ref` is `composio:session` and no token/email is accepted or returned; a second teacher sees `NOT_CONNECTED` and cannot revoke the first person's account; revoke blocks the inbox and calendar read; the Overview health tile and inbox card are per person with the exact missing input; no send/draft/approve control; 527 pytest + 14/14 live; 178 web; build 149.95 kB; 24 Playwright. Live Composio consent is not configured in the local demo, so the proven state is `FIXTURE` with the exact `COMPOSIO_API_KEY` / `MSOE_COMPOSIO_MCP_URL` input |
| 15 | WhatsApp Business in Alan: inbound summary, template draft, approved send, receipts | **DONE** — the existing HMAC-checked webhook normalises a parent message into `connector_events` once (deduped on school + connector + external id; a redelivery returns the same row and creates no second summary); the preview renders the existing attendance `provider_template` and writes **zero** approval and **zero** outbox rows; staging creates exactly **one** `SEND_PARENT_NOTIFICATION` with `channel=whatsapp` and **zero** outbox rows; approval execution creates **one** outbox row and calls the existing `messaging.deliver_whatsapp` (mocked, no network); missing consent and the 20:00–07:00 GST curfew block a routine send and `force` cannot bypass either, while an audited `URGENT_COMPLIANCE` passes the curfew; receipts move `SENT → DELIVERED → READ` monotonically and a cross-school receipt is refused `403` and audited; no read endpoint sends; 544 pytest + 14/14 live; 199 web; build 152.02 kB gzip; 26 Playwright |
| 16 | Teams via Composio: channel/chat read + **staged messages** (draft → one-click approval → outbox), meeting brief from the calendar | **DONE** — Teams is a third per-person connector (Gmail, Calendar, Teams), scoped by `school_id` + `person_id`; channels and messages read from the person's own account and are PII-scrubbed; the preview writes **zero** approval and **zero** outbox rows; staging creates exactly **one** `SEND_TEAMS_MESSAGE` and **zero** outbox rows; approval execution creates **one** outbox row and calls the Teams transport exactly once, and a revoked account blocks it **even with `force`**; the meeting brief cites calendar evidence with an as-of and reports `live_join: false`, `recording: false`, `transcript: null`; there is no inbound listener, no `@mention` subscription and no Azure app registered (`connect_url("teams")` refuses); 558 pytest + 14/14 live; 214 web; build 153.25 kB gzip; 28 Playwright |
| 17 | Teams depth + buffer: channel context for briefs, meeting prep and notes from a **shared transcript** (no live join), absorb slippage from Days 14–16 | **DONE** — the meeting brief cites **calendar and channel** evidence, each with its own status, source and as-of (`cites_calendar_and_channel: true`); a missing account is reported as `BLOCKED`/`NOT_CONNECTED`, never as an empty channel; the agenda is built from calendar lines and the attendee list names its own absence instead of inventing names. Notes are parsed from a transcript the organiser pastes: **proposals only**, every item `assignment: false`, an owner is only ever an explicit hint, and a line without an action/decision marker is not turned into one (`NO_ACTIONS`). The parse writes **zero** approval and **zero** outbox rows, stores no transcript, and is deterministic under `MSOE_LLM_EXTERNAL=off`. No join, record, live-transcription or webhook route exists. Days 14–16 landed clean, so the buffer was not needed for slippage and no Phase C work was pulled forward. 567 pytest + 14/14 live; 222 web; build 154.92 kB gzip; 29 Playwright |
| 18 | Host integration: iframe launch for iSAMS/PowerSchool/Gibbon + extension fallback + role map | **DONE** — the plugin runs inside the mock host after the existing signed launch (no second endpoint, no second secret, no URL/storage token); unsigned, forged, expired, replayed and cross-school assertions are typed, audited refusals. The role comes from the signed token through the Gibbon/iSAMS/PowerSchool map; an unmapped role is `guest` with `role_source=default`, never teacher and never admin, and a teacher cannot reach `timetable.generate` or `campaigns.manage` while a principal can. The bridge checks `event.origin` exactly, refuses any role/tenant/permission, applies theme/locale as CSS variables, and keeps composer state through a 360 px resize. `frame-ancestors` follows the manifest and a non-listed ancestor is refused by the browser; the runbook names that path. The extension opens the standalone surface with no token and no second auth path; its runtime is **BLOCKED** on a Chrome/Edge host, a real framing-refusing tenant and a distribution channel. 579 pytest + 14/14 live; 236 web; build 158.32 kB gzip; 34 Playwright |

### Phase E — Voice (Days 19–21)

| Day | Work | Gate |
|---|---|---|
| 19 | Push-to-talk streaming STT/TTS (LiveKit/Pipecat, self-hosted), transcript in chat | **DONE** — one hold-and-release round-trip sends the fixture transcript `“How many students are in Grade 8?”` through the real chat spine; the assistant answers `“Grade 8 has 12 active student(s).”`, the PII-safe answer is read aloud locally, and the state returns to Idle. The text composer stays enabled throughout. Consent is explicit and recording is refused; no audio is stored (no audio column, `audio_stored: false`). Mute, barge-in and “Read this answer” work. A session is person- and tenant-scoped, and there is no approval/send/record route (zero approval/outbox rows). The live LiveKit/Pipecat stack is **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` (`MSOE_VOICE_TTS_VOICE` for self-hosted TTS); the fixture and browser-speech paths are what is proven. 594 pytest + 14/14 live; 778 collected; 246 web; build 160.97 kB gzip; 35 Playwright |
| 20 | Hands-free/wake word + call assist (listen + suggest; no recording by default) | **DONE** — hands-free starts only from its mode button, shows a visible indicator, and every turn requires the wake word (`WAKE_WORD_REQUIRED` otherwise); the fixture wake phrase sends `“How many students are in Grade 9?”` and the answer is spoken locally. Call assist has its own consent (`CALL_ASSIST_CONSENT_REQUIRED` otherwise), transcribes only the staff member's side, returns a clause-backed policy answer with a policy pill and next steps, **never speaks by default**, never records, and the explicit “Read this answer” is the only speech. Both modes are person/tenant-scoped, write zero approval/outbox rows, and report the live stack **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` (+ `MSOE_VOICE_WAKE_MODEL`, `MSOE_VOICE_TTS_VOICE`). 597 pytest + 14/14 live; 781 collected; 246 web; build 162.23 kB gzip; 37 Playwright |
| 21 | Voice polish: barge-in, mute, Arabic, offline fallback | **DONE** — barge-in (mic/Escape/one visible Stop) stops TTS and the run in all three modes with no stuck `Speaking`; mute is one tap, marks the hands-free/call-assist indicator muted, cancels an in-flight turn and leaves the text composer enabled. Arabic push-to-talk uses the existing offline router (`“كم عدد الطلاب في الصف ٩؟”` → roster Grade 9), renders RTL, keeps the citation/metric or typed Arabic refusal, and reads aloud with `ar-AE`. Missing/throwing/voiceless `speechSynthesis` degrades to readable text, a localized note and `Idle`. Transcripts are scrubbed for e-mail, EID, mobile and a spaced landline in English and Arabic; no audio is stored, zero approval/outbox rows, no voice approval route. `MSOE_LLM_EXTERNAL=off` end to end; live stack **BLOCKED** on `MSOE_VOICE_LIVEKIT_URL` + `MSOE_VOICE_STT_MODEL` (+ `MSOE_VOICE_WAKE_MODEL`, `MSOE_VOICE_TTS_VOICE`). 619 pytest + 14/14 live; 803 collected; 253 web; build 162.91 kB gzip; 43 ALAN Playwright |

### Phase F — Hardening + freeze (Days 22–25)

| Day | Work | Gate |
|---|---|---|
| 22 | Adversarial: cross-tenant body spoof, curfew bypass, batch force, medication override, prompt injection, file paths | **DONE** — zero high/medium findings after fixing one medium: `force` could bypass the 20:00–07:00 GST curfew for a routine parent message outside the WhatsApp branch. The curfew is now a hard execution gate for every `SEND_PARENT_NOTIFICATION`, `SEND_FAMILY_DIGEST` and `SEND_CAMPAIGN` that declares a priority; only `URGENT_COMPLIANCE` passes and the bypass is audited. Cross-tenant body spoof is refused (or ignored where the body field is not a selector), a voice session body tenant cannot move the row, and a cross-tenant approval cannot execute. `execute-batch` refuses `force` with `BATCH_FORCE_FORBIDDEN` and obeys the curfew per item; medication consent/allergy remains a hard gate that `force` cannot bypass. Prompt injection creates zero approval/outbox rows and cannot invent a clause; artifact/template filenames and symlinks cannot escape their directories. 632 pytest + 14/14 live; 816 collected; 253 web; build 162.91 kB gzip; 43 ALAN Playwright |
| 23 | Role/privacy matrix, memory governance, retention, connector revocation, **policy pack review + change log** | **DONE** — front office has only `dashboard`, `chat` and `front_office`; clinic detail, fee-risk analysis, approvals, audit and executive are refused by the API, while chat and read-only ROI/worklog stay available. The memory drawer stores only `language`, `tone`, `report_format`, `slides` and `voice_locale`, scoped by school + person; free text is refused, values are validated, and list/edit/forget/clear are audited without the value. Retention now covers `voice_sessions` (PII-scrubbed transcripts, no audio) alongside attendance, audit and runs; memory, clinic records and students stay outside the automatic sweep. Connector revoke remains effective (health `BLOCKED`, inbox `REVOKED`, send blocked). A reviewed circular is imported into a local pack, re-mapped to an existing risk, logged in `CHANGELOG.jsonl` with reviewer/note/before-after versions, and cited by the next chat answer with the new `policy_pack_version`. 641 pytest + 14/14 live; 825 collected; 253 web; build 162.91 kB gzip; 43 ALAN Playwright |
| 24 | Demo seed, runbook, evidence pack, performance | **DONE** — deterministic synthetic seed (tenant-scoped, additive, idempotent: second run adds no row, three pending approvals, zero outbox rows) covers roster Grades 7–12, the Day 3 attendance ladder, SEN attendance exemption, clinic consent/allergy, grading queue, timetable/sports surfaces, connector fixtures and a voice transcript. **20/20 golden prompts** (roster, attendance, policy, graph, clinic, grading, timetable, sports, SEN, campaign preview, WhatsApp draft, Teams draft, memory, Arabic roster/policy, typed EN/AR refusals, voice-as-text, cross-tenant refusal, connector health) with **0 ungrounded numbers** and **0 approval/outbox rows** created by the runner; every prose number traces to the executed tool observation/evidence. p95 turn **368.98 ms**, first chat event **26.4 ms**, plugin first paint **133/114/136 ms** at 1440×900/1024×768/360×800 with **0 px** overflow. `docs/alan-demo-runbook.md` covers seed/reset, the 20-minute path, Arabic, voice BLOCKED inputs, recovery and responsive checks; front office keeps only the `chat`-gated attendance/family read cards. Evidence: `evidence/alan/day24-gate.json`, `day24-golden-prompts.json`, `day24-performance.json`, `playwright-alan-day24.log`. 643 pytest + 14/14 live; 827 collected; 253 web; build 162.91 kB gzip; 44 ALAN Playwright |
| 25 | Freeze: full regression, tag `v2.0-alan`, handover | **DONE** — all acceptance green; annotated tag `v2.0-alan` created on the freeze commit; tree clean. `make test-full` **643 pytest + 14/14 live + 10/10 Gibbon writeback + 5/5 sync**, stack restored synthetic; `pytest --collect-only -q` **827**; `pytest test_alan_*.py` **463**; web **253**; build **162.91 kB gzip** (cap 200 kB); ALAN Playwright **44**; clinic **1**; grading **1**; sinker **1**. Final golden run **20/20 with 0 ungrounded numbers and 0 approval/outbox delta**; p95 **241.56 ms**, first event **22.78 ms**. Seed synthetic/idempotent, 3 pending approvals, 0 outbox. Handover in `docs/alan-handover.md`; freeze evidence in `evidence/alan/day25-freeze.json`; blocked live inputs and open issues recorded. **No feature after this day.** |

### Frontend definition of done by phase

The UI is built inside each phase, not saved for the end.

| Phase | UI that must exist by the end of the phase | Gate |
|---|---|---|
| A (1–4) | Alan tab live: threads, transcript, evidence pills, composer, SSE reconnect; Overview tiles from the API; morning brief card | Ask in the plugin; a citation or a refusal is visible; no placeholder number |
| B (5–9) | Welfare and data-health case cards; campaign/approval cards; grading moderation; portal co-sign matrix; timetable + exam proposal; sports sheet; SEN picker | Every card shows evidence + as-of; no dead end, no blank page |
| C (10–13) | Teacher Studio; artifact viewer (pages/slides/sheets, citations, download); templates settings; campaign composer; RTL + accessibility pass | Deck and rubric download; RTL walkthrough at 1280×800; keyboard-only path |
| D (14–18) | Connector settings (connect/revoke/health); Gmail/WhatsApp/Teams inbox cards; Teams staged message; meeting brief/notes; host iframe + theme | Per-person connect works; Teams is draft-only; plugin runs inside the mock host |
| E (19–21) | Voice UI: mic states, transcript, consent screen, call assist, mute/barge-in, offline text fallback | One voice round-trip in the plugin; text fallback always available |
| F (22–25) | Adversarial UI tests; role/privacy views (front office); memory drawer; demo polish + runbook | Zero XSS/tenant leaks; demo rehearsed on 1440×900 and iPad |

**If a day's gate fails:** stop feature work, fix the gate, do not start the
next day. Cut from the end of Phase C before cutting Phase B or D.

## 13. What ships in 25 days

### Ships

- Plugin shell with Overview + Alan chat + Workbench, embedded in the school's system.
- Proactive worker: 06:30 GST morning brief, event briefs, weekly ROI, work-done infographics.
- Every existing Alchemist service as a native tool (attendance, clinic, grading, SEN, substitutes, portal, comms, approvals/audit, timetable, sports, ROI).
- Concierge + bounded subagents with evidence, refusal and a work summary.
- Artifacts: DOCX/XLSX/PPTX/PDF, template specs + sample upload, validation, previews.
- Teacher Studio: lesson deck, rubric, worksheet.
- SEN binder (student + grade index), inspection evidence pack.
- **Versioned policy pack**: effective dates, EN/AR clause titles, monthly + on-circular review, pack version on every citation.
- **Role coverage**: principal, headmaster, VP, front office, teacher, PE, nurse, compliance, IT, admin.
- **Exam-date proposal** with constraints and trade-offs (not a full solver).
- Timetable disruption repair with statutory-minute protection; sports team sheets with clearance.
- Composio per-person connectors: **Gmail** read/draft/send-via-approval, **Calendar** read, **WhatsApp Business** inbound summary + approved templates, **Teams** channel/chat read + staged messages (draft → one human click → outbox), meeting briefs from the calendar.
- **Teams meeting brief + notes** from a transcript the organiser shares; live join is deferred (founder decision 2026-11-13).
- Push-to-talk, hands-free and **call assist** voice with streaming STT/TTS and transcript.
- **Circular / awareness campaigns**: cohort resolution (student school email → parent email → skip), class-teacher routing, DOCX/PDF circular, dry-run preview, one approval, per-recipient receipts.
- Full plugin UI: Overview, chat with evidence rail, approvals, artifacts, campaigns, Teacher Studio, timetable, sports, SEN, settings, front office, RTL, keyboard and responsive.
- Memory (language, tone, format), role matrix, host session bridge.
- Closed-source integration: iframe + signed launch, extension fallback, native module/LTI where available.

### Later (post-freeze, only if green)

- Teams live meeting join (media bot or hosted meeting-bot).
- @mention listening / real-time Teams triggers.
- Inbound telephony / phone line.
- Always-on recording or wake word by default.
- Autonomous external sends.
- Full timetable optimisation.
- Native mobile app or installable PWA.
- Per-school custom themes beyond the manifest branding.
- Multi-school switch inside one thread.
- Microsoft 365 mail/Drive beyond what Composio exposes.

### Not planned

- Certificates, fixtures or brackets.
- Arbitrary shell or code execution.
- Voice-only approvals; voice biometrics or emotion inference.
- 764-plugin parity or a generic plugin catalogue.
- A third-party UI kit or chart library.
- Forking a school's SIS, or shipping our source to the host.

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
python3 -m pytest -q test_alan_*.py
python3 scripts/alan_connector_connect.py --status
```

Metrics:

- 20 golden Alan prompts: ≥95% correct workflow, 0 ungrounded numbers, every citation carries a clause id and `policy_pack_version`.
- Policy pack review cadence recorded; a new circular can be imported, reviewed, re-indexed and cited.
- Overview tiles match trace/ROI.
- All four artifact formats open and validate in the viewer.
- `PPT-TEMPLATE.md` spec is followed (slide order, count, footer).
- Memory survives restart; delete works.
- Role gate: teacher cannot generate timetable; VP can.
- Front office cannot see fees/clinic detail.
- 0 unapproved writes; 0 cross-tenant; 0 PII in logs.
- Plugin loads in a mock host iframe; host role comes from the signed session;
  no console error and no frame-escape.
- WCAG 2.2 AA: keyboard-only path, focus trap in dialogs, `aria-live` for chat
  and voice, charts with a table fallback, 200% zoom.
- RTL walkthrough at 1280×800; EN default; no layout break.
- Initial JS ≤ 200 KB gzip; first paint < 1s; every screen has loading, empty,
  error and stale states.
- Offline deterministic path green.
- Each staff member connects their own Gmail/Calendar; no school-wide mailbox read.
- Teams reply is a draft; meeting notes are evidence-backed; no live send.
- Call assist produces suggestions and never an approval.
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
| 25-day scope | Phases and gates; cut from the end of Phase C first; no new features Day 25. |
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

**Live variant:** the same script with the human click sending through Gmail,
Teams and an approved WhatsApp template. The offline variant is unchanged and
needs no credential.

**The line:** “The Agent who handles your school’s most repetitive tasks,
backed by your database so it doesn’t hallucinate, and grounded in real Ministry
of Education policies.”

---

## 17. Open inputs (25-day plan)

Items 1–7 were the Day 1 inputs; they are resolved or fixture-backed. With the
extended timeline the remaining inputs are:

1. One school system for the plugin demo (Gibbon is already the reference).
2. Its role names for the role map.
3. A sample PPTX or approval to use the Alchemist template.
4. Whether the portal demo uses 1Password TOTP or manual Live View.
5. A test tenant/test student for any live portal path.
6. A Composio session and one connected account per demo staff member
   (Gmail/Calendar/Teams); fixtures remain the fallback.
7. Voice provider choice: self-hosted LiveKit/Pipecat/faster-whisper/Piper or an
   approved cloud voice provider.
8. **Policy pack owner, review cadence and corpus scope** — which MoE/KHDA/ADEK
   documents are in scope, who signs off a new circular, and how often the pack
   is re-reviewed. Without this, the claim stays "100% of the loaded pack".

Everything else is decided in this document plus the normative addendum.
