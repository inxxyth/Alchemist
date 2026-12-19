import { plainErrorMessage } from "../../api";
import {
  isMachineCodeHeadline,
  refusalHeadline,
  resolveLocale,
  type Locale,
} from "../../../i18n/i18n";
import type { WorkspaceCitation } from "./types";

type Pair = { en: string; ar: string };

const COPY: Record<string, Pair> = {
  eyebrow: { en: "Ask & Work", ar: "اسأل واعمل" },
  title: {
    en: "Ask questions or prepare work",
    ar: "اطرح أسئلة أو جهّز عملاً",
  },
  intro: {
    en: "Ask questions and research school records, or prepare tasks and drafts for a named person to review. Nothing is sent or changed without approval.",
    ar: "اطرح أسئلة وابحث في سجلات المدرسة، أو جهّز مهاماً ومسودات ليراجعها شخص محدد بالاسم. لا يُرسل شيء أو يُغيَّر دون موافقة.",
  },
  readOnlyBadge: {
    en: "Proposals only — approval stays with people",
    ar: "مقترحات فقط — الموافقة تبقى بيد الأشخاص",
  },
  signedInRole: { en: "Signed in as", ar: "مسجل الدخول باسم" },
  modeGroupLabel: { en: "Conversation mode", ar: "وضع المحادثة" },
  modeChat: { en: "Chat / Research", ar: "محادثة / بحث" },
  modeWork: { en: "Work", ar: "العمل" },
  modeChatHint: {
    en: "Read-only questions and research.",
    ar: "أسئلة وبحث للقراءة فقط.",
  },
  modeWorkHint: {
    en: "Prepare tasks and drafts for human review.",
    ar: "تجهيز المهام والمسودات لمراجعة بشرية.",
  },
  historyLabel: {
    en: "Projects and thread history",
    ar: "المشاريع وسجل المحادثات",
  },
  projectsHeading: { en: "Project spaces", ar: "مساحات المشاريع" },
  newThreadTitle: { en: "New thread title", ar: "عنوان المحادثة الجديدة" },
  newThreadTitlePlaceholder: {
    en: "Optional title",
    ar: "عنوان اختياري",
  },
  newThreadProject: { en: "Project (optional)", ar: "المشروع (اختياري)" },
  newThreadProjectPlaceholder: {
    en: "Project name or reference",
    ar: "اسم المشروع أو مرجعه",
  },
  newThreadButton: { en: "New thread", ar: "محادثة جديدة" },
  creatingThread: { en: "Starting thread…", ar: "جارٍ بدء المحادثة…" },
  projectUnfiled: { en: "No project", ar: "بدون مشروع" },
  projectThreadCount: { en: "threads", ar: "محادثات" },
  threadsLoading: {
    en: "Loading conversations…",
    ar: "جارٍ تحميل المحادثات…",
  },
  threadsEmpty: {
    en: "No conversations yet. Start a new thread to begin.",
    ar: "لا توجد محادثات بعد. ابدأ محادثة جديدة للبدء.",
  },
  threadHistoryEmptyForMode: {
    en: "No conversations in this mode yet.",
    ar: "لا توجد محادثات في هذا الوضع بعد.",
  },
  retry: { en: "Try again", ar: "المحاولة مرة أخرى" },
  threadLoading: {
    en: "Loading conversation…",
    ar: "جارٍ تحميل المحادثة…",
  },
  threadEmptyTitle: { en: "Start a conversation", ar: "ابدأ محادثة" },
  threadEmptyBody: {
    en: "Write a message below to start a new thread. Nothing is sent outside the school without a named person's approval.",
    ar: "اكتب رسالة أدناه لبدء محادثة جديدة. لا يُرسل شيء خارج المدرسة دون موافقة شخص محدد بالاسم.",
  },
  threadModeChat: { en: "Chat / Research", ar: "محادثة / بحث" },
  threadModeWork: { en: "Work", ar: "العمل" },
  authorYou: { en: "You", ar: "أنت" },
  authorAlan: { en: "Alan", ar: "آلان" },
  messagesLabel: { en: "Conversation messages", ar: "رسائل المحادثة" },
  noMessages: { en: "No messages yet.", ar: "لا توجد رسائل بعد." },
  toolTraceTitle: { en: "Work trace", ar: "سجل العمل" },
  toolTraceNone: { en: "No tool steps recorded.", ar: "لم تُسجَّل خطوات أدوات." },
  readOnlyApprovalTitle: {
    en: "Waiting for named approval",
    ar: "بانتظار موافقة شخص محدد",
  },
  readOnlyApprovalBody: {
    en: "This is read-only here. A named staff member must review it in the approvals inbox before anything is sent or changed.",
    ar: "هذا للقراءة فقط هنا. يجب أن يراجعه موظف محدد بالاسم في صندوق الموافقات قبل إرسال أو تغيير أي شيء.",
  },
  approvalReference: { en: "Reference", ar: "المرجع" },
  suggestionLabel: { en: "Suggested follow-up", ar: "متابعة مقترحة" },
  citationsLabel: {
    en: "Sources cited in this answer",
    ar: "المصادر المستشهد بها في هذه الإجابة",
  },
  citationFallback: {
    en: "A source is attached to this answer.",
    ar: "أُرفق مصدر بهذه الإجابة.",
  },
  detailGeneric: { en: "School source", ar: "مصدر المدرسة" },
  evidenceCount: { en: "Evidence items", ar: "عناصر الأدلة" },
  refusalMissing: { en: "What's missing", ar: "المطلوب" },
  refusalNextSteps: { en: "What you can try", ar: "ما يمكنك تجربته" },
  refusalDismiss: { en: "Dismiss", ar: "إغلاق" },
  composerLabel: { en: "Message Alan", ar: "راسل آلان" },
  composerPlaceholder: {
    en: "Ask a question or describe the work you need… Use @ to mention and / for commands.",
    ar: "اطرح سؤالاً أو صف العمل الذي تحتاجه… استخدم @ للإشارة و / للأوامر.",
  },
  sendButton: { en: "Send", ar: "إرسال" },
  sendingButton: { en: "Sending…", ar: "جارٍ الإرسال…" },
  stageWorkLabel: {
    en: "Stage an internal follow-up task only",
    ar: "تجهيز مهمة متابعة داخلية فقط",
  },
  stageWorkHint: {
    en: "Creates an internal task for a named person. Nothing is sent externally and no approval is executed.",
    ar: "يُنشئ مهمة داخلية لشخص محدد بالاسم. لا يُرسل شيء خارجياً ولا تُنفَّذ أي موافقة.",
  },
  composerHintBase: {
    en: "Mention people or teams with @; start with / for commands. Hints only prepare work for approval.",
    ar: "أشر إلى الأشخاص أو الفرق باستخدام @؛ وابدأ بـ / للأوامر. التلميحات تجهّز العمل للموافقة فقط.",
  },
  composerHintMention: {
    en: "Mention hint: @ helps route the follow-up to the right team. Nothing is sent automatically.",
    ar: "تلميح الإشارة: تساعد @ في توجيه المتابعة إلى الفريق المناسب. لا يُرسل شيء تلقائياً.",
  },
  composerHintSlash: {
    en: "Command hint: commands are suggestions that prepare work for review; they never send or execute anything.",
    ar: "تلميح الأوامر: الأوامر اقتراحات تجهّز العمل للمراجعة؛ ولا ترسل أو تنفّذ أي شيء.",
  },
  composerTooLong: {
    en: "That message is too long. Shorten it to 8,000 characters or fewer.",
    ar: "الرسالة طويلة جداً. اختصرها إلى 8,000 حرف أو أقل.",
  },
  emptyMessageError: {
    en: "Enter a message before sending.",
    ar: "أدخل رسالة قبل الإرسال.",
  },
  stagedNotice: {
    en: "An internal follow-up task was staged for a named person. No external message was sent; any external action still needs separate approval.",
    ar: "جُهّزت مهمة متابعة داخلية لشخص محدد بالاسم. لم تُرسل أي رسالة خارجية؛ وأي إجراء خارجي يحتاج موافقة منفصلة.",
  },
  uploadLabel: { en: "Attach a file for preview", ar: "أرفق ملفاً للمعاينة" },
  uploadHint: {
    en: "Accepted: PDF, JPEG, PNG or HEIC up to 10 MB.",
    ar: "المقبول: PDF أو JPEG أو PNG أو HEIC حتى 10 ميغابايت.",
  },
  uploadUnavailable: {
    en: "File upload isn't connected to school storage yet. Files stay on this device and nothing is sent.",
    ar: "رفع الملفات غير متصل بتخزين المدرسة بعد. تبقى الملفات على هذا الجهاز ولا يُرسل شيء.",
  },
  uploadPiiWarning: {
    en: "Files may contain student names, IDs or contact details. Remove or mask personal information before uploading.",
    ar: "قد تحتوي الملفات على أسماء طلاب أو أرقام هوية أو بيانات تواصل. أزل المعلومات الشخصية أو أخفِها قبل الرفع.",
  },
  uploadsLabel: { en: "File previews", ar: "معاينات الملفات" },
  uploadNoFiles: { en: "No files selected.", ar: "لم تُحدَّد ملفات." },
  uploadReady: {
    en: "Ready for review (not uploaded).",
    ar: "جاهز للمراجعة (لم يُرفع).",
  },
  uploadInvalidType: {
    en: "That file type isn't supported. Use PDF, JPEG, PNG or HEIC.",
    ar: "نوع الملف غير مدعوم. استخدم PDF أو JPEG أو PNG أو HEIC.",
  },
  uploadEmpty: {
    en: "That file is empty. Choose another file.",
    ar: "الملف فارغ. اختر ملفاً آخر.",
  },
  uploadTooLarge: {
    en: "That file is larger than 10 MB. Choose a smaller file.",
    ar: "حجم الملف أكبر من 10 ميغابايت. اختر ملفاً أصغر.",
  },
  uploadClear: { en: "Clear file previews", ar: "مسح معاينات الملفات" },
  uploadKindPdf: { en: "PDF document", ar: "مستند PDF" },
  uploadKindImage: { en: "Image", ar: "صورة" },
  uploadKindUnknown: { en: "File", ar: "ملف" },
  panelLabel: {
    en: "Outputs, sources and work",
    ar: "المخرجات والمصادر والعمل",
  },
  outputsTitle: { en: "Outputs and artifacts", ar: "المخرجات والملفات المُعدّة" },
  outputsEmpty: {
    en: "No outputs have been prepared in this thread yet.",
    ar: "لم تُعدّ أي مخرجات في هذه المحادثة بعد.",
  },
  sourcesTitle: { en: "Sources", ar: "المصادر" },
  sourcesEmpty: {
    en: "No sources are attached to this conversation yet.",
    ar: "لم تُرفق مصادر بهذه المحادثة بعد.",
  },
  evidenceRefs: { en: "Evidence references", ar: "مراجع الأدلة" },
  workTasksTitle: { en: "Work tasks", ar: "مهام العمل" },
  workTasksLoading: { en: "Loading work tasks…", ar: "جارٍ تحميل مهام العمل…" },
  workTasksEmpty: {
    en: "No work tasks yet. Add an internal task or ask for follow-up in Work mode.",
    ar: "لا توجد مهام عمل بعد. أضف مهمة داخلية أو اطلب متابعة في وضع العمل.",
  },
  workTaskTitleLabel: { en: "Internal task title", ar: "عنوان المهمة الداخلية" },
  workTaskNoteLabel: { en: "Note (optional)", ar: "ملاحظة (اختيارية)" },
  workTaskCreate: { en: "Add internal task", ar: "إضافة مهمة داخلية" },
  workTaskCreateHint: {
    en: "Internal only; a named person must pick it up. Nothing is sent or approved automatically.",
    ar: "داخلي فقط؛ يجب أن يتولاها شخص محدد بالاسم. لا يُرسل أو يُعتمد شيء تلقائياً.",
  },
  workTaskTitleRequired: {
    en: "Enter a title for the internal task.",
    ar: "أدخل عنواناً للمهمة الداخلية.",
  },
  taskOwnerYou: { en: "You", ar: "أنت" },
  taskOwnerAssigned: { en: "Assigned staff member", ar: "موظف مسؤول" },
  taskProgress: { en: "Progress", ar: "التقدم" },
  taskRecordedSteps: { en: "recorded steps", ar: "خطوات مسجلة" },
  taskLastStep: { en: "Last recorded step", ar: "آخر خطوة مسجلة" },
  taskNoSteps: { en: "No steps recorded yet.", ar: "لم تُسجَّل خطوات بعد." },
  handoffSummary: { en: "Hand off", ar: "تسليم المهمة" },
  handoffTo: { en: "New owner", ar: "المسؤول الجديد" },
  handoffToPlaceholder: {
    en: "Staff reference",
    ar: "مرجع الموظف",
  },
  handoffReason: { en: "Reason", ar: "السبب" },
  handoffReasonPlaceholder: {
    en: "Short reason for the handoff",
    ar: "سبب قصير لتسليم المهمة",
  },
  handoffButton: { en: "Hand off task", ar: "تسليم المهمة" },
  handoffHint: {
    en: "Handoff records an internal ownership change in the task log. It does not execute or send anything.",
    ar: "يسجّل التسليم تغييراً داخلياً للمسؤول في سجل المهمة. ولا ينفّذ أو يرسل أي شيء.",
  },
  handoffMissing: {
    en: "Enter a new owner and a short reason.",
    ar: "أدخل مسؤولاً جديداً وسبباً قصيراً.",
  },
  taskCreatedNotice: { en: "Internal task created.", ar: "أُنشئت المهمة الداخلية." },
  handoffDoneNotice: { en: "Task handed off.", ar: "سُلّمت المهمة." },
  statusOpen: { en: "Open", ar: "مفتوحة" },
  statusInProgress: { en: "In progress", ar: "قيد التنفيذ" },
  statusWaitingApproval: {
    en: "Waiting for approval",
    ar: "بانتظار الموافقة",
  },
  statusBlocked: { en: "Blocked", ar: "متوقفة" },
  statusDone: { en: "Done", ar: "منجزة" },
  statusCancelled: { en: "Cancelled", ar: "ملغاة" },
  statusRecorded: { en: "Status recorded", ar: "حالة مسجلة" },
  eventCreated: { en: "Task created", ar: "أُنشئت المهمة" },
  eventUpdated: { en: "Task updated", ar: "حُدّثت المهمة" },
  eventAssigned: { en: "Owner assigned", ar: "عُيّن مسؤول" },
  eventStarted: { en: "Work started", ar: "بدأ العمل" },
  eventBlocked: { en: "Marked blocked", ar: "وُسمت كمتوقفة" },
  eventHandoff: { en: "Handed off", ar: "سُلّمت" },
  eventDone: { en: "Completed", ar: "أُنجزت" },
  eventCancelled: { en: "Cancelled", ar: "أُلغيت" },
  eventRecorded: { en: "Recorded step", ar: "خطوة مسجلة" },
  kindPolicy: { en: "Policy", ar: "سياسة" },
  kindDataset: { en: "School records", ar: "سجلات المدرسة" },
  kindDocument: { en: "Document", ar: "مستند" },
  kindOutput: { en: "Prepared output", ar: "مخرج مُعدّ" },
  kindArtifact: { en: "Prepared artifact", ar: "ملف مُعدّ" },
  kindReport: { en: "Report", ar: "تقرير" },
  kindInvestigation: { en: "Investigation", ar: "تحقيق" },
  kindDraft: { en: "Draft", ar: "مسودة" },
  kindLetter: { en: "Letter", ar: "خطاب" },
  kindTask: { en: "Task", ar: "مهمة" },
  kindSource: { en: "Source", ar: "مصدر" },
  toolKindRead: { en: "Read", ar: "قراءة" },
  toolKindPropose: { en: "Proposed for approval", ar: "مقترح للموافقة" },
  toolKindStep: { en: "Recorded step", ar: "خطوة مسجلة" },
  toolNameWorkQueuePropose: {
    en: "Staged an internal task for a named person",
    ar: "تجهيز مهمة داخلية لشخص محدد بالاسم",
  },
  toolNameAttendanceSummary: {
    en: "Read the attendance summary",
    ar: "قراءة ملخص الحضور",
  },
  toolStepGeneric: { en: "Recorded step", ar: "خطوة مسجلة" },
  liveIdle: { en: "Live updates not connected", ar: "التحديثات المباشرة غير متصلة" },
  liveConnecting: {
    en: "Connecting to live updates…",
    ar: "جارٍ الاتصال بالتحديثات المباشرة…",
  },
  liveOpen: { en: "Live updates connected", ar: "التحديثات المباشرة متصلة" },
  liveSynced: { en: "Up to date", ar: "محدَّث" },
  liveReconnecting: {
    en: "Live updates interrupted; reconnecting…",
    ar: "انقطعت التحديثات المباشرة؛ جارٍ إعادة الاتصال…",
  },
  liveClosed: {
    en: "Live updates stopped. Reload the thread to reconnect.",
    ar: "توقفت التحديثات المباشرة. أعد تحميل المحادثة لإعادة الاتصال.",
  },
  liveStatusLabel: { en: "Live update status", ar: "حالة التحديثات المباشرة" },
  offlineSendError: {
    en: "You appear to be offline. Your message wasn't sent; check your connection and try again.",
    ar: "يبدو أنك غير متصل. لم تُرسل رسالتك؛ تحقق من اتصالك وحاول مرة أخرى.",
  },
  genericError: {
    en: "I can't complete that request right now; please review the details and try again.",
    ar: "لا أستطيع إكمال هذا الطلب الآن؛ يرجى مراجعة التفاصيل والمحاولة مرة أخرى.",
  },
  roleFallback: { en: "Staff member", ar: "موظف المدرسة" },
  createdOn: { en: "Created", ar: "أُنشئ" },
  updatedOn: { en: "Updated", ar: "حُدّث" },
  dateRecorded: { en: "Date recorded", ar: "تاريخ مسجل" },
  workModeOnly: {
    en: "Work tasks are available in Work mode.",
    ar: "مهام العمل متاحة في وضع العمل.",
  },
};

export function awT(key: string, locale?: string | null): string {
  const loc = resolveLocale(locale);
  const pair = COPY[key];
  if (!pair) return key;
  return loc === "ar" ? pair.ar : pair.en;
}

export function hasAwCopy(key: string): boolean {
  return key in COPY;
}

export function awCopyKeys(): string[] {
  return Object.keys(COPY);
}

export function isBareCode(value: string): boolean {
  const trimmed = value.trim();
  return (
    trimmed.length > 0 &&
    (isMachineCodeHeadline(trimmed) || /^[A-Z][A-Z0-9_]{2,}$/.test(trimmed))
  );
}

function ensurePlainText(
  text: string | null | undefined,
  locale: Locale,
  fallbackCode = "UNKNOWN_ERROR",
): string {
  const trimmed = (text ?? "").trim();
  if (!trimmed) return plainErrorMessage(fallbackCode, locale);
  if (isBareCode(trimmed)) {
    return refusalHeadline(trimmed, locale);
  }
  return trimmed;
}

export function plainMessageContent(content: string, locale: Locale): string {
  const trimmed = (content ?? "").trim();
  if (!trimmed) return "";
  if (isBareCode(trimmed)) return plainErrorMessage(trimmed, locale);
  return content;
}

export function plainErrorText(error: unknown, locale: Locale): string {
  const loc = resolveLocale(locale);
  if (error && typeof error === "object") {
    const record = error as {
      userMessage?: unknown;
      code?: unknown;
      message?: unknown;
    };
    if (typeof record.userMessage === "function") {
      try {
        const value = (record.userMessage as (l?: string) => unknown)(loc);
        if (typeof value === "string" && value.trim()) {
          return ensurePlainText(value, loc);
        }
      } catch {
        /* fall through to code/message handling */
      }
    }
    if (typeof record.code === "string" && record.code.trim()) {
      const fallback =
        typeof record.message === "string" ? record.message : undefined;
      return plainErrorMessage(record.code, loc, fallback);
    }
    if (typeof record.message === "string" && record.message.trim()) {
      return ensurePlainText(record.message, loc);
    }
  }
  return plainErrorMessage("UNKNOWN_ERROR", loc);
}

export function isOfflineError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const code = (error as { code?: unknown }).code;
  return code === "OFFLINE" || code === "NETWORK_ERROR";
}

export function sendFailureText(error: unknown, locale: Locale): string {
  if (isOfflineError(error)) return awT("offlineSendError", locale);
  return plainErrorText(error, locale);
}

export function formatWorkedFor(
  durationMs: number | null | undefined,
  locale: Locale,
): string | null {
  if (
    typeof durationMs !== "number" ||
    !Number.isFinite(durationMs) ||
    durationMs < 0
  ) {
    return null;
  }
  const loc = resolveLocale(locale);
  const seconds = durationMs / 1000;
  if (seconds < 60) {
    const value = seconds < 10 ? seconds.toFixed(1) : seconds.toFixed(0);
    return loc === "ar" ? `استغرق العمل ${value} ث` : `Worked for ${value}s`;
  }
  const minutes = Math.floor(seconds / 60);
  const rem = Math.round(seconds - minutes * 60);
  return loc === "ar"
    ? `استغرق العمل ${minutes} د ${rem} ث`
    : `Worked for ${minutes}m ${rem}s`;
}

export function formatWorkedSteps(count: number, locale: Locale): string {
  const loc = resolveLocale(locale);
  const safe = Number.isFinite(count) && count > 0 ? Math.round(count) : 0;
  if (loc === "ar") {
    return safe === 1
      ? "تمت خطوة واحدة"
      : `تمت ${safe} خطوات`;
  }
  return safe === 1
    ? "Worked through 1 step"
    : `Worked through ${safe} steps`;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function plainDateLabel(value: string | null | undefined): string {
  const trimmed = (value ?? "").trim();
  if (!trimmed) return "";
  const match = /^(\d{4}-\d{2}-\d{2})/.exec(trimmed);
  return match ? match[1] : "";
}

function safeDetail(value: string | null | undefined, locale: Locale): string {
  const trimmed = (value ?? "").trim();
  if (!trimmed) return "";
  if (isBareCode(trimmed)) return awT("detailGeneric", locale);
  return trimmed;
}

export interface CitationLabels {
  source: string;
  revision: string;
  effective: string;
  clause: string;
  document: string;
  snapshot: string;
  separator: string;
}

export function citationLabels(locale: Locale): CitationLabels {
  const loc = resolveLocale(locale);
  return loc === "ar"
    ? {
        source: "المصدر",
        revision: "المراجعة",
        effective: "تاريخ السريان",
        clause: "البند",
        document: "الوثيقة",
        snapshot: "النسخة",
        separator: " • ",
      }
    : {
        source: "Source",
        revision: "Revision",
        effective: "Effective",
        clause: "Clause",
        document: "Document",
        snapshot: "Snapshot",
        separator: " • ",
      };
}

export function formatCitationLine(
  citation: WorkspaceCitation,
  locale: Locale,
): string {
  const labels = citationLabels(locale);
  const parts: string[] = [];
  const source = safeDetail(citation.source, locale);
  if (source) parts.push(`${labels.source}: ${source}`);
  const revision = safeDetail(citation.revision, locale);
  if (revision) parts.push(`${labels.revision}: ${revision}`);
  const effective = plainDateLabel(citation.effective_date);
  if (effective) parts.push(`${labels.effective}: ${effective}`);
  const clause = safeDetail(citation.clause_id, locale);
  if (clause) parts.push(`${labels.clause}: ${clause}`);
  const documentId = safeDetail(citation.document_id, locale);
  if (documentId) parts.push(`${labels.document}: ${documentId}`);
  const snapshot = safeDetail(citation.snapshot_id, locale);
  if (snapshot) parts.push(`${labels.snapshot}: ${snapshot}`);
  if (parts.length === 0) return awT("citationFallback", locale);
  return parts.join(labels.separator);
}

export function plainTaskStatusLabel(
  status: string | null | undefined,
  locale: Locale,
): string {
  const key = (status ?? "").trim().toLowerCase();
  const map: Record<string, string> = {
    open: "statusOpen",
    in_progress: "statusInProgress",
    waiting_approval: "statusWaitingApproval",
    blocked: "statusBlocked",
    done: "statusDone",
    cancelled: "statusCancelled",
    canceled: "statusCancelled",
  };
  return awT(map[key] ?? "statusRecorded", locale);
}

export function plainTaskEventLabel(
  event: string | null | undefined,
  locale: Locale,
): string {
  const key = (event ?? "").trim().toLowerCase();
  const map: Record<string, string> = {
    created: "eventCreated",
    updated: "eventUpdated",
    assigned: "eventAssigned",
    started: "eventStarted",
    blocked: "eventBlocked",
    handoff: "eventHandoff",
    handed_off: "eventHandoff",
    done: "eventDone",
    completed: "eventDone",
    cancelled: "eventCancelled",
    canceled: "eventCancelled",
  };
  return awT(map[key] ?? "eventRecorded", locale);
}

export function plainSourceKindLabel(
  kind: string | null | undefined,
  locale: Locale,
): string {
  const key = (kind ?? "").trim().toLowerCase();
  const map: Record<string, string> = {
    policy: "kindPolicy",
    policy_pack: "kindPolicy",
    dataset: "kindDataset",
    data: "kindDataset",
    roster: "kindDataset",
    records: "kindDataset",
    document: "kindDocument",
    source: "kindSource",
  };
  return awT(map[key] ?? "kindSource", locale);
}

export function plainOutputKindLabel(
  kind: string | null | undefined,
  locale: Locale,
): string {
  const key = (kind ?? "").trim().toLowerCase();
  const map: Record<string, string> = {
    investigation: "kindInvestigation",
    report: "kindReport",
    draft: "kindDraft",
    letter: "kindLetter",
    artifact: "kindArtifact",
    document: "kindDocument",
    task: "kindTask",
  };
  return awT(map[key] ?? "kindOutput", locale);
}

export function plainToolKindLabel(
  kind: string | null | undefined,
  locale: Locale,
): string {
  const key = (kind ?? "").trim().toLowerCase();
  if (key === "read") return awT("toolKindRead", locale);
  if (key === "propose") return awT("toolKindPropose", locale);
  return awT("toolKindStep", locale);
}

export function plainToolName(
  name: string | null | undefined,
  locale: Locale,
): string {
  const key = (name ?? "").trim().toLowerCase();
  const map: Record<string, string> = {
    "work_queue.propose": "toolNameWorkQueuePropose",
    "work_queue.create": "toolNameWorkQueuePropose",
    "read_attendance_summary": "toolNameAttendanceSummary",
  };
  return awT(map[key] ?? "toolStepGeneric", locale);
}

export function taskOwnerLabel(
  ownerId: string | null | undefined,
  actorId: string,
  locale: Locale,
): string {
  if (ownerId && ownerId === actorId) return awT("taskOwnerYou", locale);
  return awT("taskOwnerAssigned", locale);
}

export function liveStateLabel(state: string, locale: Locale): string {
  switch (state) {
    case "open":
      return awT("liveOpen", locale);
    case "synced":
      return awT("liveSynced", locale);
    case "connecting":
      return awT("liveConnecting", locale);
    case "reconnecting":
      return awT("liveReconnecting", locale);
    case "closed":
      return awT("liveClosed", locale);
    default:
      return awT("liveIdle", locale);
  }
}
