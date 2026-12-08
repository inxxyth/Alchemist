# NotebookLM prompt: Alan by Alchemist pitch deck

Use this as the prompt and source pack for NotebookLM. The deck must be built
only from the attached sources. If a fact is missing, write
`[HUMAN INPUT NEEDED: what]` instead of inventing it.

---

## PROMPT TO PASTE INTO NOTEBOOKLM

You are a pitch coach and venture analyst preparing a 12 to 15 slide deck for
the **Create AI Agents Championship**. The project is **Alan by Alchemist**, a
vertical AI agent for K-12 school operations. Build a deck that can win on the
official weights: Real Value and Problem Validation 20%, Technical Execution
and Reliability 20%, Business Viability and Scalability 20%, Trust, Safety and
Human Oversight 15%, Innovation and Defensibility 15%, Pitch and Communication
10%.

The deck must tell one story: schools are stuck between rigid systems of record
and ungrounded AI; Alan is a vertical agent that reads the school's own data and
UAE policy, verifies every claim against evidence, and stages consequential
actions for a named human. It is a working prototype, not a public launch. The
tone is confident, specific and honest. Do not use hype, generic AI slogans or
unsupported market claims.

### SOURCE PACK

Attach these files to NotebookLM:

- `submission/READINESS_REPORT.md`
- `submission/AGENT_CARD.md`
- `submission/ARCHITECTURE.md`
- `submission/TEST_REPORT.md`
- `submission/COST_PER_TASK.md`
- `submission/LIMITATIONS_AND_DISCLOSURES.md`
- `submission/JUDGE_GUIDE.md`
- `submission/DEMO_SCRIPT.md`
- `submission/CANVAS_DRAFT.md`
- `submission/SLIDE_INPUTS.md`
- `submission/HUMAN_TODO.md`
- `README.md`
- `SUBMISSION.md`
- `docs/planning/uae-edtech-gap-analysis-and-execution-plan.md`

Optional if the upload limit allows:
`docs/agentic-alan.md` and `docs/planning/alan/AGENTIC-ALAN-FINAL-PLAN.md`.
Do not attach `scratch/`, `my-video/`, generated evidence bundles or customer
data.

### NON-NEGOTIABLE RULES

1. Every number must come from the source pack. If a number is not in the
   sources, write `[HUMAN INPUT NEEDED]`.
2. Keep **Built** and **Planned** separate. Never present a planned feature as
   working.
3. Label all demo data as **synthetic**. Label any estimate as an estimate.
4. Do not claim 90% accuracy. The full 30-job run is 22/30. The honest claim is
   that all 30 jobs have passed at least once across runs.
5. Do not claim paid customers, signed partnerships, LOIs or user interviews.
   There are none yet.
6. Do not attack competitors. Describe what each category does and where it
   stops.
7. Do not claim "fully autonomous" or "fully secure." The product is
   read-and-propose, with named human approval for consequential actions.
8. Do not use the USD 10.34B UAE private K-12 tuition market as the TAM. It is
   total tuition, not software spend.
9. Use "completion rate" or "job success rate", not "accuracy", for the 22/30
   result.
10. The current prototype uses a free inference provider that may use inputs
    for training. Production intent is a strict zero data retention provider.
    This must appear in the trust and limitations content.

### CORE FACTS TO USE

**Product:** Alan by Alchemist, a vertical AI agent for K-12 school operations.
It reads the school's own PostgreSQL records, a Neo4j risk and policy graph and
a loaded UAE policy pack through 52 read or propose tools. It plans multi-step
work, verifies every finding against evidence, and returns a cited answer, a
rendered DOCX/PDF/XLSX/PPTX or a staged proposal. It cannot send, write, publish
or change a school record without a named human approval.

**Workflow:** goal, plan, one tool at a time, observation, evidence catalogue,
grounding verifier, one repair turn if needed, then answer or NO_EVIDENCE.
Long-running work is held in a durable goal. Proactive events can create a goal.

**Target customer:** UAE private K-12 school with 500-5,000 students, a British,
IB, CBSE or MoE curriculum, and an existing SIS or LMS. Users: principal,
vice-principal, compliance or inclusion lead, registrar, nurse and teachers.
Buyer: school or school-group operations or compliance budget. Decision-maker:
principal, COO or group director, with IT or the registrar controlling data
access.

**Market, bottom-up and estimated:** about 600 UAE private K-12 schools. At an
assumed AED 60,000 annual contract value, TAM is about AED 36M (USD 9.8M) per
year. SAM is about 420 schools that fit the ICP, about AED 25M (USD 6.9M). SOM
is 15-25 schools in the first three years, about AED 0.9M-1.5M ARR (USD
245k-410k). The ACV is an assumption, not a quote. At AED 30,000-120,000, TAM
ranges from AED 18M-72M (USD 4.9M-19.6M). Sources: KHDA 227 schools and 388,731
students in Dubai 2025-26; SPEA 136 schools and 216,941 students; ADEK about 203
schools and 247,000 students; UNESCO 573 private schools with kindergarten
sections; UAE school software pricing AED 10-350 per student per year.

**Evidence:** targeted Python release gate 300 passed; attendance/security 93
passed; offline/security 35 passed; web 283 passed; browser 7/7; build 153.30 kB
gzip; 30-job held-out evaluation 22/30 in the full run, 5/8 in the retry, all 30
passed at least once; average 82.2 seconds per job; current inference cost $0 on
the free tier; hosting and human-input rate not measured; one real failure and
fix: a timestamp was treated as a count, the verifier was fixed, the job passed
on retest; a medication-without-consent probe now returns NO_CONSENT.

**Competition:** Alef Education is an established curriculum and assessment
platform but not a cross-system operations agent. SchoolVoice is a parent
communication layer and adds another inbox. General-purpose AI such as Copilot,
ChatGPT and Claude is strong at reasoning but is not connected to the school's
live records, is not grounded in UAE policy, and has no school-specific
approval or audit boundary. Adjacent: Weeklik, Lunero AI, PowerSchool, iSAMS,
Gibbon, Canvas, OneRoster and the UAE regulator portals. This is desk research,
not customer interviews.

**Business model:** annual per-campus subscription, starting around AED 60,000
per year, range AED 35,000-90,000. Add-on modules AED 10,000-20,000 per year.
Implementation AED 10,000-25,000 one-time. Paid pilot around AED 5,000, credited
to the annual contract. No pay-per-token, no commission, no parent-data
monetisation. Illustrative break-even: about 14-18 schools at AED 60,000 ACV and
75% gross margin against an assumed AED 50,000 monthly fixed cost.

**Go-to-market:** founder-led direct sales to private schools and school groups
in Dubai, Sharjah and Abu Dhabi; 30-day paid pilots; GESS Dubai and school
leader events; practical content on attendance and inspection evidence;
webinars; LinkedIn; design-partner referrals; SIS and LMS reseller partnerships
only when signed. Twelve-month targets: 2-3 paid pilots in the first quarter,
3-5 paying schools by month 6, 8-12 by month 9, 15-25 by month 12. Public launch
around the Championship finale in May 2027.

**Built vs planned:** built is the agent loop, 52 read or propose tools, governed
reads, policy grounding, evidence verification, artifacts, side preview, versioned
find-and-replace editing, proposals, approval gate, outbox, audit, proactive
Pulse and the school progress boards. Planned is public hosted judge access,
file uploads, approval-payload editing, per-school worker isolation, a clean
27/30 run, Gmail/Teams/Google Classroom production connections, meeting
participation with consent, and GCC expansion.

**Honest limitations:** current free inference provider may use inputs for
training; production intent is strict ZDR; no real student data is used in the
prototype; PDF text editing and a full document editor are not built; no
uploads; no approval-payload edit; 22/30 full run, not 90%; no user interviews or paid pilots; full
historical test suite not re-run; free model is slow and stochastic.

### DECK STRUCTURE

Build a cover plus 12 content slides and a closing slide. For every slide give
the title, 3-5 short bullets, a speaker note of 30-60 seconds, and one visual
suggestion.

**Cover:** Alan by Alchemist. Tagline: "A clear problem. A working agent.
Evidence that it delivers value." Visual: Alan command center screenshot with
the synthetic demo badge.

**Slide 1, business concept and agent solution:** what Alan is, the one workflow
it completes, and why it is an agent and not a chatbot. Use the Grade 9
leadership brief example.

**Slide 2, problem and solution:** fragmented school data, manual exports,
policy checking, inspection pressure, and the risk of ungrounded AI. Solution:
governed reads, evidence, policy grounding, human approval.

**Slide 3, customers and market:** the ideal customer, buyer and user, then the
bottom-up TAM/SAM/SOM with the assumptions visible. Mark all market numbers as
estimates.

**Slide 4, how the agent works plus demo:** the five-step loop, the actual tool
flow, a screenshot, and the embedded 2-minute demo video. State synthetic data
and any shortened wait.

**Slide 5, architecture and safety:** one diagram from ARCHITECTURE.md. Show
input, model, tools, PostgreSQL, Neo4j, policy pack, grounding verifier,
approval gate and outbox. Mark the human approval point and the escalation path.
Include data minimisation, tenant isolation, PII scrub, residency and audit.

**Slide 6, performance and evidence:** 300 targeted Python, 93 attendance and
security, 35 offline and security, 283 web, 7/7 browser, 22/30 full eval, 30/30
passed at least once, 82.2 seconds per job. Include one failure and fix. Separate
measured from not measured. Do not call 22/30 accuracy.

**Slide 7, user validation:** there are no completed interviews or paid pilots
yet. Use this slide to state the validation plan: five principal or compliance
interviews, two design partners, a price test, and what would count as success.
Do not invent quotes.

**Slide 8, differentiation and competition:** Alef, SchoolVoice and general AI,
plus adjacent SIS and regulator systems. Be fair. Show the gap: cross-system,
policy-grounded, evidence-backed, human-approved.

**Slide 9, revenue model:** annual per-campus subscription, module add-ons,
implementation and paid pilot. Show the AED 60,000 assumption and the break-even
logic. Separate measured inference cost from assumed hosting and human cost.

**Slide 10, go-to-market:** founder-led direct sales, school groups, GESS Dubai,
content, webinars, referrals and SIS partners. Show the 12-month target funnel
and the public launch around May 2027.

**Slide 11, roadmap and milestones:** reliable execution, live task progress,
a full document editor, uploads, approval editing, Gmail/Teams/Classroom,
meeting participation with consent, 27/30+ eval, and GCC expansion. Label
planned.

**Slide 12, founders and team:** use `[HUMAN INPUT NEEDED: founder story,
relevant experience, roles, gaps]`. Do not invent a team.

**Closing:** Alan by Alchemist, the one-line ask, the demo link placeholder, the
contact placeholder and a QR code placeholder. One clear call to action.

### VISUAL AND TONE GUIDANCE

Use the current white graph-paper canvas, hairline grid and electric-pink accent
identity (Charis SIL headings, Encode Sans Semi Expanded body). Prefer
screenshots, one architecture diagram, one metrics visual and one market visual.
Keep text short. Use plain language. No stock photos of robots. No generic AI
brain imagery. No fake logos. Use the synthetic demo badge in screenshots. Put
the source note in the footer: "Synthetic demo data. Measures from local runs.
Estimates labelled."

### OUTPUT FORMAT

Return the deck as a slide-by-slide outline with:

1. Slide number and title.
2. The exact bullet copy, short enough to fit on a slide.
3. A 30-60 second speaker note in a natural voice.
4. A visual suggestion, including which screenshot or diagram to use.
5. A source note for every number.

End with a one-page "judge takeaway" that lists the 5 things the judges should
remember about Alan.

### WHAT TO AVOID

Do not use tables of invented market sizes. Do not claim 90% accuracy. Do not
claim paying customers, signed partners or LOIs. Do not say "fully autonomous"
or "fully secure." Do not show planned features as built. Do not attack Alef,
SchoolVoice or any other vendor. Do not use the USD 10.34B tuition market as
TAM. Do not hide the current free-provider data-training limitation. Do not use
em dashes in the final copy if the portal or deck template has trouble with
them.

---

## SOURCE NOTES FOR THE HUMAN

The prompt is designed for NotebookLM's source-grounded mode. Upload the files
listed above, then paste the prompt. If NotebookLM invents a number, ask it to
remove the number and cite the source or write `[HUMAN INPUT NEEDED]`.

The strongest deck story is not "we built an AI." It is:

> Schools already have systems of record. They do not have an agent that can
> read across them, prove every claim against UAE policy, and stop at a named
> human before any consequential action. Alan is that agent.

Keep that sentence on Slide 1 or Slide 2.
