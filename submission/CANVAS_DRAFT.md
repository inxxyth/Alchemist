# AI Agent Business Canvas — draft

Technical answers are drawn from the code. Business sections are deliberately
blank where no evidence exists; do not fill them with invented numbers.

## 1. Problem

- **What problem?** School operations questions span attendance, clinic,
  grading, SEN, staffing and policy. The answer is fragmented across systems,
  and the evidence trail is manual.
- **Who experiences it?** Principals, vice-principals, compliance leads, school
  nurses and teachers; families feel the delay.
- **Cost:** **[HUMAN INPUT NEEDED: measured hours per case from interviews]**.
- **Evidence:** the 30-job corpus and the synthetic school workflow demonstrate
  the task; real customer evidence is **[HUMAN INPUT NEEDED: interviews,
  observation, pilot data]**.

## 2. Market opportunity

- **TAM / SAM / SOM:** **[HUMAN INPUT NEEDED: sourced market model]**.
- **Demand evidence:** **[HUMAN INPUT NEEDED: interviews, LOIs, waitlist]**.
- **First segment:** UAE K–12 private schools using Gibbon, PowerSchool, iSAMS,
  OneRoster or a CSV export.

## 3. Solution

- **Task completed end to end:** a cross-domain school investigation: read the
  school's data/policy, verify every claim against evidence, return a grounded
  answer or a rendered brief.
- **Why an agent, not a chatbot?** It chooses tools, reads live school data,
  checks its own claims, can revise or refuse, and can stage a proposal.
- **Trigger:** a goal in the Alan Chat/Cowork surface, or the chat API.
- **Working now:** agentic loop, 52 read/propose tools, governed
  `school.query`, evidence verification, DOCX/PDF/XLSX/PPTX artifacts,
  proposals, approval gate, outbox and audit.

## 4. Current solutions

- SIS reports, spreadsheets, email threads, manual policy search and
  point-solution messaging tools.
- They fall short on cross-system evidence, policy grounding and a single
  auditable approval path.
- **Switch trigger:** **[HUMAN INPUT NEEDED: validated buyer pain]**.

## 5. Target audience

- **Users:** principals, vice-principals, compliance staff, nurses, teachers.
- **Payer:** school / school group; possibly a regulator-funded pilot.
- **First users:** **[HUMAN INPUT NEEDED: named design partners]**.
- **Reach:** **[HUMAN INPUT NEEDED: channel plan]**.

## 6. Ideal customer persona

- A UAE private-school principal or compliance lead with 500–5,000 students,
  multiple systems and an inspection/regulator deadline.
- **Daily frustration:** “show me the evidence” takes hours.
- **Frequency:** daily during term; inspection peaks.
- **Proof:** **[HUMAN INPUT NEEDED: interview or pilot evidence]**.

## 7. Key differentiators

- **Grounded by construction:** findings cite exact evidence ids; missing data
  is `NO_EVIDENCE`.
- **Policy-grounded:** the school's own policy pack, not model memory.
- **Safe by construction:** no write tool; every consequential action is a
  named-human approval.
- **Host-agnostic:** one agent beside Gibbon, PowerSchool, iSAMS, OneRoster or a
  CSV drop.
- **Measured value:** **[HUMAN INPUT NEEDED: time saved from a real pilot]**.

## 8. Competitors

- **Direct:** SIS reporting suites, school BI dashboards, compliance consultants.
- **Indirect:** spreadsheets, email, generic chat assistants.
- **Strengths/limits:** **[HUMAN INPUT NEEDED: competitor matrix]**.
- **Sustainable edge:** the school knowledge graph + policy pack + approval/audit
  spine, which is harder to copy than a prompt wrapper.

## 9. Go-to-market plan

- **First customers:** **[HUMAN INPUT NEEDED]**.
- **Channels:** **[HUMAN INPUT NEEDED: direct outreach, school groups, connector
  partners]**.
- **6–12 month plan:** **[HUMAN INPUT NEEDED]**.
- **Adoption metric:** **[HUMAN INPUT NEEDED]**.

## 10. Commercial model

- **Who pays / for what unit:** **[HUMAN INPUT NEEDED: per school, per seat,
  per task or enterprise licence]**.
- **Cost per task:** measured inference **$0** on the free tier; hosting and
  human review **NOT YET MEASURED**. See [COST_PER_TASK.md](COST_PER_TASK.md).
- **Margin at scale:** **[HUMAN INPUT NEEDED]**.
- **Funding:** **[HUMAN INPUT NEEDED]**.

## 11. Operational and agent model

- **Model:** free OpenCode Go `iceman-contributor-free`; paid models are refused
  by code. Offline deterministic path when external inference is off.
- **Tools/data:** 52 read/propose tools; PostgreSQL + Neo4j + policy pack.
- **Workflow:** goal → plan → tool → observe → verify → result; one repair turn
  then refusal.
- **Approval points:** every send/write/publish/clinic/portal action; named
  human; outbox + audit.
- **Data protection:** tenant scope, PII scrub, retention, UAE residency,
  audited refusals.
- **Tests:** 300 targeted Python, 93 attendance/security, 35 offline/security,
  283 web, 7/7 browser checks; 30-job eval 22/30 with every job passed at least
  once. See [TEST_REPORT.md](TEST_REPORT.md).

## 12. Key partners and scale

- **Essential partners:** SIS vendors/connectors; a hosting provider in the UAE;
  school design partners; a policy-pack owner per school.
- **Dependencies/risks:** model latency and availability; school data access;
  regulator/policy changes; hosting cost.
- **Scale plan:** per-school tenant workers, queue, spend caps, monitoring.
- **Next resources/milestones:** **[HUMAN INPUT NEEDED: funding, hires,
  partnerships, dates]**.
