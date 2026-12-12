// Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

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
  register: "Morning register",
  markbook: "My Mark Book",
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
  connectors: "Connectors",
  approvalNote: "Human approval required for every write",
  signedInAs: "Signed in as",
  signOut: "Sign out",
  language: "العربية",
  accessDenied: "Not available for your role",
  accessDeniedDetail:
    "Ask a school administrator to grant the required permission.",
  denialTitle: "This screen is outside your role",
  denialWhat: "You asked for {path}. Opening it needs {scope}.",
  denialRole: "Your signed-in role is {role}, and that key is not part of it.",
  denialMissing: "What is missing: {scope}.",
  denialTry: "What you can try next",
  denialHome: "Open the home screen for your role",
  denialAsk:
    "Ask a school administrator to grant {scope} to your role in RBAC. Nothing on this screen was changed or sent.",
  denialNoHome:
    "Ask a school administrator to grant a read permission to your role.",
  denialVersion: "Permissions version {version}",
  signInTitle: "Sign in to Alan",
  signInDetail:
    "Open this dashboard from your school system for single sign-on, or enter a service key for local development.",
  serviceKey: "Service API key",
  serviceKeyHint: "Held in memory only — never written to browser storage.",
  signIn: "Sign in",
  signInFailed: "Sign-in failed",
  skipToContent: "Skip to content",
  primaryNavigation: "Primary",
  schoolNavigation: "School sections",
  navOpen: "Open navigation",
  navClose: "Close navigation",
  navToday: "Today",
  navWork: "Work",
  navTrust: "Trust",
  navSettings: "Settings",
  uiSimple: "Simple",
  uiExpert: "Expert",
  uiModeAria: "Detail level",
  uiModeHelp: "Simple hides technical detail until you ask for it.",
  technicalDetails: "Technical details",
  showAllSignals: "Show all signals",
  overviewSignals: "Signals",
  overviewChannels: "Channels",
  overviewOperations: "Operations",
  weekAtAGlance: "Week at a glance",
  approvalSummary: "Approval outcomes",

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
  redirect: "Redirect",
  runLabel: "run",
  statusStreamError: "Stream error",
  statusReady: "Ready",
  statusRunning: "Running",
  progressPlanning: "Planning the steps…",
  progressStep: "Step {current} of {total}: {tool}",
  statusAnswered: "Answered",
  statusRefused: "Refused",
  statusNeedsInput: "Needs input",
  statusStopped: "Stopped",
  statusStoppedBeforeAnswer: "Stopped before an answer",
  planHeading: "Plan",
  planSummary: "{done} of {total} steps complete",
  planPending: "Pending",
  planRunning: "Running",
  planDone: "Done",
  planFailed: "Failed",
  planSkipped: "Skipped",
  subagentsHeading: "Specialists",
  subagentSteps: "{count} step(s)",
  proposalHeading: "Approval required",
  proposalBody:
    "Alan prepared this proposal. Nothing is sent or saved until a named human approves it.",
  proposalAction: "Action {id}",
  proposalLink: "Open the approval inbox",
  artifactsHeading: "Files from this answer",
  artifactsOpen: "Open file",
  followUpsHeading: "Follow-ups",
  viewModeAria: "Detail level",
  viewSimple: "Simple",
  viewExpert: "Expert",
  expertTraceHeading: "Tool trace",
  expertTraceEmpty: "No tool steps were recorded.",
  followUpClinic: "Show clinic visits by grade this week.",
  followUpAttendance: "Which grades have the most absences this week?",
  followUpStaffing: "Which classes are uncovered next week?",
  followUpGrading: "Show the grading moderation queue.",
  followUpBrief: "Give me the school brief for today.",
  followUpApprovals: "What is pending approval?",
  followUpRoi: "How many minutes were saved this month?",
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

  // Day 14 — per-person Gmail and Calendar connectors.
  connectorsSubtitle:
    "Your own Gmail and Google Calendar: connect, revoke, health and a read-only inbox preview.",
  connectorSettingsAria: "Connector settings",
  connectorReadOnlyNote:
    "Read and draft only. Alan never sends from this page; sending stays behind an approval.",
  connectorGmail: "Gmail",
  connectorCalendar: "Google Calendar",
  connectorStatusFixture: "Fixture (synthetic)",
  connectorStatusProven: "Proven",
  connectorStatusBlocked: "Blocked",
  connectorStatusError: "Error",
  connectorStatusConnected: "Connected",
  connectorStatusRevoked: "Revoked",
  connectorConnect: "Connect",
  connectorReconnect: "Reconnect",
  connectorRevoke: "Revoke",
  connectorScopes: "Scopes",
  connectorMissingInput: "Missing input",
  connectorNoAccount: "Not connected for this staff member.",
  connectorAccountActive: "Your account",
  connectorHealthTitle: "Connector health · your accounts",
  connectorHealthDetail:
    "Per person. One staff member cannot read another's mail.",
  connectorHealthAria: "Your connector health",
  connectorManage: "Manage connectors",
  connectorLoading: "Loading connectors…",
  connectorUnavailable: "The connector registry is unavailable.",
  connectorInboxTitle: "Your inbox",
  connectorInboxAria: "Your connected inbox",
  connectorInboxBlocked: "Connect Gmail to read your own inbox.",
  connectorInboxEmpty: "No messages in your connected mailbox.",
  connectorInboxReadOnly:
    "Read-only preview. Nothing is sent from here.",
  connectorInboxMessages: "{count} messages",
  connectorInboxSource: "source: {source}",
  connectorActionFailed: "The connector action failed.",
  connectorConnectedOn: "Connected {date}",

  // Day 15 — WhatsApp Business. Every string below is read-only surface.
  whatsappTitle: "WhatsApp Business",
  whatsappAria: "WhatsApp inbound, draft and delivery receipts",
  whatsappReadOnly:
    "Read-only: Alan cannot send, draft or approve from this card. Sending stays behind the approval gate.",
  whatsappTransportReady: "Cloud API configured",
  whatsappTransportBlocked: "Cloud API not configured",
  whatsappOfficialOnly:
    "Official WhatsApp Business Cloud API only. No unofficial bridge.",
  whatsappInboundTotal: "{count} verified inbound",
  whatsappInboundEmpty: "No inbound WhatsApp messages yet.",
  whatsappInboundAria: "Inbound WhatsApp messages by intent",
  whatsappInboundIntent: "{intent} · {count}",
  whatsappDraftTitle: "Draft and approval",
  whatsappPendingDraft: "{count} WhatsApp notice(s) awaiting approval",
  whatsappNothingSent: "Nothing sent yet",
  whatsappNothingPending: "No WhatsApp notice is waiting for approval.",
  whatsappDraftTemplate: "Template {name}",
  whatsappOpenApprovals: "Open approvals",
  whatsappReceiptsTitle: "Delivery receipts",
  whatsappReceiptEmpty: "No delivery receipts yet.",
  whatsappReceiptAsOf: "Last receipt {as_of}",
  whatsappReceiptNoAsOf: "No receipt timestamp — counts are not fresh.",
  whatsappReceiptSent: "Sent {count}",
  whatsappReceiptDelivered: "Delivered {count}",
  whatsappReceiptRead: "Read {count}",
  whatsappReceiptFailed: "Failed {count}",
  whatsappUnavailable: "The WhatsApp summary is unavailable.",
  whatsappBlockedConsent: "Missing consent",
  whatsappBlockedCurfew: "Held by curfew",
  whatsappBlockedTransport: "Missing Cloud API credentials",
  whatsappPreviewAria: "WhatsApp template draft preview",
  whatsappPreviewTemplate: "{name} · {language}",
  whatsappPreviewRecipient: "Recipient {masked}",
  whatsappPreviewConsentGranted: "Consent on file",
  whatsappPreviewConsentMissing: "No consent on file",
  whatsappPreviewCurfewOpen: "Outside the curfew window",
  whatsappPreviewCurfewHeld: "Held until {release} GST",
  whatsappPreviewSendable: "Ready to stage",
  whatsappPreviewNotSendable: "Not sendable: {reasons}",

  // Day 16 — Microsoft Teams. Staged messages and the calendar brief.
  teamsStagedTitle: "Microsoft Teams · staged messages",
  teamsStagedAria: "Messages staged for Teams approval",
  teamsStagedEmpty: "No Teams message is staged.",
  teamsStagedDetail:
    "Nothing has been sent. Approval happens on the approvals page; Alan cannot send.",
  teamsNothingSent: "Nothing sent yet",
  teamsAwaitingApproval: "Awaiting approval",
  teamsChannelFallback: "Teams channel",
  teamsBriefTitle: "Meeting brief",
  teamsBriefAria: "Calendar events for the brief",
  teamsBriefDay: "Calendar for {day}",
  teamsBriefEmpty: "No calendar events for this day.",
  teamsBriefBlocked: "Calendar unavailable: {reason}",
  teamsBriefRelated: "{count} related approval(s) are waiting.",
  teamsBriefReadOnly:
    "Read-only brief from your calendar. No live join, no recording, no transcript.",
  teamsLoading: "Loading Teams…",
  teamsUnavailable: "The Teams summary is unavailable.",
  teamsEvidenceCalendar: "Calendar",
  teamsEvidenceChannel: "Channel",
  teamsChannelContextTitle: "Channel context",
  teamsChannelContextEmpty: "No recent messages in this channel.",
  teamsChannelContextBlocked: "Channel unavailable: {reason}",
  teamsNotesTitle: "Notes from a shared transcript",
  teamsNotesHelp:
    "Paste the transcript the organiser shared. Alan proposes; a human decides.",
  teamsNotesPlaceholder: "Paste the shared transcript…",
  teamsNotesParse: "Read transcript",
  teamsNotesEmpty: "No action or decision line was found.",
  teamsNotesCount:
    "{count} proposal(s) · {actions} action(s) · {decisions} decision(s)",
  teamsNotesSuggested: "Suggested follow-up",
  teamsNotesPrivacy:
    "Nothing is stored, sent or assigned. Proposals only; staging and sending stay behind the approval gate.",
  teamsNotesAction: "Action",
  teamsNotesDecision: "Decision",
  teamsNotesAria: "Proposals from the shared transcript",
  teamsNotesOwnerHint: "Owner hint: {owner}",
  teamsNotesDueHint: "Due hint: {due}",
  teamsEvidenceAria: "Brief evidence sources",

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
  proactiveTitle: "Proactive scans · today",
  proactiveSchedule: "Scheduled at {time}.",
  proactiveLoading: "Loading the proactive scans…",
  proactiveUnavailable: "The proactive scans are unavailable.",
  proactiveScansAria: "Proactive scans",
  proactiveTasksAria: "Proposed tasks",
  proactiveEmpty: "No proactive scan has run yet.",
  proactiveScanOk: "Ready",
  proactiveScanRefused: "Refused",
  proactiveScanNotYet: "Not run yet",
  proactiveStale: "Stale",
  proactiveNoTasks: "Nothing needs a follow-up.",
  proactiveReadOnly:
    "Scans are reads. A proposed task is a suggestion; nothing is staged, sent or approved here.",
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

  // Agent-first Alan surface.
  agentHomeAria: "Alan agent home",
  agentComposerPlaceholder: "How can I help you today?",
  agentChat: "Chat",
  agentCowork: "Cowork",
  agentHigh: "Alan · High",
  agentQuick: "Quick",
  agentDeep: "Deep",
  agentReady: "Ready",
  agentUnavailable: "Agentic reasoning unavailable",
  agentPulse: "Pulse",
  agentActiveWork: "What Alan is doing",
  agentNoActive: "Nothing is running. Give Alan a problem to solve.",
  agentRecent: "Recent goals",
  agentGoals: "Goals",
  agentWorkbench: "Workbench",
  agentActivity: "Activity",
  agentFiles: "Files",
  agentEvidence: "Evidence",
  agentCurrentTask: "Current task",
  agentWaiting: "Waiting",
  agentNew: "New",
  agentOpen: "Open",
  agentGst: "GST",
  agentNoGoals: "No goals yet.",
  agentAskIntro: "Alan can investigate a problem, use school data and policy, and prepare the work.",
  agentHandoff:
    "Alan reads, investigates, prepares and proposes. Nothing is sent and no school record changes without a named human approval.",
  agentStop: "Stop",
  agentRedirect: "Redirect",
  caughtTitle: "Things I've caught on to",
  caughtLive: "Proactive · live",
  caughtLede:
    "I watch attendance, the clinic and grading. When something needs you, it lands here.",
  caughtOnLookout: "Alan's on the lookout",
  caughtNothing:
    "Nothing needs you right now. I'll tap you here when something does.",
  caughtWatching:
    "Absence patterns, clinic visits and grading that needs a human.",
  caughtAsk: "Ask me about this…",
  caughtAskIt: "Ask me about it",
  caughtOpenFull: "Open full chat",
  caughtBack: "Back to caught items",
  caughtSeeAll: "See all activity",
  caughtAgain: "Check again",
  caughtJustNow: "Just caught",
  caughtRecently: "Caught recently",
  caughtOpening: "Opening…",
  caughtDismiss: "Dismiss",
  caughtUnread: "New",
  caughtDisclaimer:
    "Alan shows the evidence and proposes. Nothing is sent without your approval.",
  caughtLoading: "Looking at what changed…",
  caughtError: "I lost the thread for a moment. The school data is still safe.",
  caughtRetry: "Try again",
  caughtThinking: "Alan is looking into it…",

  // Chat and evidence.
  askAlan: "Ask Alan",
  composerPlaceholder:
    "Ask about the roster, attendance or a policy risk type. Ctrl/Cmd+Enter sends.",
  send: "Send",
  stop: "Stop",
  voiceNote:
    "Push-to-talk is available; voice can never approve anything, and typing always works.",
  voiceConsentTitle: "Voice consent",
  voiceConsentBody:
    "Alan turns your speech into text and stores the transcript with this conversation. No audio is stored, and you can stop and type instead at any time.",
  voiceConsentFixture:
    "The live voice stack is not configured ({missing}), so this build uses a synthetic transcript and never opens the microphone.",
  voiceConsentAllow: "Allow voice",
  voiceConsentDeny: "Not now",
  voiceMute: "Mute",
  voiceUnmute: "Unmute",
  voiceUnavailable: "Voice status is unavailable. The text composer still works.",
  voiceFixtureNote: "Synthetic transcript. Live voice needs {missing}.",
  voiceReadyNote: "Live voice is configured.",
  voiceLoading: "Checking the voice stack…",
  voiceError: "Voice stopped: {detail}. The text composer still works.",
  voiceStopReading: "Stop reading",
  voiceStop: "Stop voice",
  voiceIndicatorMuted: "muted — not listening or speaking",
  voiceNoSpeech:
    "Speech playback is unavailable here; the answer stays in the chat and typing still works.",
  readAnswer: "Read this answer",
  stopReading: "Stop reading",
  voiceModes: "Voice modes",
  voiceModePush: "Push to talk",
  voiceModeHandsFree: "Hands-free",
  voiceModeCallAssist: "Call assist",
  voiceIndicatorActive: "active — no audio is recorded",
  voiceEnd: "End",
  voiceWakeFixture: "Say “Hey Alan” (fixture)",
  voiceCallFixture: "Suggest from a call line (fixture)",
  voiceHandsFreeNote:
    "Hands-free fixture: needs {missing}. Nothing listens until you start it.",
  voiceCallAssistNote:
    "Call assist: only your side is transcribed, no audio is recorded, and suggestions are not spoken unless you ask.",
  voiceConsentHandsFree:
    "Hands-free starts only when you tap it. Nothing listens before that; mute or end at any time. No audio is stored.",
  voiceConsentCallAssist:
    "Call assist transcribes only your side of the call. No audio is recorded, nothing is sent, and suggestions are not spoken unless you ask.",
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
  pillRefusal: "Couldn't confirm",
  pillStopped: "Stopped",
  pillDefault: "Evidence",
  rejectionDefault: "No admissible evidence for this question.",
  refusalTitle: "I couldn't answer that yet",
  refusalFallback:
    "I didn't find a school record I could point to for this question, so I stopped rather than guess.",
  refusalTry: "What you can try",
  refusalTryOne: "Add the grade, date range or student",
  refusalTryTwo: "Ask about attendance, clinic, grading or policy",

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
    "Push to talk: {state}. Hold to speak, release to send.",
  micStatus: "Voice: {state}. Synthetic transcript; no audio is stored.",
  // Day 18 — host integration.
  hostTitle: "School integration",
  hostDetail:
    "Read-only. Alan never changes your school system, and this card cannot send or approve anything.",
  hostStatusLabel: "Host status",
  hostStatusFixture: "Fixture host",
  hostStatusConfigured: "Configured host",
  hostAdapter: "Adapter",
  hostName: "Host",
  hostRoleSource: "Role source",
  hostRoleSourceHost: "Signed host token",
  hostRoleSourceSession: "Session",
  hostRoleSourceDefault: "Least privilege (unmapped)",
  hostHostRole: "Host role",
  hostMappedRole: "Mapped role",
  hostRoleUnmapped:
    "Your school role is not mapped yet. Ask your administrator. Alan stays at least privilege until it is.",
  hostEmbed: "Embed URL",
  hostAncestors: "Allowed host origins",
  hostFallback: "If your school blocks framing",
  hostFallbackExtension: "Extension opens the standalone surface",
  hostFallbackNone: "No fallback configured",
  hostMissing: "Still missing",
  hostMissingRealProfile:
    "A real host profile for your school system, with MSOE_HOST_MANIFEST set and its launch secret in the host environment.",
  hostNoOrigins: "No origin is listed yet.",
  hostReadOnly: "No secret, token or parent contact is shown on this card.",
  hostLaunchRefused: "The school sign-in was refused ({code}).",
  hostLaunchRefusedDetail:
    "Nothing was opened. Ask your administrator to launch Alan again from the school system.",
  hostClose: "Close",
} as const;

export type MessageKey = keyof typeof en;

const ar: Record<MessageKey, string> = {
  plugin: "آلان",
  chat: "المحادثة",
  artifacts: "الملفات",
  dashboard: "لوحة المعلومات",
  agent: "العميل الذكي",
  attendance: "الحضور",
  register: "سجل الحضور الصباحي",
  markbook: "دفتر العلامات",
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
  connectors: "الموصلات",
  approvalNote: "يلزم اعتماد بشري لكل عملية كتابة",
  signedInAs: "مسجّل الدخول باسم",
  signOut: "تسجيل الخروج",
  language: "English",
  accessDenied: "غير متاح لدورك",
  accessDeniedDetail: "اطلب من مسؤول النظام المدرسي منحك الصلاحية المطلوبة.",
  denialTitle: "هذه الشاشة خارج نطاق دورك",
  denialWhat: "طلبت {path}. يتطلب فتحها {scope}.",
  denialRole: "دورك المسجّل هو {role}، وهذه الصلاحية ليست ضمنه.",
  denialMissing: "الصلاحية المفقودة: {scope}.",
  denialTry: "ما يمكنك تجربته الآن",
  denialHome: "افتح الشاشة الرئيسية لدورك",
  denialAsk:
    "اطلب من مسؤول النظام المدرسي منح {scope} لدورك في إدارة الصلاحيات. لم يتم تغيير أو إرسال أي شيء من هذه الشاشة.",
  denialNoHome:
    "اطلب من مسؤول النظام المدرسي منح دورك صلاحية قراءة.",
  denialVersion: "إصدار الصلاحيات {version}",
  signInTitle: "تسجيل الدخول إلى Alan",
  signInDetail:
    "افتح لوحة المعلومات من نظام مدرستك للدخول الموحّد، أو أدخل مفتاح خدمة للتطوير المحلي.",
  serviceKey: "مفتاح خدمة API",
  serviceKeyHint: "يبقى في الذاكرة فقط — لا يُكتب في تخزين المتصفح.",
  signIn: "تسجيل الدخول",
  signInFailed: "فشل تسجيل الدخول",
  skipToContent: "انتقل إلى المحتوى",
  primaryNavigation: "التنقل الرئيسي",
  schoolNavigation: "أقسام المدرسة",
  navOpen: "افتح التنقل",
  navClose: "أغلق التنقل",
  navToday: "اليوم",
  navWork: "العمل",
  navTrust: "الثقة",
  navSettings: "الإعدادات",
  uiSimple: "مبسّط",
  uiExpert: "تفصيلي",
  uiModeAria: "مستوى التفاصيل",
  uiModeHelp: "المبسّط يخفي التفاصيل التقنية حتى تطلبها.",
  technicalDetails: "التفاصيل التقنية",
  showAllSignals: "عرض كل الإشارات",
  overviewSignals: "الإشارات",
  overviewChannels: "القنوات",
  overviewOperations: "العمليات",
  weekAtAGlance: "لمحة عن الأسبوع",
  approvalSummary: "نتائج الموافقات",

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
  redirect: "إعادة التوجيه",
  runLabel: "تشغيل",
  statusStreamError: "خطأ في البث",
  statusReady: "جاهز",
  statusRunning: "قيد التشغيل",
  progressPlanning: "جارٍ تخطيط الخطوات…",
  progressStep: "الخطوة {current} من {total}: {tool}",
  statusAnswered: "تمت الإجابة",
  statusRefused: "مرفوض",
  statusNeedsInput: "يحتاج إلى توضيح",
  statusStopped: "متوقف",
  statusStoppedBeforeAnswer: "توقف قبل الإجابة",
  planHeading: "الخطة",
  planSummary: "{done} من {total} خطوات مكتملة",
  planPending: "قيد الانتظار",
  planRunning: "قيد التنفيذ",
  planDone: "مكتملة",
  planFailed: "فشلت",
  planSkipped: "تم تجاوزها",
  subagentsHeading: "المتخصصون",
  subagentSteps: "{count} خطوة",
  proposalHeading: "يلزم اعتماد",
  proposalBody:
    "أعد آلان هذا المقترح. لا يُرسل أو يُحفظ شيء حتى يعتمده مسؤول محدد بالاسم.",
  proposalAction: "الإجراء {id}",
  proposalLink: "افتح صندوق الاعتماد",
  artifactsHeading: "ملفات هذه الإجابة",
  artifactsOpen: "افتح الملف",
  followUpsHeading: "متابعات",
  viewModeAria: "مستوى التفصيل",
  viewSimple: "مبسّط",
  viewExpert: "متقدم",
  expertTraceHeading: "مسار الأدوات",
  expertTraceEmpty: "لم تُسجَّل خطوات أدوات.",
  followUpClinic: "اعرض زيارات العيادة حسب الصف هذا الأسبوع.",
  followUpAttendance: "أي الصفوف لديها أكثر الغيابات هذا الأسبوع؟",
  followUpStaffing: "أي الحصص غير مغطاة الأسبوع القادم؟",
  followUpGrading: "اعرض قائمة انتظار مراجعة الدرجات.",
  followUpBrief: "أعطني ملخص المدرسة لهذا اليوم.",
  followUpApprovals: "ما الذي ينتظر الاعتماد؟",
  followUpRoi: "كم دقيقة تم توفيرها هذا الشهر؟",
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

  connectorsSubtitle:
    "حساباك الشخصيان في Gmail وGoogle Calendar: اتصال وإلغاء وصحة ومعاينة بريد للقراءة فقط.",
  connectorSettingsAria: "إعدادات الموصلات",
  connectorReadOnlyNote:
    "قراءة ومسودة فقط. لا يرسل آلان من هذه الصفحة؛ الإرسال يبقى خلف اعتماد.",
  connectorGmail: "Gmail",
  connectorCalendar: "تقويم Google",
  connectorStatusFixture: "بيانات تجريبية",
  connectorStatusProven: "مثبت",
  connectorStatusBlocked: "متوقف",
  connectorStatusError: "خطأ",
  connectorStatusConnected: "متصل",
  connectorStatusRevoked: "ملغى",
  connectorConnect: "اتصال",
  connectorReconnect: "إعادة الاتصال",
  connectorRevoke: "إلغاء الاتصال",
  connectorScopes: "النطاقات",
  connectorMissingInput: "المدخل المفقود",
  connectorNoAccount: "غير متصل لهذا الموظف.",
  connectorAccountActive: "حسابك",
  connectorHealthTitle: "صحة الموصلات · حساباتك",
  connectorHealthDetail:
    "لكل شخص. لا يستطيع موظف قراءة بريد موظف آخر.",
  connectorHealthAria: "صحة موصلاتك",
  connectorManage: "إدارة الموصلات",
  connectorLoading: "جارٍ تحميل الموصلات…",
  connectorUnavailable: "سجل الموصلات غير متاح.",
  connectorInboxTitle: "بريدك",
  connectorInboxAria: "بريدك المتصل",
  connectorInboxBlocked: "اتصل بـ Gmail لقراءة بريدك الخاص.",
  connectorInboxEmpty: "لا توجد رسائل في بريدك المتصل.",
  connectorInboxReadOnly: "معاينة للقراءة فقط. لا يُرسل شيء من هنا.",
  connectorInboxMessages: "{count} رسائل",
  connectorInboxSource: "المصدر: {source}",
  connectorActionFailed: "فشل إجراء الموصل.",
  connectorConnectedOn: "متصل {date}",

  whatsappTitle: "WhatsApp للأعمال",
  whatsappAria: "رسائل واتساب الواردة والمسودة وإيصالات التسليم",
  whatsappReadOnly:
    "للقراءة فقط: لا يستطيع آلان الإرسال أو الصياغة أو الاعتماد من هذه البطاقة. الإرسال يبقى خلف بوابة الاعتماد.",
  whatsappTransportReady: "واجهة Cloud API مهيأة",
  whatsappTransportBlocked: "واجهة Cloud API غير مهيأة",
  whatsappOfficialOnly:
    "واجهة WhatsApp Business Cloud الرسمية فقط. لا جسر غير رسمي.",
  whatsappInboundTotal: "{count} رسالة واردة موثقة",
  whatsappInboundEmpty: "لا توجد رسائل واتساب واردة بعد.",
  whatsappInboundAria: "الرسائل الواردة حسب النية",
  whatsappInboundIntent: "{intent} · {count}",
  whatsappDraftTitle: "المسودة والاعتماد",
  whatsappPendingDraft: "{count} إشعار واتساب في انتظار الاعتماد",
  whatsappNothingSent: "لم يُرسل شيء بعد",
  whatsappNothingPending: "لا يوجد إشعار واتساب في انتظار الاعتماد.",
  whatsappDraftTemplate: "القالب {name}",
  whatsappOpenApprovals: "فتح الاعتمادات",
  whatsappReceiptsTitle: "إيصالات التسليم",
  whatsappReceiptEmpty: "لا توجد إيصالات تسليم بعد.",
  whatsappReceiptAsOf: "آخر إيصال {as_of}",
  whatsappReceiptNoAsOf: "لا يوجد وقت لإيصال — الأعداد ليست حديثة.",
  whatsappReceiptSent: "مُرسل {count}",
  whatsappReceiptDelivered: "تم التسليم {count}",
  whatsappReceiptRead: "تمت القراءة {count}",
  whatsappReceiptFailed: "فشل {count}",
  whatsappUnavailable: "ملخص واتساب غير متاح.",
  whatsappBlockedConsent: "الموافقة مفقودة",
  whatsappBlockedCurfew: "محتجز بحظر الوقت",
  whatsappBlockedTransport: "بيانات اعتماد Cloud API مفقودة",
  whatsappPreviewAria: "معاينة قالب واتساب",
  whatsappPreviewTemplate: "{name} · {language}",
  whatsappPreviewRecipient: "المستلم {masked}",
  whatsappPreviewConsentGranted: "الموافقة مسجلة",
  whatsappPreviewConsentMissing: "لا توجد موافقة مسجلة",
  whatsappPreviewCurfewOpen: "خارج فترة حظر الوقت",
  whatsappPreviewCurfewHeld: "محتجز حتى {release} بتوقيت الخليج",
  whatsappPreviewSendable: "جاهز للتجهيز",
  whatsappPreviewNotSendable: "غير قابل للإرسال: {reasons}",

  teamsStagedTitle: "Microsoft Teams · الرسائل المجهزة",
  teamsStagedAria: "رسائل مجهزة لاعتماد Teams",
  teamsStagedEmpty: "لا توجد رسالة Teams مجهزة.",
  teamsStagedDetail:
    "لم يُرسل شيء. يتم الاعتماد في صفحة الاعتمادات؛ لا يستطيع آلان الإرسال.",
  teamsNothingSent: "لم يُرسل شيء بعد",
  teamsAwaitingApproval: "في انتظار الاعتماد",
  teamsChannelFallback: "قناة Teams",
  teamsBriefTitle: "ملخص الاجتماع",
  teamsBriefAria: "أحداث التقويم للملخص",
  teamsBriefDay: "تقويم {day}",
  teamsBriefEmpty: "لا توجد أحداث تقويم لهذا اليوم.",
  teamsBriefBlocked: "التقويم غير متاح: {reason}",
  teamsBriefRelated: "{count} اعتماد مرتبط في الانتظار.",
  teamsBriefReadOnly:
    "ملخص للقراءة فقط من تقويمك. لا انضمام مباشر ولا تسجيل ولا نص مكتوب.",
  teamsLoading: "جارٍ تحميل Teams…",
  teamsUnavailable: "ملخص Teams غير متاح.",
  teamsEvidenceCalendar: "التقويم",
  teamsEvidenceChannel: "القناة",
  teamsChannelContextTitle: "سياق القناة",
  teamsChannelContextEmpty: "لا توجد رسائل حديثة في هذه القناة.",
  teamsChannelContextBlocked: "القناة غير متاحة: {reason}",
  teamsNotesTitle: "ملاحظات من نص مشترك",
  teamsNotesHelp:
    "ألصق النص الذي شاركه المنظِّم. يقترح آلان؛ ويقرر الإنسان.",
  teamsNotesPlaceholder: "ألصق النص المشترك…",
  teamsNotesParse: "قراءة النص",
  teamsNotesEmpty: "لم يُعثر على سطر إجراء أو قرار.",
  teamsNotesCount:
    "{count} مقترح · {actions} إجراء · {decisions} قرار",
  teamsNotesSuggested: "متابعة مقترحة",
  teamsNotesPrivacy:
    "لا يُخزَّن شيء ولا يُرسل ولا يُسند. مقترحات فقط؛ التجهيز والإرسال خلف بوابة الاعتماد.",
  teamsNotesAction: "إجراء",
  teamsNotesDecision: "قرار",
  teamsNotesAria: "مقترحات من النص المشترك",
  teamsNotesOwnerHint: "تلميح المسؤول: {owner}",
  teamsNotesDueHint: "تلميح الموعد: {due}",
  teamsEvidenceAria: "مصادر أدلة الملخص",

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
  proactiveTitle: "الفحوص الاستباقية · اليوم",
  proactiveSchedule: "مجدولة عند {time}.",
  proactiveLoading: "جارٍ تحميل الفحوص الاستباقية…",
  proactiveUnavailable: "الفحوص الاستباقية غير متاحة.",
  proactiveScansAria: "الفحوص الاستباقية",
  proactiveTasksAria: "المهام المقترحة",
  proactiveEmpty: "لم يُشغَّل أي فحص استباقي بعد.",
  proactiveScanOk: "جاهز",
  proactiveScanRefused: "مرفوض",
  proactiveScanNotYet: "لم يُشغَّل بعد",
  proactiveStale: "قديم",
  proactiveNoTasks: "لا شيء يحتاج متابعة.",
  proactiveReadOnly:
    "الفحوص قراءة فقط. المهمة المقترحة اقتراح؛ لا شيء يُجهَّز أو يُرسل أو يُعتمد هنا.",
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

  agentHomeAria: "الصفحة الرئيسية لآلان",
  agentComposerPlaceholder: "كيف يمكنني مساعدتك اليوم؟",
  agentChat: "محادثة",
  agentCowork: "عمل مشترك",
  agentHigh: "آلان · عالٍ",
  agentQuick: "سريع",
  agentDeep: "عميق",
  agentReady: "جاهز",
  agentUnavailable: "الاستدلال الوكيلي غير متاح",
  agentPulse: "النبض",
  agentActiveWork: "ما يعمل عليه آلان",
  agentNoActive: "لا شيء يعمل الآن. أعطِ آلان مشكلة ليحلها.",
  agentRecent: "الأهداف الأخيرة",
  agentGoals: "الأهداف",
  agentWorkbench: "مساحة العمل",
  agentActivity: "النشاط",
  agentFiles: "الملفات",
  agentEvidence: "الأدلة",
  agentCurrentTask: "المهمة الحالية",
  agentWaiting: "بانتظار",
  agentNew: "جديد",
  agentOpen: "فتح",
  agentGst: "GST",
  agentNoGoals: "لا أهداف بعد.",
  agentAskIntro: "يمكن لآلان التحقيق في مشكلة واستخدام بيانات المدرسة والسياسة وإعداد العمل.",
  agentHandoff:
    "يقرأ آلان ويحقق ويجهّز ويقترح. لا يُرسل شيء ولا يتغير سجل مدرسي دون اعتماد بشري باسمه.",
  agentStop: "إيقاف",
  agentRedirect: "إعادة التوجيه",
  caughtTitle: "أشياء لاحظتها",
  caughtLive: "استباقي · مباشر",
  caughtLede:
    "أراقب الحضور والعيادة والتصحيح. عندما يحتاج شيء انتباهك، يظهر هنا.",
  caughtOnLookout: "آلان يراقب",
  caughtNothing:
    "لا شيء يحتاجك الآن. سأنبّهك هنا عندما يحدث شيء.",
  caughtWatching:
    "أنماط الغياب، زيارات العيادة، والتصحيح الذي يحتاج إلى إنسان.",
  caughtAsk: "اسألني عن هذا…",
  caughtAskIt: "اسألني عنها",
  caughtOpenFull: "فتح المحادثة كاملة",
  caughtBack: "رجوع إلى ما لاحظته",
  caughtSeeAll: "عرض كل النشاط",
  caughtAgain: "تحقق مرة أخرى",
  caughtJustNow: "لاحظته للتو",
  caughtRecently: "لاحظته مؤخراً",
  caughtOpening: "أفتح…",
  caughtDismiss: "إغلاق",
  caughtUnread: "جديد",
  caughtDisclaimer:
    "يعرض آلان الأدلة ويقترح. لا يُرسل شيء دون اعتمادك.",
  caughtLoading: "أتحقق مما تغيّر…",
  caughtError: "فقدت الخيط لحظة. بيانات المدرسة ما زالت سليمة.",
  caughtRetry: "حاول مرة أخرى",
  caughtThinking: "آلان يتحقق من الأمر…",

  askAlan: "اسأل آلان",
  composerPlaceholder:
    "اسأل عن الطلاب أو الحضور أو نوع خطر في السياسة. Ctrl/Cmd+Enter للإرسال.",
  send: "إرسال",
  stop: "إيقاف",
  voiceNote:
    "الضغط للتحدث متاح؛ لا يستطيع الصوت اعتماد أي شيء، والكتابة تعمل دائمًا.",
  voiceConsentTitle: "موافقة الصوت",
  voiceConsentBody:
    "يحوّل آلان كلامك إلى نص ويحفظ النص مع هذه المحادثة. لا يُحفظ أي صوت، ويمكنك التوقف والكتابة في أي وقت.",
  voiceConsentFixture:
    "لم يتم تهيئة حزمة الصوت المباشر ({missing})، لذلك يستخدم هذا الإصدار نصًا تجريبيًا ولا يفتح الميكروفون.",
  voiceConsentAllow: "السماح بالصوت",
  voiceConsentDeny: "ليس الآن",
  voiceMute: "كتم",
  voiceUnmute: "إلغاء الكتم",
  voiceUnavailable: "حالة الصوت غير متاحة. محرر النص يعمل.",
  voiceFixtureNote: "نص تجريبي. الصوت المباشر يحتاج {missing}.",
  voiceReadyNote: "الصوت المباشر مُهيّأ.",
  voiceLoading: "جارٍ فحص حزمة الصوت…",
  voiceError: "توقف الصوت: {detail}. محرر النص يعمل.",
  voiceStopReading: "إيقاف القراءة",
  voiceStop: "إيقاف الصوت",
  voiceIndicatorMuted: "مكتوم — لا يستمع ولا يتحدث",
  voiceNoSpeech:
    "تشغيل الصوت غير متاح هنا؛ تبقى الإجابة في المحادثة ويعمل محرر النص.",
  readAnswer: "إقرأ هذا الجواب",
  stopReading: "إيقاف القراءة",
  voiceModes: "أوضاع الصوت",
  voiceModePush: "اضغط للتحدث",
  voiceModeHandsFree: "بدون استخدام اليدين",
  voiceModeCallAssist: "مساعدة المكالمة",
  voiceIndicatorActive: "نشط — لا يُسجَّل أي صوت",
  voiceEnd: "إنهاء",
  voiceWakeFixture: "قل «يا آلان» (تجريبي)",
  voiceCallFixture: "اقترح من سطر مكالمة (تجريبي)",
  voiceHandsFreeNote:
    "وضع بدون يدين تجريبي: يحتاج {missing}. لا يستمع قبل أن تبدأه.",
  voiceCallAssistNote:
    "مساعدة المكالمة: يُحوَّل جانبك فقط، ولا يُسجَّل صوت، ولا تُقرأ الاقتراحات إلا إذا طلبت.",
  voiceConsentHandsFree:
    "يبدأ وضع بدون يدين عند النقر فقط. لا يستمع قبل ذلك؛ ويمكنك الكتم أو الإنهاء في أي وقت. لا يُحفظ أي صوت.",
  voiceConsentCallAssist:
    "تحوّل مساعدة المكالمة جانبك فقط. لا يُسجَّل صوت، ولا يُرسل شيء، ولا تُقرأ الاقتراحات إلا إذا طلبت.",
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
  pillRefusal: "لم أستطع التأكد",
  pillStopped: "متوقف",
  pillDefault: "دليل",
  rejectionDefault: "لا توجد أدلة مقبولة لهذا السؤال.",
  refusalTitle: "لم أستطع الإجابة على ذلك بعد",
  refusalFallback:
    "لم أجد سجلاً مدرسياً يمكنني الاستناد إليه لهذا السؤال، لذلك توقفت بدلاً من التخمين.",
  refusalTry: "ما يمكنك تجربته",
  refusalTryOne: "أضف الصف أو الفترة أو اسم الطالب",
  refusalTryTwo: "اسأل عن الحضور أو العيادة أو التصحيح أو السياسة",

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
  micAria: "اضغط للتحدث: {state}. استمر للكلام وأفلت للإرسال.",
  micStatus: "الصوت: {state}. نص تجريبي؛ لا يُحفظ أي صوت.",
  hostTitle: "تكامل المدرسة",
  hostDetail:
    "للقراءة فقط. لا يغيّر آلان نظام مدرستك، ولا تستطيع هذه البطاقة الإرسال أو الاعتماد.",
  hostStatusLabel: "حالة المضيف",
  hostStatusFixture: "مضيف تجريبي",
  hostStatusConfigured: "مضيف مُهيّأ",
  hostAdapter: "الموصّل",
  hostName: "المضيف",
  hostRoleSource: "مصدر الدور",
  hostRoleSourceHost: "رمز مضيف موقّع",
  hostRoleSourceSession: "جلسة",
  hostRoleSourceDefault: "أقل صلاحية (دور غير معيّن)",
  hostHostRole: "دور المضيف",
  hostMappedRole: "الدور المعيّن",
  hostRoleUnmapped:
    "دورك المدرسي غير معيّن بعد. اطلب من مدير المدرسة تعيينه. يبقى آلان على أقل صلاحية حتى ذلك الحين.",
  hostEmbed: "رابط التضمين",
  hostAncestors: "أصول المضيف المسموح بها",
  hostFallback: "إذا كانت مدرستك تمنع التضمين",
  hostFallbackExtension: "الإضافة تفتح الواجهة المستقلة",
  hostFallbackNone: "لا يوجد بديل مُهيّأ",
  hostMissing: "المدخل المفقود",
  hostMissingRealProfile:
    "ملف مضيف حقيقي لنظام مدرستك، مع ضبط MSOE_HOST_MANIFEST وسر الإطلاق في بيئة المضيف.",
  hostNoOrigins: "لا يوجد أصل مُدرج بعد.",
  hostReadOnly: "لا يظهر في هذه البطاقة أي سر أو رمز أو جهة اتصال ولي أمر.",
  hostLaunchRefused: "تم رفض تسجيل دخول المدرسة ({code}).",
  hostLaunchRefusedDetail:
    "لم يُفتح شيء. اطلب من مدير المدرسة إطلاق آلان مرة أخرى من نظام المدرسة.",
  hostClose: "إغلاق",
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

/**
 * One screen gate.
 *
 * `scopes` are the `domain:action` keys returned by `/api/v1/me`. `legacy` is
 * the flat permission the pre-RBAC contract returned: it is consulted ONLY
 * when the response has no `scopes` field, so an older backend keeps the
 * current navigation working without the frontend inventing a grant.
 * `anyApprove` opens a queue to anyone holding any domain's `:approve` key.
 */
export interface AccessRule {
  scopes?: string[];
  legacy?: string;
  anyApprove?: boolean;
}

/** The subset of MeResponse needed to decide access. */
export interface AccessSubject {
  scopes?: readonly string[] | null;
  permissions?: readonly string[] | null;
}

/** True when `/me` carried the RBAC contract (even with zero scopes). */
export function scopesKnown(
  subject: AccessSubject | null | undefined,
): subject is AccessSubject & { scopes: readonly string[] } {
  return Array.isArray(subject?.scopes);
}

// `approve` covers `propose` covers `read`; the non-standard actions in the
// plan (admin/configure/override/manage) are at least as strong as approve but
// stay inside their own domain, so `system:admin` never opens a student screen.
const ACTION_RANK: Record<string, number> = {
  read: 1,
  propose: 2,
  approve: 3,
  admin: 3,
  configure: 3,
  manage: 3,
  override: 3,
};

function splitScope(scope: string): [string, string] {
  const separator = scope.indexOf(":");
  if (separator < 0) return [scope, ""];
  return [scope.slice(0, separator), scope.slice(separator + 1)];
}

/**
 * Does a held scope satisfy a required `domain:action`?
 *
 * Matching is by domain plus an action rank, so `clinic:approve` satisfies
 * `clinic:read` while `clinic:read` never satisfies `clinic:approve`.
 */
export function hasScope(
  scopes: readonly string[] | null | undefined,
  required: string,
): boolean {
  if (!scopes?.length || !required) return false;
  if (!required.includes(":")) return scopes.includes(required);
  const [domain, action] = splitScope(required);
  const neededRank = ACTION_RANK[action];
  return scopes.some((held) => {
    const [heldDomain, heldAction] = splitScope(held);
    if (heldDomain !== domain) return false;
    if (heldAction === action) return true;
    const heldRank = ACTION_RANK[heldAction];
    return (
      neededRank !== undefined &&
      heldRank !== undefined &&
      heldRank >= neededRank
    );
  });
}

/** Apply one gate to the current `/me` shape. */
export function canAccess(
  subject: AccessSubject | null | undefined,
  rule?: AccessRule | null,
): boolean {
  if (!rule) return true;
  if (scopesKnown(subject)) {
    if (
      rule.anyApprove &&
      subject.scopes.some((scope) => splitScope(scope)[1] === "approve")
    ) {
      return true;
    }
    return (rule.scopes ?? []).some((required) => hasScope(subject.scopes, required));
  }
  return Boolean(rule.legacy && subject?.permissions?.includes(rule.legacy));
}

/** Anyone who may approve at least one proposal domain. */
export function canApproveAny(subject: AccessSubject | null | undefined): boolean {
  return canAccess(subject, { anyApprove: true, legacy: "approvals" });
}

/**
 * Re-staging creates a new proposal and never approves: a proposer or an
 * approver may do it. Front-office outbox readers alone may not.
 */
export function canRestage(subject: AccessSubject | null | undefined): boolean {
  if (scopesKnown(subject)) {
    return subject.scopes.some((scope) => {
      const action = splitScope(scope)[1];
      return action === "propose" || action === "approve";
    });
  }
  return Boolean(subject?.permissions?.includes("approvals"));
}

/**
 * The first screen this subject should land on.
 *
 * `policy:read` + `roster:read` identifies the principal (the only role the
 * plan gives policy read), so the dashboard stays a leadership home; everyone
 * else lands in the house their scopes open. Scopes-only: no role names.
 */
export function homePathFor(subject: AccessSubject | null | undefined): string | null {
  if (!scopesKnown(subject)) {
    const permissions = subject?.permissions ?? [];
    if (permissions.includes("dashboard")) return "/";
    if (permissions.includes("clinic")) return "/clinic";
    if (permissions.includes("approvals")) return "/attendance";
    if (permissions.includes("templates.manage")) return "/templates";
    if (permissions.includes("chat")) return "/chat";
    return null;
  }
  const scopes = subject.scopes;
  if (hasScope(scopes, "policy:read") && hasScope(scopes, "roster:read")) return "/";
  if (hasScope(scopes, "outbox:read")) return "/approvals";
  if (hasScope(scopes, "clinic:read")) return "/clinic";
  // A teacher holds attendance:propose for own classes but also grading:read,
  // so grading wins; the ops lead has attendance without grading and lands there.
  if (hasScope(scopes, "attendance:read") && !hasScope(scopes, "grading:read")) {
    return "/attendance";
  }
  if (hasScope(scopes, "grading:read")) return "/grading";
  if (hasScope(scopes, "cover:read")) return "/substitutes";
  if (hasScope(scopes, "family:read")) return "/compliance";
  if (hasScope(scopes, "system:read")) return "/connectors";
  if (hasScope(scopes, "audit:read")) return "/audit";
  // A role can hold a single narrow key (for example roster:read only). It
  // still gets a real home rather than a dead-end denial.
  for (const path of [
    "/compliance",
    "/graph",
    "/chat",
    "/plugin",
    "/artifacts",
    "/substitutes",
    "/templates",
  ]) {
    if (canAccess(subject, navAccess[path])) return path;
  }
  return null;
}

// The agent surfaces read school data the user can already read; they are not
// a separate invented permission. IT admin holds none of these domains, so the
// zero-student-content boundary holds.
const ASSISTANT_SCOPES = [
  "attendance:read",
  "cover:read",
  "family:read",
  "clinic:read",
  "grading:read",
  "roster:read",
  "policy:read",
  "outbox:read",
];

export const navAccess: Record<string, AccessRule> = {
  "/plugin": { scopes: ASSISTANT_SCOPES, legacy: "chat" },
  "/chat": { scopes: ASSISTANT_SCOPES, legacy: "chat" },
  "/operations": { scopes: ASSISTANT_SCOPES, legacy: "chat" },
  "/artifacts": { scopes: ASSISTANT_SCOPES, legacy: "chat" },
  // Leadership overview; policy read is the principal/head key per the plan.
  "/": { scopes: ["policy:read"], legacy: "dashboard" },
  "/attendance": { scopes: ["attendance:read"], legacy: "approvals" },
  "/register": { scopes: ["attendance:read"], legacy: "approvals" },
  "/clinic": { scopes: ["clinic:read"], legacy: "clinic" },
  "/compliance": {
    scopes: ["family:read", "policy:read"],
    legacy: "compliance",
  },
  "/grading": { scopes: ["grading:read"], legacy: "curriculum" },
  "/markbook": { scopes: ["grading:read"], legacy: "curriculum" },
  "/curriculum": {
    scopes: ["grading:read", "policy:read"],
    legacy: "curriculum",
  },
  "/substitutes": { scopes: ["cover:read"], legacy: "substitutes" },
  "/approvals": {
    scopes: ["outbox:read"],
    anyApprove: true,
    legacy: "approvals",
  },
  "/audit": { scopes: ["audit:read"], legacy: "audit" },
  "/graph": { scopes: ["roster:read", "policy:read"], legacy: "graph" },
  "/templates": { scopes: ["policy:read"], legacy: "templates.manage" },
  "/connectors": { scopes: ["connector:read"], legacy: "chat" },
};
