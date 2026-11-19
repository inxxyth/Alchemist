export type Locale = "en" | "ar";

// Defaults mirror the `branding:` block in client.manifest.yml; the VITE_*
// values are build-time overrides for white-labelled deployments.
const env = import.meta.env;

export const branding: {
  productName: string;
  shortName: string;
  productTagline: string;
  logoUrl: string;
  brandColor: string;
  locales: Locale[];
  defaultLocale: Locale;
} = {
  productName: env.VITE_PRODUCT_NAME ?? "MSOE Alchemist",
  shortName: env.VITE_PRODUCT_SHORT_NAME ?? "Alchemist",
  productTagline: env.VITE_PRODUCT_TAGLINE ?? "School operations",
  logoUrl: env.VITE_LOGO_URL ?? "",
  brandColor: env.VITE_BRAND_PRIMARY ?? "",
  locales: ["en", "ar"] as Locale[],
  defaultLocale: ((env.VITE_LOCALE ?? "en") as Locale) === "ar" ? "ar" : "en",
};

/**
 * Every user-facing string on the plugin, chat, evidence rail, artifact viewer
 * and templates surface lives here with an English and an Arabic value.
 *
 * English is the default (`branding.defaultLocale`).  Arabic is selected by the
 * language toggle; `dirFor` is the single mapping from locale to `dir`.
 */
const en = {
  // Navigation (the 13 Workbench page bodies stay out of scope).
  plugin: "Alan",
  chat: "Chat",
  artifacts: "Artifacts",
  dashboard: "Dashboard",
  agent: "Agent",
  attendance: "Attendance",
  clinic: "Clinic",
  compliance: "Compliance",
  grading: "Grading desk",
  curriculum: "Curriculum",
  substitutes: "Substitutes",
  executive: "Executive",
  sinker: "Portal sinker",
  approvals: "Approvals",
  audit: "Audit",
  graph: "Graph",
  templates: "Templates",
  approvalNote: "Human approval required for every write",
  signedInAs: "Signed in as",
  signOut: "Sign out",
  language: "العربية",
  accessDenied: "Not available for your role",
  accessDeniedDetail:
    "Ask a school administrator to grant the required permission.",
  signInTitle: "Connect to Alchemist",
  signInDetail:
    "Open this dashboard from your school system for single sign-on, or enter a service key for local development.",
  serviceKey: "Service API key",
  serviceKeyHint: "Held in memory only — never written to browser storage.",
  signIn: "Sign in",
  signInFailed: "Sign-in failed",
  skipToContent: "Skip to content",
  primaryNavigation: "Primary",
  schoolNavigation: "School sections",

  // Plugin shell.
  pluginTitle: "Alchemist · Alan",
  humanApprovalRequired: "Human approval required",
  alanSections: "Alan sections",
  tabOverview: "Overview",
  tabAlan: "Alan",
  tabWorkbench: "Workbench",
  alanGuardrail:
    "Alan reads, explains, renders and proposes — nothing is sent without human approval.",
  conversationsHeading: "Conversations",
  conversationsAria: "Conversations",
  newConversation: "New conversation",
  noConversations:
    "No conversations yet. Start one to ask about the roster, attendance or a policy risk type.",
  noMessagesYet: "No messages yet.",
  startConversation: "Start a conversation.",
  askIntro: "Ask about the roster, attendance or a policy risk type.",
  createThreadIntro:
    "Create a conversation, then ask about the roster, attendance or a policy risk type.",
  conversationSection: "Conversation",
  evidenceSection: "Evidence",
  evidenceHeading: "Evidence",
  conversationTranscript: "Conversation transcript",
  loadingConversations: "Loading conversations…",
  reconnect: "Reconnect",
  runLabel: "run",
  statusStreamError: "Stream error",
  statusReady: "Ready",
  statusRunning: "Running",
  statusAnswered: "Answered",
  statusRefused: "Refused",
  statusStopped: "Stopped",
  statusStoppedBeforeAnswer: "Stopped before an answer",
  workbenchDashboard: "Connector health, ROI and the approval queue.",
  workbenchArtifacts:
    "Rendered files with counts, citations and download.",
  workbenchAgent: "Read/propose run trace with evidence and refusals.",
  workbenchAttendance: "Scan, stage and track outreach.",
  workbenchClinic: "Closed episodes, medication gate and follow-ups.",
  workbenchCompliance: "Policy-grounded safeguarding review.",
  workbenchGrading: "Evidence-backed moderation and publish.",
  workbenchCurriculum: "Standards alignment and gap analysis.",
  workbenchSubstitutes: "Cover ranking and dispatch drafts.",
  workbenchExecutive: "Grounded answers for leadership.",
  workbenchSinker: "Portal prepare and readback staging.",
  workbenchApprovals: "The human gate for every external action.",
  workbenchAudit: "Decisions, refusals and side effects.",
  workbenchGraph: "Student → RiskFlag → Standard → Policy.",
  workbenchTemplates:
    "School template versions, sample upload and rollback.",

  // Overview.
  overviewAria: "Alan overview",
  greeting: "Good morning. Here is what needs you today.",
  overviewAsOf: "As of {as_of} · computed from live rows",
  packLabel: "pack {pack}",
  workDone7d: "Work done (7-day)",
  workDone7dAria: "Agent runs over the last seven days",
  runsLastSeven:
    "{count} run(s) across the last seven days, {timezone}.",
  workflowsToday: "Workflows today",
  workflowsTodayAria: "Agent runs by workflow today",
  noRunsToday: "No agent runs yet today.",
  approvalOutcomes: "Approval outcomes",
  approvalOutcomesAria: "Approval outcomes",
  approved: "Approved {count}",
  rejected: "Rejected {count}",
  pending: "Pending {count}",
  noDecisions: "No approval decisions recorded yet.",
  decisionsAllTime: "{count} decision(s), all time.",
  morningBrief: "Morning brief · {time}",
  stale: "Stale",
  countedLines: "Counted lines",
  asOf: "as of {as_of}",
  asOfCapital: "As of {as_of}",
  asOfLabel: "As of",
  sourceLabel: "source",
  asOfInline: "as of {as_of}",
  needsYou: "Needs you",
  waiting: "{count} waiting",
  approvalsBody:
    "A named human approves or rejects every external action. Alan cannot approve or execute anything.",
  nothingStaged: "Nothing is staged yet.",
  nothingStagedDetail:
    "Approvals appear here only after a named human stages the action. Alan cannot approve or execute anything.",
  openApprovals: "Open approvals",
  noOverviewData: "The overview returned no data.",
  loadingOverview: "Loading the overview…",
  events: "events",
  unknownTime: "an unknown time",
  tileWorkToday: "Work today",
  tileWorkTodayDetail: "agent runs since 00:00 GST",
  tileNeedsYou: "Needs you",
  tileNeedsYouDetail: "actions pending human approval",
  tileFiles: "Files",
  tileFilesDetail: "artifacts in the school workspace",
  tileHoursReturned: "Hours returned",
  tileHoursReturnedDetail: "from the ROI ledger",
  pathCount: "{count} path(s)",

  // Morning brief.
  briefEmptyText: "No brief yet. It runs at 06:30 GST.",
  briefNoRows:
    "Every source returned zero rows today. Nothing needs you.",
  briefRefusedPrefix: "Brief refused: ",
  briefUnreadablePrefix: "Source not readable: ",
  briefNoReason: "no readable source for this brief.",

  // Chat and evidence.
  askAlan: "Ask Alan",
  composerPlaceholder:
    "Ask about the roster, attendance or a policy risk type. Ctrl/Cmd+Enter sends.",
  send: "Send",
  stop: "Stop",
  voiceNote:
    "Push-to-talk arrives with the voice slice; voice cannot approve anything.",
  evidenceForAnswer: "Evidence for this answer",
  noEvidenceTitle: "No evidence to show yet.",
  noEvidenceDetail:
    "Ask a question and this rail shows the rows, clause and pack version behind the answer.",
  speakerYou: "You",
  speakerTool: "Tool",
  speakerSystem: "System",
  speakerAlan: "Alan",
  refusalNoEvidence: "No admissible evidence for this question.",
  cancelledByYou: "Stopped by you.",
  tableCaption: "Table",
  evidencePath: "Evidence path",
  hashPrefix: "hash {hash}",
  packPrefixShort: "pack {pack}",
  clauseLabel: "Clause {clause}",
  pillRoster: "Roster",
  pillRosterGrade: "Grade {grade}",
  pillRosterCount: "{count} rows",
  pillPolicy: "Clause {clause}",
  pillAttendance: "Attendance",
  pillAttendanceDays: "{count} effective days",
  pillGraph: "Graph path",
  pillRefusal: "Refusal · {code}",
  pillStopped: "Stopped",
  pillDefault: "Evidence",
  rejectionDefault: "No admissible evidence for this question.",

  // Bilingual clause captions. A missing Arabic title is never translated.
  clauseArabicTitle: "Arabic title",
  clauseArabicMissing: "Arabic title not in pack",
  clauseEnglishMissing: "English title not recorded",

  // Welfare and data health.
  welfareTitle: "Welfare convergence · last 14 days",
  welfareLoading: "Loading the welfare scan…",
  welfareUnavailable: "The welfare scan is unavailable.",
  welfareCasesAria: "Welfare convergence cases",
  welfareAction:
    "A case proposes an intervention; nothing is staged, sent or approved here.",
  studentLabel: "Student {id}",
  gradeShort: "Grade {grade}",
  uncited: "Uncited",
  welfareClinicVisits: "clinic visits: {count}",
  welfareAbsentDays: "absent days: {count}",
  welfareFriday: "Friday or holiday-adjacent",
  welfarePoints: "{count} points vs the recorded mean",
  welfareSenTier: "SEN tier {count}",
  welfareClause: "Clause {clause}",
  welfareClauseTitle: "Clause {clause} · {title}",
  welfareSummary:
    "cases in the window: {count} · punitive notices cancelled: {suppressed}",
  welfareEmpty:
    "No converging case in the window. Clinic visits, absences and grade movement did not meet all three thresholds.",
  welfareUncited:
    "Not cited: no safeguarding clause resolved, so the attendance notice stands.",
  welfareCancelled: "Truancy notice cancelled",
  healthOk: "Every register in scope is complete enough to send from.",
  healthSection:
    "Grade {grade} · {present}/{active} present ({pct}%)",
  healthBlockerGrade: "Grade {grade}",
  healthBlockerSchool: "School",
  healthSummaryBlocked: "{grades} blocked",
  healthSummaryStale: "the SIS sync is stale",
  healthSummaryTail: "Other grades still process.",
  sisUnknown: "SIS sync: no timestamp recorded (not treated as stale).",
  sisStale:
    "SIS sync: stale · last success {age}h ago (ceiling {max}h).",
  sisFresh: "SIS sync: fresh · last success {age}h ago.",
  dataHealthTitle: "Data health · registers and SIS",
  dataHealthLoading: "Loading the data-health check…",
  dataHealthUnavailable: "The data-health check is unavailable.",
  dataHealthBlockersAria: "Data health blockers",
  dataHealthSectionsAria: "Register completeness",

  // Family shield and attendance outreach.
  familyShieldTitle: "Family anti-fatigue · one digest",
  familyLoading: "Loading the family alerts…",
  familyUnavailable: "The family digest preview is unavailable.",
  familyDigestsAria: "Family digests",
  familyLabel: "Family {id}",
  rawAlerts: "{count} raw alert(s)",
  digestsLabel: "{count} digest(s)",
  fewerPercent: "{pct}% fewer",
  curfewUntil: "Held by curfew until {time} GST",
  curfewDefault: "Held by curfew until 07:00 GST",
  withinWindow: "Within the sending window",
  noRedaction: "No redaction needed",
  redactions: "{count} redaction(s){types}",
  familyAction:
    "One consolidated message per family. Nothing is staged or sent here.",
  shieldEmpty: "No undelivered family alert. Nothing to consolidate today.",
  outreachTitle: "Attendance outreach · pending",
  outreachLoading: "Loading the attendance scan…",
  outreachUnavailable: "The attendance scan is unavailable.",
  outreachStagesAria: "Issues by escalation stage",
  outreachEmpty: "No attendance issue in the current window.",
  outreachSummary:
    "issues: {count} · eligible: {eligible}{suppressed}{duplicate} · staging needs a human.",
  outreachSuppressed: " · suppressed by a welfare case: {count}",
  outreachDuplicate: " · duplicate or cooling down: {count}",

  // Grading moderation and portal co-sign.
  moderationTitle: "Grading moderation · two keys",
  moderationLoading: "Loading the grading queue…",
  moderationUnavailable: "The grading moderation summary is unavailable.",
  moderationQueueAria: "Grading submissions by status",
  moderationAnomaliesAria: "Anomaly reasons by code",
  moderationTwoKeyDefault:
    "Publishing is two-key: teacher moderation, then human approval.",
  moderationEvidence:
    "Source {source}{rows}{hash}",
  moderationEvidenceRows: " · {count} submission row(s)",
  queueNeedsReview: "Needs review",
  queueReady: "Ready to stage",
  queuePending: "Pending approval",
  queuePublished: "Published",
  queueRefused: "Refused",
  cosignTitle: "Portal co-sign · ADEK eSIS",
  cosignLoading: "Loading the portal readiness matrix…",
  cosignUnavailable: "Portal co-sign readiness is unavailable.",
  cosignRefused: "Refused",
  cosignVerified: "Verified",
  cosignFieldsAria: "Portal fields",
  cosignSummary: "{verified} / {total} fields verified",
  cosignEvidence: "Source {source}{rows}{hash}",
  cosignEvidenceRows: " · {count} target field(s)",
  cosignReadOnly:
    "Read-only co-sign: no submit, no export pack and no credential is included.",
  cosignProfile: " · profile v{version}",
  cosignSnapshotReviewed: " · reviewed snapshot",
  cosignDrift: " · drift: {snapshot}",

  // Artifact viewer.
  artifactsSubtitle:
    "Every rendered file, with real counts, citations and a school-scoped download.",
  artifactViewerAria: "Artifact viewer",
  artifactHeaderNote:
    "Counts are a reopen of the file, not a stored guess. Every download is by artifact id and scoped to your school.",
  refresh: "Refresh",
  loadingArtifacts: "Loading artifacts…",
  artifactListAria: "Artifact list",
  artifactReady: "Ready",
  artifactMissing: "File missing",
  artifactSpecHash: "Spec hash",
  artifactRun: "Run",
  artifactCitations: "Citations",
  artifactNoCitation: "No citation was recorded for this file.",
  artifactOpen: "Open / download",
  artifactEmptyDetail: "Nothing is staged and nothing is sent.",
  artifactSlides: "{count} slides",
  artifactSheets: "{count} sheets",
  artifactPages: "{count} pages",
  artifactHeadings: "{count} headings",
  artifactNoCount: "No page count",
  artifactMacro: "Macro detected — do not open.",
  artifactExternal: "External link detected — inspect before opening.",
  artifactClean: "No macros or external links.",
  artifactPresent: "File is present in the school workspace.",
  artifactAbsent: "The registry row exists, but the file is missing.",
  artifactEmpty:
    "No artifact has been generated yet. Ask Alan to render a lesson deck, rubric or worksheet.",
  artifactUnavailable:
    "The artifact registry is unavailable. Nothing was downloaded.",

  // Templates.
  templatesSubtitle:
    "School-owned artifact contracts: upload a sample, version the markdown, activate or roll back.",
  templateSettingsAria: "Template settings",
  templateSourceSchool: "School template v{version}",
  templateShipped: "Shipped template",
  templateKind: "Kind",
  templateRenderNote:
    "Every render records the template id, version and spec hash it ran under. Activating a version changes the next render, never an existing file.",
  templateVersions: "{kind} versions",
  templateColVersion: "Version",
  templateColName: "Name",
  templateColStatus: "Status",
  templateColSpec: "Spec hash",
  templateColSample: "Sample",
  templateColCreated: "Created",
  templateColAction: "Action",
  templateActive: "Active",
  templateInactive: "Inactive",
  templateActivate: "Activate",
  templateRollback: "Roll back",
  templateUseShipped: "Use shipped template",
  templateCreateTitle: "Create a version",
  templateName: "Name",
  templateSpec: "Spec markdown",
  templateSample: "Sample file (optional)",
  templateSampleLabel: "Sample: {filename}",
  templateSampleNote:
    "A sample is refused by name for a macro, an external link, a wrong extension or a file over 10 MB. An accepted sample is stored under its SHA-256 and its hash becomes part of the spec hash.",
  templateCreate: "Create version",
  templateCreated:
    'Created {kind} version "{name}". It is inactive until you activate it.',
  templateActivated: "Activated v{version}.",
  templateRolledBack: "Rolled back one version.",
  templateReset: "Using the shipped template.",
  templateEmpty:
    "No school template yet. Alan uses the shipped template contract.",
  templateEmptyDetail:
    "Create the first version below; it starts inactive until you activate it.",
  templateLoading: "Loading school templates…",
  templateNoSample: "No sample",
  templateNoSpec: "No spec text",
  templateUnavailable:
    "The template registry is unavailable. Nothing was changed.",
  templateVersionShort: "v{version}",
  templateSha: "spec {hash}",

  // Voice seam.
  micIdle: "Idle",
  micListening: "Listening",
  micThinking: "Thinking",
  micSpeaking: "Speaking",
  micMuted: "Muted",
  micAria:
    "Microphone: {state}. Cycles the push-to-talk state.",
  micStatus: "Voice: {state}. No audio is captured in this build.",
} as const;

export type MessageKey = keyof typeof en;

const ar: Record<MessageKey, string> = {
  plugin: "آلان",
  chat: "المحادثة",
  artifacts: "الملفات",
  dashboard: "لوحة المعلومات",
  agent: "العميل الذكي",
  attendance: "الحضور",
  clinic: "العيادة",
  compliance: "الامتثال",
  grading: "مكتب التصحيح",
  curriculum: "المناهج",
  substitutes: "البدلاء",
  executive: "الإدارة التنفيذية",
  sinker: "مستلم البوابة",
  approvals: "الموافقات",
  audit: "التدقيق",
  graph: "الرسم المعرفي",
  templates: "القوالب",
  approvalNote: "يلزم اعتماد بشري لكل عملية كتابة",
  signedInAs: "مسجّل الدخول باسم",
  signOut: "تسجيل الخروج",
  language: "English",
  accessDenied: "غير متاح لدورك",
  accessDeniedDetail: "اطلب من مسؤول النظام المدرسي منحك الصلاحية المطلوبة.",
  signInTitle: "الاتصال بـ Alchemist",
  signInDetail:
    "افتح لوحة المعلومات من نظام مدرستك للدخول الموحّد، أو أدخل مفتاح خدمة للتطوير المحلي.",
  serviceKey: "مفتاح خدمة API",
  serviceKeyHint: "يبقى في الذاكرة فقط — لا يُكتب في تخزين المتصفح.",
  signIn: "تسجيل الدخول",
  signInFailed: "فشل تسجيل الدخول",
  skipToContent: "انتقل إلى المحتوى",
  primaryNavigation: "التنقل الرئيسي",
  schoolNavigation: "أقسام المدرسة",

  pluginTitle: "Alchemist · آلان",
  humanApprovalRequired: "يلزم اعتماد بشري",
  alanSections: "أقسام آلان",
  tabOverview: "نظرة عامة",
  tabAlan: "آلان",
  tabWorkbench: "مساحة العمل",
  alanGuardrail:
    "آلان يقرأ ويشرح ويعرض ويقترح — لا يُرسل شيء دون اعتماد بشري.",
  conversationsHeading: "المحادثات",
  conversationsAria: "المحادثات",
  newConversation: "محادثة جديدة",
  noConversations:
    "لا توجد محادثات بعد. ابدأ محادثة واسأل عن الطلاب أو الحضور أو نوع خطر في السياسة.",
  noMessagesYet: "لا توجد رسائل بعد.",
  startConversation: "ابدأ محادثة.",
  askIntro: "اسأل عن الطلاب أو الحضور أو نوع خطر في السياسة.",
  createThreadIntro:
    "أنشئ محادثة ثم اسأل عن الطلاب أو الحضور أو نوع خطر في السياسة.",
  conversationSection: "المحادثة",
  evidenceSection: "الأدلة",
  evidenceHeading: "الأدلة",
  conversationTranscript: "نص المحادثة",
  loadingConversations: "جارٍ تحميل المحادثات…",
  reconnect: "إعادة الاتصال",
  runLabel: "تشغيل",
  statusStreamError: "خطأ في البث",
  statusReady: "جاهز",
  statusRunning: "قيد التشغيل",
  statusAnswered: "تمت الإجابة",
  statusRefused: "مرفوض",
  statusStopped: "متوقف",
  statusStoppedBeforeAnswer: "توقف قبل الإجابة",
  workbenchDashboard: "صحة الموصلات والعائد وقائمة الموافقات.",
  workbenchArtifacts: "ملفات معروضة مع الأعداد والاستشهادات والتنزيل.",
  workbenchAgent: "مسار تشغيل للقراءة والاقتراح مع الأدلة والرفض.",
  workbenchAttendance: "فحص وتجهيز ومتابعة التواصل.",
  workbenchClinic: "حالات مغلقة وبوابة دواء ومتابعات.",
  workbenchCompliance: "مراجعة حماية مستندة إلى السياسة.",
  workbenchGrading: "مراجعة ونشر مدعومان بالأدلة.",
  workbenchCurriculum: "مواءمة المعايير وتحليل الفجوات.",
  workbenchSubstitutes: "ترتيب التغطية ومسودات الإرسال.",
  workbenchExecutive: "إجابات موثّقة للقيادة.",
  workbenchSinker: "تجهيز البوابة وقراءة الاستجابة.",
  workbenchApprovals: "البوابة البشرية لكل إجراء خارجي.",
  workbenchAudit: "القرارات والرفض والآثار الجانبية.",
  workbenchGraph: "Student → RiskFlag → Standard → Policy.",
  workbenchTemplates: "إصدارات قوالب المدرسة ورفع العينات والتراجع.",

  overviewAria: "نظرة عامة على آلان",
  greeting: "صباح الخير. هذا ما يحتاجك اليوم.",
  overviewAsOf: "اعتبارًا من {as_of} · محسوبة من صفوف حية",
  packLabel: "الحزمة {pack}",
  workDone7d: "العمل المنجز (7 أيام)",
  workDone7dAria: "تشغيلات آلان خلال آخر سبعة أيام",
  runsLastSeven:
    "عدد التشغيلات خلال آخر سبعة أيام: {count}، {timezone}.",
  workflowsToday: "سير العمل اليوم",
  workflowsTodayAria: "تشغيلات آلان حسب سير العمل اليوم",
  noRunsToday: "لا توجد تشغيلات لآلان اليوم بعد.",
  approvalOutcomes: "نتائج الموافقات",
  approvalOutcomesAria: "نتائج الموافقات",
  approved: "معتمد {count}",
  rejected: "مرفوض {count}",
  pending: "قيد الانتظار {count}",
  noDecisions: "لم تُسجَّل قرارات موافقة بعد.",
  decisionsAllTime: "إجمالي القرارات: {count}.",
  morningBrief: "الموجز الصباحي · {time}",
  stale: "قديم",
  countedLines: "الأسطر المحسوبة",
  asOf: "اعتبارًا من {as_of}",
  asOfCapital: "اعتبارًا من {as_of}",
  asOfLabel: "اعتبارًا من",
  sourceLabel: "المصدر",
  asOfInline: "اعتبارًا من {as_of}",
  needsYou: "يحتاجك",
  waiting: "{count} بانتظارك",
  approvalsBody:
    "يعتمد شخص باسمه أو يرفض كل إجراء خارجي. لا يستطيع آلان الاعتماد أو التنفيذ.",
  nothingStaged: "لا شيء مجهّز بعد.",
  nothingStagedDetail:
    "تظهر الموافقات هنا فقط بعد أن يجهّز شخص باسمه الإجراء. لا يستطيع آلان الاعتماد أو التنفيذ.",
  openApprovals: "فتح الموافقات",
  noOverviewData: "لم تُرجع النظرة العامة أي بيانات.",
  loadingOverview: "جارٍ تحميل النظرة العامة…",
  events: "أحداث",
  unknownTime: "وقت غير معروف",
  tileWorkToday: "العمل اليوم",
  tileWorkTodayDetail: "تشغيلات آلان منذ 00:00 GST",
  tileNeedsYou: "يحتاجك",
  tileNeedsYouDetail: "إجراءات بانتظار اعتماد بشري",
  tileFiles: "الملفات",
  tileFilesDetail: "ملفات في مساحة عمل المدرسة",
  tileHoursReturned: "ساعات موفرة",
  tileHoursReturnedDetail: "من سجل العائد",
  pathCount: "{count} مسار",

  briefEmptyText: "لا يوجد موجز بعد. يعمل عند 06:30 GST.",
  briefNoRows: "كل المصادر أعادت صفر صفوف اليوم. لا شيء يحتاجك.",
  briefRefusedPrefix: "رفض الموجز: ",
  briefUnreadablePrefix: "المصدر غير مقروء: ",
  briefNoReason: "لا يوجد مصدر مقروء لهذا الموجز.",

  askAlan: "اسأل آلان",
  composerPlaceholder:
    "اسأل عن الطلاب أو الحضور أو نوع خطر في السياسة. Ctrl/Cmd+Enter للإرسال.",
  send: "إرسال",
  stop: "إيقاف",
  voiceNote:
    "الضغط للتحدث يأتي مع شريحة الصوت؛ لا يستطيع الصوت اعتماد أي شيء.",
  evidenceForAnswer: "أدلة هذه الإجابة",
  noEvidenceTitle: "لا توجد أدلة لعرضها بعد.",
  noEvidenceDetail:
    "اطرح سؤالًا وسيعرض هذا الشريط الصفوف والبند وإصدار الحزمة خلف الإجابة.",
  speakerYou: "أنت",
  speakerTool: "أداة",
  speakerSystem: "النظام",
  speakerAlan: "آلان",
  refusalNoEvidence: "لا توجد أدلة مقبولة لهذا السؤال.",
  cancelledByYou: "أوقفته أنت.",
  tableCaption: "جدول",
  evidencePath: "مسار الأدلة",
  hashPrefix: "بصمة {hash}",
  packPrefixShort: "الحزمة {pack}",
  clauseLabel: "البند {clause}",
  pillRoster: "الطلاب",
  pillRosterGrade: "الصف {grade}",
  pillRosterCount: "{count} صفوف",
  pillPolicy: "البند {clause}",
  pillAttendance: "الحضور",
  pillAttendanceDays: "{count} من الأيام الفعلية",
  pillGraph: "مسار الأدلة",
  pillRefusal: "رفض · {code}",
  pillStopped: "متوقف",
  pillDefault: "دليل",
  rejectionDefault: "لا توجد أدلة مقبولة لهذا السؤال.",

  clauseArabicTitle: "العنوان العربي",
  clauseArabicMissing: "العنوان العربي غير موجود في الحزمة",
  clauseEnglishMissing: "العنوان الإنجليزي غير مسجّل",

  welfareTitle: "تقاطع الرعاية · آخر 14 يومًا",
  welfareLoading: "جارٍ تحميل فحص الرعاية…",
  welfareUnavailable: "فحص الرعاية غير متاح.",
  welfareCasesAria: "حالات تقاطع الرعاية",
  welfareAction:
    "الحالة تقترح تدخلًا؛ لا شيء يُجهَّز أو يُرسل أو يُعتمد هنا.",
  studentLabel: "الطالب {id}",
  gradeShort: "الصف {grade}",
  uncited: "غير موثّق",
  welfareClinicVisits: "زيارات العيادة: {count}",
  welfareAbsentDays: "أيام الغياب: {count}",
  welfareFriday: "الجمعة أو ملاصق لعطلة",
  welfarePoints: "{count} نقطة مقابل المتوسط المسجّل",
  welfareSenTier: "مستوى الدعم الخاص: {count}",
  welfareClause: "البند {clause}",
  welfareClauseTitle: "البند {clause} · {title}",
  welfareSummary:
    "عدد الحالات في الفترة: {count} · الإشعارات التأديبية الملغاة: {suppressed}",
  welfareEmpty:
    "لا توجد حالة متقاطعة في الفترة. زيارات العيادة والغياب وتغيّر الدرجات لم تستوفِ العتبات الثلاث.",
  welfareUncited:
    "غير موثّق: لم يُحدَّد بند حماية، لذا يبقى إشعار الحضور قائمًا.",
  welfareCancelled: "أُلغي إشعار التغيّب",
  healthOk: "كل سجل ضمن النطاق مكتمل بما يكفي للإرسال.",
  healthSection: "الصف {grade} · {present}/{active} حاضر ({pct}%)",
  healthBlockerGrade: "الصف {grade}",
  healthBlockerSchool: "المدرسة",
  healthSummaryBlocked: "{grades} متوقف",
  healthSummaryStale: "مزامنة نظام المعلومات قديمة",
  healthSummaryTail: "بقية الصفوف تُعالج.",
  sisUnknown: "مزامنة نظام المعلومات: لا يوجد توقيت مسجّل (لا تُعد قديمة).",
  sisStale:
    "مزامنة نظام المعلومات: قديمة · آخر نجاح قبل {age} ساعة (الحد {max} ساعة).",
  sisFresh: "مزامنة نظام المعلومات: حديثة · آخر نجاح قبل {age} ساعة.",
  dataHealthTitle: "صحة البيانات · السجلات ونظام المعلومات",
  dataHealthLoading: "جارٍ تحميل فحص صحة البيانات…",
  dataHealthUnavailable: "فحص صحة البيانات غير متاح.",
  dataHealthBlockersAria: "عوائق صحة البيانات",
  dataHealthSectionsAria: "اكتمال السجلات",

  familyShieldTitle: "الحد من إرهاق الأسر · ملخص واحد",
  familyLoading: "جارٍ تحميل التنبيهات الأسرية…",
  familyUnavailable: "معاينة الملخص الأسري غير متاحة.",
  familyDigestsAria: "ملخصات الأسر",
  familyLabel: "الأسرة {id}",
  rawAlerts: "{count} تنبيه خام",
  digestsLabel: "{count} ملخص",
  fewerPercent: "{pct}% أقل",
  curfewUntil: "محتجز حتى {time} GST",
  curfewDefault: "محتجز حتى 07:00 GST",
  withinWindow: "ضمن نافذة الإرسال",
  noRedaction: "لا حاجة لإخفاء البيانات",
  redactions: "{count} إخفاء{types}",
  familyAction:
    "رسالة موحدة واحدة لكل أسرة. لا شيء يُجهَّز أو يُرسل هنا.",
  shieldEmpty: "لا يوجد تنبيه أسري غير مُسلَّم. لا شيء لتجميعه اليوم.",
  outreachTitle: "تواصل الحضور · قيد الانتظار",
  outreachLoading: "جارٍ تحميل فحص الحضور…",
  outreachUnavailable: "فحص الحضور غير متاح.",
  outreachStagesAria: "المشكلات حسب مرحلة التصعيد",
  outreachEmpty: "لا توجد مشكلة حضور في الفترة الحالية.",
  outreachSummary:
    "المشكلات: {count} · المؤهلون: {eligible}{suppressed}{duplicate} · التجهيز يتطلب موافقة بشرية.",
  outreachSuppressed: " · موقوف بسبب حالة رعاية: {count}",
  outreachDuplicate: " · مكرر أو في فترة تهدئة: {count}",

  moderationTitle: "مراجعة التصحيح · مفتاحان",
  moderationLoading: "جارٍ تحميل قائمة التصحيح…",
  moderationUnavailable: "ملخص مراجعة التصحيح غير متاح.",
  moderationQueueAria: "تسليمات التصحيح حسب الحالة",
  moderationAnomaliesAria: "أسباب الشذوذ حسب الرمز",
  moderationTwoKeyDefault:
    "النشر بمفتاحين: مراجعة المعلم ثم موافقة بشرية.",
  moderationEvidence: "المصدر {source}{rows}{hash}",
  moderationEvidenceRows: " · {count} صف تسليم",
  queueNeedsReview: "بحاجة للمراجعة",
  queueReady: "جاهز للتجهيز",
  queuePending: "بانتظار الموافقة",
  queuePublished: "منشور",
  queueRefused: "مرفوض",
  cosignTitle: "التوقيع على البوابة · ADEK eSIS",
  cosignLoading: "جارٍ تحميل مصفوفة جاهزية البوابة…",
  cosignUnavailable: "جاهزية التوقيع على البوابة غير متاحة.",
  cosignRefused: "مرفوض",
  cosignVerified: "موثّق",
  cosignFieldsAria: "حقول البوابة",
  cosignSummary: "{verified} / {total} حقلًا موثّقًا",
  cosignEvidence: "المصدر {source}{rows}{hash}",
  cosignEvidenceRows: " · {count} حقلًا مستهدفًا",
  cosignReadOnly:
    "توقيع للقراءة فقط: لا إرسال ولا حزمة تصدير ولا بيانات اعتماد.",
  cosignProfile: " · الملف v{version}",
  cosignSnapshotReviewed: " · لقطة مراجعة",
  cosignDrift: " · انحراف: {snapshot}",

  artifactsSubtitle:
    "كل ملف معروض، مع أعداد حقيقية واستشهادات وتنزيل مقيّد بالمدرسة.",
  artifactViewerAria: "عارض الملفات",
  artifactHeaderNote:
    "الأعداد ناتجة عن إعادة فتح الملف، لا عن تخمين مخزّن. كل تنزيل يتم بمعرّف الملف وضمن مدرستك.",
  refresh: "تحديث",
  loadingArtifacts: "جارٍ تحميل الملفات…",
  artifactListAria: "قائمة الملفات",
  artifactReady: "جاهز",
  artifactMissing: "الملف مفقود",
  artifactSpecHash: "بصمة المواصفة",
  artifactRun: "التشغيل",
  artifactCitations: "الاستشهادات",
  artifactNoCitation: "لم تُسجَّل استشهادات لهذا الملف.",
  artifactOpen: "فتح / تنزيل",
  artifactEmptyDetail: "لا شيء مجهّز ولا شيء مُرسل.",
  artifactSlides: "{count} شريحة",
  artifactSheets: "{count} ورقة عمل",
  artifactPages: "{count} صفحة",
  artifactHeadings: "{count} عنوان",
  artifactNoCount: "لا يوجد عدد صفحات",
  artifactMacro: "تم اكتشاف ماكرو — لا تفتح الملف.",
  artifactExternal: "تم اكتشاف رابط خارجي — افحصه قبل الفتح.",
  artifactClean: "لا توجد وحدات ماكرو أو روابط خارجية.",
  artifactPresent: "الملف موجود في مساحة عمل المدرسة.",
  artifactAbsent: "سجل الملف موجود، لكن الملف مفقود.",
  artifactEmpty:
    "لم يُنشأ أي ملف بعد. اطلب من آلان إنشاء عرض درس أو معيار تقييم أو ورقة عمل.",
  artifactUnavailable: "سجل الملفات غير متاح. لم يتم تنزيل أي شيء.",

  templatesSubtitle:
    "عقود ملفات مملوكة للمدرسة: ارفع عينة، وأصدر نسخة من markdown، وفعّل أو تراجع.",
  templateSettingsAria: "إعدادات القوالب",
  templateSourceSchool: "قالب المدرسة v{version}",
  templateShipped: "القالب المشحون",
  templateKind: "النوع",
  templateRenderNote:
    "كل عرض يسجّل معرّف القالب وإصداره وبصمة مواصفته. تفعيل إصدار يغيّر العرض التالي فقط، ولا يغيّر ملفًا موجودًا.",
  templateVersions: "إصدارات {kind}",
  templateColVersion: "الإصدار",
  templateColName: "الاسم",
  templateColStatus: "الحالة",
  templateColSpec: "بصمة المواصفة",
  templateColSample: "العينة",
  templateColCreated: "أُنشئ",
  templateColAction: "إجراء",
  templateActive: "نشط",
  templateInactive: "غير نشط",
  templateActivate: "تفعيل",
  templateRollback: "تراجع",
  templateUseShipped: "استخدام القالب المشحون",
  templateCreateTitle: "إنشاء إصدار",
  templateName: "الاسم",
  templateSpec: "مواصفة markdown",
  templateSample: "ملف العينة (اختياري)",
  templateSampleLabel: "العينة: {filename}",
  templateSampleNote:
    "تُرفض العينة بالاسم عند وجود ماكرو أو رابط خارجي أو امتداد خاطئ أو ملف يتجاوز 10 ميجابايت. تُخزَّن العينة المقبولة تحت بصمة SHA-256 وتدخل بصمتها في بصمة المواصفة.",
  templateCreate: "إنشاء إصدار",
  templateCreated:
    'أُنشئ إصدار {kind} بالاسم "{name}". يبقى غير نشط حتى تفعّله.',
  templateActivated: "تم تفعيل v{version}.",
  templateRolledBack: "تم التراجع إصدارًا واحدًا.",
  templateReset: "يُستخدم القالب المشحون.",
  templateEmpty: "لا يوجد قالب مدرسي بعد. يستخدم آلان عقد القالب المشحون.",
  templateEmptyDetail:
    "أنشئ أول إصدار أدناه؛ يبدأ غير نشط حتى تفعّله.",
  templateLoading: "جارٍ تحميل قوالب المدرسة…",
  templateNoSample: "لا توجد عينة",
  templateNoSpec: "لا يوجد نص للمواصفة",
  templateUnavailable: "سجل القوالب غير متاح. لم يتم تغيير أي شيء.",
  templateVersionShort: "v{version}",
  templateSha: "المواصفة {hash}",

  micIdle: "خامل",
  micListening: "يستمع",
  micThinking: "يفكر",
  micSpeaking: "يتحدث",
  micMuted: "مكتوم",
  micAria: "الميكروفون: {state}. يبدّل حالة الضغط للتحدث.",
  micStatus: "الصوت: {state}. لا يُسجَّل أي صوت في هذا الإصدار.",
};

export const translations: Record<Locale, Record<MessageKey, string>> = {
  en,
  ar,
};

export type Vars = Record<string, string | number>;

export function interpolate(template: string, vars?: Vars): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) => {
    const value = vars[name];
    return value === undefined ? match : String(value);
  });
}

export function translate(locale: Locale, key: MessageKey, vars?: Vars): string {
  const template = translations[locale]?.[key] ?? translations.en[key];
  return interpolate(template, vars);
}

export function dirFor(locale: Locale): "ltr" | "rtl" {
  return locale === "ar" ? "rtl" : "ltr";
}

export function isLocale(value: unknown): value is Locale {
  return value === "en" || value === "ar";
}

export function messageKeys(): MessageKey[] {
  return Object.keys(translations.en) as MessageKey[];
}

export const navPermission: Record<string, string | null> = {
  "/plugin": "chat",
  "/chat": "chat",
  "/artifacts": "chat",
  "/": "dashboard",
  "/agent": "executive",
  "/attendance": "approvals",
  "/clinic": "clinic",
  "/compliance": "compliance",
  "/grading": "curriculum",
  "/curriculum": "curriculum",
  "/substitutes": "substitutes",
  "/executive": "executive",
  "/sinker": "approvals",
  "/approvals": "approvals",
  "/audit": "audit",
  "/graph": "graph",
  "/templates": "templates.manage",
};
