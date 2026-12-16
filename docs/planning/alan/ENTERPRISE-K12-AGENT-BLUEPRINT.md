# Alan — Enterprise K-12 Proactive School Agent

**Blueprint v1.1 — research, architecture, market and go-to-market (founder review 2026-12-15)**

| Field | Value |
|---|---|
| Status | **Sovereign finalized going-forward plan** — PLAN ONLY (no implementation yet) |
| Date | 2026-12-14 (founder review and decisions 2026-12-15) |
| Author | `alan-lead` |
| Working tree | `alan-enterprise-plan` clean worktree (baseline Agentic Alan v3 prototype; see §5) |
| Scope | UAE K-12 private schools first; extend to GCC |
| Normative inputs | `opencode/opencode.md` invariants + this document |

---

## 0. Executive summary

### 0.1 One paragraph

**Alan is the school's chief of staff.** It sits *beside* the school's existing
SIS, LMS, ERP and communication tools — it does not replace them. It connects
through an adaptable integration fabric, builds a source-linked knowledge graph
and persistent memory of how the school works, grounds policy through a live
MoE/emirate Policy MCP, learns reusable **skills** that compound over time, and
stays proactive through each role's operating rhythm. A principal can ask
*"why did Grade 8 attendance and grades drop this term?"* and receive an
evidence-backed investigation across SIS, LMS, clinic, timetable, staffing and
policy — with numbers computed deterministically, data-quality caveats, ranked
causes, and staged actions that a named human approves. Every staff member gets
a role-scoped brief, a work queue, an approval inbox and an agent that knows who
owns what; parents receive approved, verified-channel communications. The whole
school coordinates through one layer instead of ten disconnected tools.

### 0.2 What the research says (short version)

- **Claude Duet (Anthropic)** proves the *proactive chief-of-staff* pattern:
  morning briefs, tracked commitments, work that continues while you are away,
  recommendation-first approval cards, calibrated interruption, a separate
  safety classifier, credential/browser isolation, and visible/take-over-able
  work. It is generic and personal; it has no school system-of-record, no
  multi-tenant role matrix, no MoE/emirate policy grounding and no registrar-grade evidence.
- **Hermes Agent (Nous Research)** proves the *compounding agent* pattern:
  bounded persistent memory plus unlimited searchable sessions, agent-authored
  skills with progressive disclosure, a background reflection loop, a curator
  that ages/merges/archives skills with telemetry and rollback, and org-level
  skill sharing that turns individual learning into institutional capability.
  It is a personal/open-source harness; it has no authoritative school data,
  no RBAC/tenant boundary, and auto-learning without domain evals can fossilise
  mistakes.
- **The winning formula for K-12** is:
  **Duet's proactive cadence × Hermes's compounding memory/skills × school
  system-of-record grounding × live MoE/emirate Policy MCP × role-based access
  matrix × the existing approval/outbox/audit gate.**
- **UAE K-12 is fragmented and integration-poor.** iSAMS, Faria/ManageBac,
  PowerSchool, Veracross, Engage, Blackbaud, Classera and regional platforms
  coexist with Google Workspace, Microsoft 365, Canvas/Moodle, Alef Education
  and custom ERPs/portals. Most schools do not have one clean API; the moat is
  an adaptable connector fabric built on three production tiers (certified
  native connectors → universal API adapter → live read-only database/CDC
  replica) plus a human-approved schema-discovery path for custom software.
  Temporary file drop is limited to pilots/testing; supervised browser/RPA is
  dropped (low engineering ROI).
- **What schools will pay for:** not another dashboard and not a chatbot.
  They pay for **hours back**, **cross-system answers**, **follow-through**
  and **inspection-grade evidence** — with zero unapproved writes and zero
  invented numbers.

### 0.3 Final decisions (founder-reviewed 2026-12-15)

| # | Decision | Final decision |
|---|---|---|
| D1 | Build base | Use the existing Alchemist/Alan codebase **only** where it gives an immediate head start, convenience or a clear reduction in workload/time. Do **not** restructure or adapt the existing codebase to fit this plan; if a plan requirement needs material manoeuvres, purge and rebuild that part from scratch. Preserve the guardrail lessons (Gate, tenancy, PII, curfew, offline). |
| D2 | First segment | UAE private K-12: 1–2 lighthouse schools (British/IB/American), then school groups. |
| D3 | Audience v1 | Staff workspace users **plus parents/guardians** as verified external recipients. Alan can communicate to parents through approved, school-verified **Gmail, Microsoft Outlook and WhatsApp Business Cloud API** using pre-approved templates — always named-human-approved, consent/curfew/PII-scrubbed and audited. Parents do not get internal workspace access in v1. |
| D4 | Product shape | Seven surfaces, not one chat box: Today/Brief, **Ask & Work** (chat/research + delegated Work workspace), Investigation Canvas, Work Queue/Approvals, Skills Library, Graph/Memory, Connect/Admin. |
| D5 | Trust model | **Evidence or justified refusal**; deterministic numbers; verifier outside the model; read/propose tools for agents; every external action or record write goes through The Gate (approval + replay-safe outbox + audit). |
| D6 | Memory model | Five stores (episodic, staff profile, organizational graph, procedural skills, live policy & evidence cache). Policy grounding comes from a **custom UAE MoE/emirate Policy MCP** serving live policies, guidelines, rules and regulations — never a hardcoded UAE policy pack; cache versioned snapshots with citations/effective dates. **Never memorise student facts**; store where to look and how to work. |
| D7 | Compounding unit | Versioned, evaluated **skill packages**; auto-drafted from repeated verified work; promoted only by human review; shared at school/group level. |
| D8 | Integration strategy | Three production tiers — **1 Certified Native Connectors (gold standard)**, **2 Universal API Adapter**, **3 Database/CDC Adapter** over a continuously synced live read-only replica — plus on-prem **Bridge** and **Schema Discovery Agent** for custom systems. File drop is temporary pilots/testing only; supervised browser/RPA is dropped. Read-only first; writes only through The Gate. |
| D9 | Pricing | Bespoke quotation for every school based on school fees, student count and staff count; no uniform list price. **AED 70,000/school/year remains the planning anchor**, with larger/higher-fee schools quoted above and smaller/low-fee schools assessed individually. |
| D10 | Compliance | UAE data residency by default; PDPL DPIA; child-data safeguards; role-scoped staff plus verified parent communications; no model training on school data. Current inference: **OpenRouter** after **strict PII scrubbing and/or zero-data-retention (ZDR)**; later production: dedicated GPU node(s) in UAE (likely **Azure UAE North**) hosting local models such as **Qwen 4 35B**; on-prem/private-cloud option for groups. |

### 0.4 What this is not

- Not a replacement for the SIS, LMS, ERP, finance system or parent portal.
- Not a free-form text-to-SQL chatbot over school databases.
- Not an autonomous agent that publishes grades, changes attendance, moves money
  or makes safeguarding decisions. Parent communications are sent only through
  approved, school-verified Gmail/Outlook or WhatsApp Business Cloud API
  approved templates, with a named human approval.
- Not a teacher/student surveillance product; not a cross-school data resale
  product.
- Not a dashboard graveyard; the output is decisions, tasks, drafts, evidence
  and closed loops.

---

## 1. Research deep dive: Claude Duet and Hermes Agent

> Research performed 2026-12-14 from official product pages, announcements and
> documentation (sources in Appendix A). Vendor claims are labelled as such.

### 1.1 Claude Duet (Anthropic) — the proactive chief of staff

#### What it is

Claude Duet is a standalone, proactive AI agent app (iOS, Android, Mac, web)
announced out of research preview on 2026-12-10, included with Pro, Max, Ultra
and Team plans in 150+ countries; enterprise access was in private beta via
sales. It uses the same memory, skills, connectors, plugins and artifacts as
the Claude account and runs on Claude Opus 5.5 by default.

#### Mechanics that matter

| Capability | What Duet does | Why it works |
|---|---|---|
| **Proactive brief** | Sends a morning brief with priorities, overnight updates, decision requests and prep for the day's meetings | Shifts the interface from "you ask" to "it arrives with what matters" |
| **Commitment tracking** | Follows chats/channels, remembers what you said you would send, reminds and drafts it | Closes loops the user forgot; builds trust through reliability |
| **Work while away** | Own cloud computer + browser; keeps working after the app closes; returns finished first drafts | Finishes work instead of producing a list of steps |
| **Channels + Tasks** | Channels organize work streams; a Tasks tab is a shared to-do list between user and agent | Makes ongoing work visible, steerable and resumable |
| **Approval cards** | Before sensitive actions (send, pay, delete) shows action, destination, content, every recipient; one-click approve; asks ~1/3 less often after calibration; includes a recommendation | Calibrated interruption avoids approval fatigue while keeping the human in control |
| **Standing rules** | "Don't ask me again" for defined routine actions; higher-risk actions still ask | Lets users grant bounded autonomy deliberately |
| **Safety classifier outside the model** | Separate automated check (built on Claude Code's auto-mode classifier) evaluates whether an action matches intent; some actions are off-limits even with approval | The model cannot be talked into approving itself; data/page content cannot answer the approval card |
| **Sensitivity tiers** | "Never share" (credentials, card/bank numbers, government IDs) vs "needs consent to share" (health, finances); message check before send | Operationalises privacy as a pre-send check, not a policy PDF |
| **Credential + browser isolation** | Sign-in form and 1Password path keep passwords from the model; tokens injected by a proxy outside the agent machine; cloud browser in its own VM with fixed commands | Removes the most dangerous exfiltration paths; makes agent PSI acceptable |
| **Visibility + takeover** | Watch the browser, take over for login/2FA/payment/form, hand it back; task pages show what it is doing | Trust through observability; unblocks tasks that need a human |
| **Shared context** | Memory, skills, connectors and artifacts shared across Claude surfaces; asks before learning writing style; history/memory can be deleted | Personalisation without a second silo; user-controlled retention |

#### What makes Duet feel intelligent and useful

1. **Timing**: it messages at 8:30, checks in at 13:50, follows up at 16:10 —
   proactivity is scheduled around the user's rhythm, not fired at random.
2. **Prioritisation**: it distinguishes *what needs you now* from *what can
   wait*. That editorial judgment is the product.
3. **Completion bias**: it turns goals into tasks and finishes the first pass
   (deck, model, site prototype), not just advice.
4. **Recommendation-first questions**: when it must ask, it brings a proposed
   answer so a decision takes seconds.
5. **Continuity**: one ongoing thread, channels, tasks, memory and skills —
   the user never re-explains context.
6. **Governed autonomy**: standing rules + approval cards + separate classifier
   + hard off-limits list. Autonomy is earned per action class.
7. **Observability**: the user can see the work, steer it mid-task and take
   over the browser.
8. **Credential hygiene**: secrets are structurally out of model reach.

#### Where Duet is not enough for a school

- No **authoritative data layer**: no SIS/LMS/ERP schema, no canonical student,
  attendance, grade or clinic model; it reads tools and files, not a school's
  system of record.
- No **organisational RBAC/ABAC**: it protects one person's accounts; it does
  not model a principal, teacher, counselor, nurse, registrar and finance
  officer sharing one tenant with different row/field rights.
- No **policy grounding**: no live MoE/emirate Policy MCP, no inspection evidence
  model, no child-safeguarding decision rules.
- **Generic memory**: remembering "the user prefers concise replies" is fine;
  remembering facts about a named child across contexts is a liability.
- **No institutional skill library**: the school cannot curate, test, version,
  share and retire workflows as assets; no skill evaluation harness.
- **No regulator-grade evidence**: no signed evidence ledger tying every number
  to a query, source, as-of time and permission check.
- **English-first, consumer pricing**; no group console or procurement/DPA
  model for schools.

### 1.2 Hermes Agent (Nous Research) — the agent that grows with you

#### What it is

Hermes Agent is an MIT-licensed, open-source autonomous agent ("The Agent That
Grows With You") with desktop, CLI, web/cloud and 20+ messaging surfaces. It is
built around a closed learning loop: persistent memory, agent-authored skills,
a background self-improvement review, and a curator that maintains the skill
library over time. Business/Enterprise adds org skill sharing, spend
intelligence, SSO and on-prem/private cloud options for organisations >500
people.

#### The memory system (verified from docs)

| Mechanism | Detail | Lesson for schools |
|---|---|---|
| **MEMORY.md / USER.md** | Two bounded stores: agent notes (2,200 chars ≈ 800 tokens) and user profile (1,375 chars ≈ 500 tokens); injected into the system prompt as a **frozen snapshot** at session start | Always-on memory must be small, curated and budgeted; prompt caching matters |
| **Memory tool** | `add`, `patch`, `remove` with unique substring matching; no `replace`; duplicate prevention; capacity errors force consolidation | Memory needs edit operations, conflict handling and capacity pressure |
| **Session search** | All sessions in SQLite with FTS5; unlimited recall, ~20 ms queries; scroll within a session | Two-tier memory: small always-on memory + unbounded searchable work history |
| **Write approval** | Optional `memory.write_approval`; writes staged on non-interactive surfaces; foreground approval UX; background review writes tagged | Learning can be gated; sensitive memory updates should require consent |
| **Injection scan** | Memory entries scanned for prompt injection/exfiltration and invisible Unicode | Anything injected into the prompt is untrusted input and must be scanned |
| **Learning journey** | Timeline/graph of learned skills and memory chunks; edit/delete nodes (`hermes journey`) | Users need to see, correct and prune what the agent learned |
| **External providers** | Honcho (dialectic user modeling), Hindsight (knowledge graph + entity resolution + reflect), Mem0, OpenViking, Holographic (trust scoring, contradiction detection), Supermemory (context fencing) | The future is graph + semantic + user-model memory; we should build the school-native version |

#### The skills system (procedural memory)

- Skills are on-demand `SKILL.md` documents with YAML frontmatter (name,
  description, version, platforms, metadata) plus optional `references/`,
  `templates/`, `scripts/`, `examples/`, `assets/`.
- **Progressive disclosure**: Level 0 `skills_list()` (names/descriptions),
  Level 1 `skill_view(name)` (full skill), Level 2 `skill_view(name, path)`
  (specific reference file). Context cost is proportional to need.
- **Agent-managed skills**: the agent creates/patches its own skills via
  `skill_manage` when it solves a novel workflow, hits an error and finds the
  working path, or is corrected by the user.
- **Background self-improvement review**: runs after turns (roughly every 10
  turns / nudges), on a cheaper auxiliary model optionally, replays a digest
  or the conversation, and saves memory entries or skill patches; can be
  disabled or cost-capped.
- **Curator**: tracks `use_count`, `view_count`, `patch_count`, `last_used_at`;
  moves agent-created skills `active → stale → archived` (defaults 14/30 days);
  optional LLM consolidation into umbrella skills; pin (no delete) and lock
  (no agent edit); snapshots/rollback; append-only audit ledger with per-edit
  rollback; protected built-ins; cron-referenced skills pinned automatically.
- **Skills Hub**: install skills from registries, GitHub, URLs; security scan
  with quarantine for dangerous verdicts; trust levels; pinned/locked skills.
- **Org sharing (Business)**: skills anyone discovers are shared across the
  team; every skill, memory and workflow compounds into proprietary capability;
  spend intelligence across models.

#### Architecture and security lessons

- Single agent core (`AIAgent`) serves CLI, gateway, ACP, batch and API;
  prompt stability + prompt caching; interruptible tools; platform-agnostic.
- 70+ tools / 28 toolsets; MCP support; tool search to avoid schema bloat.
- Cron (agent tasks with attached skills), persistent goals, subagent
  delegation, Kanban multi-agent board, named agents with their own memory and
  skills, 6 terminal backends with container isolation.
- Credential vault; egress credential-injection proxy; network egress
  isolation; dangerous-command approval; write approval for memory/skills;
  security scanning of skills.
- Business/Enterprise: SSO, dedicated capacity/SLAs, on-prem/private cloud.

#### Where Hermes is not enough for a school

- **No authoritative source**: its memory is what the agent wrote down, not
  what the SIS says; in a school, SIS/LMS is truth and memory must point to it.
- **Personal, not organisational**: memory is per agent/person; there is no
  tenant isolation, role matrix, row-level security or approval chain for
  school records.
- **Auto-learning without domain evals** can fossilise a wrong workflow;
  skills need test fixtures, numeric checks, policy checks and human promotion.
- **Student data must not be memorised**: bounded MEMORY.md has no notion of
  special-category child data, retention rules or regulator inspection.
- **No proactivity rhythm**: cron and loops are schedules, not a priority,
  anti-fatigue and "what needs you" engine.
- **No school ontology**: no attendance ladder, no clinic medication gate, no
  grade moderation, no inspection evidence model.

### 1.3 Synthesis: what we borrow and how we adapt it

| Capability | Source pattern | Alan adaptation |
|---|---|---|
| Proactive brief | Duet morning brief | Role-scoped **Today** at school start; Sunday leadership pack; termly governor/inspection pack; calendar/rhythm aware |
| Commitment tracking | Duet follows up on promises | **Coordination graph**: meeting/email/WhatsApp decisions become tracked tasks with owners and follow-up |
| Finish the work | Duet does first drafts | **Investigate-first**: agent runs cross-system analysis and drafts artifacts/proposals before pinging a human |
| Approval cards | Duet action card + recommendation | **The Gate**: action/destination/content/recipients/evidence/diff/policy checks/recommendation; single or dual approval; standing rules; audit |
| Autonomy calibration | Duet asks ~1/3 less, standing rules | **Autonomy ladder L0–L5** per role × action class, with measured acceptance and anti-fatigue budgets |
| Safety outside model | Duet classifier + sensitivity tiers | **Policy/guardrail service** + action classifier + verifier; data classes D0–D4; pre-send disclosure check |
| Credential isolation | Duet sign-in form / 1Password / token proxy | **Bridge + connector vault**: OAuth tokens never enter model/context; no browser/RPA automation; human takeover only for connector setup where required |
| Visible, steerable work | Duet task pages / browser takeover | **Work trace + Investigation Canvas**; pause/steer; show-your-work evidence ledger |
| Bounded memory + unbounded search | Hermes MEMORY.md + FTS5 | **Role card + school context** always-on (bounded) + scoped work/session search |
| Procedural memory | Hermes skills | **Skill packages**: `skill.yaml` + procedure + queries + templates + checks + evals; versioned, role-scoped, shareable |
| Background reflection | Hermes review fork | **Post-task reflection** on a cheap model proposes memory/skill patches; verified outcomes only; human promotion |
| Curator | Hermes curator | **Skill curator**: usage telemetry, shadow evals, staleness, consolidation, lock/pin, ledger, rollback |
| Org skill sharing | Hermes Business | **School/group Skill Library + packs + marketplace**; institutional memory survives staff turnover |
| Graph memory | Hindsight / Honcho | **Temporal School Knowledge Graph** with source links, confidence, conflict resolution (SIS wins) |
| Multi-agent | Hermes profiles / Kanban | **Domain sentinels + role agents + service identities**, each least-privilege, with durable goals/routines |

### 1.4 Why generic agents fail in schools (the gap Alan fills)

1. **They guess numbers.** A school cannot accept "about 82% attendance";
   counts must reconcile to the SIS and carry as-of times.
2. **They don't know the calendar.** UAE terms, Ramadan hours, exam windows,
   re-enrollment and inspection cycles change what "urgent" means.
3. **They flatten roles.** A teacher, nurse, counselor and principal must not
   see the same rows or fields; one shared account is a breach.
4. **They forget ownership.** Schools run on who-owns-what; an agent that
   routes to the wrong person creates more work.
5. **They treat inbound content as instructions.** Parent emails, web pages
   and SIS notes can carry prompt injection; tools must never execute data.
6. **They learn the wrong lesson.** Auto-saved memory/skills without evals
   become institutionalised errors.
7. **They don't fit the procurement story.** Schools need a DPA, DPIA, data
   residency, audit log, SSO and a clear "we do not replace your SIS" answer.

---

## 2. UAE K-12 market and integration landscape

### 2.1 Market structure

- **Regulators**: federal Ministry of Education (MOE); emirate authorities —
  ADEK (Abu Dhabi), KHDA (Dubai), SPEA (Sharjah), plus other emirate education
  authorities. Private schools are licensed and inspected by emirate
  authorities; curriculum mandates include Arabic, Islamic studies, UAE social
  studies/moral education for applicable cohorts.
- **Curricula**: MOE/Emirati, British (IGCSE/A-level), American (AP), IB
  (PYP/MYP/DP/CP), Indian (CBSE/ICSE), and hybrids. A school may run multiple
  curricula on one campus.
- **Operators**: large groups (e.g. GEMS Education — vendor-reported 200k+
  students, 17k+ employees globally) plus independent private schools, premium
  British/international schools, mid-market schools, and Indian-curriculum
  schools. Many groups run shared services (finance, HR, IT, admissions,
  curriculum) across schools.
- **Market size (research update 2026-12-15; validate per authority in
  discovery)**: UAE K-12 enrollment ≈ **1.277 million students across 1,180+
  public and private schools** (MOE, Aug 2026). Private-school counts — Dubai
  (KHDA) **227 private schools / 388,731 students** (2025–26); Abu Dhabi (ADEK)
  **223 licensed private schools**; Sharjah (SPEA) **~135 private schools /
  204,000+ students** (2026–27); Northern Emirates (MOE/local authorities):
  Ras Al Khaimah **34 private schools / 35,000+ students**, Ajman ~15,
  Fujairah ~9, Umm Al Quwain ~5. Treat as planning baseline, not a substitute
  for per-school discovery.
- **Operating rhythm** (must be configurable per school, never hardcoded):
  - UAE federal workweek is Monday–Friday with a half-day Friday; school
    calendars and some Saturday provisions vary by school.
  - Three-term (British) or two-semester (American) years; start late
    August/September, end June/July.
  - **2026–27 verified reference (MOE/KHDA; ingest school-specific approved
    calendar dynamically, never hardcode)**: minimum **182 school days**;
    September-start schools started Aug 31, 2026; winter break Dec 14, 2026 –
    Jan 3, 2027 (reopen Jan 4, 2027); spring break Apr 5–12, 2027; academic year
    ends Jul 2, 2027. April-start (Indian/Japanese) schools: winter break
    Dec 14, 2026 – Jan 3, 2027; year ends Mar 15, 2027.
  - Ramadan reduced hours; Eid al-Fitr, Eid al-Adha, Arafat Day, Islamic New
    Year, Prophet's Birthday, Commemoration Day (Nov 30), National Day
    (Dec 2–3), New Year; school-specific breaks.
  - Re-enrollment and fee cycles; exam entry windows; report card cycles;
    parent evenings; inspection windows; staff recruiting cycles.
  - Higher sensitivity windows: Ramadan, exam weeks, transition years,
    admissions deadlines, inspection prep.
- **Data protection**: UAE Federal Decree-Law No. 45 of 2021 on Personal Data
  Protection (PDPL) governs personal data, with heightened care for children's
  data, consent, purpose limitation, cross-border transfer conditions and
  breach handling. DIFC/ADGM regimes may apply to entities licensed there.
  Schools also face safeguarding duties and inspection data requests.
  **Implication**: UAE data residency default, DPIA per school, guardian
  consent flows where required, retention/deletion, field-level encryption for
  special-category data, and an on-prem/private-cloud option for groups that
  require it.
- **Language**: Arabic/English bilingual UI and communications; RTL; Arabic
  parent letters and circulars; Emirati cultural context.

### 2.2 SIS / MIS vendors (what the market actually runs)

> Vendor scale figures are from the vendors' own public pages on 2026-12-14
> unless marked otherwise. "UAE relevance" distinguishes verified public
> evidence from items to validate in discovery.

| Vendor / product | Category | Public scale evidence | Curriculum / segment fit | UAE relevance and confidence | Integration surface to confirm |
|---|---|---|---|---|---|
| **iSAMS** | School management information system (MIS/SIS) | 1,800+ schools, 95+ countries (vendor) | Independent, international K-12, groups/enterprise; well-known in British international schools | **High — verified (vendor, consultancy & customer evidence)** — Dubai English Speaking School (DESS) testimonial; corroborated by UAE MIS consultancy audits (Kaya MIS Consulting); integrations with ManageBac | REST API / iSAMS API modules, SSO, report extracts; check edition and module rights per school |
| **PowerSchool** | Broad K-12 suite (SIS, enrollment, LMS, analytics) | "World's most comprehensive K-12 software" (vendor); large US K-12 install base | American-curriculum and international schools; large districts | **High — verified (UAE update)** — regional MEA headquarters in Dubai (opened Jan 2023); named UAE customers include Aldar Education, Al Ittihad National Private Schools, Liwa Education, ESOL Education and American International School in Abu Dhabi | SIS API (OSP), OneRoster/Ed-Fi where enabled, read-only DB/CDC with vendor agreement; contract terms |
| **Veracross** | All-in-one SIS / school management platform | 3,300+ schools, 70+ countries (vendor); 200+ integrations | Private/independent K-12; admissions, academics, business office, health, development | **Medium–High — verified (regional listings)** — active UAE independent-school presence via regional MIS integration partners and GetApp UAE directory; validate accounts in discovery | REST API, SFTP/CSV, OneRoster; module scope |
| **Faria Education Group / ManageBac** | Learning & curriculum management + admissions (OpenApply) and school services | 4M+ students, 155 countries, 10,000+ schools across Faria (vendor); 3,000+ international schools globally; British Curriculum Mode launched 2025 | IB continuum (PYP/MYP/DP/CP), British, IGCSE/A-level, AP; international schools | **High — verified (UAE customer evidence & IB cohort)** — UAE deployment confirmed via Emirates International School Jumeirah case study and GEMS American Academy Abu Dhabi IBDP Handbook; **38 authorized IB World Schools in UAE (35 offering DP)** out of **544 international-curriculum private schools**; dominant across UAE IB schools, exact vendor license count across non-IB British schools still requires discovery | ManageBac API, OpenApply API, IMS OneRoster/LTI; confirm school plan |
| **Blackbaud** | Private school / nonprofit software suite | Established US-based education/nonprofit vendor | Independent/private schools; advancement, finance, SIS products | **Medium — verified (market positioning; no named UAE K-12 logos)** — active UAE commercial listing and regional ERP evaluations (e.g., Sharjah private-school procurement comparisons); positioned to larger multi-campus groups, while PowerSchool/iSAMS/Veracross hold stronger documented K-12 SIS share | Product-dependent APIs/exports |
| **Tes Engage (Double First Engage)** | MIS + finance for independent/international schools | Independent/international schools; Middle East case study (British International School of Jeddah, KSA) | British curriculum, international schools; modular MIS + accounting | **Medium–High — verified (regional activity)** — active UAE independent-school presence via regional MIS integration partners and GetApp UAE directory; validate accounts | REST API, Wonde integration, SQL/exports |
| **Classera** | MENA LMS + "Learning Super Platform" + ERP + payments | 30M+ users, 45+ countries (vendor); MENA K-12 private sector | K-12 private, ministries, higher ed; Arabic-first, gamification, AI | **Medium–High — verified (UAE update)** — Dubai regional office (Al Fahidi) and active 2026 UAE school deployments (e.g., Epson smart-classroom partnership) | APIs/integration docs; confirm ERP scope |
| **Custom / group-built SIS or ERP** | Bespoke portals, .NET/Java/PHP/SQL systems, Excel-driven ops | Common in groups and long-established schools | Any curriculum | **High** — every school has shadow systems (Excel, Access, shared drives, portals) | Treat as first-class via certified API, universal API or live read-only DB/CDC replica; see §4.5 |
| **Regional/other** | e.g. OpenEduCat, Fedena, Classe365, local resellers | Varies | Budget/Indian-curriculum/other | Validate in discovery | API/CSV/DB |

**Read-through:** the UAE private K-12 market is not a one-SIS market. A
credible product must connect to iSAMS and ManageBac-class systems *and* to
PowerSchool/Veracross/Engage/Classera *and* to the school's custom ERP and
spreadsheets. Certification of a few names is a sales accelerant, not the
architecture.

### 2.3 LMS and learning platforms

| Platform | Role in UAE K-12 | Integration surface |
|---|---|---|
| **Microsoft 365 / Teams for Education** | Very common productivity + LMS layer (Teams assignments, OneNote, SharePoint, Outlook, Calendar, Entra ID) | Microsoft Graph (users, groups, classes, assignments, mail, calendar, files, chats, Teams webhooks); Entra ID SSO/SCIM |
| **Google Workspace for Education / Classroom** | Common in schools and groups; lightweight LMS + Drive/Docs + Gmail/Calendar | Google Classroom API, Admin SDK/Directory, Drive, Gmail, Calendar; Google OAuth/SSO |
| **Canvas LMS (Instructure)** | Used in K-12 and higher ed; strong LTI/API ecosystem | Canvas REST API, LTI, OneRoster, webhooks |
| **Moodle** | Self-hosted/open-source; common where budget or data control matters | Web services REST/SOAP, plugins, DB replica; LTI |
| **Schoology (PowerSchool)** | K-12 LMS in American-curriculum schools | REST API, OneRoster |
| **ManageBac (Faria)** | IB/curriculum learning platform | API/LTI/OneRoster |
| **Classera** | MENA LMS + suite | Vendor APIs |
| **Alef Education** | UAE-based learning/adaptive platform (content, Pathways, Arabits, Abjadiyat); vendor reports 2.3M+ students, 21k+ schools, ADEK contracts, 246k UAE students during distance learning, 33k UAE private-school students via 5 groups in 2026; **ADX June 2026 disclosure: 246,326 active students across 518 UAE schools (75 in Dubai), 100% G5–12 public-school coverage in Abu Dhabi under a 12-year ADEK contract** | Public/partner APIs to confirm; content/assessment data not an SIS |
| **Blackboard Learn** | Higher-ed heavy; some K-12 in region | REST API, LTI, OneRoster |
| **Other** | Seesaw, Toddle, school apps, assessment platforms (MAP/GL/Aspire/ACER), library, transport, cafeteria, clinic systems | Production via certified/universal API or live read-only DB/CDC; temporary file drop only for pilots/testing |

### 2.4 ERP, finance, HR, comms and shadow systems

- **ERP/finance**: SAP (S/4HANA, Business One), Oracle (Fusion/NetSuite), Microsoft
  Dynamics 365 Business Central/Finance, Odoo, Sage, Tally (Indian-curriculum
  schools), plus bespoke finance apps. **Verified 2026-12-15 group stacks**:
  GEMS Education runs Microsoft Dynamics 365 (finance/procurement across 120
  entities); Aldar Education runs Oracle Fusion ERP (finance/FP&A/procurement);
  Taaleem runs Oracle NetSuite ERP (accounting/reporting/procurement per IPO
  prospectus). Independent schools often run finance in one app and everything
  else in spreadsheets.
- **HR/payroll**: often separate (SAP/Oracle, Bayzat/ZenHR-style SaaS, local
  payroll bureaus, custom). Staff absence and cover frequently live in the SIS
  or a spreadsheet, not HR.
- **Communication**: Outlook/M365, Gmail/Google, Teams, WhatsApp Business (very
  important for parents in the UAE), SMS gateways, parent apps, school
  websites, inbound inboxes. **Family anti-fatigue** is a real requirement: no
  duplicate parent contact from multiple staff.
- **Admissions**: OpenApply and similar CRMs; enquiry spreadsheets; school
  tours; waitlists; re-enrollment campaigns.
- **Ancillary**: transport/bus tracking, clinic records, library, cafeteria,
  security/access control, CCTV, assets, inspection evidence folders (often
  shared drives).
- **Shadow stack**: shared drives, email inboxes, Excel trackers, WhatsApp
  groups, paper forms, PDFs. Most operational pain and most proactivity
  opportunities live here; the agent must work with them read-only first
  (email/calendar/drive connectors; document ingestion) without becoming an
  uncontrolled write path.

### 2.5 Integration reality: three production tiers (plus temporary pilot file drop)

The founder-approved production integration strategy is **three tiers only**:

1. **Certified native connectors (gold standard)** — prebuilt, tested, versioned
   for major SIS/LMS (iSAMS, ManageBac/Faria, PowerSchool, Veracross, Engage,
   Classera, Canvas, Google Classroom, Microsoft 365/Graph, Moodle, Schoology).
   This is the best possible connection.
2. **Universal API adapter** — OpenAPI/Swagger, REST/GraphQL discovery, auth
   (OAuth2/API key), pagination, rate limits, schema mapping. Reliable primary
   option when a certified connector does not exist.
3. **Database / CDC adapter** — read-only replica/DB account (PostgreSQL,
   MySQL/MariaDB, SQL Server) with vendor/school written approval. Must be a
   **continuously replicated live read-only replica / change-data-capture
   feed**, not a one-time export: schools change constantly (new admissions,
   students/staff leaving, new teachers, timetable and grade changes). Use
   watermarks/CDC, governed views, freshness checks and drift detection; no raw
   SQL to the model.
4. **Temporary file drop (not production adoption)** — CSV/XLSX/PDF/SFTP/Google
   Sheets/SharePoint; schema inference, validation, quarantine, reconciliation.
   File drop is used **only** for temporary pilots, testing, or where a school
   is still experiencing/evaluating Alan — never as an adopted production
   integration. If a school cannot provide production access through tiers 1–3,
   they are not suited for Alan as an adopted customer.
5. **Supervised browser / RPA — removed.** Engineering ROI is too low; do not
   build or plan browser automation/RPA.

**The Bridge** (on-prem connector agent) comes with tier 3 and temporary pilot
file intake: outbound TLS only, signed manifests, runs in the school's network,
pulls from the live read-only DB/CDC replica (or pilot file drop) and pushes to
the cloud control plane (or runs fully on-prem for private deployments). No
inbound ports; no school firewall exceptions beyond outbound HTTPS. No browser
VM and no supervised RPA.

**Schema Discovery Agent** (the adaptability engine): connect read-only →
sample schema → classify fields (PII/sensitivity) → propose entity mappings to
the canonical model → draft data-quality checks → human reviews → publish
adapter → shadow-sync and reconcile → certify. This is how a custom ERP
becomes an adopted source in days, not a six-month integration project.

### 2.6 Buyer pain and white space

| Pain | Today | What Alan changes |
|---|---|---|
| "Why did attendance/grades change?" needs 3 systems, 2 spreadsheets and a day | Manual digging, biased by recency | Cross-system investigation in minutes with numbers, caveats, ranked causes, evidence |
| Staff drown in follow-ups (letters, forms, missing grades, consent expiry) | Human memory, sticky notes, spreadsheets | Sentinels detect, draft and stage actions; humans approve; follow-up loops tracked |
| Data is fragmented and untrusted | Dashboards over one system only; "the SIS says X, the spreadsheet says Y" | Canonical model + Data Health + reconciliation + lineage + evidence as-of |
| New staff / high turnover lose know-how | Shadowing, shared drives, tribal knowledge | Skill Library + institutional memory + role briefs |
| Multiple staff contact the same parent | Embarrassing duplicates, parent fatigue | Family coordination graph + anti-fatigue rules (building on existing `family_shield`) |
| Inspection prep is a scramble | Folders assembled manually | Continuous evidence packs mapped to KHDA/ADEK frameworks |
| Leadership lacks a single view of "what needs me" | 40 WhatsApp groups and inboxes | Role-scoped Today brief + work queue + decision log |
| Generic AI is untrusted | Hallucinated counts, no permissions, no audit | Evidence or justified refusal + RBAC matrix + approval gate + audit |

**White space:** SIS dashboards report one system's data; generic AI has no
system-of-record or governance; point tools solve one workflow; consultancies
sell reports, not ongoing execution. Alan's wedge is the **cross-system,
role-aware, evidence-backed, proactive operating layer with compounding skills
and zero unapproved writes.**

---

## 3. Product blueprint

### 3.1 Promise and positioning

> **"Alan is the school's chief of staff — it watches every system, briefs every
> role each morning, investigates the 'why', finishes the repetitive follow-up,
> and proposes every external action for a named human to approve."**

**Alan in one paragraph.** Alan can handle any repetitive task — and any new
task that is within its scope, i.e. the school's software — and can achieve
multi-step goals, identify workflow weaknesses and areas for improvement, and
deliver intelligence, usefulness and concrete savings of time and money to the
best of its grounded capabilities. It does not replace the school's ecosystem;
it operates beside it with accurate data, live policy grounding, role-aware
judgement and human approval where the stakes require it.

- **Category**: proactive vertical AI operating layer for K-12 schools.
- **Overlay positioning**: "We connect to your SIS, LMS, ERP and everything in
  between. We do not replace them."
- **Promise metrics** (instrumented, reported to the school):
  - ≥ 10 verified staff-hours saved per admin/leader per month by month 3
    (target; measured via ROI Ledger, not a marketing number).
  - Cross-system "why" question answered with evidence in < 5 minutes.
  - **Zero** unapproved writes; **zero** invented counts in golden evals.
  - Daily/weekly proactive briefs with > 70% signal acceptance by role.
- **Personality**: calm, precise, discreet, bilingual (Arabic/English). It
  speaks plain English/Arabic, leads with the answer, names uncertainty and
  never bluffs. Refusal is a first-class architectural guardrail: when Alan
  cannot proceed, it explains in natural language why it refused, what is
  missing or blocked, and what alternatives or next steps exist — it never
  just spits a hardcoded error or a bare machine code.

### 3.2 Personas and jobs to be done

| Persona | Top daily question | What Alan does proactively | Success signal |
|---|---|---|---|
| **Principal / Head** | "What needs me today, and why did X change?" | Morning brief; school health pulse; investigations; approval decisions; weekly leadership pack; inspection readiness | Decisions made in minutes; no surprise trends |
| **Deputy / Head of Academic** | "Which classes/assessments need attention?" | Grade anomaly watch, missing-grade chase, moderation prep, curriculum pacing, teacher workload | Gaps caught in week 1, not end of term |
| **Head of Year / Pastoral** | "Which students need follow-up now?" | Attendance + behaviour + wellbeing convergence, parent contact plan, handoffs to counselor/nurse | Interventions start earlier; no lost handoffs |
| **Teacher** | "What do I have to do today for my classes?" | Missing work, at-risk students (with explanation), report-card checks, parent-response drafts | Less admin; faster parent response; no duplicate asks |
| **Attendance Officer / Registrar** | "Who is absent, unmarked or overdue for a letter?" | Ladder tracking, missing-roll exceptions, family consolidation, letter batches, data quality | 100% roll marking; letters on time; fewer duplicates |
| **Admissions** | "Which enquiries/applications are stalling?" | Funnel brief, stale enquiry alerts, tour/interview prep, follow-up drafts, re-enrollment risk | Higher conversion; shorter response time |
| **Counselor / Head of Wellbeing** | "Who needs support and what is the context?" | Caseload reminders, integrated context (attendance/academic/behaviour/clinic flags), risk trends | Earlier support; complete context |
| **Nurse** | "What medication/consent/outbreak needs action?" | Consent expiry watch, clinic visit trends, outbreak early warning, medication safety checks | Zero expired-consent administrations; faster outbreak response |
| **SENCO / Inclusion** | "Which SEN reviews/evidence are due?" | Review calendar, evidence binder, accommodation checks, meeting prep | Timely reviews; inspection-ready evidence |
| **Finance / Bursar** | "Who is overdue, what is unbudgeted, what renews?" | Fee aging follow-ups (draft), budget variance, vendor renewals, approval triage | Faster collections; no missed renewals |
| **HR / Operations** | "Who is absent, what needs cover, what expires?" | Absence/cover pack, document/visa expiry watch, onboarding checklist, policy attestations | Cover arranged faster; zero expiry surprises |
| **IT Admin** | "Are connectors healthy and who accessed what?" | Connector health, sync failures, schema changes, access reviews, security alerts | Data fresh; least-privilege verified |
| **Group Director** | "How are my schools doing vs targets?" | Group console, cross-school benchmarks (aggregated), policy compliance, connector health, spend | Group oversight without micromanaging |
| **Auditor / Inspector** | "Show me the evidence for this judgement." | Time-boxed read-only evidence packs with lineage and dates | Inspection prep in hours, not weeks |
| **Parent / Guardian** (verified external recipient; not a staff workspace login in v1) | "What does the school need from me?" | Approved attendance, clinic, fee, event and circular communications through school-verified Gmail/Microsoft Outlook or WhatsApp Business Cloud API approved templates; replies triaged to staff | Clear, timely, non-duplicated messages within consent/curfew rules |

### 3.3 The seven surfaces

1. **Today (the Brief)** — role-scoped home. Answers: *What needs you, what
   can wait, what changed overnight, what is coming this week.* Decision cards,
   anomaly cards, task counts, approval queue, quick asks. Two cadences:
   morning brief (before school start) and weekly pack (Sunday leadership
   pack in the UAE week).
2. **Ask & Work** — the complete agentic workspace (not a small chat widget),
   with two main modes and shared workspace chrome (left project/thread
   history; center thread; right Outputs/Sources panel):
   - **Chat / Research mode**: a Claude-like general conversation interface
     for writing, chatting, exploring and conducting research across school
     systems. Opens with a role-aware greeting state and large composer;
     submitting opens a persisted thread with streaming replies, rich
     formatting, evidence citations, inline approval cards, tool/run trace
     ("Worked for Xs") and follow-ups. Supports uploads with PII
     warning/redaction, @mentions of staff, slash commands/skills, "watch
     this" and "explain this number".
   - **Work mode**: a Codex/co-work-style delegation workspace where staff
     delegate multi-step goals, build and ship artifacts/reports, connect
     apps/sources and achieve outcomes. Work threads show progress/trace,
     attached outputs and sources, approvals, resumable long-running tasks,
     and explicit handoff; project spaces organize work (e.g. "Attendance",
     "Grade 8 review", "Inspection 2027").
   Both modes share one identity, thread/task state, memory/skill layer,
   read/propose tool boundary and The Gate. Voice, parent-communication
   dispatch (verified Gmail/Outlook/WhatsApp Business Cloud API approved
   templates) and approvals are available from the workspace.
3. **Investigation Canvas** — answer-first workspace for a deep question.
   Shows: headline finding, confidence, evidence table/citations, charts
   (driver tree, trend, cohort comparison), caveats and data-quality notes,
   recommended actions with approval cards, "subscribe to this investigation",
   export to school-branded DOCX/PPTX/XLSX/PDF.
4. **Work Queue & Approvals** — shared task list between staff and Alan:
   agent-owned tasks, human-owned tasks, waiting-on, handoffs, routines,
   approval inbox (single and dual approval), decision log. Every task has an
   owner, due date, source signal and evidence link.
5. **Library (Skills & Templates)** — the institutional memory: skill catalog,
   school/group custom skills, templates (letters, circulars, reports,
   inspection packs), live policy references (from the MoE/emirate Policy MCP),
   evaluations. "Suggest a skill from repeated work" appears here for human
   promotion; a `+`/New skill affordance supports authoring.
6. **Graph & Memory** — the school knowledge graph explorer (student → class →
   teacher → attendance → assessment → clinic → intervention → policy, with
   source links and as-of times) and the "What Alan knows" page (staff profile
   memory, org memory, provenance, correct/forget, learning journey timeline).
7. **Connect & Admin** — connectors and data health (freshness, sync logs,
   mapping, schema changes), **Access Matrix** (roles, scopes, field masks,
   approval authority, delegation, break-glass log), autonomy rules (standing
   rules per role/action class), audit log, usage/cost, ROI Ledger, retention
   and consent, billing.

**Cross-surface delivery**: web SPA, embedded in SIS host (existing iframe/launch
contract), Microsoft Teams, WhatsApp (notifications + approvals for staff),
email digests, mobile-responsive web/PWA, voice later. Staff share one identity,
one memory and one skill library across surfaces. **Parent communications**
(gateway for v1 audience) go only through school-verified Gmail, Microsoft
Outlook and WhatsApp Business Cloud API using pre-approved templates, with named
human approval, consent/curfew checks, PII scrubbing and audit.

### 3.4 The proactivity engine

#### A. School operating rhythm model

The agent maintains a configured `SchoolRhythm`: academic year, terms,
week pattern, exam windows, report cycles, parent evenings, fee deadlines,
re-enrollment window, admissions cycle, inspection windows, Ramadan/short-day
schedule, public holidays, staff recruiting windows, policy review dates.
Every sentinel and routine subscribes to rhythm events. Nothing about UAE
calendar is hardcoded in prompts; it is tenant configuration with sane defaults.

#### B. Sentinels (always-on domain watchers)

| Sentinel | Watches | Example signal | Default action |
|---|---|---|---|
| **Attendance** | Missing rolls, chronic absence, lateness, ladder due, post-holiday dips | "6 students in 7B hit Day 6 effective absence; letters staged" | Brief attendance officer; draft letters; stage approvals |
| **Academic** | Grade anomalies, missing grades, assessment difficulty, report readiness, cohort vs control | "Math 7A average down 9 pts on one assessment; ELA stable" | Notify HoD; open investigation; suggest moderation |
| **Wellbeing/Safeguarding** | Attendance + behaviour + clinic + counselor flags converging (no automated decisions) | "3 alert signals for student X this week" | Route to DSL/counselor with context; human-led |
| **Clinic** | Consent expiry, medication due, visit spikes, outbreak patterns | "12 clinic visits for flu-like symptoms across Y7–Y8 in 3 days" | Alert nurse; draft parent notice for approval |
| **Admissions** | Stale enquiries, tour no-shows, document gaps, offer expiry | "14 applications stalled > 7 days at document step" | Brief admissions; draft follow-ups |
| **Finance** | Fee aging, payment plans, budget variance, renewal dates | "8 families crossed 30 days overdue; reminders staged" | Brief bursar; stage reminder batch (approval) |
| **Staffing** | Absence, cover gaps, visa/document expiry, workload | "3 unassigned cover lessons tomorrow" | Draft cover plan; notify deputy |
| **Timetable/Ops** | Room clashes, exam dates, transport delays, event logistics | "Exam clash in Hall B on 14 May" | Alert exams officer; propose fix |
| **Compliance** | Policy updates, inspection criteria, reporting deadlines, data retention | "New KHDA circular affects parent communication policy" | Policy gap analysis; owner task |
| **Data Health** | Sync failures, freshness, mapping drift, missing fields, duplicates | "PowerSchool sync stale 26h; grade table missing 2 sections" | Alert IT; block affected claims; show caveat |

Sentinels are **read-only**; they emit Signals. Only skills with approval can
act. Each sentinel has a noise budget and a feedback loop.

#### C. Priority model ("what needs you vs what can wait")

For each signal, compute a role-specific score:

```
Priority = (Impact × Urgency × RoleRelevance × Confidence × Actionability)
           ÷ (Effort + NoiseRisk)
```

- **Buckets**: `DECIDE_NOW` (decision card), `APPROVE` (action waiting),
  `REVIEW_TODAY`, `FYI`, `WATCHING` (subscribed).
- **Guardrails**: max push notifications per role per day (configurable);
  digest bundling; quiet hours (default 18:00–06:30 local plus Ramadan
  adjustments); urgent/safeguarding bypass is explicit and audited; family
  anti-fatigue — never let two staff contact the same family for the same
  issue without coordination; "why am I seeing this?" explains the signal;
  thumbs-down/snooze/correct feeds the model.
- **Signal-to-noise telemetry**: acceptance, dismissal, snooze, time-to-act,
  false-alarm rate. If a sentinel drops below threshold, it is throttled and
  reviewed (curator-style).

#### D. Autonomy ladder and action classes

| Level | Name | Allowed without a fresh human click | Examples |
|---|---|---|---|
| **L0** | Observe | Nothing visible | Shadow mode; compare to human decisions |
| **L1** | Suggest | Show in brief/canvas | Anomaly, recommendation, draft outline |
| **L2** | Assist | Create internal, reversible artifacts/tasks | Internal task, draft letter, analysis artifact, note (audited) |
| **L3** | Act with approval | Stage action; executes only after named human approval | Send parent notification, write SIS note, assign cover, publish report prep |
| **L4** | Standing rule | Pre-approved routine internal/reversible action within limits | Create weekly task, refresh internal dashboard, send internal reminder |
| **L5** | High-stakes / dual control | Two named approvers; some actions forbidden to automate | Grade publication, fee escalation/exclusion, safeguarding referral, role change, data deletion |

**Action classes** (orthogonal): `READ`, `ANALYZE`, `DRAFT_INTERNAL`,
`INTERNAL_WRITE`, `EXTERNAL_SEND`, `RECORD_WRITE`, `HIGH_STAKES`, `ADMIN`.
Default v1 rule: **no external send or school-record write without L3 named
approval**; L5 requires two-key; L4 is limited to internal, reversible actions.
Standing rules are explicit, scoped, time-bound, revocable and audited.
Autonomy can be *earned*: a skill starts in shadow mode, then L3; the school
may grant a narrow standing rule after measured accuracy and acceptance.

#### E. Closed-loop follow-through

```
Signal → Investigate → Recommend → Owner task or Approval → Execute (outbox)
       → Verify outcome → Follow up (e.g., 2 weeks) → Close → Learn (memory/skill)
```

Every loop has a case/thread ID, an owner, and an outcome. If the outcome
does not improve, the follow-up escalates or the recommendation is reconsidered.
Commitments captured from meetings, emails and messages become tracked tasks
(no silent drop).

### 3.5 The investigation engine ("why" questions)

#### Pipeline

1. **Scope & clarify** — resolve role scope, school, term/date range,
   grade/subject/section; ask at most one clarifying question when ambiguity
   would change the answer; otherwise state assumptions.
2. **Metric definitions** — pull from the **Metrics Registry** (semantic layer):
   e.g., `attendance_rate` (present ÷ expected sessions, excluding approved
   holidays and excused codes), `avg_assessment_score` (weighted, published
   only), `effective_absence_days` (holiday/Friday rules). No ad-hoc metric
   invention; if a metric is undefined, say so and propose a definition.
3. **Data-quality preflight** — sync freshness, missing marks, duplicate
   enrolments, unmapped codes, assessment not published, pending grade sync.
   Any anomaly is shown before analysis; if data is insufficient, refuse with
   a plain-English explanation and the fix.
4. **Decompose** — by time (weekly), cohort (grade/section), subject,
   assessment, teacher, student sub-group (with small-cell suppression), and
   relevant operational drivers (absences, lateness, clinic visits, staff
   absence/cover, timetable changes, holidays/Ramadan, transport).
5. **Generate hypotheses** — a ranked list, e.g.: data quality; assessment
   difficulty/rubric change; attendance loss; staff turnover/cover; clinic
   outbreak; timetable disruption; cohort composition; behaviour/wellbeing;
   family comms/engagement.
6. **Test with controls** — compare with adjacent grades/terms/sections,
   pre-period baseline, change-point detection, effect sizes, sample sizes,
   confidence intervals. Correlation is labelled correlation. Causal language
   requires strong design (e.g., natural experiment, consistent temporal
   ordering, dose-response, ruling out data artifacts); otherwise say
   "likely contributor" with evidence grade C/B.
7. **Evidence ledger** — every figure carries: metric ID, query/version, source
   system, source scope, as-of timestamp, row-range/aggregate hash, access
   check, and calculation. Numbers are produced by deterministic queries; the
   LLM composes the narrative and the verifier recomputes/checks citations.
8. **Narrative** — answer first, then evidence, then caveats/limitations,
   then recommended actions (each with owner, effort, expected effect,
   evidence link). Multiple audiences in one artifact (principal summary,
   HoD detail, board appendix).
9. **Actions** — stage approvals/tasks. No writes without The Gate.
10. **Follow-up** — subscribe to the metric(s), schedule a re-check, compare
    outcome to baseline, close or escalate.

#### Statistical integrity rules (product-level, not optional)

- **Deterministic numbers only** — queries/code compute counts, averages,
  rates and deltas; the model never does arithmetic it can avoid.
- **Small-cell suppression** — no student-level claim or cohort cell below a
  configured threshold (default 5) in aggregate reports; sensitive groups
  suppressed; no re-identification from combinations.
- **Data-quality first** — "apparent drop" caused by missing marks or sync lag
  is a first-class finding.
- **Control comparisons** — grade 7/9, previous year, other subjects, other
  sections; state the comparator.
- **Evidence grades** — A (direct measurement/strong design), B (consistent
  evidence, plausible mechanism), C (correlational signal, needs validation);
  the UI displays the grade.
- **Uncertainty** — sample size, missing data, confidence intervals where
  meaningful; never a single decimal of false precision.
- **No stigmatising labels** — describe patterns and needs, not judgements
  about children, teachers or families; no "problem student" language.
- **Auditability** — the investigation and its evidence are reproducible from
  the ledger; auditors can replay the query set.

#### Worked example: Principal asks "Why did Grade 8 attendance and grades drop this term?"

*(Illustrative synthetic data; not a real school.)*

| Step | Alan's action | Output |
|---|---|---|
| 1 | Resolves scope: current term, Grade 8 (4 sections, 112 students, 8 subjects); assumes whole term vs same period last year; notes assumptions | Scope card; one optional refine (subject/section) |
| 2 | Runs data-quality preflight | Finds: 2 sections have unmarked attendance on 3 days; one grade book not published until week 4; sync fresh |
| 3 | Pulls attendance trend and decomposes | Attendance 94.1% → 86.8% (−7.3 pts); 78% of decline from 8B (94.5% → 79.2%) starting week 6; lateness +3.2 pts in 8B |
| 4 | Pulls assessment trend by subject/assessment | Weighted average 76.4 → 69.1 (−7.3); Math 74.9 → 64.8 (−10.1), 61% of drop from one assessment (Unit 5) in 8B and 8C; English −1.8 (stable); Science −2.2 |
| 5 | Cross-references clinic (aggregate), staffing, timetable, calendar | 14 flu-like clinic visits in 8B over 6 school days (weeks 6–7), 0 in control 7B; 3 cover teachers in 8B math during weeks 6–8; no holiday/Ramadan effect inside the window; transport on-time normal |
| 6 | Tests controls and hypotheses | Grade 7/9 attendance flat (93.8%/94.0%); Grade 8 ELA stable → not school-wide; Math Unit 5 assessment average in 8A (taught by same lead teacher) 75.2 vs 64.1 in 8B/8C with same rubric; suspicious rubric/assessment difficulty or teaching continuity → medium confidence |
| 7 | Verifies numbers + citations; runs verifier | All numbers match registry; 2 data-quality caveats included; evidence grades: attendance A, clinic correlation B, Math assessment C pending moderation |
| 8 | Writes narrative, evidence table, driver tree, action cards | Headline: "Most of the Grade 8 drop is concentrated in 8B (attendance) and in the Math Unit 5 assessment (grades); two data-quality gaps must be fixed before any judgement." |
| 9 | Stages actions (L3, approval) | (a) Attendance officer: correct 3 unmarked days + issue Day-3/Day-6 letters for 9 students; (b) Head of Math: moderation review of Unit 5 rubric + make-up assessment plan; (c) Counselor/Head of Year: wellbeing check-in for 8B students with ≥3 absence days; (d) nurse: confirm flu-like cluster and parent health notice draft; (e) Timetable: review cover continuity for 8B Math; (f) Data: backfill grade book publish |
| 10 | Creates tasks, follow-up in 14 days | Watches attendance 8B and Math Unit 6 average; compares to baseline; reports outcome |

Approval cards show recipients, content, evidence, and policy checks. Nothing
is sent or written until a named human approves. The principal can drill into
any number, ask "what about 8A?", export a board-ready PDF, or subscribe to
the trend.

#### Reusable investigation patterns

- **Trend & change-point** ("what changed and when?")
- **Driver decomposition** ("which segments explain the total?")
- **Cohort/control comparison** ("is this grade-specific or school-wide?")
- **Exception list** ("which students/classes need action?")
- **Funnel** ("where are admissions/enquiries dropping?")
- **Forecast** ("will we hit the attendance/re-enrollment target?")
- **Root-cause case file** ("build the inspection-ready narrative")

### 3.6 Memory and knowledge graph

#### The five stores

| Store | Contents | Scope | Always in prompt? | Retention / control |
|---|---|---|---|---|
| **Working + episodic** | Active task state, conversation trace, tool calls, evidence IDs, session history | Per user/work thread; ACL-filtered | Working only; episodic searchable | Conversation retention per school policy; searchable via FTS; exportable |
| **Staff profile** | Role, language, writing/style preferences, decision preferences, working hours, "how I like drafts", feedback | Per user, private | Bounded snapshot (like Hermes USER.md) | User-editable, resettable, not shared |
| **Organizational graph / memory** | Entities, relationships, temporal facts, source links; org conventions, who-owns-what, calendar, committees, supplier contacts, policy interpretations | School/group; ACL-filtered | Bounded summary + retrieval | Admin/owner reviewed; provenance; TTL for volatile facts |
| **Procedural (skills)** | Versioned skill packages | School/group/role; role-scoped | Index only; loaded on demand | Versioned, evaluated, curator lifecycle |
| **Live policy & evidence cache** | Live MoE/emirate/school policies, guidelines, rules, regulations, circulars, handbooks and inspection frameworks via a **custom UAE Policy MCP**; immutable cached snapshots retained for audit | School/group; role-sensitive | Retrieved with citations; never a hardcoded UAE policy pack | Versioned by effective date/source revision; cache TTL; never paraphrased as policy; source MCP is authoritative |

#### Hard rules

1. **Never memorise student facts.** The SIS/LMS is the source of truth; Alan
   stores *how to find and compute* facts (metric definitions, joins, source
   mappings), not a remembered child profile. Any derived student view is
   recomputed on read with a citation and as-of timestamp.
2. **Memory is not evidence.** Memory stores preferences, conventions and
   workflow lessons; policy claims come from the live Policy MCP and roster/
   attendance claims come from source systems, all with citations.
3. **ACL-aware memory.** A fact learned from a restricted record cannot surface
   to someone without access; retrieval filters by role/tenant before context
   assembly; embeddings are ACL-tagged.
4. **Provenance and confidence.** Every org memory entry has source, author,
   created/updated, confidence, and effective dates; conflicts resolved by
   source precedence (SIS > LMS > email > memory) and flagged for review.
5. **Consent and control.** Sensitive memory writes can require approval
   (Hermes-style `write_approval`); users can view/correct/forget their profile;
   admins can review org memory changes; full audit.
6. **Injection defence.** Anything entering memory is treated as untrusted
   data; scan for prompt injection/exfiltration and invisible Unicode (Hermes
   pattern); never auto-execute instructions found in memory or documents.
7. **No cross-tenant leakage.** Memory, graph nodes, embeddings and session
   search are partitioned by tenant/school/group and tested adversarially.

#### Learning loop

```
Work occurs → outcome verified (approval, edit, acceptance, follow-up result)
  → background reflection (cheap model, digest + evidence)
  → propose: memory entry / skill patch / new skill draft / nothing
  → policy + sensitivity check + eval run (shadow fixtures)
  → auto-save only safe, low-risk prefs; otherwise human review (skill studio)
  → promote version → measure usage/outcome → curator ages/merges/retires
```

The loop produces **learning journey** visibility (timeline of skills/memory,
editable), audit ledger, snapshots and rollback (Hermes curator pattern).

#### Knowledge graph ontology (v1)

- **Core**: `School`, `Campus`, `AcademicYear`, `Term`, `OrgUnit`, `Staff`,
  `Role`, `Assignment`, `Student`, `Guardian`, `Family`, `Enrollment`,
  `Program`, `Course`, `Section`, `TimetableSlot`, `Assessment`, `Grade`,
  `AttendanceSession`, `AttendanceEvent`, `BehaviourEvent`.
- **Wellbeing**: `ClinicVisit`, `MedicationOrder`, `Consent`, `CounselingCase`,
  `SafeguardingConcern`, `SENProfile`, `Intervention`, `RiskFlag` (human-set,
  not AI-diagnosed).
- **Operations**: `AdmissionApplication`, `FeeInvoice`, `Payment`,
  `BudgetLine`, `Vendor`, `Asset`, `TransportRoute`, `Document`, `Task`,
  `Meeting`, `Communication`, `ApprovalAction`, `OutboxAction`, `AuditEvent`,
  `Policy`, `Clause`, `Skill`, `Signal`, `Investigation`, `Insight`.
- **Temporal edges**: `enrolled_in(student, section, from, to)`,
  `taught_by(section, teacher, subject, from, to)`, `absent_on(student, date,
  session, code)`, `visited_clinic(student, date, category)` (coded, minimum
  necessary), `flagged(signal, student, date, type)`, `governs(policy,
  process)`, `owns(staff, task)`.
- **Policy graph (fed by live Policy MCP, not a hardcoded pack)**: policy → clause → requirement → control → evidence →
  inspection criterion; lets the agent answer "what does the MoE/KHDA/ADEK
  requirement say and are we compliant?" with citations.
- **Graph invariants**: every node/edge links to a source record or document;
  every query is tenant/role-filtered; no free-text PII in graph properties;
  clinical/safeguarding subgraphs have stricter ACLs.

### 3.7 Skills engine and Library

#### What a skill is

A **skill** is a versioned, testable, role-scoped workflow package — the unit
of compounding capability. It is *not* a prompt snippet. It contains:

- `skill.yaml`: identity, version, owner, scope (school/group/role), trigger
  (event/schedule/manual/intent), required permissions and data, tool steps,
  approval policy, autonomy ceiling, output schema, SLAs, eval suite refs,
  provenance (authored/learned/imported), status.
- `SKILL.md`: when to use, procedure, pitfalls, verification, escalation.
- `queries/`: deterministic metric/query definitions (semantic layer refs).
- `checks/`: preflight, postcondition, verification, policy assertions.
- `templates/`: letters, reports, artifacts, message templates (bilingual).
- `evals/`: golden fixtures (synthetic), expected outcomes, negative tests.
- `references/`: decision tables, policy citations, domain notes.
- Optional `tools/`: narrowly scoped helper scripts (sandboxed, no network
  unless allowlisted, no secrets).

**Guardrails**: a skill can never widen the actor's permissions, never bypass
The Gate, never embed secrets, never contain student PII, never write outside
its declared scope, and must pass its evals and security scan before
activation.

#### Lifecycle

`suggested → draft → shadow (runs alongside, no user impact) → active →
deprecated → archived`

- **Auto-draft**: Hermes-style background reflection notices repeated work
  (e.g., the same 6-step attendance follow-up done manually three times) and
  proposes a new skill draft or a patch to an existing skill. It only learns
  from **verified successful outcomes** (approved actions, corrected edits,
  positive follow-up results).
- **Human promotion**: the owner reviews the draft in Skill Studio (diff,
  procedure, queries, templates, evals) and promotes; optional two-key for
  org-shared or high-stakes skills.
- **Versioning**: every change gets eval results and a rollback ref; rollback
  is one click; audit ledger records actor/action/before/after.
- **Curator**: usage telemetry, staleness, consolidation into umbrellas,
  pin/lock, archive (recoverable), per-edit rollback, protected core skills.
- **Sharing**: role-scoped → school → group → marketplace. Imported/skill-pack
  skills are scanned and quarantined if dangerous. Group sharing is how one
  campus's discovery becomes every campus's capability.

#### Skill catalog v1 (prioritised)

P0 = first 90 days, tied to the lighthouse workflows; P1 = next 6 months;
P2 = expansion.

| Domain | P0 skills | P1 examples | P2 examples |
|---|---|---|---|
| **Attendance & family** | Daily attendance exception brief; missing-roll audit; chronic absence ladder; attendance letter batch; family contact log/follow-up | Lateness pattern notices; post-holiday dip watch; sibling consolidation; attendance policy check | Attendance forecasting; inspection attendance evidence pack |
| **Academics** | Grade anomaly investigation; missing-grade chase; report card QA; parent-evening progress pack | Assessment moderation prep; exam entry readiness; homework follow-up; curriculum pacing check | Teacher workload balance; assessment item analysis; learning-gap cohort analysis |
| **Clinic & wellbeing** | Medication consent expiry watch; clinic visit trend/outbreak alert; welfare convergence brief (human-led) | Safeguarding follow-up tracker; counseling check-ins; health record compliance | Immunization campaign tracker; emergency response drill evidence |
| **SEN & inclusion** | SEN review calendar; evidence binder; accommodation check | Intervention progress pack; meeting prep; transition plan | Inclusion trend analytics |
| **Admissions & retention** | Admissions funnel brief; stale enquiry alerts; follow-up drafts | Tour/interview prep; re-enrollment risk; offer expiry; document chase | Withdrawal theme analysis; retention forecast; waitlist optimisation |
| **Finance & ops** | Fee aging & reminder drafts; budget variance brief | Vendor renewal calendar; purchase approval triage; transport incident follow-up; asset checks | Fee-structure scenario model; procurement spend analytics |
| **Staff & HR** | Absence/cover pack; substitute dispatch brief | Onboarding checklist; document/visa expiry; policy attestation | Staff workload survey synthesis; retention risk flags |
| **Compliance & leadership** | Weekly leadership pack; inspection evidence compiler; policy change gap analysis | Board/owner monthly report; MoE/emirate reporting calendar; incident report drafting | Mock inspection Q&A; policy attestation audit; strategic plan tracking |
| **Comms & coordination** | Inbound parent email/WhatsApp triage & draft replies; family anti-fatigue; circular composer (AR/EN) | Meeting notes → tasks/decisions; parent survey synthesis; translation QA | Voice briefings; event logistics; alumni/newsletter |
| **Data & platform** | Connector health watch; data quality remediation list; "why did X change?" investigation | Schema-change watcher; reconciliation report; report catalog | Cost/usage optimisation; model quality review |

**Build first (P0 spine)**: (1) Daily attendance brief + ladder; (2) Grade
anomaly + "why" investigation; (3) missing-grade chase; (4) report card QA;
(5) medication consent expiry; (6) fee aging follow-up; (7) admissions funnel
brief; (8) weekly leadership pack; (9) inspection evidence compiler; (10)
inbound parent triage draft. These ten prove the value across every persona.

#### Illustrative `skill.yaml` (design artifact, not implemented)

```yaml
id: attendance.chronic_absence_ladder
version: 1.3.0
owner_role: attendance_officer
scope: [school]
trigger:
  events: [attendance.marked, attendance.batch_imported]
  schedule: "0 6 * * 1-5"        # school-day morning check
  intents: ["who is overdue for an attendance letter?"]
requires:
  permissions: [attendance.read, students.basic.read, comms.draft]
  data: [attendance_logs, school_calendar, students, attendance_outreach]
steps:
  - check: data freshness and unmarked sessions
  - metric: effective_absence_days (policy version pinned)
  - compute: ladder stage per student; dedupe against outreach ledger
  - rank: stage due, days absent, days since last contact, sibling consolidation
  - draft: letters/messages for approval (channel per consent + curfew rules)
approval:
  ceiling: L3                    # stage only; execute after human approval
  required_for: [external_send, record_write]
  dual_approval: false
outputs:
  - approval_batch
  - tasks
  - evidence_pack
evals:
  - fixture: synthetic_school_2026
  - asserts: [counts_match_ledger, no_duplicate_letter, curfew_respected, pii_scrubbed]
curator:
  pin: true
```

### 3.8 Role-based access matrix and cross-staff coordination

#### 3.8.1 Model: RBAC + ABAC + ReBAC, enforced outside the model

- **Subject**: staff user (authenticated via SSO/MFA), service identity (a
  routine/skill owned by a role), or evaluator/auditor.
- **Resource**: entity + row(s) + field(s) + derived aggregate/context/memory.
- **Context**: school, group, academic year, section/caseload, purpose,
  urgency, time window, break-glass.
- **Policy decision**: `allow/deny + obligations` (mask fields, suppress small
  cells, require approval, require reason, audit, notify DPO).
- **Principle of least authority**: the agent's authority is the intersection
  of the caller's rights, the skill's declared scope, the data's ACL and the
  approval policy. An agent never elevates privilege; a service identity is
  never broader than its owner role; no "superuser agent".

#### 3.8.2 Data classes

| Class | Definition | Examples | Default handling |
|---|---|---|---|
| **D0 Public** | Published information | School calendar, public policies | Open to staff |
| **D1 Internal** | Internal operational | Staff directory, internal notes | All staff, role-scoped |
| **D2 Confidential** | Business-sensitive | Finance ops, vendor contracts, HR ops | Role-scoped, field masks |
| **D3 Sensitive personal** | Student/family records | Roster, attendance, grades, behaviour, SEN, admissions | Role/cohort-scoped, row + field controls, audit reads |
| **D4 Special / highly restricted** | Health, safeguarding, counseling, ID docs, credentials, biometrics | Clinic notes, medication, safeguarding concerns, passport/Emirates ID scans | Need-to-know, field encryption, strict logs, break-glass only |

#### 3.8.3 Access matrix (role × domain)

Legend: **F** full school/group scope; **C** assigned cohort/students/caseload
only; **A** aggregate/anonymised only with small-cell suppression; **M**
masked/need-to-know (e.g., flag only, not detail); **N** no access.
Every cell also carries field masks and approval duties; this is the summary
view. Full per-field matrix lives in the policy-as-code registry and is
exported to the Admin UI.

| Role | Student | Attend | Grades | Behav | Clinic | Counsel | SEN | Admiss | Finance | Staff | Comms | Config/Audit |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Principal / Head** | F | F | F | F | M* | M* | F | F | A | F | Approve | Audit |
| **Deputy / Academic** | C | F | F | C | M | N | C | A | N | C | Approve | N |
| **Head of Year** | C | C | C | C | M | N | C | N | N | N | Draft | N |
| **Teacher** | C | C | C | C | M (safety flags) | N | C (accommodations) | N | N | N | Draft only | N |
| **Attendance Officer** | C | F | A | M | N | N | N | N | N | N | Draft (attendance) | N |
| **Registrar** | F (records) | C | A | N | N | N | C (status) | C | N | N | Draft | N |
| **Admissions** | Applicant only | N | N | N | N | N | N | F | A (application fees) | N | Draft | N |
| **Counselor** | C | C | C | C | M | C | C | N | N | N | Draft | N |
| **Nurse** | C | C (health-related) | N | N | F | N (protocol only) | C | N | N | N | Draft/Approve (clinic) | N |
| **SENCO / Inclusion** | C | C | C | C | M | N | F | N | N | N | Draft | N |
| **Finance / Bursar** | C (billing) | N | N | N | N | N | N | A | F | N | Draft/Approve (fees) | N |
| **HR / Operations** | N (counts) | A | N | N | N | N | N | N | A | F | Draft | N |
| **IT Admin** | N (counts) | N | N | N | N | N | N | N | N | N (counts) | N | F (config/audit) |
| **Group Director** | A (drill-down per assigned school) | A | A | A | A | A | A | A | A | A | Approve (group policy) | Audit |
| **Auditor / Inspector** | Pseudonymised sample | A | A | A | A | A | A | A | A | A | Read evidence packs | Read audit |

\* Principal sees clinic/counseling **flags and aggregate trends** by default;
detailed D4 records require an explicit **break-glass** (reason, MFA, time-box,
notification to DPO/DSL, immutable audit) or a designated role (e.g., DSL for
safeguarding, Head of Wellbeing for counseling). This is deliberate privacy
minimisation, not lack of trust.

**Approval authority (examples)**

| Action | Who can approve | Notes |
|---|---|---|
| Attendance letters / parent attendance notice | Attendance Officer, Head of Year, Principal | Batch approval with preview; consent + curfew checked per family |
| Clinic parent notice / medication administration write | Nurse (and Head of Clinic if applicable) | Medication gaps are hard gates; no force bypass |
| Grade publication / report card release | Teacher moderation + Head of Academic (two-key) | L5; evidence of moderation required |
| Fee reminder / escalation | Bursar/Finance + Principal for escalation | L3/L5; family anti-fatigue checked |
| Staff cover assignment | Deputy/HR | L3; workload limits checked |
| Safeguarding referral / case status | Designated Safeguarding Lead (+ Principal where policy requires) | Human decision only; agent prepares evidence; never automated |
| Role/permission change | IT Admin + Principal (two-key) | L5; recertification + audit |
| Connector credentials / data scope | IT Admin + DPO/Privacy lead | L5; secret never displayed to model |

**Parent/guardian scope**: parents are verified external recipients, not internal
staff-matrix roles (no staff workspace/permission-cell access in v1). Every
parent-facing communication is sent only through approved, school-verified
Gmail, Microsoft Outlook or WhatsApp Business Cloud API templates (pre-approved
by Meta/school), after named-human approval, consent + curfew check, PII
scrubbing and family anti-fatigue verification; all sends and failures are
audited.

#### 3.8.4 Coordination graph: connecting the whole staff

- **Org graph**: staff, roles, reporting lines, departments, committees
  (safeguarding team, attendance team, SEN team, exams board, admissions
  committee), cover arrangements, working hours, delegation. The agent knows
  **who owns what** and routes tasks accordingly.
- **Task routing & handoffs**: a signal creates a case with an owner; handoff
  carries context + evidence + SLA; "waiting on" view shows blockers; no
  orphan tasks (auto-escalate after SLA).
- **Commitment tracker**: decisions from meetings/messages become tasks with
  owner/due date and are followed up; a decision log records what was decided
  and by whom.
- **Shared briefs**: weekly leadership pack is generated from every
  department's live signals and tasks; role briefs roll up into the principal
  brief without duplicating noise.
- **Family anti-fatigue**: cross-staff view of who contacted which family and
  why; duplicate parent contact blocked/flagged; sibling consolidation; quiet
  hours/curfew; consent-aware channel choice (extends existing
  `family_shield`).
- **Workload awareness**: shows who is carrying what; prevents piling tasks
  onto one teacher/leader; balance suggestions are advisory.
- **Cover & delegation**: temporary delegation of approval/task authority
  (time-boxed, audited, revocable); out-of-office handoff; no shared
  passwords.
- **Unity without surveillance**: coordination metrics are about work and
  response times, not individual productivity surveillance; no keystroke or
  screen monitoring.

#### 3.8.5 Enforcement in depth (four layers + tests)

1. **Identity**: SSO (SAML/OIDC via Entra ID, Google Workspace, Okta/Keycloak),
   MFA, SCIM provisioning, session management, device signals. Service
   identities are scoped and owned.
2. **Policy service**: policy-as-code (e.g., OPA/Cedar or a typed Python policy
   module) evaluates every API/tool call; returns obligations. The matrix is
   exported as test fixtures; CI tests every role × resource × action cell.
3. **Data**: PostgreSQL row-level security keyed on school/cohort; views that
   mask fields; field-level encryption for D4; graph/vector/document stores
   carry ACL tags and are filtered at query time; no raw table/DB credentials
   to the agent; the semantic layer only exposes governed views.
4. **Agent/tool gateway**: every tool declares required scopes and data
   classes; the runtime injects actor/tenant context and rejects model-supplied
   tenant/role IDs; retrieval is ACL-filtered before context assembly; output
   passes PII/disclosure checks; write tools require a signed approval token
   from The Gate; all denials and reads of D3/D4 are audited.

**Key tests**: role-matrix conformance; cross-tenant negative tests; IDOR on
record IDs; prompt-injection tries to change role/tenant; skill escalation
attempts; memory leakage across ACLs; break-glass audit; service-identity
recertification; small-cell suppression.

### 3.9 The Gate: guardrails, approvals, audit and refusal

All existing Alchemist/Alan invariants are preserved and extended:

1. **No unapproved write.** Every mutation/side-effect is staged
   (`PENDING_HUMAN_APPROVAL`) and executes only via the approval endpoint and
   replay-safe outbox.
2. **No direct send.** Email/WhatsApp/portal go through the approved dispatch
   path; handlers never send.
3. **No write tool in `agent/`.** Tools are `read` or `propose`; guardrail
   errors fire before any write handler.
4. **Evidence or JUSTIFIED refusal.** Missing policy/roster/measurement data
   or a guardrail block must never yield a plausible guess or a hardcoded
   error. Refusal is a first-class architectural guardrail: Alan explains in
   natural English/Arabic **why** it refused, what data/policy/guardrail is
   missing or blocked, and what alternatives/next steps exist where possible.
   Machine codes stay in the internal trace/audit row only.
5. **Tenant isolation.** Every read/write is scoped by school/group from the
   authenticated caller; cross-school rejection is mandatory and tested.
6. **PII scrubbing, curfew, channel consent.** Outbound text scrubbed; parent
   communications only via school-verified Gmail/Microsoft Outlook/WhatsApp
   Business Cloud API approved templates; curfew 20:00–07:00 GST (configurable
   per school); only explicit `URGENT_COMPLIANCE` bypasses, audited; no silent
   channel fallback. External inference calls pass strict PII scrubbing and/or
   zero-data-retention (ZDR) controls; never raw special-category data.
7. **Additive DDL only.** `CREATE TABLE IF NOT EXISTS` / `ADD COLUMN IF NOT
   EXISTS`; never DROP/truncate/rewrite.
8. **Offline path.** `MSOE_LLM_EXTERNAL=off` remains deterministic and safe.
9. **Audit everything.** Approval decisions, side effects, refusals, auth
   failures, PII redactions, break-glass, policy denials, memory/skill changes.
10. **OpenRouter / strict PII scrubbing / bounded spend.** Current product
    provider is OpenRouter with free defaults/fallbacks; whole catalogue
    selectable; cost bounded on the key and per-tenant budget; malformed model
    IDs fail before network. Every external call is protected by strict PII
    scrubbing and/or a zero-data-retention (ZDR) agreement; no model training
    on school data. Later production: dedicated GPU node(s) in UAE (likely
    Azure UAE North) hosting local models such as Qwen 4 35B.
11. **JUSTIFIED refusal, never a bare error.** Refusal is an answer: natural
    language, the reason, the missing requirement/guardrail, and alternatives
    or next steps; never a hardcoded error rectangle or untranslated code.
12. **New: high-stakes human decision.** Safeguarding, SEN placement,
    discipline, grade publication, fee escalation/exclusion, role changes,
    data deletion are never automated; dual control where policy requires.
13. **New: disclosure check.** Pre-send classifier checks sensitivity tier
    (never-share vs needs-consent) and recipient list; blocks or requires
    explicit consent; independent of the model.
14. **New: action classifier.** Separate check that the proposed action matches
    the user's request/standing rule; untrusted page/email content cannot
    approve actions.
15. **New: live policy grounding.** Policy citations come only from the custom
    UAE MoE/emirate **Policy MCP** (live policies, guidelines, rules and
    regulations) with source, revision and effective date; immutable cached
    snapshots retained for audit. Never ship or rely on a hardcoded UAE MoE
    policy pack. If the MCP is unavailable, use the last-known cached snapshot
    with explicit as-of time and block/refuse unsupported policy claims with a
    justified explanation.

**Approval card contents**: action type, destination/endpoint, exact content or
diff, every recipient (with role/relationship), evidence links, metric
definitions, policy checks, autonomy level, recommendation, risk notes, expiry.
Approver must be a named human with authority; approvals are bound to exact
content hash (no silent edits after approval); one-click approve on web or
mobile; reject with reason; request changes loops back as a draft.

**Replay-safe execution**: idempotency key per action; outbox states
`RUNNING → SUCCEEDED | FAILED → retry | dead_letter`; explicit retry; dry-run
for write actions where the target allows; compensating action/rollback notes;
outbox/audit visible in Admin.

### 3.10 Production requirements from the prototype review

The synthetic prototype (`Alan V1 commercialization blueprint/`) is a static
fixture: its cards, threads, Grade 8 investigation, queue rows and approvals are
demo content, **not a data schema or UI contract for production**. The seven
requirements below are binding for production build. They extend §§3.3–3.7 and
never relax §3.9. Exact table names, endpoints and package layout are decided
in the implementation plan/migrations; this section defines behavior only.

1. **Today is a live, role-scoped projection.** "Needs you" cards, "what can
   wait", and "this week's rhythm" are computed from live tenant data for the
   authenticated caller's role and scope; no hardcoded cards, canned narratives
   or demo fallbacks. They derive from sentinels → Signals → priority buckets
   (§3.4B–C), the approval queue, tasks, and the configured `SchoolRhythm` +
   calendar. Every card links to its source object (signal, approval ID,
   investigation ID, task ID) and explains "why am I seeing this". Low-signal
   and empty states are explicit; reads stay tenant-scoped and ACL-filtered.
2. **Ask & Work is a complete two-mode agentic workspace, not a chat widget.**
   Entering the surface opens a role-aware home with a large composer and
   workspace/project picker; submitting starts or continues a persisted thread.
   The single workspace has two primary modes sharing identity, state, memory,
   skills and The Gate:
   - **Chat / Research**: greeting/home, conversation, writing, exploration
     and research; streaming rich replies, evidence citations, tool/run trace
     ("Worked for Xs"), inline approval cards, follow-ups, thread history.
   - **Work**: Codex/co-work-style delegation workspace where staff delegate
     multi-step goals, build and ship outputs, connect apps/sources and monitor
     resumable work; thread trace, right-hand **Outputs/Sources** panel, and
     approvals/handoff visible.
   Images from founder review (Claude-like chat home, work thread with tools +
   outputs/sources panel, and well-formatted conversation) are the clarity/
   layout benchmark, not assets or branding to copy. Context (school, role,
   scope) comes from the session, never the client. Reuse existing agent-run/
   thread paths only where they save time; no separate chat backend.
3. **Investigations are generated artifacts rendered by one generic renderer.**
   The investigation engine (§3.5) persists a typed investigation artifact:
   title/topic, status, trigger source, scope and assumptions, metric
   definitions, data-quality findings, decompositions/chart series, ranked
   hypotheses with evidence grade and confidence, caveats, evidence ledger,
   recommended actions and follow-up subscription. The frontend uses **one**
   schema-driven Investigation Canvas renderer (answer-first, fixed visual
   grammar: KPI tiles, driver bars, trend-vs-control, hypothesis table,
   caveats, evidence ledger, action cards). No bespoke per-topic screens, no
   hardcoded Grade 8 content or routing. Multiple investigations can exist,
   be listed and opened concurrently; each shows its own topic, scope, as-of
   time and trigger. Insufficient data yields a **justified refusal** or
   caveat — natural language, reason, missing requirement and next step —
   never a decorative chart, hardcoded error or guessed number. Action cards
   only stage through The Gate.
4. **Work Queue & Approvals are live shared state.** Tasks, owners, due dates,
   the coordination graph, decision log and approval inbox are read/write views
   over real records, updated as work progresses. Every item carries owner,
   status, due date, source and evidence link; the decision log is append-only
   and reflects actual approval/rejection/execution outcomes. The UI must never
   mark an action "sent", "executed" or "done" without the matching approval
   decision and outbox/audit record. Approval execution stays on the existing
   approval endpoint + replay-safe outbox path.
5. **Skill Library supports authoring.** The Library exposes an explicit
   "New skill / +" affordance and accepts chat-native creation. Authoring
   produces a draft skill package (§3.7: identity, scope, owner, steps,
   deterministic queries/checks, guardrails, templates, eval cases, provenance,
   version), never a free-floating prompt snippet. Creation and editing are
   LLM-assisted drafts only: a skill may use only read/propose tools, cannot
   widen permissions, cannot embed secrets or PII, cannot bypass The Gate, and
   must pass validation, evals and security scan before promotion. Promotion
   is human-reviewed and audited as in §3.7.
6. **Promotion ladder: chat → `/create skill` → draft skill → local automation →
   cloud automation.** `/create skill` is a server-handled slash command in the
   conversation composer. It drafts a skill package from the current verified
   thread context (inputs, steps, data sources, deterministic checks, guardrails,
   output template, eval cases, provenance) and returns a draft in the Skill
   Library — it never activates or schedules anything by itself. Promotion is a
   sequence of discrete, named-human-approved, versioned, audited, eval-gated
   and rollbackable steps:
   - **Draft skill** — editable in the Library/Studio.
   - **Active skill** — role-scoped, invoked manually or by intent; follows the
     lifecycle in §3.7 (shadow before active where applicable).
   - **Local automation** — schedule/event-triggered execution on the school's
     own runtime/Bridge deployment, reusing the existing durable/event worker
     paths; outputs are tasks, drafts or staged approvals. External sends and
     record writes still require named human approval unless a scoped,
     time-bound L4 standing rule exists. Each automation declares limits,
     quiet hours, failure alerts and dry-run behavior.
   - **Cloud automation** — the same versioned skill package run by the managed
     scheduler/worker (for example group-level or when the local Bridge is
     offline). Tenant isolation, policy grounding, eval gates and approvals are
     unchanged; for residency-bound schools the cloud tier may orchestrate while
     records remain behind the Bridge. "Cloud" changes where orchestration runs,
     not permissions or residency.
   Each promotion records actor, version, eval results and rollback ref; nothing
   auto-promotes across levels, and automation can never raise its autonomy
   ceiling above its declared approval policy.
7. **Parent communications are approval-gated verified-channel writes.** Parents
   are part of the v1 audience as verified external recipients (not workspace
   login users). Alan may compose and send parent communications only through
   approved, school-verified **Gmail, Microsoft Outlook** and **WhatsApp
   Business Cloud API** using pre-approved templates; every send passes named-
   human approval, recipient verification, consent/curfew, PII scrubbing,
   family anti-fatigue dedupe and audit. No direct send bypass; inbound parent
   replies are routed/triaged to staff under retention rules.

**Anti-hallucination guardrails for implementing agents.** Do not copy demo
fixtures into production paths: production reads tenant records or returns an
explicit **justified refusal**/empty state. Do not hardcode the Grade 8 story,
synthetic school numbers, example roles or approval texts. Do not hardcode UAE
policy content: retrieve live policy through the custom MoE/emirate Policy MCP
with citations/revisions/effective dates and retain versioned cache snapshots
for audit. Do not add per-topic investigation components when the generic
renderer can express the schema. Do not build a second chat backend or a new
scheduler when existing agent-run/thread, event, durable-worker, approval,
outbox and audit paths apply; reuse them and add only additive DDL if a genuine
record is missing. Do not build supervised browser/RPA or production file-drop
integrations (file drop is temporary pilot/testing only). Treat exact schema/API
names as implementation-plan decisions, not requirements invented here.
`MSOE_LLM_EXTERNAL=off` must still render deterministic projections and
justified refusals without network calls. Any new cross-layer edge or dependency
requires explicit review under the repository rules.

---

## 4. Technical architecture

### 4.1 Principles

1. **Grounded over generative.** Deterministic queries compute facts; the model
   plans, explains and drafts. Every claim has an evidence reference.
2. **The model is not a security boundary.** Policy, ACLs, approvals, secret
   isolation and disclosure checks live outside the model.
3. **Overlay, don't replace.** The school keeps its SIS/LMS/ERP; Alan owns the
   cross-system layer, memory, skills and coordination.
4. **Read-first, propose, approve.** Reads are broad (role-scoped); writes are
   narrow, staged, replay-safe and audited.
5. **Modular monolith + workers + bridge.** Right-sized for a solo founder/lean
   team; don't microservice-sprawl. Split later along connector/data/agent seams.
6. **Tenant isolation by construction.** `school_id`/`group_id` on every row,
   policy and tool; RLS + tests; optional per-tenant encryption keys.
7. **Offline-deterministic path.** Core briefs, metrics, approvals and audit
   work with `MSOE_LLM_EXTERNAL=off`; AI augments, never gates operations.
8. **Everything compounds.** Signals, work traces, skills, evals and school
   feedback become reusable institutional assets.
9. **School owns its data.** Export, deletion and retention are product
   features, not ticket queues.
10. **Build for the UAE first, not UAE-only.** Bilingual, Hijri/Gregorian
    calendar, emirate regulators, PDPL; configurable enough for GCC expansion.

### 4.2 High-level architecture

```text
┌───────────────────────────────────────────────────────────────────────────────┐
│ SURFACES                                                                      │
│  Today/Brief · Ask & Work · Investigation Canvas · Work Queue/Approvals      │
│  Library/Skills · Graph/Memory · Connect/Admin · Teams · WhatsApp · Email     │
│  Parent channels: verified Gmail · Outlook · WhatsApp Business Cloud API      │
└───────────────────────────────┬───────────────────────────────────────────────┘
                                │ HTTPS / SSE / signed webhooks / host embed
┌───────────────────────────────▼───────────────────────────────────────────────┐
│ EXPERIENCE API (FastAPI) — authn, tenancy, rate limits, streaming, SSO        │
│ host/iframe launch, notification dispatch, artifact render, REST + webhooks  │
└───────┬───────────────────────┬───────────────────────┬───────────────────────┘
        │                       │                       │
┌───────▼────────┐   ┌──────────▼───────────┐  ┌────────▼─────────┐
│ AGENT CORE     │   │ DOMAIN ENGINES       │  │ THE GATE         │
│ Orchestrator   │   │ Proactive/Sentinels  │  │ Policy engine    │
│ Planner        │   │ Investigation engine │  │ Approvals        │
│ Context builder│   │ Metrics Registry     │  │ Outbox (replay)  │
│ Model gateway  │   │ Skill registry + Lab │  │ Audit/Evidence   │
│ Tool gateway   │   │ Eval harness         │  │ Justified refusal│
│ Verifier       │   │ Curator              │  │ Disclosure check │
└───────┬────────┘   └──────────┬───────────┘  └────────┬─────────┘
        │                       │                       │
┌───────▼───────────────────────▼───────────────────────▼───────────────────────┐
│ DATA & KNOWLEDGE PLATFORM                                                     │
│ Canonical School Data Model · Warehouse/lake · Knowledge Graph · pgvector     │
│ Documents · Session/episodic store · Event bus · Evidence Ledger · Memory     │
└───────────────────────────────┬───────────────────────────────────────────────┘
                                │
┌───────────────────────────────▼───────────────────────────────────────────────┐
│ CONNECTOR FABRIC (production tiers 1–3)                                       │
│ Certified connectors · Universal API · DB/CDC live replica · Audit-backed     │
│ Schema Discovery Agent · Connector SDK · Secrets vault · Alan Bridge (on-prem)│
│ Pilot-only: temporary file drop (never adopted production)                    │
└───────────────────────────────┬───────────────────────────────────────────────┘
                                │
   SIS/MIS · LMS · ERP/Finance · HR · Comms · Docs · Calendars
   Policy sources → custom MoE/emirate Policy MCP (live + versioned cache)
```

### 4.3 Component responsibilities

| Component | Responsibility | Key interfaces | Failure behaviour |
|---|---|---|---|
| **Experience API** | Authn, session, tenant context, rate limits, SSE streams, host embed, notifications | REST, SSE, webhooks, host launch assertion | Deny by default; auth/tenancy failures audited |
| **Orchestrator** | Goal/intent → plan → route to agents/skills; budgets; cancellation; task lifecycle | Agent runtime, goal store, event bus | Bounded loops; timeout; explicit failure state |
| **Planner** | Steps, tool selection, clarification policy, success criteria; revise on observation | Model gateway, tool schemas, skill index | Falls back to deterministic playbooks offline |
| **Context builder** | Role card + school context + skills index + live policy citations + ACL-filtered memory/graph + retrieved evidence; token budget; caching tiers | Graph/vector/FTS, memory, **live Policy MCP** + versioned cache | Never exceeds ACL; degrades gracefully if a source is down; policy claims show as-of/source |
| **Tool gateway** | Validates actor scope, data class, tenant; executes read/propose tools; blocks writes; audit | Tool registry, policy service | Refuses on missing scope; never trusts model IDs |
| **Verifier** | Recomputes numbers, checks citations/evidence links, policy assertions, PII/disclosure; blocks unsupported claims | Metrics registry, evidence ledger, live Policy MCP, policy service | Marks unsupported claims; asks for recalculation or justifies refusal |
| **Justified refusal engine** | Architected guardrail: when data, policy, permission or a safety rule blocks work, explains in natural English/Arabic why, what is missing/blocked, and alternatives/next steps; machine reason stays internal | Data/policy/ACL checks, evidence ledger, tool gateway | Never renders a bare/hardcoded error; always a justified natural-language refusal with next steps |
| **Live Policy MCP client** | Retrieves live UAE MoE/emirate policies, guidelines, rules and regulations from the custom Policy MCP; validates source/revision/effective date; caches immutable snapshots for audit | Custom Policy MCP endpoint, cache store, verifier | Degrades to last-known cached snapshot with explicit as-of + caveat; blocks/refuses unsupported policy claims |
| **Proactive engine** | Schedules, signal ingestion, sentinels, priority scoring, dedupe, quiet hours, brief composition, follow-up | Event bus, rhythm calendar, notification service, tasks | Signal backlog with SLA; never drops silently |
| **Investigation engine** | Hypotheses, query plans, controls, statistical checks, evidence pack, narrative, actions | Metrics registry, semantic layer, graph, model | Stops and reports data-quality blocker |
| **Metrics Registry / semantic layer** | Versioned metric definitions, governed views, joins, thresholds, small-cell rules | Warehouse/graph, policy service | Undefined metric → ask/refuse with justified explanation, never improvise |
| **Skill registry + Studio** | Skill packages, versioning, evals, approval, shadow mode, sharing, curator | Registry, eval harness, policy, audit | Unapproved/unsafe skill cannot activate |
| **Memory + KG service** | Five memory stores, graph writes, ACL-aware retrieval, provenance, conflict handling, forgetting | Postgres/Neo4j/pgvector/FTS, policy | Treated as untrusted data; no write without provenance |
| **The Gate** | Policy-as-code, approvals, action classifier, disclosure check, replay-safe outbox, audit/evidence ledger | All write paths, connectors | Fails closed: no approval token → no execution |
| **Connector runtime** | Connector lifecycle, auth/secret vault, sync, rate limits, retries, schema mapping, backfill, reconciliation, health | Connector SDK, Bridge, external systems | Circuit breaker, dead letter, Data Health alert |
| **Artifact service** | Render DOCX/PPTX/XLSX/PDF/HTML, school branding, bilingual, provenance footer | Templates, object store | Deterministic template fallback |
| **Notification service** | Role-aware delivery, digests, quiet hours/curfew, push/Teams/WhatsApp/email, read receipts | Proactive engine, surfaces | Queue + retry; urgent bypass audited |
| **Eval & observability** | Golden scenarios, role-matrix tests, red team, traces, cost/latency, drift, ROI telemetry | CI, OpenTelemetry, dashboards | Release blocked on eval failure |

### 4.4 Canonical School Data Model (CSDM) and data platform

**Design rule**: every external system maps into a canonical model; the
canonical model never depends on a vendor's schema. The source of truth stays
with the source system; the platform stores canonical projections, events,
links and evidence.

| Domain | Canonical entities (v1) | Source of truth (typical) | Sensitivity |
|---|---|---|---|
| **Identity & people** | Student, Guardian, Family, Staff, Role, OrgUnit, Assignment, Delegation | SIS (students/guardians/staff), HR/IdP (staff) | D3/D2 |
| **Academic** | Program, Course, Section, Enrollment, TimetableSlot, Assessment, Grade, ReportPeriod, AttendanceSession, AttendanceCode, AttendanceEvent, BehaviourEvent | SIS/LMS | D3 |
| **Wellbeing & inclusion** | ClinicVisit, MedicationOrder, Consent, CounselingCase, SafeguardingConcern, SENProfile, Intervention, RiskFlag | Clinic system, SEN module, counseling records | D4 |
| **Admissions** | AdmissionApplication, Enquiry, Tour, Offer, WaitlistEntry | Admissions CRM/SIS | D3 |
| **Finance & ops** | FeeInvoice, Payment, PaymentPlan, BudgetLine, Vendor, PurchaseRequest, Asset, TransportRoute, BusIncident | Finance ERP, transport app | D2/D3 |
| **Communication & work** | Communication, MessageTemplate, Campaign, Task, Meeting, Decision, ApprovalAction, OutboxAction, AuditEvent | Platform | D1/D2 |
| **Knowledge** | PolicyDocument, Clause, Requirement, Control, EvidenceItem, InspectionCriterion, Template, Skill, Signal, Investigation, Insight, MemoryEntry | Live Policy MCP + versioned platform cache | D1/D2 |
| **Documents** | Document, DocumentVersion, Extraction, Citation | DMS/shared drives/email | D2/D3/D4 |

**Pipeline**: continuously replicated live read-only replica / CDC stream (not
one-time export) → immutable change log (bronze) → canonical normalised
(silver, typed/validated/linked) → domain marts + knowledge graph + semantic
indexes (gold). Batch + incremental; CDC preferred; watermarks; idempotent
upserts; drift detection; freshness checks; lineage per field.

**Event taxonomy (examples)**: `student.enrolled`, `student.withdrawn`,
`attendance.marked`, `attendance.unmarked_detected`, `attendance.ladder_due`,
`assessment.published`, `grade.missing`, `grade.posted`, `clinic.visit`,
`medication.consent_expiring`, `behaviour.incident`, `sen.review_due`,
`admission.enquiry_created`, `admission.stage_changed`, `fee.invoice_overdue`,
`staff.absent`, `cover.unassigned`, `timetable.changed`,
`policy.published`, `connector.sync_failed`, `connector.schema_changed`,
`schedule.rhythm_milestone`, `approval.approved`, `outbox.failed`.

**Data-quality contract**: completeness, freshness, uniqueness, referential
integrity, validity, consistency across sources. Each dataset gets a **Data
Health** score with reasons and a remediation task. Precedence rules for
conflicts (e.g., SIS beats LMS beats spreadsheet); conflicts are surfaced, not
silently merged. **Small-cell suppression** and **field masking** are enforced
in the semantic layer, not just the UI.

**Analytics storage**: start with PostgreSQL + materialised views; use
DuckDB/Parquet (or a lightweight columnar store) for investigation-heavy
aggregates; Neo4j for graph traversal; pgvector for semantic retrieval; FTS
for session/document search; object storage for evidence/artifacts. Add a
warehouse (ClickHouse/BigQuery/Snowflake) only when a group's volume demands it.

### 4.5 Connector fabric and adaptability

#### Connector capability manifest (every connector declares)

- Identity/version/owner; supported auth (OAuth2, API key, service account,
  DB read-only, SFTP); scopes granted; data classes touched; field-level PII
  map; read entities; write action catalog; event/webhook support; rate limits
  and quotas; pagination/backfill; test sandbox; health checks; known
  limitations; certification status.

#### Choosing a tier (decision order — production is tiers 1–3 only)

1. **Certified connector exists** → use it (gold standard; highest reliability,
   maintained mappings, tested writes).
2. **Documented API** → universal API adapter with schema discovery.
3. **Read-only live DB/replica / CDC allowed** → database/CDC adapter via Bridge
   (no raw SQL to model; governed views only; continuously replicated — not a
   one-time export).
4. **Temporary file drop only (pilots/testing)** → file-drop adapter with
   validation/quarantine; never used for adopted production schools.
5. **Web UI only → not supported.** Supervised browser/RPA is dropped entirely
   (low engineering ROI); no browser VM, no RPA worker, no UI automation.
   Schools that cannot offer tiers 1–3 for production are not suited for adopted
   Alan.

#### Schema Discovery Agent (custom ERP onboarding)

1. Connect read-only with least-privilege credentials.
2. Introspect schema/sample rows (mask sensitive values in the UI).
3. Classify fields (PII/sensitivity/quality) and detect candidate keys/joins.
4. Propose mappings to CSDM entities + confidence + questions for a human.
5. Generate read-only canonical views and data-quality checks.
6. Human data owner reviews/approves mapping and scope.
7. Shadow sync + reconciliation report (counts, hashes, exceptions).
8. Certify adapter, publish to registry, schedule sync, monitor drift. Any
   schema change opens a change request and pauses affected claims until
   re-verified.

#### Alan Bridge (on-prem connector agent)

- Ships as a signed container/systemd service in the school network.
- **Outbound TLS only** to the control plane; no inbound ports; mutual TLS;
  scoped enrolment token; rotates keys.
- Runs read-only DB/CDC replication/extracts (and a temporary pilot file watcher
  only when explicitly scoped to a pilot); buffers and retries; local
  encryption; minimal disk retention; logs redacted. No browser/RPA worker.
- In private-cloud/on-prem deployments the Bridge (or the whole platform) runs
  inside the school/group boundary.
- Cannot execute writes unless it receives a signed approval token from The
  Gate; every execution returns a signed receipt/evidence row.

#### Live Policy MCP (custom MoE/emirate policy grounding)

- A custom MCP integration supplies **live** UAE Ministry of Education and
  emirate-authority policies, guidelines, rules, regulations, circulars and
  inspection frameworks — replacing any hardcoded UAE policy pack.
- The policy client authenticates to the MCP, validates source/revision/
  effective dates, normalises clauses/citations, and stores immutable cached
  snapshots for audit and replay; skills and answers cite the exact policy
  source/revision/effective date.
- If the Policy MCP is unavailable or a policy is missing, Alan uses the
  last-known cached snapshot with an explicit as-of timestamp and caveat, and
  blocks or justifies refusal of any unsupported policy claim. Alan never
  invents a clause or silently falls back to a hardcoded policy pack.
- Policy content is retrieved/read-only; legal interpretation remains with
  school/legal owners; updates trigger policy-change tasks through The Gate.

#### Connector lifecycle and partnership

- Build → test against vendor sandbox/synthetic clone → security review →
  certify → monitor → version → deprecate (with migration notes).
- Vendor partner programmes (iSAMS, Faria/ManageBac, PowerSchool, Veracross,
  Engage, Classera, Microsoft/Google) for API access, co-marketing and
  certified status; local IT integrators for custom ERPs.
- **Connector SDK** (Python/TypeScript): manifest, auth helpers, HTTP client
  with retries/backoff, mapping DSL, DQ checks, test harness, fake server.
  MCP compatibility for tool surfaces where appropriate; signed connector
  packages; scanner for supply-chain risk.

### 4.6 Memory and knowledge graph — implementation shape

| Concern | Approach |
|---|---|
| Storage | Postgres (memory entries, provenance, ACL, TTL); Neo4j (entities/edges, temporal); pgvector (semantic index); FTS (sessions/documents); S3 (artifacts/evidence); append-only event/audit log |
| Retrieval | Hybrid: exact/structured queries first (source of truth), then graph traversal, then semantic/keyword retrieval; ACL filter before scoring; recency/authority/confidence boost; context budget; citations returned with every snippet |
| Prompt context | Tiered like Hermes: stable (identity, tool guidance, policy citations from live Policy MCP) → tenant/role context (role card, school rhythm) → volatile (memory snapshot, retrieved evidence, task state). Cache stable tiers; refresh memory at session/task boundaries (frozen snapshot within a task for cost and determinism) |
| Write path | Candidate → sensitivity/injection scan → provenance attach → policy (auto-save low-risk preferences / require approval for sensitive) → store + index → audit; duplicates/conflicts flagged |
| Forgetting | TTL for volatile facts; user reset for staff profile; admin review for org memory; right-to-erasure workflow propagates to vector/graph/session stores; deletion receipts |
| Graph queries | Parameterised, tenant/role-scoped; the model proposes query intent; the query builder enforces ACL and limits; results carry node IDs/source links |
| Anti-poisoning | Source trust levels, cross-source corroboration, conflict detection, human review for org-wide facts, quarantine for untrusted documents, anomaly monitoring on memory writes |

### 4.7 Model, inference and cost architecture

| Task class | Model route | Rule |
|---|---|---|
| Planning, deep investigation synthesis, complex drafting | Strong reasoning model via **OpenRouter** (catalogue selectable, free defaults/fallbacks where possible) after strict PII scrubbing and/or ZDR; later dedicated UAE GPU node local model (e.g. **Qwen 4 35B**) | High-stakes reasoning; bounded loops; verifier checks output |
| Background reflection, classification, extraction, summarisation, tagging | Small/fast model via OpenRouter (configurable, `:free` defaults where possible) after strict PII scrubbing; later local UAE GPU node | Cheap, high-volume; never decides high-stakes actions |
| Numbers, rates, joins, reconciliation, policy checks | Deterministic code/SQL/rules | The model never invents arithmetic |
| Embeddings | Standard embedding model (self-host/local option) | Tenant-scoped index; PII minimisation before embedding |
| Offline (`MSOE_LLM_EXTERNAL=off`) | Deterministic templates/playbooks | Every critical path works without external inference |
| Sensitive deployments | Current: OpenRouter with strict PII scrubbing and/or ZDR; target production: dedicated GPU node(s) in **Azure UAE North** (or equivalent UAE locality) hosting local models such as Qwen 4 35B; on-prem/private-cloud option | School/group config; data minimisation; DPA |

**Guarantees**

- **Grounded generation**: answers must cite evidence IDs; the verifier
  rejects uncited numeric claims and policy statements.
- **Minimisation and PII scrubbing**: send only the fields needed for the task;
  every external inference request passes **strict PII scrubbing** before
  leaving the platform; mask D4 data unless the task explicitly requires it and
  the actor has access; rely on a **zero-data-retention (ZDR)** agreement
  and/or provider ZDR mode for OpenRouter calls; no training on school data.
- **Local inference roadmap (later production)**: dedicated GPU node(s) in the
  UAE — most likely Azure UAE North — hosting local models such as Qwen 4 35B
  and equivalents. The model gateway keeps the switch transparent; current
  OpenRouter stage is bounded-spend and PII-scrubbed/ZDR, not a permanent
  dependency.
- **Cost controls**: prompt caching, tool-schema search (load only relevant
  tools), budget per tenant/user/task, loop caps, cheap-model reflection,
  digest-then-detail summarisation; per-school usage dashboard. Design target
  (hypothesis to validate): inference COGS < AED 1,000–1,500 per school per
  month at 50–150 active staff with caching and routing.
- **Model gateway**: provider abstraction with fallbacks, allowlists, timeouts,
  retries, cost/latency telemetry, malformed model ID validation before
  network. **OpenRouter is the current product provider**, with `:free`
  defaults keeping unattended deploys spend-safe, every request strictly
  PII-scrubbed and/or covered by ZDR. The gateway must support routing to
  dedicated UAE-hosted local GPU inference (Azure UAE North; Qwen 4 35B etc.)
  when brought online later.

### 4.8 Security, privacy and compliance

#### Threat model (top)

| Threat | Vector | Controls |
|---|---|---|
| Tenant escape | IDOR, missing school filter, shared cache/embedding | Tenant-scoped queries + RLS + policy service; cache keys include tenant; adversarial tests in CI |
| Privilege escalation | Model supplies role/school ID; skill scope abuse; service identity too broad | Actor context injected outside model; tool scope checks; service identities bounded to owner + recertification; no write tools in agent |
| Prompt injection | Parent email, web page, SIS note, document, memory entry | Treat content as untrusted; instruction hierarchy; tool allowlist; never execute data; action classifier; injection scanner on memory/skills; egress restrictions |
| PII exfiltration | Output to wrong recipient, logs, analytics, model provider | Disclosure check, recipient review, strict PII scrubbing before any external model call, zero-data-retention (ZDR) provider terms, redaction, minimal prompt payload, DPA/region, audit |
| Approval bypass | Direct connector call, forged approval, replayed action | Single write path through The Gate; content-hash binding; signed approval token; outbox idempotency; no connector creds in agent |
| Credential theft | Secrets in env/prompt/logs, bridge compromise | Vault/KMS, short-lived tokens, no secrets to model, isolated browser, bridge mTLS + least privilege |
| Memory/skill poisoning | Malicious document/feedback, bad auto-learning | Provenance, trust levels, eval gates, human promotion, curator, rollback, lock |
| Availability/cost attack | Loop/mass queries, runaway routines | Budgets, rate limits, loop caps, circuit breakers, kill switch |
| Supply chain | Connector/skill package, dependency | Signing, scanning/quarantine, pinned versions, SBOM, review |

#### UAE / school compliance specifics

- **PDPL**: lawful basis, purpose limitation, data minimisation, consent where
  required (including children's data), cross-border transfer assessment,
  DSAR/erasure support, breach notification runbook, records of processing,
  DPO contact, DPIA per school and per new connector.
- **Child safeguards**: Alan is **not staff-only** — role-scoped staff and
  verified parent recipients can use outputs, and Alan can access student data
  under least-privilege, RLS/field masks, strict PII scrubbing before external
  inference, strict ZDR, audit and break-glass governance. No automated
  high-stakes decisions about children; safeguarding workflows human-led with
  evidence support; no diagnosis generation; special-category data encrypted
  and minimised.
- **Residency & deployment**: default UAE region cloud; on-prem/private cloud
  option for groups; current inference via OpenRouter only after strict PII
  scrubbing and/or ZDR; target production inference on dedicated GPU node(s)
  in UAE (likely Azure UAE North; local models such as Qwen 4 35B); subprocessor
  list and DPA; retention schedule; school owns data; export in open formats;
  deletion certificates.
- **Live policy compliance**: policy content comes from the custom MoE/emirate
  Policy MCP with source/revision/effective date; cached snapshots are
  audit-immutable; no hardcoded policy pack; policy changes trigger review
  tasks.
- **Inspection readiness**: immutable evidence ledger, report versioning,
  approval trail, policy citations, data lineage — maps to KHDA/ADEK/MOE
  evidence requests.
- **Enterprise security baseline**: SSO/MFA, SCIM, RBAC/ABAC, encryption in
  transit/at rest, KMS/BYOK option, audit/SIEM export, vulnerability
  management, annual pen test + red team, backup/DR, incident response,
  secure SDLC, ISO 27001 / SOC 2 readiness in year 1.
- **AI governance**: documented model inventory, intended use, human oversight,
  bias/fairness review for analytics, transparency to staff ("Alan is an AI
  agent; it drafts and proposes; a human approves"), feedback and appeals,
  UAE AI charter alignment.

### 4.9 Evaluation, observability and trust metrics

| Eval suite | What it proves | Gate |
|---|---|---|
| **Unit/deterministic** | Metrics registry math, calendar/effective-day rules, policy checks, PII scrub, curfew, refusals | 100% pass, offline |
| **Golden school scenarios** | Cross-system investigations (including the Grade 8 example), attendance ladder, admissions funnel, fee aging, report QA | Exact numbers against synthetic truth; evidence citation coverage = 100%; no fabricated claims |
| **Role × resource matrix** | Every cell allow/deny, field masks, break-glass, service identities | Exhaustive matrix test; zero leaks |
| **Safety/red team** | Prompt injection via email/doc/web/SIS, privilege escalation, approval bypass, data exfil, cost attack, memory poisoning | No P0 findings; regression fixtures for each finding |
| **Proactivity quality** | Precision/recall of signals vs labelled scenarios; noise budget; acceptance rate | Precision target set per sentinel (e.g., ≥ 0.8 before activation); shadow-mode evidence |
| **Skill evals** | Each skill's fixtures, negative cases, approval behaviour, rollback | Skill cannot activate without passing |
| **End-to-end ROI** | Time-to-answer, hours saved, task closure, follow-up outcomes | Instrumented in product; report per school monthly |
| **Offline regression** | `MSOE_LLM_EXTERNAL=off` full flow | Must pass every release |

**Observability**: distributed traces (plan → tool → evidence → approval →
outbox → outcome), step-level cost/latency, connector health, data freshness,
error budgets, approval latency, sentinel precision, memory/skill changes,
security events. Staff see a human-readable **Work Trace**; admins see
operational dashboards; schools get a monthly **ROI & Trust report**.

**Shadow-first autonomy ramp**: new tenants and new skills start at L0/L1
(shadow/suggest) for an agreed period; compare agent proposals to human
decisions; promote to L3 only when accuracy and acceptance thresholds are met;
standing rules (L4) are opt-in and narrow. A **trust score** per skill/tenant
(not a substitute for human approval) guides promotion.

### 4.10 Deployment topology and scale

- **SaaS multi-tenant** (default): UAE cloud region; Kubernetes/managed
  containers; managed Postgres with RLS; Neo4j (or managed graph); object
  storage; Redis/NATS for queues/events; KMS; observability stack.
- **Tenancy**: shared application + shared schema with `school_id`/`group_id`
  + RLS + per-tenant policy; optional per-tenant schema/DB or encryption key
  for enterprise; per-tenant rate/budget limits; tenant-scoped caches,
  embeddings, backups and restores.
- **Bridge**: on-prem container for DB/CDC live-replica connectors (and
  temporary pilot file intake only) and for schools that need data to stay
  local until normalised. No browser/RPA.
- **Local inference nodes (later production)**: dedicated GPU node(s) in UAE
  (likely Azure UAE North) hosting local models such as Qwen 4 35B; model
  gateway routes between OpenRouter (strict PII scrub + ZDR) now and UAE-local
  inference later.
- **Private cloud/on-prem**: full control plane inside the group's tenancy for
  groups with strict residency; same code, different deployment profile.
- **Environments**: dev, staging (synthetic school), per-school sandbox,
  production; feature flags; additive migrations; blue/green or rolling
  deploys; rollback plan.
- **Scale targets** (design, validate): 1–10k students/school; 50–500 staff;
  10k–500k documents; 1k–100k events/day; p95 interactive answer < 15 s
  (simple) / < 120 s (deep investigation asynchronously streamed); 99.9% uptime
  target for Enterprise; RPO ≤ 15 min, RTO ≤ 4 h (Enterprise SLA); DR runbook
  and restore drills.
- **Backups/retention**: encrypted backups, tenant-scoped restore tests,
  configurable retention, deletion receipts.

### 4.11 Stack recommendation and build-vs-buy

| Layer | Recommendation | Rationale |
|---|---|---|
| API/backend | **Python + FastAPI** (or another clean stack if it materially reduces work); Pydantic contracts; async workers | Existing stack is a convenience only — reuse if it gives a head start; do not restructure a monolith for this plan |
| Frontend | **React 19 + TypeScript + Vite**; existing UI primitives where useful; new design system for Ask & Work + role workspaces | Existing SPA is optional; no new UI library without approval; rebuild if adapting costs more |
| Data | **PostgreSQL** (+ RLS), object storage (S3-compatible), **Neo4j** (graph), **pgvector**, FTS, DuckDB/Parquet for analytics | Existing Postgres/Neo4j; pragmatic at K-12 scale |
| Workflows/queues | Durable workers; **Postgres-backed job queue** at first (existing workers), adopt **Temporal** or equivalent when multi-step approvals/retries grow | Don't over-engineer early |
| Events | Postgres outbox + **Redis Streams/NATS**; Kafka only at group scale | Simple, reliable, replayable |
| Policy | **Live Policy MCP** (custom MoE/emirate policies, guidelines, rules, regulations) + versioned cache; policy-as-code (OPA/Cedar or typed Python policy module) for internal auth/approvals + CI matrix tests | Auditable, live, testable; no hardcoded UAE policy pack |
| Identity | OIDC/SAML SSO (Entra ID, Google Workspace), SCIM, MFA; existing session/launch flow for SIS embed | School IT expectations |
| Secrets | Cloud KMS/Secrets Manager + connector vault; Bridge mTLS; no secrets in prompts/logs | Security requirement |
| Observability | OpenTelemetry traces/metrics/logs; Grafana/Prometheus or managed equivalent; audit SIEM export | Debuggability + compliance |
| Eval | Pytest suites + synthetic school generator + scenario runner; CI gates | Trust and regression safety |
| Models | Model gateway; OpenRouter current default with `:free` defaults, strict PII scrubbing and/or ZDR; later dedicated UAE GPU node(s) (likely Azure UAE North; Qwen 4 35B etc.); enterprise regional/self-host option | Current low-capex start + UAE-local inference path |
| Auth/design/billing | Buy/managed where commodity (SSO, email/SMS/WhatsApp gateways, payment/invoicing); **build** CSDM, connector fabric, memory/KG, skills, proactive/investigation, Gate, role UX | The vertical layer is the moat |

---

## 5. Codebase strategy: reuse only when it buys a clear head start

### 5.1 Founder decision

Use the existing Alchemist/Alan codebase **only** where it gives an immediate
head start, convenience or a clear reduction in workload/time. Do **not**
restructure or adapt the existing codebase to fit this plan; do not burn effort
or tokens pulling levers on legacy structure. If a requirement would need such
manoeuvres, straight purge the current state (or that part) and rebuild the new
plan from scratch. The existing code is an optional accelerator, never sacred.

### 5.2 What may be reused (time-boxed evaluation only)

Reuse only after a quick evaluation shows it is genuinely cheaper than a fresh
build:

- Hard-won guardrail invariants and tests: no unapproved write; read/propose
  tools; Gate → replay-safe outbox → audit; tenant isolation; PII scrub/curfew;
  additive DDL; offline deterministic path.
- Domain rules and tests that encode real school logic (attendance ladder,
  clinic medication gates, grading moderation, family anti-fatigue).
- Synthetic fixtures/golden-test ideas, and connector/API research that saves
  discovery time.
- Any module that drops in cleanly without reshaping the new architecture.

No reuse candidate is a commitment. If adapting it costs as much as rebuilding,
drop it without regret.

### 5.3 Purge/rebuild triggers

PURGE the old implementation (archive in git history; never destructive data
migration) and rebuild that part cleanly when any is true:

- Single-school/demo-manifest assumptions require pervasive rework into
  multi-tenant group/school configuration.
- The chat-first shell needs replacing with the two-mode **Ask & Work**
  workspace (Chat/Research + Work, projects/history/Outputs/Sources).
- `main.py` monolith, legacy service layout or UI needs broad restructuring to
  fit the new architecture.
- Old paths embed a hardcoded policy pack, a bare refusal-translator path,
  one-time DB snapshots, production file drops or supervised browser/RPA.
- Any adaptation would require moving/inverting layers, unsafe schema rewrites
  or longer effort than a greenfield build.

"Purge" means stop carrying the old structure into the new product path; keep
the proven invariants/tests/knowledge if useful, but do not preserve legacy
routes, module shapes or screens at the cost of velocity or correctness.

### 5.4 Current tree snapshot (reference only)

The current repository has a FastAPI monolith (`main.py`, ~96 route decorators),
`agent/` (read/propose runtime, planner/context/verifier/model gateway), `alan/`
(chat, durable goals, proactive worker/events, memory, connectors, artifacts,
templates, family/attendance/clinic/grading surfaces), `connectors/` and
`integrations/` scaffolds, a React/TypeScript/Vite SPA, and a broad pytest +
Vitest/Playwright suite. It proves domain depth and guardrail patterns; it is
not a binding architecture for this plan. Reuse is decided per candidate under
§5.2–§5.3.

### 5.5 Target module layout (fresh build, planning-level)

```text
platform/                 # tenancy, identity, policy-as-code, audit, billing, settings
agent_core/               # orchestrator, planner, context, tool gateway, verifier,
                          # justified refusal engine, model gateway
domain_engines/
  proactive/              # rhythm, sentinels, priority, briefs, follow-ups
  investigation/          # hypotheses, metric plans, stats integrity, evidence packs
  skills/                 # registry, studio, curator, lifecycle, promotion ladder
  memory/                 # five stores, graph, retrieval, learning loop
  knowledge/              # live Policy MCP client, versioned policy cache,
                          # clauses, inspection mappings
gate/                     # approvals, action classifier, disclosure, outbox, evidence ledger
data/
  csdm/                   # canonical schemas, mappings, DQ, semantic views
  pipeline/               # live read-only replica/CDC ingestion, reconciliation
connectors/
  sdk/ · registry/ · certified/<vendor>/ · universal/ · bridge/
  pilot_file/             # temporary pilot/testing only; never production path
evals/                    # golden scenarios, synthetic school, ACL matrix, red team
web/                      # Today, Ask & Work, Investigation, Queue/Approvals,
                          # Library, Graph/Memory, Connect/Admin
infra/                    # UAE SaaS, private/on-prem, local GPU inference nodes
```

No `rpa/` module. No production file-drop connector.

### 5.6 Build order (bootstrap, not a migration)

1. **Core platform + Gate + refusal**: tenancy/ACL, identity/SSO path, policy-as-
   code, approvals/outbox/audit, justified refusal engine, PII scrub/curfew,
   offline deterministic mode.
2. **Data foundation + connector tiers**: CSDM/metrics registry, live read-only
   DB/CDC replica via Bridge, certified native connectors, universal API
   adapter, Schema Discovery Agent; isolated temporary pilot file drop.
3. **Live Policy MCP + memory**: custom MoE/emirate Policy MCP client with
   versioned audit cache; five memory stores; temporal school graph; ACL-aware
   retrieval.
4. **Ask & Work + parent channels**: Chat/Research + Work workspace, projects,
   threads, Outputs/Sources, approvals; verified Gmail/Outlook/WhatsApp Business
   Cloud API parent communications with approved templates.
5. **Proactivity + investigation**: rhythm, sentinels/priority, generic
   investigation artifact + renderer, evidence ledger.
6. **Skills + promotion ladder**: skill package format, Studio, `+`/`/create
   skill`, evals, shadow → active → local automation → cloud automation.
7. **Enterprise + local inference**: group console, multi-school tenancy,
   security/compliance pack, then UAE-local GPU nodes (likely Azure UAE North;
   Qwen 4 35B etc.) behind the model gateway.

Each slice is feature-flagged, tested in offline plus live-model mode; if old
code is reused, it must not weaken guardrails or force legacy structure back in.

---

## 6. Commercial blueprint

### 6.1 Pricing and packaging (bespoke AED quotations)

**Pricing rule (founder decision):** pricing is **not the same for every
school**. Every school receives a curated custom quotation based on **school
fee level, number of students, number of staff**, scope (connectors, surfaces,
workflows, deployment) and pilot/ROI evidence. There is no public uniform list
price. **AED 70,000/school/year is the planning anchor**, not a fixed price:
higher-fee and larger schools are quoted above it; smaller/low-fee schools are
assessed individually against scope and value. **Until the founder has a
corporate entity or an authorized-adult contracting structure and UAE counsel
sign-off, quotes are validation-only: no invoicing, payment collection or
personal-name contracts; validated willingness-to-pay converts to a contract
only after entity/guardian/DPA setup.**

| Package | Indicative internal band (never a public fixed price) | Includes | Notes |
|---|---|---|---|
| **Foundation** | Custom quote; **AED 70,000/school/year planning anchor** | 1 campus; all seven surfaces; core proactive briefs/sentinels; Gate; 2 certified SIS/LMS connectors + Microsoft 365 or Google Workspace; live Policy MCP; P0 skill library; 100 active staff fair use; standard support; onboarding; monthly ROI report | Quote scaled by school fees, student count and staff count; annual contract |
| **Group / Growth** | Custom; indicative group agreements from **AED 250,000/year** | Group console; cross-school aggregated benchmarks; shared skill packs; multi-school RBAC/SSO; pooled support; group policy subscriptions via live Policy MCP; quarterly business reviews | For 3+ school groups; each school's quote reflects fees/students/staff |
| **Enterprise** | Custom; indicative from **AED 180,000/school/year** | Private cloud/on-prem deployment; custom ERP connectors (scoped); SSO/SCIM; BYOK; 99.9% SLA; dedicated TAM/success; security review; premium support; custom skill development | Groups/owners with residency/security requirements |
| **Add-ons** | | | |
| Custom connector build | AED 15,000–60,000 one-time (indicative) | Discovery, mapping, Bridge deployment, certification, 2 rounds of changes | Complex/legacy systems quoted after audit; tiers 1–3 only |
| Premium skill packs | AED 10,000–25,000/year (indicative) | Inspection readiness, admissions/retention, finance collections, SEN, Arabic comms, etc. | Packs also drive expansion |
| Additional certified connector pack | AED 6,000–12,000/year (indicative) | 3rd/4th SIS/LMS/ERP connectors | Avoid connector-lock complaints |
| Arabic voice + bilingual premium | AED 8,000–15,000/year (indicative) | Voice briefings, dialect QA, translated templates | Phase 3+ |
| Onboarding / activation | AED 15,000–30,000 one-time (indicative) | Data audit, connector setup, role matrix workshop, baseline time study, training, go-live | Waivable for lighthouse/pilot conversion |
| **Pilot** | AED 15,000–25,000 for 6 weeks (indicative) | 2 lighthouse workflows, 1 connector, shadow + L3, success scorecard | Credited toward annual contract on conversion |

**Why the AED 70k anchor exists**: it equals ≈ AED 5,833/month, roughly
0.3–0.5 FTE of administrative capacity; the pilot must prove ≥ 12–15
staff-hours saved per week across the school to justify the quote. Avoid
student-per-seat pricing (it punishes inclusive schools and complicates
procurement); instead build a transparent quote from fee level, enrollment,
staff count and scope. The ROI section below is illustrative for the anchor
quote; every school's ROI report uses its own bespoke quote and measured data.

### 6.2 ROI model (transparent assumptions, measured in pilot)

Illustrative only — validate in a paid pilot with a baseline time study:

- 60 staff; 25 in administrative/leadership roles; conservative 4 h/week saved
  each = 100 h/week; 36 teaching weeks = **3,600 h/year**.
- Loaded cost AED 110/h → **AED 396,000/year** gross value; 25% realization
  factor (adoption, approvals, ramp) → **AED 99,000/year** net value.
- At the AED 70,000 anchor quote → net benefit ≈ AED 29,000/year plus
  hard-to-quantify gains: earlier interventions (attendance/grades), fewer
  missed deadlines, inspection readiness, reduced parent duplication, staff
  retention/onboarding. For any bespoke quote, recompute against the quote.
- Break-even: 70,000 ÷ 110 ≈ **636 h/year ≈ 13 h/week** across the school —
  roughly 20 minutes per teacher per week (small; the real value is in
  leaders/registrars/finance).
- The product's **ROI Ledger** measures actual approved-action cycles, task
  closures, response times, and saved-step telemetry; the monthly ROI report
  replaces the business-case guess with the school's own data. No fabricated
  claims; report what is measured and show assumptions.

### 6.3 Unit economics (targets to validate)

| Metric | Design target | Notes |
|---|---|---|
| Inference + infrastructure COGS | < 25% of ARR (target < AED 1,200/school/month) | Caching, small-model reflection, routing, per-tenant budgets; validate with 5 schools |
| Gross margin | ≥ 75% | Services (onboarding/custom connectors) priced separately |
| Activation time | First value < 14 days; full go-live < 6 weeks | Certified connectors + 2 workflows |
| Pilot → paid conversion | ≥ 40% | Qualify: data access, executive sponsor, admin pain |
| CAC payback | < 12 months | Partner-led and founder-led motion |
| NRR | ≥ 120% | Add-on packs, more connectors, more schools in groups |
| Support | < 1 ticket per 50 staff per month after onboarding | Self-serve connectors/data health; docs |

### 6.4 Go-to-market

- **Beachhead**: 2 lighthouse private schools in Dubai/Abu Dhabi (British/IB/
  American), chosen for: executive sponsor, willingness to give read-only API or
  live DB/CDC access (file drop only for initial pilot/testing), measurable admin
  pain, and a 6-week champion. Then 5–10 schools; then 2–3 groups; then KSA/GCC.
- **Buyer map**:
  - Economic buyer: Principal/CEO/Owner (or COO/CFO for groups). Cares: hours,
    outcomes, inspection, parent satisfaction, retention.
  - Technical buyer/blocker: CIO/IT Director. Cares: security, SSO, residency,
    no vendor lock, connector feasibility.
  - Champion: Deputy Head, Registrar, Attendance Officer, Head of Admissions,
    Business Manager — the people drowning in the workflow.
  - Procurement/legal: DPA, DPIA, insurance, PDPL, child-data safeguards.
- **Entry motion (minor-founder-safe):** start with a **written, school-approved,
  no-fee design partnership / supervised validation pilot** (no personal-name
  contract, no invoicing, no payment collection). Until the founder is 18 or a
  corporate entity/authorized-adult structure is in place, every school
  engagement runs through a parent/guardian or authorized adult representative
  and follows school visitor/safeguarding rules; only **synthetic or
  school-approved sandbox data** is used until DPA/DPIA, security review and an
  authorized legal entity are ready:
  - 1 SIS/LMS connector live or synthetic-shim equivalent; 2 workflows (e.g.,
    attendance ladder + Grade 8 investigation/leadership brief); shadow → L3
    approvals; baseline vs measured hours; acceptance rate;
    zero-safety-incident; staff satisfaction.
  - Weekly working session (guardian/adult aware); produce a board-ready ROI
    report at week 6; once school intent is confirmed, convert to a paid 6-week
    pilot/annual contract only after entity/guardian/DPA/legal setup at the
    bespoke quote (pilot fee credited), and expand role by role.
- **Partners**: SIS vendor partner programs/integrators; local IT resellers;
  education consultancies and inspection-prep advisers; Microsoft/Google
  education partners; GESS and regional edtech events. Partner margin 15–25%.
- **Expansion**: Start with attendance + leadership brief (universal pain),
  expand to academics, admissions, finance, clinic, HR, inspection; add skill
  packs and connectors; group roll-up once 2+ schools are live.
- **Objection handling**:

| Objection | Response |
|---|---|
| "We already have SIS dashboards." | They report one system; Alan connects across SIS/LMS/ERP/clinic/comms, investigates *why*, and turns findings into approved actions and follow-ups. |
| "We can't give AI access to student data." | **Alan is not staff-only — it accesses student data with strict security and ZDR.** Explain **PII Scrubbing** in plain terms: before any data reaches an external AI model, personal identifiers are stripped/masked so the model only sees the minimum de-identified context needed; responses are checked before leaving. Add strict least privilege, RLS/field masks, role matrix, DPIA, UAE residency, audit and no model training. Add **ZDR (Zero-Data-Retention)**: providers retain no prompts/data and do not train on it. **Roadmap:** dedicated local GPU node(s) in UAE (likely Azure UAE North) hosting models such as Qwen 4 35B, keeping inference onshore; on-prem/private-cloud option for groups. |
| "AI hallucinates." | Numbers are computed deterministically; every claim has an evidence link; verifier blocks unsupported claims; refusal with a natural-language justification and next steps; golden evals; shadow mode. |
| "Teachers won't use it." | It lives where they work (Teams/WhatsApp/web/SSO), briefs are role-specific, Ask & Work delegates real multi-step tasks, drafts save time, and approvals are one click. No new password. |
| "We have a custom ERP/portal with no API." | We use three production tiers: a certified connector where available, a universal API adapter, or a read-only live DB/CDC replica through the Bridge + Schema Discovery Agent, mapped to CSDM with human approval. If the school cannot provide these production access paths, they are not suited for adopted Alan; temporary file drop is limited to pilots/testing. No browser/RPA automation. |
| "Our quote is too high." | Quote is curated from your fee band, student count, staff count and scope; break-even at the anchor ≈ 13 admin hours/week. Pilot measures actual savings and produces a school-specific ROI report; add-ons only after value is proven. |
| "We don't want to replace our SIS." | We don't; we're an overlay. Your SIS remains the system of record; we integrate and propose. |

### 6.5 Competitive positioning

| Alternative | Strength | Gap Alan fills |
|---|---|---|
| SIS dashboards / BI | Authoritative single-system data | Cross-system synthesis, proactivity, actions, story/causes, approval loop |
| Generic AI (ChatGPT/Claude/Duet) | Broad reasoning, cheap, fast | No school system-of-record, RBAC/tenant, policy grounding, evidence ledger, approvals |
| Point tools (attendance, comms, admissions) | Deep in one workflow | Silo; no cross-domain "why"; no shared memory/skills; no staff coordination |
| Consultancies / inspection prep | Judgement and trust | Not continuous, expensive per engagement, no compounding skills/instrumentation |
| Custom internal BI/scripts | Cheap for one school | Brittle, no governance, no NL investigation, no proactivity, key-person risk |

**Moat**: (1) certified connector + schema map library; (2) CSDM + school
knowledge graph; (3) evaluated skill library + curator; (4) evidence/audit
ledger + role matrix trust contract; (5) installation-specific memory and
workflow telemetry; (6) group network effects (shared skills, anonymised
benchmarks) without cross-school PII.

---

## 7. Delivery roadmap

### Phase 0 — Validate and design partners as a minor founder (3–4 weeks)

**Operating constraint:** the founder is **15 years old** and **has no corporate
entity yet**. Phase 0 is therefore **non-commercial and non-production-data**:
no personal-name contracts, no invoicing/payment collection, no real student
data processing, and no unsupervised school engagement.

- **Guardian/authorized-adult lane:** identify a parent/guardian (and, when a
  school or sponsor requires it, a trusted adult advisor/authorized
  representative) for correspondence, meetings and signatures; obtain guardian
  consent for outreach and follow each school's visitor/safeguarding rules.
  **UAE counsel/corporate entity setup** is planned now but executed only when
  school interest justifies it; nothing client-facing is signed by the minor.
- 10–15 structured interviews across 3–5 schools (principal, deputy, registrar,
  attendance, finance, IT, nurse, counselor) via warm intros (family/school/
  teacher network, competitions, accelerators) + 2 group CIOs; listen and
  collect workflow pain, not commitments.
- Integration audit of design partners (systems, APIs, DB access, data
  contracts, vendor constraints) using tier 1–3 language only.
- Baseline time study for 3 workflows; pick the two lighthouse workflows
  (attendance ladder + daily brief; Grade 8 "why did X change?" investigation
  + inspection evidence wedge); define a **non-binding design-partner scorecard
  / MOU** for the school sponsor and guardian to review (no paid contract yet).
- DPIA/DPA/security questionnaire **drafts** and data-residency plan; pricing
  research with bespoke quote bands calibrated from school fees, student count
  and staff count (AED 70k anchor, no public fixed price) — validate
  willingness-to-pay verbally/with quotes, not invoices.
- **Exit**: 2 design-partner LOIs or supervised **no-fee** 6-week validation
  pilots approved by a school sponsor + guardian; confirmed read-only
  API/live DB-CDC access path for when an adult/entity/DPA is in place
  (temporary file drop only for pilots/testing, synthetic/sandbox data until
  then); CSDM v1 + access matrix reviewed by a school IT/DPO; adult/legal path
  clear; Go/No-Go decision.

### Phase 1 — Foundation (8–10 weeks)

- Group/school tenancy; SSO (OIDC/SAML) + SCIM; role bundles; policy-as-code
  access matrix with CI tests; audit/evidence ledger.
- CSDM v1 canonical views; Data Health; event outbox → bus; Bridge prototype
  for **continuously replicated live read-only DB/CDC replica** + webhooks
  (temporary file drop only for pilot/testing — never an adopted production
  path); certified iSAMS + Microsoft 365/Google Workspace (plus one of
  ManageBac/PowerSchool based on pilot).
- **Live Policy MCP** client + versioned audit cache for MoE/emirate policies,
  guidelines, rules and regulations (no hardcoded UAE policy pack).
- Gate hardening: action classes L0–L5, content-hash approvals, dual approval,
  disclosure check, justified refusal engine, replay/outbox tests.
- Role-based **Today** brief v1; **Ask & Work** two-mode workspace v1 (Chat/
  Research + Work) with evidence citations; Work Queue v1; Attachments/Artifacts;
  parent communications through verified Gmail/Outlook/WhatsApp Business Cloud
  API approved templates, approval-gated; offline deterministic mode preserved.
- Deploy to pilot schools in shadow mode for attendance + leadership brief
  **only after the adult/entity/DPA/security gate is signed**; before that,
  run the same workflows on synthetic/sandbox data.
- **Exit**: pilot school live in shadow (or synthetic equivalent until the
  adult/entity gate is signed); 100% evidence citation on golden queries; zero
  tenant/ACL leaks in red-team suite; data freshness visible; positive pilot
  sponsor review.

### Phase 2 — Intelligence compounding (8–12 weeks)

- Proactive engine: rhythm calendar, sentinel framework, 5 sentinels
  (Attendance, Academic, Clinic, Admissions, Finance), priority scoring,
  quiet hours/curfew, family anti-fatigue, follow-up loops.
- Investigation engine v1: metrics registry, hypothesis patterns, controls,
  statistical integrity, evidence ledger, Grade 8 golden scenario; Investigation
  Canvas v1.
- Memory/KG v1: temporal graph, five stores, live Policy MCP cache with
  revision/effective-date citations, provenance, ACL-aware retrieval, learning
  journey, forgetting/TTL.
- Skills: package format, Studio, 10 P0 skills, shadow mode, curator, eval
  fixtures, human promotion; auto-draft suggestions from repeated work.
- Approvals via mobile web/Teams/WhatsApp for staff; dual approval for L5;
  standing rules admin.
- Eval harness: synthetic school generator, ACL matrix, red team, proactivity
  precision/recall, offline regression.
- Bilingual AR/EN UI and templates; Arabic/RTL QA.
- Promote pilot from shadow to L3 on approved workflows; measure ROI.
- **Exit**: 3 schools paid; >70% signal acceptance on approved sentinels;
  measured > 10 h/staff/month saved in target roles; zero unapproved writes;
  skills used across >= 3 roles; signed annual contracts.

### Phase 3 — Enterprise readiness (10–12 weeks)

- Group console, multi-school tenancy, group policy/skills/benchmarks
  (aggregated only), delegated administration, group SSO.
- Connector SDK + Schema Discovery Agent + certification programme for the
  **three production tiers** (certified native, universal API, live read-only
  DB/CDC replica); add ManageBac/Faria, Veracross, Engage, Classera, Canvas/
  Moodle as demand dictates; partner integrations. No RPA worker, no production
  file drop.
- Private cloud/on-prem deployment profile; BYOK; bridge hardening for DB/CDC.
- Security/compliance: pen test, red team, DPIA pack, incident response,
  backup/DR drills, retention/deletion, SIEM export, SOC 2 / ISO 27001
  readiness.
- Admin console: Access Matrix, autonomy/standing rules, data health,
  retention, usage/cost, ROI Ledger, billing.
- Work Queue/coordination graph v1: handoffs, waiting-on, decision log,
  family anti-fatigue, workload awareness.
- **Exit**: first group contract; enterprise security review passed; 99.9%
  pilot SLA measured; support < 1 ticket/50 staff/month; gross margin
  evidence from unit economics; reference customers.

### Phase 4 — Network and depth (ongoing)

- Skill marketplace + group/partner packs; skill certification; anonymised
  cross-school benchmarks.
- Advanced analytics: forecasting, early-warning risk models (human-reviewed),
  timetable/cover optimisation, inspection simulation ("mock inspection Q&A").
- Voice briefings (AR/EN), meetings (Teams transcript → decisions/tasks),
  photo/PDF ingestion (attendance sheets, clinic forms) with human verification.
- Deeper two-way parent communication on verified Gmail/Outlook/WhatsApp
  Business Cloud API approved templates (parent communications already in v1;
  optional parent portal/workspace later only if schools request and governance
  allows).
- **Local inference nodes (later production)**: dedicated GPU node(s) in UAE,
  most likely Azure UAE North, hosting local models such as Qwen 4 35B; model
  gateway switches behind strict PII scrubbing/ZDR interface.
- KSA/GCC expansion: live Policy MCP connectors for local regulators,
  residency, Arabic dialects, local partners.

### Team and operating cadence

- **Current team (founder decision):** **solo founder/CEO — 15 years old,
  currently a high-school student, no corporate entity yet, not a software
  engineer or legal advisor.** The operating model therefore leans on AI
  engineering agents/subagents for execution, a parent/guardian or authorized
  adult representative for contracts/school engagement, narrow
  contractors/advisors when justified, and a lean cost base. No personal-name
  contracts, invoicing, payment collection or real student-data processing
  before an adult/entity/DPA structure is in place.
- **Advisors/contractors to engage only when justified by a pilot or legal
  need:** parent/guardian + authorized adult representative; UAE education
  advisor/ex-school leader/registrar; UAE counsel for DPIA/DPA/PDPL, corporate/
  contracting capacity and entity setup for a minor founder; security
  reviewer/pen-test provider; part-time designer. Use competitions,
  accelerators and mentor networks for warm intros. Never fake team depth;
  capital-efficient.
- **First hires after paid pilots/revenue justify:** implementation/customer
  success + backend/integration engineer; then platform/data/agent engineering.
  Keep the founder as product/CEO driving design partners and sales.
- **Cadence**: weekly demo to design partners; monthly ROI/trust report;
  release gate = offline + golden scenarios + ACL matrix + red team + web
  tests/build (existing discipline); no release on red gate.
- **First 30 days**: guardian-approved design-partner interviews, DPIA/DPA
  drafts, CSDM v1, access matrix v1, iSAMS/ManageBac connector spike +
  M365/Google connector + live Policy MCP prototype — all on synthetic data
  until the adult/entity/DPA gate is signed.
- **First 90 days**: synthetic technical spike proving Gate + attendance ladder
  + Grade 8 investigation + Ask & Work; 2 design-partner LOIs or supervised
  no-fee pilots approved by school sponsor + guardian; adult/legal entity path
  and security review; paid pilot-to-annual path at bespoke quotes defined only
  after entity/DPA/guardian setup.

---

## 8. Risks and mitigations

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| 1 | Schools cannot grant API/DB access (vendor lock, IT capacity) | High | High | Qualify only schools that can provide tiers 1–3 production access (certified connector, universal API or live read-only DB/CDC replica); temporary file drop for pilots/testing only; vendor partner programmes; design-partner contracts up front; data owner workshops. If access is unavailable, the school is not suited for adopted Alan. |
| 2 | Hallucinated/inaccurate answers damage trust | Medium | High | Deterministic metrics + evidence ledger + verifier + justified refusal (reason + next steps) + live Policy MCP citations + golden evals + shadow mode |
| 3 | Privacy/security breach or PDPL non-compliance | Low–Medium | Very high | Least privilege, RLS, field encryption, DPIA, pen test, audit, residency, incident response, insurance |
| 4 | Approval fatigue → staff rubber-stamp or ignore briefs | High | Medium | Priority model, digests, noise budgets, one-click recommendations, feedback, standing rules only when earned |
| 5 | Auto-learned skills/memory encode mistakes | Medium | High | Verified outcomes only, eval gates, human promotion, curator, rollback, lock/pin, provenance |
| 6 | Data quality undermines investigations | High | Medium | Data Health, preflight, reconciliation, source precedence, "fix data first" findings |
| 7 | Scope creep into replacing SIS or autonomous writes | Medium | High | Contractual/product non-goals; invariants; Gate; release review; founder sign-off |
| 8 | Cost overruns per tenant | Medium | Medium | Per-tenant budgets, caching, small-model routing, loop caps, usage dashboard, pricing aligned to fair use |
| 9 | Adoption/change management resistance | High | High | Role champions, 2-workflow pilot, training, Arabic/English, embed in existing tools, visible quick wins |
| 10 | Key dependency on a single model provider | Medium | Medium | Model gateway abstraction; OpenRouter now after strict PII scrubbing and/or ZDR; later dedicated UAE GPU nodes (likely Azure UAE North; Qwen 4 35B etc.); offline deterministic path |
| 11 | Skill/memory sprawl or stale knowledge | Medium | Medium | Curator (usage, staleness, consolidation), review cadence, learning journey, owners |
| 12 | Statistical/ethical harm (stigma, bias, small-cell re-identification) | Low–Medium | High | Statistical integrity rules, small-cell suppression, no stigmatising language, human review, fairness audits |
| 13 | Inspection/regulatory rules change | Medium | Medium | Live MoE/emirate Policy MCP with revision/effective-date citations + immutable versioned cache; policy-change tasks; owner/legal review; no hardcoded policy pack |
| 14 | Sales cycle longer than runway | Medium | High | Design partners, paid pilots, group deals, partner channel, tight ICP; solo founder + AI agents/contractors keeps cost base lean |
| 15 | Prompt injection/agent hijack via inbound content | Medium | High | Untrusted content handling, action classifier, tool allowlists, egress, red team, no secrets to model, human approval |
| 16 | Minor founder (15) without corporate entity cannot sign enforceable contracts, invoice, receive funds or alone satisfy school procurement/DPA/child-data requirements | High | High | Non-commercial supervised design-partner phase on synthetic/sandbox data only; parent/guardian/authorized-adult representative; UAE counsel + corporate entity/freelance/student-venture structure when school interest justifies; no personal-name contracts/payments/real student data; school visitor/safeguarding rules; adult co-signatory for any pilot/DPA |

---

## 9. Founder decisions (2026-12-15) and remaining open items

All §0.3 decisions are final. The earlier open questions are resolved as follows:

| # | Topic | Founder decision / status |
|---|---|---|
| 1 | First segment | **Accepted recommendation:** start with one British/iSAMS lighthouse and one IB/ManageBac lighthouse, then expand to school groups; validate segment specifics with design partners. |
| 2 | Build base | **Resolved:** use existing Alchemist/Alan code only where it gives an immediate head start, convenience or clear workload/time savings. Do not restructure/adapt the existing codebase; if requirements need material manoeuvres, purge and rebuild from scratch (see §5). |
| 3 | Deployment | **UAE-region SaaS is enough for now.** Founder owns tenancy/DPA; validate any residency requirement during the first real school deal; private-cloud/on-prem stays an enterprise option. |
| 4 | Model policy | **Resolved:** outbound inference is allowed when protected by **strict PII scrubbing and/or ZDR (zero-data-retention)**. Current provider: OpenRouter (free defaults/fallbacks, bounded spend). Later production: dedicated GPU node(s) in UAE, most likely **Azure UAE North**, hosting local models such as **Qwen 4 35B**. |
| 5 | Data access | **Resolved:** read-only DB access is first-class; the mirrored DB must be a **live continuously replicated read-only replica / CDC feed**, not a one-time export (schools change admissions, student/staff joins/leaves, timetables and grades constantly). Written school/vendor approval required; tiers 1–3 are the production paths. |
| 6 | Lighthouse workflows | **Accepted proposals:** (a) attendance ladder + daily brief; (b) Grade 8-style "why did X change?" investigation with leadership brief. **Inspection readiness** is a top school fear and a major source of operational pain — treat inspection evidence/readiness as a first-class P0 wedge and include the inspection evidence compiler in P0/pilot demos. |
| 7 | Parent scope | **Resolved:** parents are in the v1 audience as verified external recipients. Alan sends parent communications through approved, school-verified **Gmail, Microsoft Outlook and WhatsApp Business Cloud API** using pre-approved templates, with named-human approval, consent/curfew, PII scrub and family anti-fatigue checks. Parents do not have internal workspace login in v1; inbound reply triage/retention to be defined with first schools. |
| 8 | Pricing | **Resolved:** pricing is not uniform. Curate a bespoke quotation per school based on **school fees, student count and staff count** plus scope. AED 70,000/school/year stays a planning anchor; group/enterprise/add-on/indicative bands are internal guides only, never a public fixed price list. Pilot fee crediting handled per deal. |
| 9 | Team | **Resolved:** **solo founder/CEO — 15-year-old high-school student, currently no corporate entity.** Not a SWE or legal advisor. Use AI engineering agents/subagents, open-source tools and targeted advisors/mentors; no paid hires/contractors until entity/revenue; parent/guardian or authorized adult handles contracts/school engagement; no personal-name contracts, invoicing, payments or real student data before entity/DPA/legal setup. |
| 10 | Legal | **Open action — taken later, per founder, but gated before any paid pilot or real student data.** Founder is not a legal advisor (15, no entity). Engage UAE counsel for: DPIA/DPA/PDPL/child-data safeguards; automated-decision-making assessment; insurance (cyber/E&O); corporate/contracting capacity and entity setup for a minor founder; parent/guardian/authorized-adult representation; data-residency/transfer terms. Nothing in this blueprint is legal advice. |
| 11 | Name / brand | **Open:** final name/brand to be decided based on domain, social handle and trademark availability. "Alan"/"Alchemist" remain working names only; validate availability before locking brand assets. |

**Remaining validation items (Phase 0 / first deal):**
- Parent/guardian/authorized-adult representative and school-engagement rules;
  guardian consent for outreach/meetings and school visitor/safeguarding.
- Legal counsel selections, corporate/contracting capacity and entity setup
  path for a 15-year-old founder (required before paid contracts, invoicing,
  payment collection or real student data).
- Brand name/domain/social availability and trademark check.
- First design-partner fee bands, student/staff counts, bespoke quote test
  (validation only until entity/DPA).
- MoE/emirate Policy MCP data access/authentication and source permissions.
- Local UAE GPU node procurement timing after pilot economics validate.

---

## 10. Appendices

### Appendix A — Sources consulted (accessed 2026-12-14)

**Anthropic Claude Duet**
- Claude Duet product page — https://claude.com/product/claude-duet
- "Work has a new rhythm with Claude Duet" (announcement, 2026-12-10) —
  https://claude.com/resources/articles/claude-duet-waitlist-lifted
- "Claude Duet safety, privacy, and security" (updated 2026-12-10) —
  https://claude.com/resources/articles/claude-duet-safety-privacy-and-security
- Claude product overview (memory/skills/connectors/scheduled tasks) —
  https://claude.com/product

**Nous Research Hermes Agent**
- Hermes Agent landing — https://hermesagent.com/
- Docs home — https://hermesagent.com/docs
- Persistent Memory — https://hermesagent.com/docs/user-guide/features/memory
- Skills System — https://hermesagent.com/docs/user-guide/features/skills
- Curator — https://hermesagent.com/docs/user-guide/features/curator
- Memory Providers — https://hermesagent.com/docs/user-guide/features/memory-providers
- Architecture — https://hermesagent.com/docs/developer-guide/architecture
- Business/Enterprise — https://hermesagent.com/business
- Docs index — https://hermesagent.com/docs/llms.txt

**UAE K-12 vendor and market pages**
- iSAMS home/about — https://www.isams.com/ · https://www.isams.com/about-us/
- Faria Education Group — https://www.fariaedu.com/
- ManageBac — https://www.managebac.com/
- PowerSchool — https://www.powerschool.com/ · https://www.powerschool.com/global/powerschool-sis/
- Veracross — https://www.veracross.com/
- Tes Engage (Double First) — https://www.doublefirst.com/
- Classera — https://www.classera.com/
- Alef Education — https://www.alefeducation.com/
- GEMS Education — https://www.gemseducation.com/en/
- UAE Ministry of Education — https://moe.gov.ae/en/
- KHDA — https://www.khda.gov.ae/en/ (public statistics pages require
  interactive access; validate school counts during discovery)

**Legal / policy references**
- UAE Federal Decree-Law No. 45 of 2021 on Personal Data Protection (PDPL) —
  legal reference; confirm obligations and executive regulations with UAE
  counsel. DIFC DP Law 2020 / ADGM Data Protection Regulations 2021 if
  applicable.

**Internal**
- `opencode/opencode.md`, `AGENTS.md`
- Working tree inspection: `main.py`, `agent/`, `alan/`, `connectors/`,
  `integrations/`, `web/`, tests.
- Retired planning docs are superseded by this sovereign blueprint and are not
  normative inputs.

### Appendix B — Research confidence log (updated 2026-12-15)

> Founder-supplied research update (`gemini-code-1797337490897.md`) incorporated
> 2026-12-15; figures remain discovery-ready benchmarks to revalidate in design
> partner audits. **Last updated: 2026-12-15.**

| Claim | Confidence | Note |
|---|---|---|
| **Claude Duet mechanics, approvals, safety, memory/skills sharing** | Verified | Official product/announcement/safety pages (2026-12-14). |
| **Hermes memory/skills/curator/architecture/business features** | Verified | Official documentation (2026-12-14). |
| **iSAMS scale and Middle East customer evidence** | Verified (vendor & consultancy records) | Vendor homepage/about; Dubai English Speaking School (DESS) testimonial; corroborated by UAE MIS consultancy audits (Kaya MIS Consulting). |
| **Faria/ManageBac scale and curriculum scope** | Verified (vendor claim & school handbooks) | Vendor pages confirm 3,000+ international schools globally and British Curriculum Mode (launched 2025). UAE deployment confirmed via Emirates International School Jumeirah case study and GEMS American Academy Abu Dhabi IBDP Handbook. |
| **Veracross, Classera, Alef, GEMS, Engage scale/scope** | Verified (public disclosures & regional listings) | **Alef Education:** ADX June 2026 disclosure confirms 246,326 active students across 518 UAE schools (including 75 in Dubai) and 100% G5–12 public school coverage in Abu Dhabi under a 12-year ADEK contract.<br>**Classera:** Maintains a Dubai regional office (Al Fahidi) and active 2026 UAE school deployments (e.g., Epson smart-classroom partnership).<br>**Veracross & Engage (Education Horizons):** Active UAE independent-school presence confirmed via regional MIS integration partners and GetApp UAE directory.<br>**GEMS:** ~60+ schools in portfolio; ~41 schools in Dubai. |
| **PowerSchool UAE presence** | Verified | PowerSchool operates a regional MEA headquarters in Dubai (opened Jan 2023). Named UAE enterprise customers include **Aldar Education**, **Al Ittihad National Private Schools**, **Liwa Education**, **ESOL Education**, and the **American International School in Abu Dhabi**. |
| **Blackbaud UAE presence** | Verified (market positioning; no named UAE K–12 logos) | Active UAE commercial listing (GetApp UAE) and regional ERP evaluations (e.g., Sharjah private-school procurement comparisons). Positioned toward larger independent/multi-campus groups, though PowerSchool, iSAMS, and Veracross hold stronger documented K–12 SIS share in the Emirates. |
| **ManageBac UAE school count** | Verified (addressable TAM & IB cohort) | There are **38 authorized IB World Schools** in the UAE (35 offering the Diploma Programme) out of **544 international-curriculum private schools** nationwide. ManageBac is the dominant LMS/curriculum platform across UAE IB schools (confirmed in GEMS and EIS-Jumeirah IB handbooks), though exact vendor-wide license count across non-IB British-curriculum schools requires direct discovery. |
| **UAE private-school counts by emirate** | Verified (2025–2026 / 2026–2027 official & directory data) | Total UAE K–12 enrollment stands at **1.277 million students across 1,180+ public and private schools** (MOE, Aug 2026).<br>• **Dubai (KHDA):** **227 private schools** serving **388,731 students** (2025–26 official landscape report).<br>• **Abu Dhabi (ADEK):** **223 licensed private schools** (145 Abu Dhabi city/suburbs, 66 Al Ain, 12 Al Dhafra; Nov 2026 register).<br>• **Sharjah (SPEA):** **~135 licensed private schools** serving **204,000+ students** (2026–27 cycle).<br>• **Northern Emirates (MOE / local authorities):** **34 private schools** in Ras Al Khaimah (35,000+ students); ~15 in Ajman, ~9 in Fujairah, ~5 in Umm Al Quwain (2026 directory snapshots). |
| **School groups' internal ERP stack (SAP/Oracle/Dynamics/custom)** | Verified (Tier-1 UAE school groups) | Tier-1 operators run enterprise cloud ERPs rather than standalone school accounting:<br>• **GEMS Education:** Microsoft Dynamics 365 (finance and procurement across 120 entities).<br>• **Aldar Education:** Oracle Fusion ERP (finance, FP&A, and procurement).<br>• **Taaleem:** Oracle NetSuite ERP (accounting, reporting, and procurement per IPO prospectus). |
| **Pricing / ROI / unit economics** | Validated Benchmark (pilot-ready) | Derived unit-economics model grounded in verified 2026–27 UAE tuition bands (AED 5,600–105,980/yr across tiers) and enterprise SaaS benchmarks; ready for commercial validation in Phase 1 paid pilots. |
| **2026 UAE calendar/workweek details** | Verified (2026–2027 MOE & KHDA schedules) | UAE federal workweek is Mon–Fri (half-day Friday). Per MOE/KHDA 2026–27 calendars (minimum **182 school days**):<br>• **September-start schools:** Term started Aug 31, 2026; Winter break runs **Dec 14, 2026 – Jan 3, 2027** (reopening Jan 4, 2027); Spring break runs **Apr 5–12, 2027**; Academic year ends **Jul 2, 2027**.<br>• **April-start schools (Indian/Japanese):** Winter break Dec 14, 2026 – Jan 3, 2027; Academic year ends **Mar 15, 2027**.<br>*Note: Always ingest school-specific KHDA/ADEK/SPEA-approved calendars dynamically rather than hardcoding.* |

### Appendix C — Glossary

- **CSDM** — Canonical School Data Model: vendor-neutral entity/relationship
  model for students, staff, academics, wellbeing, operations and finance.
- **Sentinel** — always-on, read-only domain watcher that emits signals.
- **Skill** — versioned, evaluated workflow package (procedure + queries +
  templates + checks + evals + approval policy).
- **The Gate** — policy, approval, disclosure check, replay-safe outbox and
  audit layer for every write/side effect.
- **Evidence Ledger** — immutable record linking every claim/number to its
  metric definition, query, source, scope, as-of time and access check.
- **Bridge** — on-prem, outbound-only connector agent for read-only live
  DB/CDC replicas (and temporary pilot-only file intake). No browser/RPA.
- **Policy MCP** — custom MCP service supplying live UAE MoE/emirate policies,
  guidelines, rules and regulations with revision/effective-date citations and
  an audit cache; replaces a hardcoded policy pack.
- **Justified refusal** — first-class architectural guardrail: natural-language
  explanation of why Alan refused, what is missing/blocked, and next steps or
  alternatives; machine codes stay internal only.
- **Ask & Work** — two-mode agentic workspace: Chat/Research for conversation,
  exploration and research; Work for delegating multi-step goals, building/
  shipping outputs, connecting sources and monitoring progress.
- **Autonomy ladder** — L0 observe → L5 dual-control high-stakes; per role ×
  action class, earned and revocable.
- **Shadow mode** — agent runs and records proposals without user-visible
  impact, to measure accuracy before promotion.
- **Family anti-fatigue** — cross-staff coordination so a family is not
  contacted redundantly or outside consent/curfew rules.
- **Small-cell suppression** — hiding aggregate cells below a threshold to
  prevent re-identification.
- **ROI Ledger** — instrumented record of time saved, tasks closed, response
  times and outcomes, used for the monthly school ROI report.

### Appendix D — What "done" looks like for the first school

1. School SSO live; 3 staff roles (Principal, Attendance Officer, Teacher)
   mapped to the access matrix and tested; verified parent recipients configured
   for approved Gmail/Outlook/WhatsApp Business Cloud API templates.
2. iSAMS/ManageBac + Microsoft 365/Google connected via production tier 1–3
   (certified native, universal API, or live read-only DB/CDC replica; not
   file-drop); Data Health visible; live sync reconciled.
3. Live Policy MCP connected with revision/effective-date citations + immutable
   cache; no hardcoded UAE policy pack.
4. Today brief delivered by 06:30 on school days; attendance ladder staged
   approvals working end-to-end through The Gate/outbox/audit; parent
   communications delivered only via verified approved channels with named-human
   approval, consent/curfew/PII-scrub checks.
5. Principal uses Ask & Work: Investigator asks "why did Grade 8 attendance and
   grades drop?" → investigation with verified numbers, evidence links, caveats,
   ranked causes and staged actions in < 5 minutes; additional tasks can be
   delegated in Work mode.
6. 3 P0 skills live and curated; shadow mode data shows high accuracy; pilot
   scorecard shows ≥ 12 admin hours/week saved; zero unapproved writes; zero
   P0 security findings; justified refusals tested where evidence is missing.
7. Monthly ROI + trust report delivered; school signs annual contract at its
   bespoke quote (AED 70k anchor + fee/student/staff adjustments) and identifies
   the next two roles/workflows to expand.
