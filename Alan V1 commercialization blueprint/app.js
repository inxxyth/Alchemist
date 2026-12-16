/* Alan — synthetic front-end demo. No backend, no network, no real data. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const ICONS = {
  today: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  ask: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-8 8H5l-2 2V12a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8Z"/><path d="M8 11h8M8 15h5"/></svg>',
  investigation: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5M9 11h4M11 9v4"/></svg>',
  work: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="m8 10 1.6 1.6L13 8M8 15.5h8"/></svg>',
  approvals: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="m8 12.2 2.6 2.6L16 9.4"/></svg>',
  skills: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/></svg>',
  graph: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="7" r="2.2"/><circle cx="12" cy="17" r="2.2"/><path d="m8 7 8-.2M7 8l4 7M17 9l-4 6" stroke-linecap="round"/></svg>',
  memory: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 4h12v17l-6-3-6 3V4Z"/><path d="M9 9h6M9 12.5h4"/></svg>',
  matrix: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3.5" y="3.5" width="17" height="17" rx="2.5"/><path d="M3.5 9.2h17M3.5 14.8h17M9.2 3.5v17M14.8 3.5v17"/></svg>',
  connectors: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-10 0V7ZM12 16v5"/></svg>',
  roi: '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>',
};

const NAV = [
  { id: 'today', label: 'Today', icon: ICONS.today },
  { id: 'ask', label: 'Ask Alan', icon: ICONS.ask },
  { id: 'investigation', label: 'Investigation', icon: ICONS.investigation },
  { id: 'work', label: 'Work Queue', icon: ICONS.work, badge: '12', quiet: true },
  { id: 'approvals', label: 'Approvals', icon: ICONS.approvals, badgeKey: 'approvals' },
  { id: 'skills', label: 'Skill Library', icon: ICONS.skills, badge: '10', quiet: true },
  { id: 'graph', label: 'Knowledge Graph', icon: ICONS.graph },
  { id: 'memory', label: 'Memory', icon: ICONS.memory },
  { id: 'matrix', label: 'Access Matrix', icon: ICONS.matrix },
  { id: 'connectors', label: 'Connectors', icon: ICONS.connectors },
  { id: 'roi', label: 'ROI & Plan', icon: ICONS.roi },
];

/* ------------------------------- Roles ------------------------------- */

const MATRIX_COLS = ['Student', 'Attend', 'Grades', 'Behav', 'Clinic', 'Counsel', 'SEN', 'Admiss', 'Finance', 'Staff', 'Comms', 'Config / audit'];

const CODE_LABEL = {
  F: 'Full — school or group scope, field masks still apply',
  C: 'Assigned cohort, section or caseload only',
  A: 'Aggregate / anonymised only; small-cell suppression applies',
  M: 'Masked / need-to-know — flag or safety context only, not detail',
  N: 'No access',
  DR: 'Draft only — can prepare content, cannot send',
  AP: 'Can approve named actions within authority',
  AU: 'Read-only audit / evidence access',
  CF: 'Configure connectors, roles and policies — no student record view',
};

const ROLE_ORDER = [
  'principal', 'deputy', 'head_of_year', 'teacher', 'attendance', 'registrar',
  'admissions', 'counselor', 'nurse', 'senco', 'finance', 'hr', 'it', 'group', 'auditor',
];

const ROLES = {
  principal: {
    label: 'Principal / Head',
    scope: 'Whole school · 1,180 students · 96 staff',
    askScope: 'Principal · whole school',
    greeting: 'Good morning, Principal.',
    subtitle: '3 things need you before 09:00. Everything else is bundled or being watched.',
    matrix: ['F', 'F', 'F', 'F', 'M', 'M', 'F', 'F', 'A', 'F', 'AP', 'AU'],
    cards: [
      { tone: 'hot', tag: 'Decision needed', pill: 'Evidence grade B', pillClass: 'pill-hot', title: 'Grade 8 attendance and grades dropped — 78% of the decline is in 8B', body: 'Attendance −7.3 pts and weighted average −7.3 pts vs last year. Two data-quality gaps must be fixed before any judgement.', meta: ['iSAMS', 'ManageBac', 'Clinic'], actions: [{ label: 'Open investigation', view: 'investigation', primary: true }, { label: 'View staged actions', view: 'approvals' }] },
      { tone: 'warn', tag: 'Approval waiting', pill: '9 families', pillClass: 'pill-warn', title: 'Day-3 and Day-6 attendance letters are staged', body: 'Consent, curfew and PII scrub checks passed. Family anti-fatigue found no duplicate contact.', meta: ['The Gate', 'L3 approval'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'calm', tag: 'Signal to watch', pill: 'Clinic', pillClass: 'pill-blue', title: '14 flu-like visits in 8B across 6 school days', body: 'The nurse has the context; a parent health notice is drafted and waiting for approval.', meta: ['Clinic sentinel', 'Weeks 6–7'], actions: [{ label: 'Ask Alan why', view: 'ask' }] },
    ],
  },
  deputy: {
    label: 'Deputy / Academic',
    scope: 'Academic · Years 7–13 · 42 teachers',
    askScope: 'Deputy Academic · Years 7–13',
    greeting: 'Good morning, Deputy.',
    subtitle: 'Academic signals found 1 moderation issue and 3 cover lessons that need continuity.',
    matrix: ['C', 'F', 'F', 'C', 'M', 'N', 'C', 'A', 'N', 'C', 'AP', 'N'],
    cards: [
      { tone: 'warn', tag: 'Moderation review', pill: 'Grade C evidence', pillClass: 'pill-warn', title: 'Math Unit 5 average is 64.1 in 8B/8C vs 75.2 in 8A', body: 'Same lead teacher and rubric. Ask the Head of Math to moderate before any grade narrative is published.', meta: ['ManageBac', 'Grade 8'], actions: [{ label: 'Open investigation', view: 'investigation', primary: true }, { label: 'Open work queue', view: 'work' }] },
      { tone: 'calm', tag: 'Staffing continuity', pill: '3 cover lessons', pillClass: 'pill-quiet', title: '8B Math cover overlaps the illness window', body: 'Weeks 6–8 had three different cover teachers. A continuity plan is ready to stage for approval.', meta: ['Timetable', 'Cover plan'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  head_of_year: {
    label: 'Head of Year',
    scope: 'Year 8 · 112 students · 4 sections',
    askScope: 'Head of Year · Year 8',
    greeting: 'Good morning.',
    subtitle: 'Year 8 has 9 attendance follow-ups and 9 wellbeing check-ins from the same window.',
    matrix: ['C', 'C', 'C', 'C', 'M', 'N', 'C', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'hot', tag: 'Attendance ladder', pill: '9 students', pillClass: 'pill-hot', title: '9 students reached Day 3 or Day 6 effective absence', body: 'Family letter batch is staged with sibling consolidation. 2 families are already 2 days overdue.', meta: ['iSAMS', 'Attendance policy ATT-04'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'warn', tag: 'Wellbeing check-ins', pill: '9 students', pillClass: 'pill-warn', title: '8B check-ins suggested for students with ≥3 absence days', body: 'Attendance, clinic and behaviour signals converge for 9 students. Counselor context is attached; human-led.', meta: ['Wellbeing sentinel', 'Human-led'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  teacher: {
    label: 'Teacher',
    scope: '8B · Mathematics · 28 students',
    askScope: 'Teacher · 8B Mathematics',
    greeting: 'Good morning.',
    subtitle: 'Your 8B tasks are short today: 4 missing-work follow-ups and report comments due Thursday.',
    matrix: ['C', 'C', 'C', 'C', 'M', 'N', 'C', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'warn', tag: 'Missing work', pill: '4 students', pillClass: 'pill-warn', title: '4 homework follow-ups for 8B are ready to review', body: 'Drafts use the school template; you decide whether to send. No student sees an automated message.', meta: ['ManageBac', 'Draft only'], actions: [{ label: 'Open work queue', view: 'work', primary: true }] },
      { tone: 'calm', tag: 'Report comments', pill: 'Due Thursday', pillClass: 'pill-quiet', title: '19 of 28 report comments drafted from your notes', body: 'Drafts are grounded in your assessments and comments. You edit and approve each one before release.', meta: ['Report cycle', 'L2 assist'], actions: [{ label: 'Open skills', view: 'skills' }] },
    ],
  },
  attendance: {
    label: 'Attendance Officer',
    scope: 'Attendance & records · whole school',
    askScope: 'Attendance Officer · whole school',
    greeting: 'Good morning.',
    subtitle: '9 ladder letters are waiting for your approval and 24 sessions are unmarked.',
    matrix: ['C', 'F', 'A', 'M', 'N', 'N', 'N', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'hot', tag: 'Approval waiting', pill: '9 letters', pillClass: 'pill-hot', title: 'Day-3 and Day-6 attendance letters are staged', body: 'One family receives a consolidated letter covering two siblings. Curfew and consent checked per family.', meta: ['The Gate', 'Family anti-fatigue'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'warn', tag: 'Data quality', pill: '24 sessions', pillClass: 'pill-warn', title: '8B and 8C have no attendance marks on 3 days', body: 'This understates attendance by ~0.6–1.1 pts. A correction request is staged for approval.', meta: ['iSAMS', 'Weeks 6–7'], actions: [{ label: 'Open approvals', view: 'approvals' }] },
      { tone: 'calm', tag: 'Pattern watch', pill: '8B lateness', pillClass: 'pill-quiet', title: 'Lateness is up 3.2 pts in 8B', body: 'Lateness is tracked separately from absence and does not trigger absence letters.', meta: ['Attendance sentinel', 'Lateness policy'], actions: [{ label: 'Open investigation', view: 'investigation' }] },
    ],
  },
  registrar: {
    label: 'Registrar',
    scope: 'Records & enrolment · whole school',
    askScope: 'Registrar · whole school',
    greeting: 'Good morning.',
    subtitle: '6 enrolment files need documents before the re-enrolment window opens Thursday.',
    matrix: ['F', 'C', 'A', 'N', 'N', 'N', 'C', 'C', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'warn', tag: 'Enrolment files', pill: '6 files', pillClass: 'pill-warn', title: '6 records are missing ID or transfer documents', body: 'Draft requests are prepared for each family; nothing is sent without your approval.', meta: ['Admissions', 'iSAMS'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'calm', tag: 'Calendar', pill: 'Thursday', pillClass: 'pill-quiet', title: 'Re-enrolment window opens Thursday', body: 'A readiness checklist and sibling consolidation preview are ready for review.', meta: ['School rhythm'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  admissions: {
    label: 'Admissions',
    scope: 'Admissions · 2027 intake',
    askScope: 'Admissions · 2027 intake',
    greeting: 'Good morning.',
    subtitle: '14 applications are stalled at the document step; 6 tours are scheduled next week.',
    matrix: ['C', 'N', 'N', 'N', 'N', 'N', 'N', 'F', 'A', 'N', 'DR', 'N'],
    cards: [
      { tone: 'hot', tag: 'Funnel watch', pill: '14 stalled', pillClass: 'pill-hot', title: '14 applications have waited >7 days at the document step', body: '6 are missing Emirates ID, 5 missing report cards, 3 missing transfer certificates. Follow-up drafts are ready.', meta: ['OpenApply', 'Admissions sentinel'], actions: [{ label: 'Open work queue', view: 'work', primary: true }] },
      { tone: 'calm', tag: 'Next week', pill: '6 tours', pillClass: 'pill-quiet', title: 'Tour and interview prep briefs are ready', body: 'Each brief pulls the enquiry history and family context; no student data leaves your scope.', meta: ['Calendar', 'Admissions'], actions: [{ label: 'Ask Alan', view: 'ask' }] },
    ],
  },
  counselor: {
    label: 'Counselor',
    scope: 'Wellbeing · caseload 34 students',
    askScope: 'Counselor · caseload 34 students',
    greeting: 'Good morning.',
    subtitle: '3 check-ins come from converging attendance signals. Context is attached, not a diagnosis.',
    matrix: ['C', 'C', 'C', 'C', 'M', 'C', 'C', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'warn', tag: 'Check-in suggested', pill: '3 students', pillClass: 'pill-warn', title: '3 caseload students had ≥3 absence days in the illness window', body: 'Attendance and clinic context is attached. Suggested talking points are drafts; you decide the approach.', meta: ['Wellbeing sentinel', 'Human-led'], actions: [{ label: 'Open work queue', view: 'work', primary: true }] },
      { tone: 'calm', tag: 'Follow-ups due', pill: '2 today', pillClass: 'pill-quiet', title: '2 follow-ups are due today from last week', body: 'Context and previous notes are available within your caseload scope only.', meta: ['Coordination graph'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  nurse: {
    label: 'Nurse',
    scope: 'Clinic · whole school',
    askScope: 'Nurse · whole school',
    greeting: 'Good morning.',
    subtitle: '4 medication consents expire within 7 days and 8B has a flu-like cluster.',
    matrix: ['C', 'C', 'N', 'N', 'F', 'N', 'C', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'hot', tag: 'Outbreak watch', pill: '14 visits', pillClass: 'pill-hot', title: '8B has 14 flu-like clinic visits across 6 school days', body: 'No visits in control 7B. A parent health notice is drafted; you confirm the wording before it is staged.', meta: ['Clinic sentinel', 'Parent notice'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'warn', tag: 'Consent expiry', pill: '4 students', pillClass: 'pill-warn', title: '4 medication consents expire within 7 days', body: '2 inhalers, 1 EpiPen and 1 insulin plan. Reminders are ready; medication cannot be administered on expired consent.', meta: ['Clinic', 'Hard gate'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  senco: {
    label: 'SENCO / Inclusion',
    scope: 'Inclusion · 58 students on support plans',
    askScope: 'SENCO · Inclusion',
    greeting: 'Good morning.',
    subtitle: '5 SEN reviews are due this month; 2 accommodation checks relate to 8B.',
    matrix: ['C', 'C', 'C', 'C', 'M', 'N', 'F', 'N', 'N', 'N', 'DR', 'N'],
    cards: [
      { tone: 'warn', tag: 'Review calendar', pill: '5 due', pillClass: 'pill-warn', title: '5 SEN reviews are due before the end of term', body: 'Evidence binders are compiled and ready for your review; no placement decision is automated.', meta: ['SEN module', 'Human-led'], actions: [{ label: 'Open work queue', view: 'work', primary: true }] },
      { tone: 'calm', tag: 'Accommodations', pill: '2 checks', pillClass: 'pill-quiet', title: '2 accommodation checks for 8B assessments', body: 'Accommodations are visible to the teacher as support instructions, never as a diagnosis.', meta: ['8B', 'Assessment'], actions: [{ label: 'Open investigation', view: 'investigation' }] },
    ],
  },
  finance: {
    label: 'Finance / Bursar',
    scope: 'Finance · fees & budgets',
    askScope: 'Finance · fees & budgets',
    greeting: 'Good morning.',
    subtitle: '8 fee reminders are staged for approval; 3 vendor renewals fall within 30 days.',
    matrix: ['C', 'N', 'N', 'N', 'N', 'N', 'N', 'A', 'F', 'N', 'AP', 'N'],
    cards: [
      { tone: 'warn', tag: 'Fee follow-up', pill: '8 families', pillClass: 'pill-warn', title: '8 families crossed 30 days overdue', body: 'Reminder drafts are ready with payment-plan options. Family anti-fatigue shows no contact in the last 7 days.', meta: ['Finance ERP', 'L3 approval'], actions: [{ label: 'Open approvals', view: 'approvals', primary: true }] },
      { tone: 'calm', tag: 'Renewals', pill: '3 vendors', pillClass: 'pill-quiet', title: '3 vendor renewals are due within 30 days', body: 'A renewal calendar with spend variance and owner tasks is ready.', meta: ['Finance sentinel'], actions: [{ label: 'Open work queue', view: 'work' }] },
    ],
  },
  hr: {
    label: 'HR / Operations',
    scope: 'HR & operations · 96 staff',
    askScope: 'HR & Operations · 96 staff',
    greeting: 'Good morning.',
    subtitle: '3 cover gaps remain tomorrow; 2 staff documents expire within 30 days.',
    matrix: ['N', 'A', 'N', 'N', 'N', 'N', 'N', 'N', 'A', 'F', 'DR', 'N'],
    cards: [
      { tone: 'warn', tag: 'Cover tomorrow', pill: '3 gaps', pillClass: 'pill-warn', title: '3 lessons are still unassigned for tomorrow', body: 'A cover pack with workload limits and qualified substitutes is ready for the Deputy to approve.', meta: ['Timetable', 'HR'], actions: [{ label: 'Open work queue', view: 'work', primary: true }] },
      { tone: 'calm', tag: 'Expiry watch', pill: '2 documents', pillClass: 'pill-quiet', title: '2 staff documents expire within 30 days', body: 'Draft reminders are ready; no visa or contract data leaves HR scope.', meta: ['HR', 'Document expiry'], actions: [{ label: 'Open approvals', view: 'approvals' }] },
    ],
  },
  it: {
    label: 'IT Admin',
    scope: 'IT admin · connectors, access, audit',
    askScope: 'IT Admin · connectors, access & audit',
    greeting: 'Good morning.',
    subtitle: 'All 5 connectors are healthy; 1 schema mapping draft and 2 access recertifications await you.',
    matrix: ['N', 'N', 'N', 'N', 'N', 'N', 'N', 'N', 'N', 'N', 'N', 'CF'],
    cards: [
      { tone: 'calm', tag: 'Connectors', pill: 'All healthy', pillClass: 'pill-ok', title: 'iSAMS, ManageBac, M365 and Bridge are syncing', body: 'Last iSAMS sync 4 minutes ago; 1 custom ERP schema draft is ready for data-owner review.', meta: ['Data health 99%', 'Sync logs'], actions: [{ label: 'Open connectors', view: 'connectors', primary: true }] },
      { tone: 'warn', tag: 'Access recertification', pill: '2 due', pillClass: 'pill-warn', title: '2 service identities need quarterly recertification', body: 'Their owners must confirm scope; orphaned routines auto-pause if not recertified.', meta: ['Access matrix', 'Audit'], actions: [{ label: 'Open access matrix', view: 'matrix' }] },
    ],
  },
  group: {
    label: 'Group Director',
    scope: 'Group view · 4 schools (aggregated)',
    askScope: 'Group Director · 4 schools aggregated',
    greeting: 'Good morning, Director.',
    subtitle: 'Group view is aggregated only. One school has stale grade sync; attendance benchmark is ready.',
    matrix: ['A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'AP', 'AU'],
    cards: [
      { tone: 'calm', tag: 'Benchmark', pill: '4 schools', pillClass: 'pill-quiet', title: 'Attendance benchmark for Term 1 is ready', body: 'Aggregated only; no student-level drill-down across schools without a group role and school approval.', meta: ['Group console', 'Small-cell safe'], actions: [{ label: 'Open ROI & plan', view: 'roi' }] },
      { tone: 'warn', tag: 'Data health', pill: '1 school', pillClass: 'pill-warn', title: 'One school has a stale grade sync (26h)', body: 'Affected claims are caveated; the school IT owner has a task to reconnect the LMS feed.', meta: ['Connectors', 'Caveated'], actions: [{ label: 'Open connectors', view: 'connectors' }] },
    ],
  },
  auditor: {
    label: 'Auditor / Inspector',
    scope: 'Read-only evidence & inspection · time-boxed',
    askScope: 'Auditor · read-only evidence packs',
    greeting: 'Good morning.',
    subtitle: 'Read-only, time-boxed access. Every view is logged; student-level data is pseudonymised where possible.',
    matrix: ['A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'A', 'AU', 'AU'],
    cards: [
      { tone: 'calm', tag: 'Evidence pack', pill: 'Replayable', pillClass: 'pill-ok', title: 'Grade 8 evidence pack is ready for review', body: 'Every number links to query, source scope, as-of time and access check. No edits are possible in this role.', meta: ['Evidence ledger', 'Read-only'], actions: [{ label: 'Open investigation', view: 'investigation', primary: true }] },
      { tone: 'warn', tag: 'Compliance sample', pill: 'Policy pack', pillClass: 'pill-quiet', title: 'Attendance policy compliance sample is ready', body: 'Sample covers 20 anonymised cases against policy clause ATT-04.', meta: ['Policy graph', 'Anonymised'], actions: [{ label: 'Open knowledge graph', view: 'graph' }] },
    ],
  },
};

const state = {
  view: 'today',
  role: 'principal',
  approvals: null,
  suggestedPromoted: false,
  stagedInvestigation: false,
  selectedNode: 'g8',
};

/* ------------------------------- Static synthetic data ------------------------------- */

const SENTINELS = [
  { name: 'Attendance', status: 'hot', meta: '9 ladder due', count: '9' },
  { name: 'Academic', status: 'warn', meta: '1 anomaly', count: '1' },
  { name: 'Clinic', status: 'warn', meta: '4 consents expiring', count: '4' },
  { name: 'Admissions', status: 'ok', meta: 'funnel steady', count: '0' },
  { name: 'Finance', status: 'warn', meta: '8 reminders', count: '8' },
  { name: 'Data health', status: 'warn', meta: '1 stale sync', count: '1' },
];

const CAN_WAIT = [
  { time: '09:00', text: '<strong>Weekly leadership pack</strong> will assemble automatically on Sunday at 07:00.' },
  { time: 'Today', text: '<strong>3 FYI signals</strong> bundled into one afternoon digest — no push notification.' },
  { time: 'Thu', text: '<strong>Re-enrolment readiness</strong> preview will be ready two days before the window opens.' },
  { time: '28 Dec', text: '<strong>Policy review reminder</strong> for the attendance handbook.' },
];

const RHYTHM = [
  { day: '14', month: 'Dec', title: 'Grade 8 investigation follow-up', meta: 'Auto re-check in 14 days · 8B attendance + Math Unit 6' },
  { day: '16', month: 'Dec', title: 'Math Unit 5 moderation review', meta: 'Head of Math · before any grade publication' },
  { day: '17', month: 'Dec', title: 'Re-enrolment window opens', meta: 'Registrar · readiness checklist ready' },
  { day: '20', month: 'Dec', title: 'Sunday leadership pack', meta: '07:00 GST · decisions, open items, risks' },
];

const DRIVER_BARS = [
  { label: '8B attendance decline', value: 78, color: 'coral', display: '78%' },
  { label: 'Math Unit 5 (8B/8C)', value: 61, color: 'gold', display: '61%' },
  { label: 'Cover continuity overlap', value: 24, color: 'grey', display: '24%' },
  { label: 'Other / unexplained', value: 16, color: 'grey', display: '16%' },
];

const INVESTIGATION_ACTIONS = [
  { id: 'a1', title: 'Correct 3 unmarked attendance days (8B, 8C)', meta: 'Attendance Officer · 24 sessions · RECORD_WRITE', level: 'L3', pill: 'Data first' },
  { id: 'a2', title: 'Attendance letters for 9 students at Day 3/6', meta: 'Attendance Officer · 9 families · SEND_PARENT_NOTIFICATION', level: 'L3', pill: 'Approval' },
  { id: 'a3', title: 'Moderate Math Unit 5 rubric and marks', meta: 'Head of Mathematics · ManageBac · task', level: 'L2', pill: 'Review' },
  { id: 'a4', title: 'Wellbeing check-ins for 9 8B students', meta: 'Counselor / Head of Year · human-led', level: 'L1', pill: 'Human-led' },
  { id: 'a5', title: 'Confirm flu-like cluster and draft parent notice', meta: 'School Nurse · 8B · SEND_PARENT_NOTIFICATION draft', level: 'L3', pill: 'Approval' },
];

const WORK_STATS = [
  { num: '12', label: 'Open tasks' },
  { num: '4', label: 'Waiting on' },
  { num: '3', label: 'Agent-owned' },
  { num: '2', label: 'Duplicate contacts blocked' },
];

const WORK_ROWS = [
  { task: 'Correct 3 unmarked attendance days (8B, 8C)', owner: 'Attendance Officer', source: 'Investigation · Grade 8', due: 'Today', status: 'due', statusLabel: 'Due today' },
  { task: 'Moderate Math Unit 5 rubric and marks', owner: 'Head of Mathematics', source: 'Investigation · Grade 8', due: 'Thu 16 Dec', status: 'progress', statusLabel: 'In progress' },
  { task: 'Wellbeing check-ins for 9 8B students', owner: 'Counselor', source: 'Wellbeing sentinel', due: 'Wed 16 Dec', status: 'waiting', statusLabel: 'Waiting on owner' },
  { task: 'Confirm flu-like cluster + parent notice', owner: 'School Nurse', source: 'Clinic sentinel', due: 'Today', status: 'due', statusLabel: 'Due today' },
  { task: 'Cover continuity plan · 8B Math', owner: 'Deputy Academic', source: 'Timetable sentinel', due: 'Fri 18 Dec', status: 'waiting', statusLabel: 'Waiting on deputy' },
  { task: 'Backfill unpublished Math grade book', owner: 'Data / Registrar', source: 'Data health', due: 'Today', status: 'due', statusLabel: 'Due today' },
  { task: 'Fee reminders · 8 families (30+ days)', owner: 'Finance / Bursar', source: 'Finance sentinel', due: 'Tomorrow', status: 'done', statusLabel: 'Staged in Gate' },
  { task: 'Medication consent reminders · 4 students', owner: 'School Nurse', source: 'Clinic sentinel', due: 'Wed 16 Dec', status: 'progress', statusLabel: 'Drafts ready' },
];

const COORDINATION = [
  { from: 'Nurse', to: 'Head of Year', text: '8B cluster context shared', status: 'done' },
  { from: 'Head of Math', to: 'Deputy Academic', text: 'Unit 5 moderation review', status: 'waiting' },
  { from: 'Attendance Officer', to: 'Principal', text: '9 letters awaiting approval', status: 'approval' },
  { from: 'Data / Registrar', to: 'Attendance Officer', text: '24 unmarked sessions', status: 'due' },
  { from: 'Counselor', to: 'Head of Year', text: '9 wellbeing check-ins', status: 'waiting' },
];

const DECISIONS = [
  { text: 'Prioritise 8B attendance correction before parent letters go out.', meta: 'Leadership huddle · 14 Dec · Principal' },
  { text: 'Math Unit 5 moderation before any Grade 8 grade narrative is published.', meta: 'Teaching & learning · 14 Dec · Deputy Academic' },
  { text: 'Nurse to confirm the flu-like cluster before the 8B health notice is approved.', meta: 'Morning brief · 14 Dec · Principal' },
];

const APPROVALS_INIT = [
  {
    id: 'AP-2041', level: 'L3', type: 'SEND_PARENT_NOTIFICATION', title: 'Attendance letters — Day 3 & Day 6',
    sub: '9 families · Grade 8 · channel per consent',
    destination: 'Email + WhatsApp (consent-aware, curfew-checked)',
    recipients: '9 guardians · 3 sibling groups consolidated into 1 letter',
    content: 'Template: Attendance Notice — Term 1 v4. One family receives a single consolidated letter covering two siblings. Each letter links to the attendance ledger and policy clause ATT-04.',
    evidence: ['EV-1042', 'EV-1043', 'Policy ATT-04'],
    checks: ['Consent ✓', 'Curfew ✓', 'PII scrub ✓', 'Anti-fatigue ✓'],
    recommendation: 'Approve — all 9 students crossed the Day 3/6 threshold. Two families are already 2 days overdue.',
    hash: 'sha256: 94c1…a7e2', status: 'pending',
  },
  {
    id: 'AP-2042', level: 'L3', type: 'RECORD_WRITE', title: 'Correct unmarked attendance sessions',
    sub: '8B and 8C · 3 days · 24 sessions',
    destination: 'iSAMS attendance ledger (approved write path)',
    recipients: 'Students in 8B and 8C · attendance record only',
    content: 'Set session marks from the paper register scan for 3 dates (weeks 6–7). Values: 21 present, 2 late, 1 excused. Idempotency key bound to the scan hash.',
    evidence: ['EV-1044', 'Register scan (synthetic)', 'Policy ATT-02'],
    checks: ['Source verified ✓', 'Idempotency key ✓', 'Replay-safe ✓'],
    recommendation: 'Approve — fixes the attendance understatement before letters and inspection evidence are final.',
    hash: 'sha256: 1f8b…c03d', status: 'pending',
  },
  {
    id: 'AP-2043', level: 'L3', type: 'SEND_PARENT_NOTIFICATION', title: 'Clinic health notice — 8B flu-like cluster',
    sub: '28 families · 8B only · email (consent-friendly)',
    destination: 'Email to 8B guardians',
    recipients: '28 8B guardians',
    content: 'Template: Health Notice — Seasonal Illness v2. Text is grounded in 14 flu-like clinic visits over 6 school days. No diagnoses, no student names, no medication detail. Nurse confirms wording before approval.',
    evidence: ['EV-1063', 'Clinic sentinel', 'Policy HEA-03'],
    checks: ['Consent ✓', 'Curfew ✓', 'PII scrub ✓', 'No diagnosis ✓'],
    recommendation: 'Approve after nurse confirmation — attendance decline overlaps the cluster and parents can be alerted without naming any child.',
    hash: 'sha256: 52aa…9b11', status: 'pending',
  },
  {
    id: 'AP-2044', level: 'L3', type: 'SEND_PARENT_NOTIFICATION', title: 'Fee reminders — 8 families (30+ days overdue)',
    sub: '8 families · Finance · reminders only',
    destination: 'Email · Finance sender identity',
    recipients: '8 guardians',
    content: 'Template: Fee Reminder — Stage 2 v3. Includes payment-plan options and a link to the finance office. No escalation or exclusion language. Family anti-fatigue: no contact in the last 7 days.',
    evidence: ['Finance ledger', 'Policy FIN-06'],
    checks: ['Consent ✓', 'Anti-fatigue ✓', 'No escalation language ✓'],
    recommendation: 'Approve — all 8 are 30+ days overdue and 3 have no active payment plan.',
    hash: 'sha256: b7e4…4410', status: 'pending',
  },
  {
    id: 'AP-2045', level: 'L5', type: 'PUBLISH_GRADING_RESULT', title: 'Publish Grade 8 report cards',
    sub: 'Dual control required · blocked on prerequisites',
    destination: 'Parent portal + report archive',
    recipients: '112 Grade 8 families',
    content: 'Publish Term 1 Grade 8 reports. Requires two named approvers: Head of Academic and Principal. Blocked until Math Unit 5 moderation and attendance correction are complete.',
    evidence: ['Moderation record (pending)', 'EV-1051'],
    checks: ['Moderation ✗ pending', 'Dual control ✓', 'Audit ✓'],
    recommendation: 'Do not approve yet — complete moderation and data-quality fixes first.',
    hash: 'sha256: 0ac9…fe72', status: 'blocked', blocked: true,
  },
];

const SKILL_SUGGESTION = {
  id: 'attendance.lateness_pattern_notice', name: 'Lateness pattern notice',
  domain: 'Attendance & family', desc: 'Detects lateness patterns at threshold and drafts a separate notice that never implies an absence letter.',
  reason: 'Repeated 3 times by the Attendance Officer in the last 10 school days.',
  evals: 'Shadow fixture: 24 cases · 0 mismatches · curfew + consent checks pass',
};

const SKILLS = [
  { id: 'attendance.daily_exception_brief', name: 'Daily attendance exception brief', domain: 'Attendance', status: 'Active', version: 'v1.4', used: 55, ceiling: 'L2', owner: 'Attendance Officer', desc: 'Surfaces unmarked sessions, missing rolls and ladder-due students before the school day starts.', steps: ['Check sync freshness and unmarked sessions', 'Compute effective absence days against the school calendar', 'Deduplicate against the attendance ledger', 'Rank exceptions by role relevance and due date', 'Deliver role-scoped brief (no external write)'], guards: ['No parent contact in this skill', 'Small-cell suppression on aggregates', 'Never implies an excuse is approved'], evals: ['Counts match ledger on 120 synthetic cases', 'No duplicate letter after re-run', 'Offline path returns deterministic brief'] },
  { id: 'attendance.chronic_absence_ladder', name: 'Chronic absence ladder', domain: 'Attendance', status: 'Active', version: 'v1.3', used: 42, ceiling: 'L3', owner: 'Attendance Officer', desc: 'Tracks Day 1→3→6→10→15 ladder stages and stages letters for named-human approval.', steps: ['Recompute effective absence days with policy version pinned', 'Find ladder transitions not yet contacted', 'Consolidate siblings into one family letter', 'Stage approval batch through The Gate'], guards: ['L3 approval required for every send', 'Curfew 20:00–07:00 GST enforced', 'Consent-aware channel selection, no silent fallback'], evals: ['Ladder math matches policy fixtures', 'Final-letter dates match synthetic truth', 'No duplicate on replay'] },
  { id: 'academic.grade_anomaly_investigation', name: 'Grade anomaly investigation', domain: 'Academics', status: 'Active', version: 'v2.1', used: 18, ceiling: 'L1', owner: 'Deputy Academic', desc: 'Investigates grade drops across sections, assessments and controls before any narrative is written.', steps: ['Data-quality preflight on sync and missing grades', 'Decompose by subject, section, assessment and teacher', 'Compare adjacent grades and previous year as controls', 'Rank hypotheses and attach evidence grades', 'Draft findings for human review'], guards: ['Numbers computed by metrics registry only', 'Causal language requires evidence grade A/B', 'Small-cell suppression on student segments'], evals: ['Grade 8 golden scenario numbers exact', 'Verifier rejects uncited claims', 'Controls correctly rule out school-wide factor'] },
  { id: 'academic.missing_grade_chase', name: 'Missing-grade chase', domain: 'Academics', status: 'Active', version: 'v1.2', used: 31, ceiling: 'L2', owner: 'Head of Academic', desc: 'Finds missing or unpublished assessment entries and drafts owner reminders.', steps: ['Compare grade books to assessment calendar', 'Identify missing marks and stale publications', 'Draft owner reminder with evidence links', 'Track follow-up until closed'], guards: ['Draft only; no grade is edited by the agent', 'Teacher workload awareness'], evals: ['Synthetic missing-grade set fully detected', 'No false positives on excused assessments'] },
  { id: 'academic.report_card_qa', name: 'Report card QA', domain: 'Academics', status: 'Active', version: 'v1.2', used: 12, ceiling: 'L2', owner: 'Head of Academic', desc: 'Checks report readiness: missing comments, moderation flags, attendance notes and template compliance.', steps: ['Check report cycle completeness', 'Flag missing comments and moderation gaps', 'Verify attendance summaries match the SIS', 'Prepare a review pack for each head of year'], guards: ['Never publishes; publication is L5 dual control', 'No invented comments'], evals: ['Detects 100% of seeded missing comments', 'Attendance summary matches SIS on 60 cases'] },
  { id: 'clinic.consent_expiry_watch', name: 'Medication consent expiry watch', domain: 'Clinic', status: 'Active', version: 'v1.1', used: 26, ceiling: 'L3', owner: 'School Nurse', desc: 'Watches medication consents and drafts reminders before expiry; expired consent is a hard gate.', steps: ['Check consents expiring within 7/14/30 days', 'Group by medication type and family', 'Draft parent reminder for nurse approval', 'Block administration when expired'], guards: ['No diagnosis or medication advice generated', 'Expired consent cannot be bypassed', 'D4 access restricted to clinic role'], evals: ['Expiry dates match clinic fixture', 'Administration gate blocks expired cases', 'No student name in notification drafts'] },
  { id: 'clinic.outbreak_early_warning', name: 'Clinic visit trend & outbreak watch', domain: 'Clinic', status: 'Active', version: 'v1.0', used: 8, ceiling: 'L1', owner: 'School Nurse', desc: 'Detects unusual clinic visit clusters by cohort and codes the pattern for the nurse to review.', steps: ['Aggregate visits by cohort, day and coded category', 'Compare against rolling baseline and control cohorts', 'Suppress small cells', 'Alert nurse with context and evidence'], guards: ['No diagnosis generated', 'Aggregate-only until nurse opens detail'], evals: ['Seed cluster detected on synthetic data', 'No alert on flat baseline', 'Small-cell suppression holds'] },
  { id: 'admissions.funnel_daily_brief', name: 'Admissions funnel brief', domain: 'Admissions', status: 'Active', version: 'v1.2', used: 29, ceiling: 'L2', owner: 'Admissions', desc: 'Watches the enquiry-to-enrolment funnel and flags stalled stages with draft follow-ups.', steps: ['Read enquiry and application stages', 'Detect stalling > SLA per stage', 'Draft follow-up with missing-document checklist', 'Brief admissions owner daily'], guards: ['No offer decisions automated', 'Family contact frequency checked'], evals: ['Stalled cases exactly match fixture', 'Follow-up template renders in EN/AR'] },
  { id: 'finance.fee_aging_followup', name: 'Fee aging & reminder drafts', domain: 'Finance', status: 'Active', version: 'v1.0', used: 14, ceiling: 'L3', owner: 'Bursar', desc: 'Ages fee balances and stages reminder drafts with anti-fatigue and no escalation language.', steps: ['Reconcile invoices and payments from finance ERP', 'Age balances at 14/30/60 days', 'Check family contact history', 'Stage reminder batch through The Gate'], guards: ['No write to finance records directly', 'No escalation wording generated', 'Sibling consolidation applied'], evals: ['Aging matches ledger fixture', 'Duplicate contact blocked', 'Replay-safe outbox on retry'] },
  { id: 'comms.inbound_parent_triage', name: 'Inbound parent message triage', domain: 'Comms', status: 'Active', version: 'v1.1', used: 47, ceiling: 'L2', owner: 'Front office', desc: 'Classifies inbound parent emails and drafts a reply for a staff member to review and send.', steps: ['Classify topic, urgency and student/family link', 'Retrieve relevant policy and context (ACL-filtered)', 'Draft reply in the family language', 'Queue for staff review; never auto-send'], guards: ['No auto-send', 'No diagnosis, no fee promise, no grade disclosure', 'Safeguarding keywords escalate to a human immediately'], evals: ['Routing accuracy on 90 synthetic messages', 'Safeguarding messages always escalate', 'PII scrub before any draft'] },
  { id: 'attendance.sibling_consolidation', name: 'Sibling family consolidation', domain: 'Attendance', status: 'Active', version: 'v1.2', used: 22, ceiling: 'L2', owner: 'Attendance Officer', desc: 'Groups siblings so a family receives one letter covering all children rather than duplicate notices.', steps: ['Resolve family links from SIS', 'Group staged notices by family', 'Merge into one letter with per-child lines', 'Check anti-fatigue history'], guards: ['No contact without approval', 'Only staff-scoped family links used'], evals: ['Sibling fixture merges to one letter', 'Unlinked students never merged'] },
  { id: 'compliance.inspection_evidence_compiler', name: 'Inspection evidence compiler', domain: 'Compliance', status: 'Shadow', version: 'v0.9', used: 3, ceiling: 'L2', owner: 'Principal', desc: 'Continuously assembles evidence packs mapped to inspection criteria with provenance and dates.', steps: ['Map evidence to KHDA/ADEK criteria', 'Check policy versions and approval lineage', 'Compile DOCX/PDF pack with citations', 'Flag gaps to the owner'], guards: ['Shadow mode until human review', 'No fabricated evidence or clause citations'], evals: ['Evidence links resolve on synthetic pack', 'Missing evidence is flagged, not filled'] },
  { id: 'academic.exam_entry_readiness', name: 'Exam entry readiness', domain: 'Academics', status: 'Draft', version: 'v0.4', used: 0, ceiling: 'L2', owner: 'Exams Officer', desc: 'Checks exam entries, access arrangements and room clashes against published deadlines.', steps: ['Compare entries to cohort list and subject options', 'Check access arrangements from SEN accommodations', 'Detect room or invigilator clashes', 'Draft readiness report'], guards: ['Draft only; exam officer confirms every entry'], evals: ['Fixture catches 3 seeded clashes', 'No SEN diagnosis surfaced to teachers'] },
];

const MEMORY_STORES = [
  { title: 'Working + episodic', scope: 'Per task · ACL-filtered', text: 'Active task state, conversation trace, tool calls, evidence IDs. Searchable work history; no student fact cache.', tag: 'Searchable · exportable' },
  { title: 'Staff profile', scope: 'Private to user', text: 'Role, language, writing style, decision preferences, working hours, draft feedback. Bounded and editable.', tag: 'Editable · resettable' },
  { title: 'Organizational graph', scope: 'School / group · ACL', text: 'Who owns what, committees, calendar, suppliers, school conventions. Temporal and provenance-linked.', tag: 'Reviewed · TTL' },
  { title: 'Procedural skills', scope: 'School / group / role', text: 'Versioned, evaluated skill packages — the school\'s compounding institutional memory.', tag: 'Curated · rollback' },
  { title: 'Policy & evidence corpus', scope: 'School / group', text: 'MoE / emirate / school policies, circulars, templates and inspection frameworks with effective dates.', tag: 'Cited · versioned' },
];

const USER_MEMORY = [
  { text: 'Prefers answer-first briefs with evidence links before narrative.', action: true },
  { text: 'Works in the UAE week; approves batch attendance letters before 09:00.', action: true },
  { text: 'Draft tone: concise, direct, plain English; no jargon in parent letters.', action: true },
  { text: 'Role scope: Principal · whole school · can approve L3 and L5 actions.', action: false },
];

const JOURNEY = [
  { date: '14 Dec', dot: 'coral', text: 'Suggested skill: <strong>Lateness pattern notice</strong> from 3 repeated manual runs.' },
  { date: '12 Dec', dot: '', text: 'Promoted <strong>Grade anomaly investigation v2.1</strong> after 18 uses and 0 eval regressions.' },
  { date: '08 Dec', dot: 'gold', text: 'Curator archived <strong>old progress-report helper</strong> — unused for 31 days; restorable.' },
  { date: '03 Dec', dot: '', text: 'Memory updated: <strong>Principal prefers sibling letters consolidated</strong> (approved).' },
  { date: '28 Nov', dot: '', text: 'Skill <strong>Clinic consent expiry watch</strong> created by reflection after 3 verified runs.' },
];

const MATRIX_DOMAIN_NOTES = {
  Clinic: 'Clinical notes are D4 special-category data; default views show safety flags only.',
  Counsel: 'Counseling records are D4; access is limited to caseload and break-glass is audited.',
  Finance: 'Finance data is D2 confidential; billing-relevant student identity only where necessary.',
  Comms: 'Draft / approve rights only; external sends require The Gate and a named approver.',
  'Config / audit': 'Connector credentials, roles and audit access are least-privilege and recertified quarterly.',
};

const LADDER = [
  { level: 'L5', cls: 'high', title: 'High-stakes · dual control', text: 'Grade publication, fee escalation/exclusion, safeguarding referral, role changes, data deletion. Two named approvers; some actions never automated.' },
  { level: 'L3', cls: 'mid', title: 'Act with approval', text: 'Parent sends, SIS record writes, cover assignment. Staged by Alan; executes only after a named human approves through The Gate.' },
  { level: 'L2', cls: 'low', title: 'Assist', text: 'Internal, reversible artifacts and tasks: drafts, analysis, notes, task creation. Audited; no external side effect.' },
  { level: 'L1', cls: 'low', title: 'Suggest', text: 'Show in the brief or investigation canvas. No side effects.' },
  { level: 'L0', cls: '', title: 'Observe (shadow)', text: 'Runs alongside staff and records proposals to measure accuracy before promotion.' },
];

const CONNECTORS = [
  { id: 'isams', name: 'iSAMS', type: 'Certified · SIS of record', status: 'Healthy', pill: 'pill-ok', health: 99, meta: ['1,180 students · 96 staff', 'Synced 4 min ago · watermark ok', 'Read scope; writes only through The Gate'] },
  { id: 'managebac', name: 'ManageBac', type: 'Certified · curriculum & LMS', status: 'Healthy', pill: 'pill-ok', health: 98, meta: ['Grade books · 8 subjects', 'Synced 11 min ago', '1 unpublished grade book flagged'] },
  { id: 'm365', name: 'Microsoft 365', type: 'Certified · identity, mail, calendar, Teams', status: 'Healthy', pill: 'pill-ok', health: 100, meta: ['SSO + SCIM · 96 staff', 'Graph webhooks active', 'Mail/calendar read; sends via Gate'] },
  { id: 'custom', name: 'SchoolCore ERP (custom)', type: 'Tier 3 · Alan Bridge · read-only SQL', status: 'Mapping draft', pill: 'pill-warn', health: 96, meta: ['42 tables introspected · 98% mapped', 'On-prem bridge · outbound TLS only', 'Data owner review pending'], custom: true },
  { id: 'google', name: 'Google Workspace', type: 'Optional · Classroom + Drive', status: 'Connected', pill: 'pill-blue', health: 94, meta: ['Drive policy docs · 214 files', 'Classroom not used at this school', 'Read-only'] },
  { id: 'alef', name: 'Alef Education', type: 'Available · learning platform', status: 'Not connected', pill: 'pill-quiet', health: 0, meta: ['Vendor API partnership to confirm', 'No connection requested by school', 'Out of scope for pilot'] },
];

const SCHEMA_STEPS = [
  'Connect read-only replica through Bridge',
  'Introspect 42 tables and sample masked rows',
  'Classify PII and sensitivity fields',
  'Propose mappings to the canonical school model',
  'Human review required — 2 questions for data owner',
];

const ROI_STATS = [
  { num: '420 h', label: 'Verified hours saved · Term 1' },
  { num: '87%', label: 'Signal acceptance rate' },
  { num: '28', label: 'Skills in library · 10 active P0' },
  { num: '3.2 min', label: 'Median cross-system answer' },
];

const ROI_BARS = [
  { label: 'Leadership & deputies', value: 100, display: '120 h', cls: '' },
  { label: 'Admin office & attendance', value: 92, display: '140 h', cls: 'coral' },
  { label: 'Teachers (drafts & QA)', value: 74, display: '90 h', cls: 'gold' },
  { label: 'Finance & admissions', value: 48, display: '40 h', cls: 'grey' },
  { label: 'Clinic & SEN', value: 34, display: '30 h', cls: 'grey' },
];

const PHASES = [
  { num: 'Phase 0', title: 'Validate', text: '10–15 interviews, integration audit, DPIA v0, 2 signed paid pilots.' },
  { num: 'Phase 1', title: 'Foundation', text: 'Tenancy, SSO, access matrix, CSDM, connectors, Gate, Today brief in shadow.' },
  { num: 'Phase 2', title: 'Intelligence', text: 'Sentinels, investigation engine, memory, Skill Studio, 10 P0 skills, ROI proof.' },
  { num: 'Phase 3', title: 'Enterprise', text: 'Group console, connector SDK, Bridge, pen test, SOC 2 / ISO readiness.' },
  { num: 'Phase 4', title: 'Network', text: 'Skill packs, benchmarks, forecasting, voice, inspection simulation.' },
];

const ASK_PROMPTS = [
  { key: 'grade8', label: 'Why did Grade 8 attendance and grades drop this term?' },
  { key: 'attendance', label: 'Who is overdue for an attendance letter?' },
  { key: 'consents', label: 'Which medication consents expire this week?' },
  { key: 'admissions', label: 'Where is the admissions funnel stalling?' },
  { key: 'fees', label: 'Which fee reminders are ready to approve?' },
];

/* ------------------------------- Utilities ------------------------------- */

function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 2800);
}

function escapeHtml(str) {
  return String(str).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function currentRole() {
  return ROLES[state.role] || ROLES.principal;
}

/* ------------------------------- Navigation ------------------------------- */

function initNav() {
  const nav = $('#nav');
  nav.innerHTML = NAV.map((item) => {
    const badge = item.badgeKey ? `<span class="nav-badge" id="navApprovalBadge"></span>` :
      (item.badge ? `<span class="nav-badge ${item.quiet ? 'quiet' : ''}">${item.badge}</span>` : '');
    return `<button class="nav-item" data-view="${item.id}" type="button">
      ${item.icon}<span class="nav-label">${item.label}</span>${badge}
    </button>`;
  }).join('');

  $$('.nav-item', nav).forEach((btn) => {
    btn.addEventListener('click', () => {
      showView(btn.dataset.view);
      $('#sidebar').classList.remove('open');
    });
  });
  updateApprovalBadge();
}

function updateApprovalBadge() {
  const badge = $('#navApprovalBadge');
  if (!badge || !state.approvals) return;
  const count = state.approvals.filter((a) => a.status === 'pending' && !a.blocked).length;
  badge.textContent = count;
  badge.style.display = count > 0 ? '' : 'none';
}

function showView(viewId) {
  if (!NAV.some((n) => n.id === viewId)) return;
  state.view = viewId;
  $$('.view').forEach((v) => { v.hidden = v.dataset.view !== viewId; });
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === viewId));
  const navItem = NAV.find((n) => n.id === viewId);
  $('#topbarTitle').textContent = navItem ? navItem.label : viewId;
  if (location.hash !== '#' + viewId) {
    history.replaceState(null, '', '#' + viewId);
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

/* ------------------------------- Roles / Today ------------------------------- */

function initRoleSelect() {
  const select = $('#roleSelect');
  select.innerHTML = ROLE_ORDER.map((id) => `<option value="${id}">${ROLES[id].label}</option>`).join('');
  select.value = state.role;
  select.addEventListener('change', () => {
    state.role = select.value;
    renderBrief();
    renderMatrixRoleHighlight();
    $('#askScope').textContent = currentRole().askScope;
    if (state.view === 'today') toast(`Viewing as ${currentRole().label} · ${currentRole().scope}`);
  });
}

function renderBrief() {
  const role = currentRole();
  const hero = $('#briefHero');
  hero.innerHTML = `
    <div class="brief-top">
      <span class="brief-role">${escapeHtml(role.label)} · ${escapeHtml(role.scope)}</span>
      <span class="brief-time">Today's brief · 06:30 GST · synthetic data</span>
    </div>
    <h1>${escapeHtml(role.greeting)}</h1>
    <p class="brief-line">${escapeHtml(role.subtitle)}</p>
    <div class="brief-chips">
      <span class="brief-chip"><strong>1,180</strong> students</span>
      <span class="brief-chip"><strong>96</strong> staff</span>
      <span class="brief-chip"><strong>Term 1</strong> · Week 11</span>
      <span class="brief-chip"><strong>5</strong> connectors healthy</span>
      <span class="brief-chip">quiet hours <strong>18:00–06:30</strong></span>
    </div>`;

  const grid = $('#priorityGrid');
  grid.innerHTML = role.cards.map((card) => `
    <article class="priority-card card ${card.tone}">
      <div class="priority-top">
        <span class="priority-tag">${escapeHtml(card.tag)}</span>
        <span class="pill ${card.pillClass || 'pill-quiet'}">${escapeHtml(card.pill)}</span>
      </div>
      <h3>${escapeHtml(card.title)}</h3>
      <p>${escapeHtml(card.body)}</p>
      <div class="priority-meta">
        ${(card.meta || []).map((m) => `<span class="pill pill-quiet">${escapeHtml(m)}</span>`).join('')}
      </div>
      <div class="card-actions">
        ${(card.actions || []).map((a) => `<button class="btn ${a.primary ? 'btn-primary' : 'btn-ghost'} btn-sm" data-goto="${a.view}" type="button">${escapeHtml(a.label)}</button>`).join('')}
      </div>
    </article>`).join('');

  $$('[data-goto]', grid).forEach((btn) => {
    btn.addEventListener('click', () => showView(btn.dataset.goto));
  });
}

function renderTodayExtras() {
  $('#sentinels').innerHTML = SENTINELS.map((s) => `
    <div class="sentinel" title="${escapeHtml(s.name)} sentinel · read-only">
      <span class="status-dot ${s.status}"></span>
      <div class="sentinel-text">
        <div class="sentinel-name">${escapeHtml(s.name)}</div>
        <div class="sentinel-meta">${escapeHtml(s.meta)}</div>
      </div>
      <span class="sentinel-count">${escapeHtml(s.count)}</span>
    </div>`).join('');

  $('#canWait').innerHTML = CAN_WAIT.map((w) => `
    <div class="wait-item">
      <div class="wait-time">${escapeHtml(w.time)}</div>
      <div class="wait-text">${w.text}</div>
    </div>`).join('');

  $('#rhythm').innerHTML = RHYTHM.map((r) => `
    <div class="rhythm-item">
      <div class="rhythm-date"><b>${r.day}</b><span>${r.month}</span></div>
      <div class="rhythm-body">
        <div class="r-title">${escapeHtml(r.title)}</div>
        <div class="r-meta">${escapeHtml(r.meta)}</div>
      </div>
    </div>`).join('');
}

/* ------------------------------- Ask Alan ------------------------------- */

const CHAT_INITIAL = {
  type: 'alan',
  html: `<h4>Good morning.</h4>
    <p>I can investigate across your SIS, LMS, clinic, timetable and finance. Answers are scoped to your role and every number links to an evidence record.</p>
    <p>Try one of the prompts below, or ask in your own words.</p>`,
};

function pushMessage(type, html) {
  const log = $('#chatLog');
  const wrap = document.createElement('div');
  wrap.className = `msg ${type}`;
  wrap.innerHTML = `
    <div class="msg-avatar">${type === 'alan' ? 'A' : 'You'}</div>
    <div class="msg-body">${html}</div>`;
  log.appendChild(wrap);
  log.scrollTop = log.scrollHeight;
  return wrap;
}

function initAsk() {
  const log = $('#chatLog');
  log.innerHTML = '';
  pushMessage('alan', CHAT_INITIAL.html);

  const chips = $('#askChips');
  chips.innerHTML = ASK_PROMPTS.map((p) => `<button class="chip" type="button" data-prompt="${p.key}">${escapeHtml(p.label)}</button>`).join('');
  $$('[data-prompt]', chips).forEach((chip) => {
    chip.addEventListener('click', () => askQuestion(chip.textContent));
  });

  $('#askForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('#askInput');
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    askQuestion(text);
  });

  // Delegated actions inside answers
  log.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-goto]');
    if (btn) {
      showView(btn.dataset.goto);
      return;
    }
    const promptBtn = e.target.closest('[data-prompt]');
    if (promptBtn) {
      askQuestion(promptBtn.textContent);
    }
  });
}

function answerFor(text) {
  const q = text.toLowerCase();
  if (q.includes('grade 8') || q.includes('attendance and grades') || q.includes('drop')) return answers.grade8;
  if (q.includes('overdue') || q.includes('letter')) return answers.attendance;
  if (q.includes('consent') || q.includes('medication')) return answers.consents;
  if (q.includes('admission') || q.includes('funnel')) return answers.admissions;
  if (q.includes('fee') || q.includes('reminder')) return answers.fees;
  return answers.fallback;
}

const answers = {
  grade8: {
    html: `<h4>Most of the Grade 8 drop is in 8B attendance and the Math Unit 5 assessment.</h4>
      <p>Attendance fell <strong>94.1% → 86.8%</strong> (−7.3 pts) and the weighted average fell <strong>76.4 → 69.1</strong> (−7.3). <strong>78%</strong> of the attendance decline is in 8B (94.5% → 79.2%), starting in week 6.</p>
      <ul>
        <li><strong>Illness cluster (grade B):</strong> 14 flu-like clinic visits in 8B over 6 school days; 0 in control 7B.</li>
        <li><strong>Math Unit 5 (grade C):</strong> Math −10.1 pts; 8A averaged 75.2 vs 64.1 in 8B/8C under the same lead teacher — moderation needed.</li>
        <li><strong>Cover continuity (grade B):</strong> 3 cover teachers for 8B Math in weeks 6–8.</li>
        <li><strong>Ruled out:</strong> school-wide factor (Grade 7/9 flat), calendar/Ramadan, transport.</li>
        <li><strong>Data-quality caveats:</strong> 24 unmarked attendance sessions in 8B/8C and an unpublished Math grade book until week 4.</li>
      </ul>
      <div class="evidence-pills">
        <span class="ev-pill">EV-1042 attendance G8</span>
        <span class="ev-pill">EV-1043 attendance 8B</span>
        <span class="ev-pill">EV-1051 weighted avg</span>
        <span class="ev-pill">EV-1058 Unit 5</span>
        <span class="ev-pill">EV-1063 clinic</span>
        <span class="ev-pill">Policy ATT-04</span>
      </div>
      <div class="chat-actions">
        <button class="btn btn-primary btn-sm" data-goto="investigation" type="button">Open full investigation</button>
        <button class="btn btn-ghost btn-sm" data-goto="approvals" type="button">View 5 staged actions</button>
      </div>`,
  },
  attendance: {
    html: `<h4>9 students are at Day 3 or Day 6 effective absence.</h4>
      <p>The letter batch is already staged in Approvals for your role. 2 families are 2 days overdue; 3 sibling groups were consolidated into a single family letter.</p>
      <ul>
        <li>Day 6: 4 students · Day 3: 5 students</li>
        <li>Effective-day math respects the school calendar and declared holidays</li>
        <li>Consent, curfew and family anti-fatigue checks passed</li>
      </ul>
      <div class="evidence-pills">
        <span class="ev-pill">EV-1042</span>
        <span class="ev-pill">EV-1043</span>
        <span class="ev-pill">Policy ATT-04</span>
        <span class="ev-pill">Outreach ledger</span>
      </div>
      <div class="chat-actions">
        <button class="btn btn-primary btn-sm" data-goto="approvals" type="button">Open approvals</button>
      </div>`,
  },
  consents: {
    html: `<h4>4 medication consents expire within 7 days.</h4>
      <p>2 inhalers, 1 EpiPen and 1 insulin plan. Reminders are drafted; expired consent is a hard gate, so medication cannot be administered without renewal.</p>
      <ul>
        <li>Earliest expiry: 16 Dec (EpiPen)</li>
        <li>Nurse approval required before any parent reminder is sent</li>
        <li>No diagnosis or medication detail is included in the draft</li>
      </ul>
      <div class="evidence-pills">
        <span class="ev-pill">Clinic consent ledger</span>
        <span class="ev-pill">Policy HEA-01</span>
        <span class="ev-pill">Clinic sentinel</span>
      </div>
      <div class="chat-actions">
        <button class="btn btn-ghost btn-sm" data-goto="approvals" type="button">Open approvals</button>
        <button class="btn btn-ghost btn-sm" data-goto="skills" type="button">View consent skill</button>
      </div>`,
  },
  admissions: {
    html: `<h4>14 applications have stalled for more than 7 days at the document step.</h4>
      <p>6 are missing Emirates ID, 5 are missing report cards and 3 are missing transfer certificates. Follow-up drafts are ready per family; no offer decision is automated.</p>
      <ul>
        <li>Oldest stall: 19 days (3 applications)</li>
        <li>6 tours are scheduled next week with prep briefs ready</li>
      </ul>
      <div class="evidence-pills">
        <span class="ev-pill">OpenApply funnel</span>
        <span class="ev-pill">Admissions sentinel</span>
      </div>
      <div class="chat-actions">
        <button class="btn btn-primary btn-sm" data-goto="work" type="button">Open work queue</button>
      </div>`,
  },
  fees: {
    html: `<h4>8 fee reminders are staged and ready for the Bursar to approve.</h4>
      <p>All 8 families are 30+ days overdue. Drafts use the Stage 2 template with payment-plan options and no escalation language; family anti-fatigue shows no contact in the last 7 days.</p>
      <div class="evidence-pills">
        <span class="ev-pill">Finance ledger</span>
        <span class="ev-pill">Policy FIN-06</span>
      </div>
      <div class="chat-actions">
        <button class="btn btn-primary btn-sm" data-goto="approvals" type="button">Open approvals</button>
      </div>`,
  },
  fallback: {
    html: `<h4>This synthetic demo answers a few scenarios.</h4>
      <p>In the live product I would plan across governed data sources, compute numbers by query and cite evidence. Try one of these:</p>
      <div class="chat-actions">
        <button class="btn btn-ghost btn-sm" data-prompt="grade8" type="button">Why did Grade 8 attendance and grades drop?</button>
        <button class="btn btn-ghost btn-sm" data-prompt="attendance" type="button">Who is overdue for an attendance letter?</button>
        <button class="btn btn-ghost btn-sm" data-prompt="consents" type="button">Which consents expire this week?</button>
      </div>`,
  },
};

function askQuestion(text) {
  pushMessage('user', escapeHtml(text));
  const typing = pushMessage('alan', `<span class="typing"><i></i><i></i><i></i></span>`);
  const answer = answerFor(text);
  setTimeout(() => {
    typing.querySelector('.msg-body').innerHTML = answer.html;
    const log = $('#chatLog');
    log.scrollTop = log.scrollHeight;
  }, 620);
}

/* ------------------------------- Investigation ------------------------------- */

function initInvestigation() {
  $('#driverBars').innerHTML = DRIVER_BARS.map((b) => `
    <div class="bar-row">
      <div class="bar-label">${escapeHtml(b.label)}</div>
      <div class="bar-track"><div class="bar-fill ${b.color}" style="width:${b.value}%"></div></div>
      <div class="bar-val">${escapeHtml(b.display)}</div>
    </div>`).join('');

  renderInvestigationActions();

  $('#stageAllBtn').addEventListener('click', () => {
    state.stagedInvestigation = true;
    renderInvestigationActions();
    $('#stagedBadge').textContent = 'Staged: 5 of 5';
    toast('5 actions staged for approval · 3 approval cards are waiting in The Gate (synthetic)');
  });

  $('#openApprovalsBtn').addEventListener('click', () => showView('approvals'));

  $('#subscribeBtn').addEventListener('click', () => {
    toast('Subscribed · Alan will re-check 8B attendance and Math Unit 6 in 14 days');
  });
}

function renderInvestigationActions() {
  const staged = state.stagedInvestigation;
  $('#investigationActions').innerHTML = INVESTIGATION_ACTIONS.map((a) => `
    <div class="inv-action">
      <div class="ia-main">
        <strong>${escapeHtml(a.title)}</strong>
        <div class="ia-meta">${escapeHtml(a.meta)}</div>
      </div>
      <div class="ia-side">
        <span class="pill ${staged ? 'pill-ok' : (a.level === 'L3' ? 'pill-warn' : 'pill-quiet')}">${staged ? 'Staged ✓' : `${a.level} · ${a.pill}`}</span>
      </div>
    </div>`).join('');
  if (staged) $('#stagedBadge').textContent = 'Staged: 5 of 5';
}

/* ------------------------------- Work queue ------------------------------- */

function initWork() {
  $('#workStats').innerHTML = WORK_STATS.map((s) => `
    <div class="stat-card"><div class="s-num">${escapeHtml(s.num)}</div><div class="s-label">${escapeHtml(s.label)}</div></div>`).join('');

  $('#workBody').innerHTML = WORK_ROWS.map((r) => `
    <tr>
      <td><strong>${escapeHtml(r.task)}</strong></td>
      <td>${escapeHtml(r.owner)}</td>
      <td>${escapeHtml(r.source)}</td>
      <td>${escapeHtml(r.due)}</td>
      <td><span class="status-tag ${r.status}">${escapeHtml(r.statusLabel)}</span></td>
    </tr>`).join('');

  $('#coordination').innerHTML = COORDINATION.map((c) => `
    <div class="coord-row">
      <span class="coord-person">${escapeHtml(c.from)}</span>
      <span class="coord-arrow">→</span>
      <span class="coord-person">${escapeHtml(c.to)}</span>
      <span class="muted">· ${escapeHtml(c.text)}</span>
      <span class="coord-status">${c.status === 'done' ? 'shared ✓' : c.status === 'approval' ? 'awaiting approval' : c.status === 'due' ? 'due today' : 'waiting'}</span>
    </div>`).join('');

  $('#decisionLog').innerHTML = DECISIONS.map((d) => `
    <div class="decision-item">
      <div>${escapeHtml(d.text)}</div>
      <div class="d-meta">${escapeHtml(d.meta)}</div>
    </div>`).join('');
}

/* ------------------------------- Approvals ------------------------------- */

function initApprovals() {
  state.approvals = APPROVALS_INIT.map((a) => ({ ...a }));
  renderApprovals();
}

function renderApprovals() {
  const list = $('#approvalList');
  const pending = state.approvals.filter((a) => a.status === 'pending' && !a.blocked);
  const approved = state.approvals.filter((a) => a.status === 'approved');
  const blocked = state.approvals.filter((a) => a.blocked);

  $('#approvalSummary').innerHTML = `
    <span class="pill pill-warn">${pending.length} awaiting approval</span>
    <span class="pill pill-ok">${approved.length} approved this session</span>
    <span class="pill pill-quiet">${blocked.length} blocked on prerequisites</span>
    <span class="pill pill-quiet">Preview only — no real sends or writes</span>`;

  list.innerHTML = state.approvals.map((a) => {
    const statusClass = a.status === 'approved' ? 'approved' : a.status === 'rejected' ? 'rejected' : '';
    const statusPill =
      a.status === 'approved' ? '<span class="pill pill-ok">Approved · queued to outbox (synthetic)</span>' :
      a.status === 'rejected' ? '<span class="pill pill-hot">Rejected</span>' :
      a.status === 'changes' ? '<span class="pill pill-warn">Changes requested</span>' :
      a.blocked ? '<span class="pill pill-warn">Blocked on prerequisites</span>' :
      '<span class="pill pill-warn">Pending human approval</span>';

    return `<article class="approval-card card ${statusClass}" data-approval="${a.id}">
      <div class="approval-head">
        <div class="approval-title">
          <span class="pill pill-blue">${escapeHtml(a.type)}</span>
          <span class="pill pill-quiet">${escapeHtml(a.level)}</span>
          <h3>${escapeHtml(a.title)}</h3>
        </div>
        ${statusPill}
      </div>
      <div class="approval-sub">${escapeHtml(a.sub)}</div>
      <div class="approval-grid">
        <div>
          <div class="approval-field"><div class="f-label">Destination</div>${escapeHtml(a.destination)}</div>
          <div class="approval-field"><div class="f-label">Recipients</div>${escapeHtml(a.recipients)}</div>
          <div class="approval-field"><div class="f-label">Content preview</div><div class="approval-content">${escapeHtml(a.content)}</div></div>
        </div>
        <div>
          <div class="approval-field"><div class="f-label">Evidence</div><div class="approval-checks">${a.evidence.map((e) => `<span class="ev-pill">${escapeHtml(e)}</span>`).join('')}</div></div>
          <div class="approval-field"><div class="f-label">Policy checks</div><div class="approval-checks">${a.checks.map((c) => `<span class="pill ${c.includes('✗') ? 'pill-warn' : 'pill-ok'}">${escapeHtml(c)}</span>`).join('')}</div></div>
          <div class="approval-field"><div class="f-label">Recommendation</div><div class="approval-recommendation">${escapeHtml(a.recommendation)}</div></div>
        </div>
      </div>
      <div class="approval-actions">
        ${a.status === 'pending' && !a.blocked ? `
          <button class="btn btn-primary btn-sm" data-act="approve" data-id="${a.id}" type="button">Approve</button>
          <button class="btn btn-danger btn-sm" data-act="reject" data-id="${a.id}" type="button">Reject</button>
          <button class="btn btn-ghost btn-sm" data-act="changes" data-id="${a.id}" type="button">Request changes</button>` :
          a.blocked ? `<button class="btn btn-ghost btn-sm" type="button" disabled>Approve (blocked)</button><span class="muted" style="font-size:11.5px">Complete moderation + attendance correction first</span>` :
          `<span class="approval-result">${a.status === 'approved' ? 'Execution is handled by the replay-safe outbox; audit row written.' : 'No side effect. Reason is recorded in the audit log.'}</span>`}
        <span class="approval-hash">${escapeHtml(a.hash)}</span>
      </div>
    </article>`;
  }).join('');

  $$('[data-act]', list).forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = state.approvals.find((a) => a.id === btn.dataset.id);
      if (!item || item.status !== 'pending') return;
      item.status = btn.dataset.act === 'approve' ? 'approved' : btn.dataset.act === 'reject' ? 'rejected' : 'changes';
      renderApprovals();
      updateApprovalBadge();
      if (item.status === 'approved') toast('Approved · bound to content hash · queued to replay-safe outbox (synthetic)');
      else if (item.status === 'rejected') toast('Rejected · no side effect · audit entry recorded (synthetic)');
      else toast('Changes requested · returned to Alan as a draft (synthetic)');
    });
  });

  updateApprovalBadge();
}

/* ------------------------------- Skills ------------------------------- */

function initSkills() {
  renderSkillSuggestion();
  renderSkillGrid();
  $('#drawer').addEventListener('click', (e) => {
    if (e.target.id === 'drawer' || e.target.closest('[data-close-drawer]')) closeDrawer();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });
}

function renderSkillSuggestion() {
  const target = $('#skillSuggest');
  if (state.suggestedPromoted) {
    target.innerHTML = '';
    return;
  }
  target.innerHTML = `
    <div class="skill-suggest card">
      <div class="skill-suggest-grid">
        <div>
          <div class="eyebrow" style="color:var(--gold)">Suggestion from repeated work</div>
          <h3 style="font-size:17px;margin-bottom:4px">${escapeHtml(SKILL_SUGGESTION.name)}</h3>
          <p class="muted" style="font-size:12.5px;max-width:640px">${escapeHtml(SKILL_SUGGESTION.desc)}</p>
          <div class="skill-meta" style="margin-top:8px">
            <span>${escapeHtml(SKILL_SUGGESTION.reason)}</span>
            <span>${escapeHtml(SKILL_SUGGESTION.evals)}</span>
          </div>
        </div>
        <div class="card-actions" style="margin:0">
          <button class="btn btn-ghost btn-sm" id="inspectSuggestion" type="button">Inspect draft</button>
          <button class="btn btn-primary btn-sm" id="promoteSuggestion" type="button">Promote to active</button>
        </div>
      </div>
    </div>`;

  $('#promoteSuggestion').addEventListener('click', () => {
    state.suggestedPromoted = true;
    renderSkillSuggestion();
    SKILLS.unshift({
      id: SKILL_SUGGESTION.id, name: SKILL_SUGGESTION.name, domain: 'Attendance', status: 'Active', version: 'v1.0',
      used: 0, ceiling: 'L3', owner: 'Attendance Officer', desc: SKILL_SUGGESTION.desc,
      steps: ['Detect lateness threshold crossings from attendance records', 'Separate lateness from absence policy tracks', 'Draft lateness notice for named-human approval', 'Record follow-up in the outreach ledger'],
      guards: ['Never implies an excuse is approved', 'L3 approval before send', 'Curfew and consent checked per family'],
      evals: ['Shadow fixture: 24 cases · 0 mismatches', 'Lateness never triggers an absence letter', 'Replay-safe approval batch'],
    });
    renderSkillGrid();
    toast('Skill promoted to active · eval record and audit entry written (synthetic)');
  });

  $('#inspectSuggestion').addEventListener('click', () => {
    openSkillDrawer({
      id: SKILL_SUGGESTION.id, name: SKILL_SUGGESTION.name, domain: 'Attendance & family', status: 'Draft', version: 'v0.1',
      used: 0, ceiling: 'L3', owner: 'Attendance Officer', desc: SKILL_SUGGESTION.desc,
      steps: ['Detect lateness threshold crossings', 'Draft a lateness notice separate from the absence ladder', 'Stage for approval through The Gate'],
      guards: ['No send without approval', 'No implication that an excuse is approved', 'Family anti-fatigue checked'],
      evals: ['Shadow fixture: 24 cases · 0 mismatches', 'Curfew + consent checks pass'],
    });
  });
}

function statusPill(status) {
  if (status === 'Active') return '<span class="pill pill-ok">Active</span>';
  if (status === 'Shadow') return '<span class="pill pill-blue">Shadow</span>';
  return '<span class="pill pill-warn">Draft</span>';
}

function renderSkillGrid() {
  $('#skillGrid').innerHTML = SKILLS.map((s, idx) => `
    <article class="skill-card card" data-skill="${idx}" tabindex="0" role="button" aria-label="Inspect ${escapeHtml(s.name)}">
      <div class="skill-card-top">
        <div>
          <div class="skill-domain">${escapeHtml(s.domain)}</div>
          <div class="skill-title">${escapeHtml(s.name)}</div>
        </div>
        ${statusPill(s.status)}
      </div>
      <div class="skill-desc">${escapeHtml(s.desc)}</div>
      <div class="skill-meta">
        <span>${escapeHtml(s.version)}</span>
        <span>${escapeHtml(s.ceiling)} ceiling</span>
        <span>${s.used} uses</span>
        <span>evals ✓</span>
      </div>
    </article>`).join('');

  $$('.skill-card', $('#skillGrid')).forEach((card) => {
    const open = () => openSkillDrawer(SKILLS[Number(card.dataset.skill)]);
    card.addEventListener('click', open);
    card.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
  });
}

function openSkillDrawer(s) {
  const panel = $('#drawerPanel');
  panel.innerHTML = `
    <div class="drawer-head">
      <div>
        <div class="eyebrow">${escapeHtml(s.domain)} · ${escapeHtml(s.version)}</div>
        <h2>${escapeHtml(s.name)}</h2>
      </div>
      <button class="drawer-close" data-close-drawer type="button" aria-label="Close">×</button>
    </div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 10px">${statusPill(s.status)}<span class="pill pill-quiet">Owner: ${escapeHtml(s.owner)}</span><span class="pill pill-quiet">Ceiling: ${escapeHtml(s.ceiling)}</span><span class="pill pill-quiet">${s.used} uses</span></div>
    <p class="muted" style="font-size:12.5px">${escapeHtml(s.desc)}</p>
    <div class="drawer-section">
      <h4>Procedure</h4>
      <ol>${s.steps.map((st) => `<li>${escapeHtml(st)}</li>`).join('')}</ol>
    </div>
    <div class="drawer-section">
      <h4>Guardrails</h4>
      <ul>${s.guards.map((g) => `<li>${escapeHtml(g)}</li>`).join('')}</ul>
    </div>
    <div class="drawer-section">
      <h4>Eval evidence</h4>
      <ul>${s.evals.map((e) => `<li>${escapeHtml(e)}</li>`).join('')}</ul>
    </div>
    <div class="drawer-section">
      <h4>Skill package (illustrative)</h4>
      <div class="drawer-code">id: ${escapeHtml(s.id)}
version: ${escapeHtml(s.version)}
owner_role: ${escapeHtml(s.owner)}
scope: [school]
approval:
  ceiling: ${escapeHtml(s.ceiling)}
  required_for: [external_send, record_write]
trigger:
  schedule: "0 6 * * 1-5"
outputs: [approval_batch, tasks, evidence_pack]
evals: ${s.evals.length} fixtures attached</div>
    </div>`;
  $('#drawer').hidden = false;
}

function closeDrawer() {
  $('#drawer').hidden = true;
}

/* ------------------------------- Knowledge graph ------------------------------- */

const GRAPH_NODES = [
  { id: 'g8', label: 'Grade 8', x: 390, y: 54, w: 128, type: 'cohort', title: 'Grade 8 cohort', text: '112 students · 4 sections · 8 subjects. Scope root for the Term 1 attendance and grade investigation.', links: ['Enrollment · iSAMS (EV-1042)', 'Weighted average · ManageBac (EV-1051)'] },
  { id: '8b', label: 'Section 8B', x: 186, y: 150, w: 118, type: 'cohort', title: 'Section 8B', text: '28 students. Attendance 94.5% → 79.2%; 78% of the Grade 8 attendance decline starts here in week 6.', links: ['Attendance ledger · iSAMS (EV-1043)', 'Clinic visits · 14 flu-like (EV-1063)'] },
  { id: '8c', label: 'Section 8C', x: 390, y: 150, w: 118, type: 'cohort', title: 'Section 8C', text: '28 students. Attendance stable; Math Unit 5 average 64.1 with 8B — moderation review suggested.', links: ['Math Unit 5 · ManageBac (EV-1058)'] },
  { id: '8a', label: 'Section 8A', x: 592, y: 150, w: 118, type: 'cohort', title: 'Section 8A', text: 'Control section: 75.2 Math Unit 5 average under the same lead teacher. Helps rule out a whole-grade teaching effect.', links: ['Math Unit 5 · ManageBac (EV-1058)'] },
  { id: 'att', label: 'Attendance', x: 72, y: 262, w: 122, type: 'risk', title: '8B attendance', text: '94.5% → 79.2% (−15.3 pts). Illness window overlaps weeks 6–7 and the cover-teacher window.', links: ['EV-1043 · as-of 14 Dec 06:30', 'Policy ATT-04'] },
  { id: 'clinic', label: 'Clinic visits', x: 224, y: 286, w: 118, type: 'risk', title: 'Clinic visits · 8B', text: '14 flu-like visits across 6 school days; 0 in control 7B. Aggregate only; nurse sees detail. Evidence grade B.', links: ['EV-1063 · coded category only', 'Outbreak sentinel alert'] },
  { id: 'math', label: 'Math Unit 5', x: 402, y: 286, w: 130, type: 'risk', title: 'Math Unit 5 assessment', text: 'Explains 61% of the grade drop. 8B/8C average 64.1 vs 8A 75.2. Evidence grade C pending moderation.', links: ['EV-1058 · ManageBac', 'Moderation task open'] },
  { id: 'staff', label: 'Cover teachers', x: 598, y: 292, w: 126, type: 'risk', title: 'Cover continuity', text: '3 cover teachers for 8B Math during weeks 6–8; overlaps the illness window. Evidence grade B.', links: ['EV-1064 · timetable', 'Deputy cover plan task'] },
  { id: 'policy', label: 'Attendance policy', x: 58, y: 404, w: 138, type: 'policy', title: 'Policy · ATT-04', text: 'Attendance ladder Day 1→3→6→10→15; effective absence counts Fridays and adjacent holidays; notices never imply an excuse is approved.', links: ['Policy corpus · version 2026.2', 'Cited by attendance ladder skill'] },
  { id: 'interv', label: 'Intervention', x: 250, y: 426, w: 122, type: 'evidence', title: 'Staged interventions', text: '5 actions staged: attendance correction, letters, moderation, wellbeing check-ins, clinic notice. All stop at The Gate.', links: ['5 approval/task records', 'Follow-up scheduled in 14 days'] },
  { id: 'evid', label: 'Evidence pack', x: 468, y: 422, w: 122, type: 'evidence', title: 'Evidence ledger', text: 'Every number links to metric definition, query, source scope, as-of time and access check. Replayable for audit and inspection.', links: ['EV-1042 … EV-1064', 'Verifier: citations 100%'] },
];

const GRAPH_EDGES = [
  ['g8', '8b'], ['g8', '8c'], ['g8', '8a'],
  ['8b', 'att'], ['8b', 'clinic'], ['8b', 'math'], ['8c', 'math'], ['8a', 'math'],
  ['staff', 'math'], ['att', 'policy'], ['att', 'interv'], ['clinic', 'interv'], ['math', 'evid'],
];

function nodeFill(type) {
  if (type === 'cohort') return '#cfe5dc';
  if (type === 'risk') return '#f7cfc3';
  if (type === 'policy') return '#d8e4f0';
  return '#f1e1b9';
}

function initGraph() {
  const svg = $('#graphSvg');
  const nodeById = Object.fromEntries(GRAPH_NODES.map((n) => [n.id, n]));

  const edgeHtml = GRAPH_EDGES.map(([a, b]) => {
    const na = nodeById[a], nb = nodeById[b];
    const ax = na.x + na.w / 2, ay = na.y + 19, bx = nb.x + nb.w / 2, by = nb.y + 19;
    const hot = ['att', 'clinic', 'math'].includes(a) || ['att', 'clinic', 'math'].includes(b);
    return `<line class="graph-edge ${hot ? 'hot' : ''}" x1="${ax}" y1="${ay}" x2="${bx}" y2="${by}" />`;
  }).join('');

  const nodesHtml = GRAPH_NODES.map((n) => `
    <g class="graph-node ${n.id === state.selectedNode ? 'selected' : ''}" data-node="${n.id}" transform="translate(${n.x},${n.y})">
      <rect width="${n.w}" height="38" rx="9" fill="${nodeFill(n.type)}" stroke="${n.type === 'risk' ? '#e7b2a3' : '#bcd0c7'}" stroke-width="1"></rect>
      <text x="${n.w / 2}" y="24" text-anchor="middle">${escapeHtml(n.label)}</text>
    </g>`).join('');

  svg.innerHTML = `<g>${edgeHtml}</g><g>${nodesHtml}</g>`;

  $$('.graph-node', svg).forEach((g) => {
    g.addEventListener('click', () => selectGraphNode(g.dataset.node));
  });

  renderGraphInfo(state.selectedNode);
}

function selectGraphNode(id) {
  state.selectedNode = id;
  $$('.graph-node').forEach((g) => g.classList.toggle('selected', g.dataset.node === id));
  renderGraphInfo(id);
}

function renderGraphInfo(id) {
  const n = GRAPH_NODES.find((x) => x.id === id) || GRAPH_NODES[0];
  $('#graphInfo').innerHTML = `
    <div class="gi-type">${escapeHtml(n.type)} · node</div>
    <h3>${escapeHtml(n.title)}</h3>
    <p>${escapeHtml(n.text)}</p>
    <div class="gi-list">
      ${n.links.map((l) => `<div class="gi-item">${escapeHtml(l)}</div>`).join('')}
    </div>
    <div class="footnote">Click any node to inspect its source links. Graph queries are tenant- and role-filtered; clinical detail is limited to the clinic role.</div>`;
}

/* ------------------------------- Memory ------------------------------- */

function initMemory() {
  $('#memoryStores').innerHTML = MEMORY_STORES.map((m) => `
    <div class="memory-store card">
      <div class="ms-scope">${escapeHtml(m.scope)}</div>
      <h4>${escapeHtml(m.title)}</h4>
      <p>${escapeHtml(m.text)}</p>
      <span class="ms-tag">${escapeHtml(m.tag)}</span>
    </div>`).join('');

  const userMem = $('#userMemory');
  function renderUserMemory() {
    userMem.innerHTML = USER_MEMORY.map((m, i) => `
      <div class="user-memory-item">
        <span>${escapeHtml(m.text)}</span>
        ${m.action ? `<span style="display:flex;gap:5px;flex:0 0 auto"><button class="btn btn-ghost btn-sm" data-mem="${i}" data-memact="correct" type="button">Correct</button><button class="btn btn-ghost btn-sm" data-mem="${i}" data-memact="forget" type="button">Forget</button></span>` : ''}
      </div>`).join('');
    $$('[data-mem]', userMem).forEach((btn) => {
      btn.addEventListener('click', () => {
        toast(btn.dataset.memact === 'correct'
          ? 'Memory correction opened · edits require your confirmation (synthetic)'
          : 'Memory entry removed · audit entry recorded (synthetic)');
      });
    });
  }
  renderUserMemory();

  $('#journey').innerHTML = JOURNEY.map((j) => `
    <div class="journey-item">
      <div class="j-date">${escapeHtml(j.date)}</div>
      <span class="j-dot ${j.dot}"></span>
      <div>${j.text}</div>
    </div>`).join('');
}

/* ------------------------------- Matrix ------------------------------- */

function initMatrix() {
  const table = $('#matrixTable');
  table.innerHTML = `
    <thead>
      <tr>
        <th>Role</th>
        ${MATRIX_COLS.map((c) => `<th title="${escapeHtml(c)}">${escapeHtml(c)}</th>`).join('')}
      </tr>
    </thead>
    <tbody>
      ${ROLE_ORDER.map((id) => {
        const r = ROLES[id];
        return `<tr data-role="${id}" class="${id === state.role ? 'active-role' : ''}">
          <td>${escapeHtml(r.label)}</td>
          ${r.matrix.map((code, i) => `<td><span class="matrix-cell" data-role="${id}" data-col="${i}" title="${escapeHtml(r.label + ' · ' + MATRIX_COLS[i] + ' — ' + CODE_LABEL[code])}"><b class="code c-${code.toLowerCase()}">${escapeHtml(code)}</b></span></td>`).join('')}
        </tr>`;
      }).join('')}
    </tbody>`;

  $$('.matrix-cell', table).forEach((cell) => {
    cell.addEventListener('click', () => showCellInfo(cell.dataset.role, Number(cell.dataset.col)));
  });

  $('#ladder').innerHTML = LADDER.map((l) => `
    <div class="ladder-item ${l.cls}">
      <span class="ladder-level">${escapeHtml(l.level)}</span>
      <div><b>${escapeHtml(l.title)}</b> — ${escapeHtml(l.text)}</div>
    </div>`).join('');
}

function renderMatrixRoleHighlight() {
  $$('#matrixTable tbody tr').forEach((tr) => {
    tr.classList.toggle('active-role', tr.dataset.role === state.role);
  });
}

function showCellInfo(roleId, colIndex) {
  const r = ROLES[roleId];
  const code = r.matrix[colIndex];
  const col = MATRIX_COLS[colIndex];
  const domainNote = MATRIX_DOMAIN_NOTES[col] || '';
  const roleNote = code === 'F'
    ? 'Full scope is still field-masked for D4 special-category data; break-glass is time-boxed, MFA-protected and audited.'
    : code === 'M'
      ? 'Need-to-know only. Attempts to view detail are audited; break-glass requires a reason and notifies the DPO/DSL.'
      : code === 'N'
        ? 'The API, semantic layer, retrieval index and tool gateway all deny this combination — hiding the button is not the control.'
        : code === 'A'
          ? 'Aggregates only with small-cell suppression (default minimum cell size 5) and no re-identification via combined slices.'
          : code === 'AP'
            ? 'Approval is bound to exact content hash and a named human; approval fatigue is monitored and dual control applies at L5.'
            : code === 'DR'
              ? 'Alan drafts; a named human sends through The Gate. No direct send path exists in the agent.'
              : code === 'CF'
                ? 'Configuration access never includes student record visibility; secrets stay in the vault and never reach the model.'
                : code === 'C'
                  ? 'Limited to assigned sections/caseload/cohort; enforced by row-level security and actor context injected outside the model.'
                  : 'Read-only access, time-boxed and fully audited.';

  $('#cellBadge').textContent = `${r.label} × ${col}`;
  $('#cellInfo').innerHTML = `
    <strong>${escapeHtml(r.label)} → ${escapeHtml(col)}: ${escapeHtml(code)}</strong>
    <p>${escapeHtml(CODE_LABEL[code])}.</p>
    <p style="margin-top:6px">${escapeHtml(roleNote)}</p>
    ${domainNote ? `<p style="margin-top:6px"><em>${escapeHtml(domainNote)}</em></p>` : ''}
    <p style="margin-top:6px" class="muted">Role scope: ${escapeHtml(r.scope)}</p>`;
}

/* ------------------------------- Connectors ------------------------------- */

function initConnectors() {
  const grid = $('#connectorGrid');
  grid.innerHTML = CONNECTORS.map((c) => `
    <article class="connector-card card" data-connector="${c.id}">
      <div class="connector-top">
        <div>
          <div class="connector-name">${escapeHtml(c.name)}</div>
          <div class="connector-type">${escapeHtml(c.type)}</div>
        </div>
        <span class="pill ${c.pill}">${escapeHtml(c.status)}</span>
      </div>
      <div>
        <div class="health-line"><span>Data health</span><span>${c.health}%</span></div>
        <div class="health-bar"><div class="health-fill ${c.health < 97 ? 'warn' : ''}" style="width:${c.health}%"></div></div>
      </div>
      <div class="connector-meta">${c.meta.map((m) => `<span>${escapeHtml(m)}</span>`).join('')}</div>
      ${c.custom ? `<button class="btn btn-ghost btn-sm" id="schemaBtn" type="button">Run schema discovery</button>
        <div class="schema-steps" id="schemaSteps">${SCHEMA_STEPS.map((s, i) => `<div class="schema-step" data-step="${i}"><span class="s-tick">✓</span><span>${escapeHtml(s)}</span></div>`).join('')}</div>
        <div id="schemaQuestions"></div>` : ''}
    </article>`).join('');

  const schemaBtn = $('#schemaBtn');
  if (schemaBtn) {
    schemaBtn.addEventListener('click', () => {
      schemaBtn.disabled = true;
      schemaBtn.textContent = 'Running read-only discovery…';
      const steps = $$('#schemaSteps .schema-step');
      steps.forEach((step, i) => {
        setTimeout(() => {
          step.classList.add('done');
          if (i === steps.length - 1) {
            schemaBtn.textContent = 'Discovery draft ready';
            $('#schemaQuestions').innerHTML = `<div class="schema-question"><strong>2 questions for the data owner:</strong><br>Is <code>tbl_students_status</code> the active enrolment flag? Should Arabic names live in the canonical name field or a locale field?</div>`;
            toast('Schema discovery draft ready · read-only · awaiting data-owner review (synthetic)');
          }
        }, 420 * (i + 1));
      });
    });
  }
}

/* ------------------------------- ROI ------------------------------- */

function initROI() {
  $('#roiStats').innerHTML = ROI_STATS.map((s) => `
    <div class="stat-card"><div class="s-num">${escapeHtml(s.num)}</div><div class="s-label">${escapeHtml(s.label)}</div></div>`).join('');

  $('#roiBars').innerHTML = ROI_BARS.map((b) => `
    <div class="roi-bar-row">
      <div>${escapeHtml(b.label)}</div>
      <div class="bar-track"><div class="bar-fill ${b.cls}" style="width:${b.value}%"></div></div>
      <div class="bar-val">${escapeHtml(b.display)}</div>
    </div>`).join('');

  $('#phaseRow').innerHTML = PHASES.map((p) => `
    <div class="phase-card">
      <div class="ph-num">${escapeHtml(p.num)}</div>
      <strong>${escapeHtml(p.title)}</strong>
      <p>${escapeHtml(p.text)}</p>
    </div>`).join('');
}

/* ------------------------------- Boot ------------------------------- */

function init() {
  initApprovals();
  initNav();
  initRoleSelect();
  renderBrief();
  renderTodayExtras();
  initAsk();
  initInvestigation();
  initWork();
  initSkills();
  initGraph();
  initMemory();
  initMatrix();
  initConnectors();
  initROI();

  // Mobile nav
  $('#menuBtn').addEventListener('click', () => $('#sidebar').classList.toggle('open'));
  document.addEventListener('click', (e) => {
    const sidebar = $('#sidebar');
    const menu = $('#menuBtn');
    if (window.innerWidth <= 980 && sidebar.classList.contains('open') && !sidebar.contains(e.target) && !menu.contains(e.target)) {
      sidebar.classList.remove('open');
    }
  });

  // Initial route
  const hash = location.hash.replace('#', '');
  if (NAV.some((n) => n.id === hash)) showView(hash); else showView('today');
  window.addEventListener('hashchange', () => {
    const h = location.hash.replace('#', '');
    if (NAV.some((n) => n.id === h) && h !== state.view) showView(h);
  });
}

document.addEventListener('DOMContentLoaded', init);
