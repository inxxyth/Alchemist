import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";

import { AnswerView } from "../../../answer/AnswerView";
import { InvestigationCanvas, RefusalNotice } from "../../../canvas/InvestigationCanvas";
import { plainModelName, plainText } from "../../../plain";
import { SkillCommandPanel } from "../../../skills/SkillCommandPanel";
import { SkillUsedBadge } from "../../../skills/SkillPalette";
import type {
  ClarifyOptions,
  InvestigationAiCatalog,
  InvestigationArtifact,
  InvestigationCapability,
  InvestigationOverride,
  InvestigationResultItem,
  PlannerAssessment,
  PlannerMetric,
  PlannerTopic,
  RefusalPayload,
  UniversalAnswer,
} from "../../../types";
import { plainErrorMessage, type FetchLike } from "../../api";
import type { Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "../../../enterprise.css";
import "./investigate.css";

export interface InvestigationRecord {
  record_id: string;
  artifact_id?: string;
  schema_version?: string;
  topic?: string;
  pattern?: string;
  title?: string;
  status?: string;
  created_at?: string;
  as_of?: string;
  comparator?: string;
  artifact: InvestigationArtifact;
  statistical_checks?: unknown[];
  replay_hash?: string;
  record_version?: number;
  follow_up_subscription?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface InvestigationCreateInput {
  topic: string;
  pattern?: string;
  scope?: Record<string, unknown>;
  comparator?: string;
  follow_up_days?: number;
  trigger_source?: string;
}

export interface InvestigationSectionOption {
  section_id: string;
  label: string;
}

export interface InvestigationTopicOption {
  id: string;
  required: string[];
  optional?: string[];
  available?: boolean;
  note?: string;
}

export interface InvestigationOptions {
  supported: boolean;
  topics: InvestigationTopicOption[];
  grades: string[];
  subjects_by_grade: Record<string, string[]>;
  sections_by_grade: Record<string, InvestigationSectionOption[]>;
}

export interface InvestigationExport {
  filename: string;
  contentType: string;
  text: string;
  format: "json" | "html";
}

export interface InvestigateSurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

interface Copy {
  heading: string;
  eyebrow: string;
  subtitle: string;
  loading: string;
  empty: string;
  emptyHint: string;
  newInvestigation: string;
  newInvestigationHint: string;
  recent: string;
  topic: string;
  pattern: string;
  create: string;
  open: string;
  exportJson: string;
  exportHtml: string;
  subscribe: string;
  subscribing: string;
  working: string;
  createdAt: string;
  patternLabel: string;
  comparator: string;
  replayHash: string;
  recordVersion: string;
  refusalTitle: string;
  missing: string;
  nextSteps: string;
  exportReady: string;
  subscribed: string;
  grade: string;
  subject: string;
  section: string;
  allGrades: string;
  allSections: string;
  chooseGrade: string;
  chooseSubject: string;
  noSubjects: string;
  unavailable: string;
  startHint: string;
  back: string;
  badgeEvidence: string;
  badgeReplay: string;
  topics: Record<string, string>;
  topicHints: Record<string, string>;
  patterns: Record<string, string>;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    heading: "Investigations",
    eyebrow: "Investigation Canvas",
    subtitle:
      "Ask a focused question, choose its scope, and Alan assembles a replayable case file from connected school records.",
    loading: "Loading investigations…",
    empty: "No investigations yet.",
    emptyHint: "Start a scoped question and the evidence will appear here when it is available.",
    newInvestigation: "New investigation",
    newInvestigationHint:
      "Pick a topic and scope. Alan only reports what the connected records support.",
    recent: "Recent case files",
    topic: "Topic",
    pattern: "Investigation pattern",
    create: "Start investigation",
    open: "Open investigation",
    exportJson: "Export JSON",
    exportHtml: "Export HTML",
    subscribe: "Follow up in 14 days",
    subscribing: "Saving follow-up…",
    working: "Loading investigation…",
    createdAt: "Created",
    patternLabel: "Pattern",
    comparator: "Comparator",
    replayHash: "Replay hash",
    recordVersion: "Version",
    refusalTitle: "I can't complete that yet",
    missing: "What is missing",
    nextSteps: "What you can try next",
    exportReady: "The export is ready.",
    subscribed: "Follow-up is scheduled.",
    grade: "Grade",
    subject: "Subject",
    section: "Section",
    allGrades: "All grades",
    allSections: "All sections",
    chooseGrade: "Choose a grade",
    chooseSubject: "Choose a subject",
    noSubjects: "No subjects are available for this grade.",
    unavailable: "unavailable",
    startHint: "Evidence, assumptions and caveats stay attached to every case file.",
    back: "Back to investigations",
    badgeEvidence: "Evidence-led",
    badgeReplay: "Replayable",
    topics: {
      attendance: "Attendance",
      assessment: "Assessment",
      clinic: "Clinic",
      finance: "Finance",
      admissions: "Admissions",
    },
    topicHints: {
      attendance: "Why attendance changed in a grade or section, compared with other grades.",
      assessment: "Why scores changed for a grade and subject, broken down by section.",
      clinic: "Clinic visits across the school, or filtered to one grade.",
      finance: "Overdue fees and collection pressure across the school, or one grade.",
      admissions: "Applicant funnel movement across connected admissions stages.",
    },
    patterns: {
      root_cause_case_file: "Root-cause case file",
      trend_change_point: "Trend / change point",
      driver_decomposition: "Driver decomposition",
      cohort_control: "Cohort / control comparison",
      exception_list: "Exception list",
      forecast: "Forecast",
      funnel: "Funnel",
    },
  },
  ar: {
    heading: "التحقيقات",
    eyebrow: "لوحة التحقيق",
    subtitle:
      "اطرح سؤالاً محدداً، واختر نطاقه، وسيجمع آلان ملفاً قابلاً للإعادة من سجلات المدرسة المتصلة.",
    loading: "جارٍ تحميل التحقيقات…",
    empty: "لا توجد تحقيقات بعد.",
    emptyHint: "ابدأ سؤالاً محدد النطاق وستظهر الأدلة هنا عندما تكون متاحة.",
    newInvestigation: "تحقيق جديد",
    newInvestigationHint:
      "اختر موضوعاً ونطاقاً. لا يعرض آلان إلا ما تدعمه السجلات المتصلة.",
    recent: "الملفات الأخيرة",
    topic: "الموضوع",
    pattern: "نمط التحقيق",
    create: "بدء التحقيق",
    open: "فتح التحقيق",
    exportJson: "تصدير JSON",
    exportHtml: "تصدير HTML",
    subscribe: "المتابعة بعد 14 يوماً",
    subscribing: "جارٍ حفظ المتابعة…",
    working: "جارٍ تحميل التحقيق…",
    createdAt: "أُنشئ",
    patternLabel: "النمط",
    comparator: "المقارن",
    replayHash: "بصمة الإعادة",
    recordVersion: "الإصدار",
    refusalTitle: "لا أستطيع إكمال ذلك بعد",
    missing: "ما هو ناقص",
    nextSteps: "ما يمكنك تجربته لاحقاً",
    exportReady: "التصدير جاهز.",
    subscribed: "تمت جدولة المتابعة.",
    grade: "الصف",
    subject: "المادة",
    section: "الشعبة",
    allGrades: "جميع الصفوف",
    allSections: "جميع الشعب",
    chooseGrade: "اختر صفاً",
    chooseSubject: "اختر مادة",
    noSubjects: "لا توجد مواد متاحة لهذا الصف.",
    unavailable: "غير متاح",
    startHint: "تبقى الأدلة والافتراضات والتحذيرات مرفقة بكل ملف.",
    back: "العودة إلى التحقيقات",
    badgeEvidence: "قائم على الأدلة",
    badgeReplay: "قابل للإعادة",
    topics: {
      attendance: "الحضور",
      assessment: "التقييم",
      clinic: "العيادة",
      finance: "المالية",
      admissions: "القبول",
    },
    topicHints: {
      attendance: "لماذا تغيّر الحضور في صف أو شعبة مقارنة بالصفوف الأخرى.",
      assessment: "لماذا تغيّرت الدرجات في صف ومادة، موزعة حسب الشعبة.",
      clinic: "زيارات العيادة على مستوى المدرسة أو لصف واحد.",
      finance: "الرسوم المتأخرة وضغط التحصيل على مستوى المدرسة أو لصف واحد.",
      admissions: "حركة المتقدمين عبر مراحل القبول المتصلة.",
    },
    patterns: {
      root_cause_case_file: "ملف الأسباب الجذرية",
      trend_change_point: "الاتجاه / نقطة التغير",
      driver_decomposition: "تفكيك العوامل",
      cohort_control: "مقارنة المجموعة والضابط",
      exception_list: "قائمة الاستثناءات",
      forecast: "التوقع",
      funnel: "المسار",
    },
  },
};

function copy(locale: Locale): Copy {
  return COPY[locale === "ar" ? "ar" : "en"];
}

interface AiCopy {
  title: string;
  subtitle: string;
  askLabel: string;
  placeholder: string;
  investigate: string;
  investigating: string;
  tryOne: string;
  refineScope: string;
  scopeApplied: string;
  scopeHint: string;
  anyTopic: string;
  topic: string;
  grade: string;
  anyGrade: string;
  subject: string;
  anySubject: string;
  section: string;
  allSections: string;
  clearScope: string;
  skillsShortcut: string;
  composerNote: string;
  planningTitle: string;
  planningHint: string;
  askNext: string;
  grounded: string;
  connectedInvestigations: string;
  scope: string;
  investigationN: string;
  couldNotAnswer: string;
  choicesNeeded: string;
  choiceNeeded: string;
  choices: string;
  clarifyHint: string;
  continueChoices: string;
  chosen: string;
  chosenCount: string;
  errorTitle: string;
  tryAgain: string;
  offlineTitle: string;
  offlineHint: string;
  noRecordsTitle: string;
  noRecordsHint: string;
  noAnswer: string;
  recordsDomain: string;
  recordsFacts: string;
  source: string;
  asOf: string;
  policyBasis: string;
  revision: string;
  effectiveDate: string;
  clause: string;
  officialPolicy: string;
  unavailableValue: string;
  weeksPeriod: string;
  fullTerm: string;
  compareWeeks: string;
}

const AI_COPY: Record<"en" | "ar", AiCopy> = {
  en: {
    title: "Ask anything about your school",
    subtitle:
      "Ask in plain English. Alan works out the right scope, reads the connected school records and explains what the evidence supports.",
    askLabel: "What do you want to investigate?",
    placeholder:
      "Ask about attendance, assessment, fees, staffing, clinic visits or policy… or type /skills",
    investigate: "Investigate",
    investigating: "Investigating…",
    tryOne: "Try one",
    refineScope: "Refine the scope",
    scopeApplied: "Choices applied",
    scopeHint: "Optional — Alan detects the scope from your question",
    anyTopic: "Any topic",
    topic: "Topic",
    grade: "Grade",
    anyGrade: "Any grade",
    subject: "Subject",
    anySubject: "Any subject",
    section: "Section",
    allSections: "All sections",
    clearScope: "Clear scope choices",
    skillsShortcut: "/skills",
    composerNote:
      "Type /skills to see approved skills, or ask about any connected records. Investigations are read-only and never contact anyone.",
    planningTitle: "Alan is planning the investigation",
    planningHint:
      "Reading your question, choosing the scope and checking the connected school records.",
    askNext: "Ask next",
    grounded: "Grounded in school records",
    connectedInvestigations: "connected investigations",
    scope: "Scope",
    investigationN: "Investigation",
    couldNotAnswer: "Could not answer",
    choicesNeeded: "choices needed",
    choiceNeeded: "choice needed",
    choices: "choices",
    clarifyHint:
      "Choose every answer below, then continue once. Alan will continue the investigation with all your choices together.",
    continueChoices: "Continue with these choices",
    chosen: "chosen",
    chosenCount: "chosen",
    errorTitle: "That investigation couldn't start",
    tryAgain: "Try again",
    offlineTitle: "External AI planning is switched off",
    offlineHint:
      "You can still run the scoped investigations below. Turn external AI on to ask free-form questions.",
    noRecordsTitle: "No connected school records",
    noRecordsHint:
      "Connect this school's records before asking Alan to investigate them.",
    noAnswer: "Alan did not return an answer for that question.",
    recordsDomain: "School records",
    recordsFacts: "Verified figures",
    source: "Source",
    asOf: "As of",
    policyBasis: "Official policy",
    revision: "Revision",
    effectiveDate: "Effective",
    clause: "Clause",
    officialPolicy: "Policy and regulation lookup",
    unavailableValue: "Not available",
    weeksPeriod: "Time period",
    fullTerm: "Use the full term",
    compareWeeks: "First weeks compared with the latest weeks",
  },
  ar: {
    title: "اسأل عن أي شيء في مدرستك",
    subtitle:
      "اطرح سؤالك بلغة واضحة، وسيحدد آلان النطاق المناسب ويقرأ سجلات المدرسة المتصلة ويشرح ما تدعمه الأدلة.",
    askLabel: "ما الذي تريد التحقيق فيه؟",
    placeholder:
      "اسأل عن الحضور أو التقييم أو الرسوم أو الموظفين أو العيادة أو السياسات… أو اكتب /skills",
    investigate: "تحقيق",
    investigating: "جارٍ التحقيق…",
    tryOne: "جرّب هذا",
    refineScope: "تضييق النطاق",
    scopeApplied: "تم تطبيق الاختيارات",
    scopeHint: "اختياري — يحدد آلان النطاق من سؤالك",
    anyTopic: "أي موضوع",
    topic: "الموضوع",
    grade: "الصف",
    anyGrade: "أي صف",
    subject: "المادة",
    anySubject: "أي مادة",
    section: "الشعبة",
    allSections: "جميع الشعب",
    clearScope: "مسح اختيارات النطاق",
    skillsShortcut: "/skills",
    composerNote:
      "اكتب /skills لعرض المهارات المعتمدة، أو اسأل عن أي سجلات متصلة. التحقيقات للقراءة فقط ولا تتواصل مع أي شخص.",
    planningTitle: "يخطط آلان للتحقيق",
    planningHint: "يقرأ سؤالك ويختار النطاق ويتحقق من سجلات المدرسة المتصلة.",
    askNext: "اسأل بعد ذلك",
    grounded: "مستند إلى سجلات المدرسة",
    connectedInvestigations: "تحقيقات مرتبطة",
    scope: "النطاق",
    investigationN: "تحقيق",
    couldNotAnswer: "تعذر الإجابة",
    choicesNeeded: "اختيارات مطلوبة",
    choiceNeeded: "اختيار مطلوب",
    choices: "اختيارات",
    clarifyHint:
      "اختر كل الإجابات أدناه ثم تابع مرة واحدة. سيكمل آلان التحقيق بجميع اختياراتك معاً.",
    continueChoices: "المتابعة بهذه الاختيارات",
    chosen: "مختار",
    chosenCount: "مختار",
    errorTitle: "تعذر بدء ذلك التحقيق",
    tryAgain: "أعد المحاولة",
    offlineTitle: "تخطيط الذكاء الاصطناعي الخارجي متوقف",
    offlineHint:
      "لا يزال بإمكانك تشغيل التحقيقات المحددة أدناه. فعّل الذكاء الاصطناعي الخارجي لطرح أسئلة حرة.",
    noRecordsTitle: "لا توجد سجلات مدرسية متصلة",
    noRecordsHint: "اربط سجلات هذه المدرسة قبل أن تطلب من آلان التحقيق فيها.",
    noAnswer: "لم يُرجع آلان إجابة عن ذلك السؤال.",
    recordsDomain: "سجلات المدرسة",
    recordsFacts: "أرقام موثقة",
    source: "المصدر",
    asOf: "حتى تاريخ",
    policyBasis: "سياسة رسمية",
    revision: "المراجعة",
    effectiveDate: "ساري من",
    clause: "البند",
    officialPolicy: "البحث في السياسات واللوائح",
    unavailableValue: "غير متاح",
    weeksPeriod: "الفترة الزمنية",
    fullTerm: "استخدام الفصل الدراسي كاملاً",
    compareWeeks: "مقارنة الأسابيع الأولى بأحدث الأسابيع",
  },
};

function aiCopy(locale: Locale): AiCopy {
  return AI_COPY[locale === "ar" ? "ar" : "en"];
}

export type ErrorCopy = Record<string, { en: string; ar: string }>;

const ERROR_COPY: ErrorCopy = {
  FEATURE_DISABLED: {
    en: "The Investigation Canvas is not enabled for this school yet. Ask an administrator to turn it on.",
    ar: "لوحة التحقيق غير مفعّلة لهذه المدرسة بعد. اطلب من المسؤول تفعيلها.",
  },
  AUTH_REQUIRED: {
    en: "Sign in to continue.",
    ar: "يرجى تسجيل الدخول للمتابعة.",
  },
  UNAUTHENTICATED: {
    en: "Sign in to continue.",
    ar: "يرجى تسجيل الدخول للمتابعة.",
  },
  FORBIDDEN: {
    en: "Your role does not allow opening that investigation.",
    ar: "دورك لا يسمح بفتح هذا التحقيق.",
  },
  ACL_DENIED: {
    en: "Your role does not allow opening that investigation.",
    ar: "دورك لا يسمح بفتح هذا التحقيق.",
  },
  TENANT_DENIED: {
    en: "That investigation belongs to a different school or group than your session.",
    ar: "هذا التحقيق يخص مدرسة أو مجموعة مختلفة عن جلستك.",
  },
  NOT_FOUND: {
    en: "That investigation was not found in this school.",
    ar: "لم يتم العثور على هذا التحقيق في هذه المدرسة.",
  },
  NO_EVIDENCE: {
    en: "I can't build this investigation because the evidence needed for it is not available yet.",
    ar: "لا أستطيع إنشاء هذا التحقيق لأن الأدلة اللازمة له غير متاحة بعد.",
  },
  INSUFFICIENT_DATA: {
    en: "I can't build this investigation because there is not enough current data in the selected scope.",
    ar: "لا أستطيع إنشاء هذا التحقيق لعدم وجود بيانات حالية كافية في النطاق المحدد.",
  },
  INVALID_REQUEST: {
    en: "The investigation request could not be processed as sent. Check the topic and scope and try again.",
    ar: "تعذرت معالجة طلب التحقيق كما أُرسل. تحقق من الموضوع والنطاق وحاول مرة أخرى.",
  },
  NOT_CONFIGURED: {
    en: "This workspace is not connected to school records yet, so an investigation cannot be run.",
    ar: "مساحة العمل هذه غير متصلة بسجلات المدرسة بعد، لذا لا يمكن تشغيل تحقيق.",
  },
  RATE_LIMITED: {
    en: "There are too many requests right now. Wait a moment and try again.",
    ar: "هناك طلبات كثيرة الآن. انتظر قليلاً وحاول مرة أخرى.",
  },
};

export function localizedInvestigateError(
  code: string | null | undefined,
  locale: Locale,
  fallback?: string | null,
): string {
  const normalized = (code ?? "").trim().toUpperCase();
  const entry = normalized ? ERROR_COPY[normalized] : undefined;
  if (entry) return locale === "ar" ? entry.ar : entry.en;
  if (fallback && fallback.trim()) {
    const cleaned = fallback.trim();
    if (!/^[A-Z][A-Z0-9_]+$/.test(cleaned)) return cleaned;
    return plainErrorMessage(normalized || "UNKNOWN_ERROR", locale, null);
  }
  return locale === "ar"
    ? "لا أستطيع إكمال طلب التحقيق الآن. يرجى المحاولة مرة أخرى."
    : "I can't complete that investigation request right now. Please try again.";
}

export class InvestigateApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly refusal: boolean;
  readonly missing?: string[];
  readonly nextSteps?: string[];
  readonly requestId?: string;

  constructor(
    code: string,
    status: number,
    refusal: boolean,
    extras?: {
      missing?: string[];
      nextSteps?: string[];
      requestId?: string;
    },
  ) {
    super(code);
    this.name = "InvestigateApiError";
    this.code = code;
    this.status = status;
    this.refusal = refusal;
    this.missing = extras?.missing;
    this.nextSteps = extras?.nextSteps;
    this.requestId = extras?.requestId;
  }

  userMessage(locale: Locale): string {
    return localizedInvestigateError(this.code, locale, null);
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function stringList(value: unknown): string[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const items = value.filter((item): item is string => typeof item === "string" && item.trim() !== "");
  return items.length ? items : undefined;
}

function normalizeRecord(raw: unknown): InvestigationRecord {
  const record = asRecord(raw);
  if (!record || typeof record.record_id !== "string" || !asRecord(record.artifact)) {
    throw new InvestigateApiError("INVALID_RESPONSE", 0, false);
  }
  return record as unknown as InvestigationRecord;
}

function normalizeOptions(raw: unknown): InvestigationOptions {
  const record = asRecord(raw);
  if (!record) throw new InvestigateApiError("INVALID_RESPONSE", 0, false);
  const grades = Array.isArray(record.grades)
    ? record.grades.filter((item): item is string => typeof item === "string")
    : [];
  const topicsRaw = Array.isArray(record.topics) ? record.topics : [];
  const topics: InvestigationTopicOption[] = topicsRaw
    .map((item): InvestigationTopicOption | null => {
      const topic = asRecord(item);
      if (!topic || typeof topic.id !== "string") return null;
      return {
        id: topic.id,
        required: stringList(topic.required) ?? [],
        optional: stringList(topic.optional) ?? [],
        available: topic.available !== false,
        note: typeof topic.note === "string" ? topic.note : "",
      };
    })
    .filter((item): item is InvestigationTopicOption => item !== null);
  const subjectsRaw = asRecord(record.subjects_by_grade) ?? {};
  const subjectsByGrade: Record<string, string[]> = {};
  for (const [grade, subjects] of Object.entries(subjectsRaw)) {
    subjectsByGrade[grade] = stringList(subjects) ?? [];
  }
  const sectionsRaw = asRecord(record.sections_by_grade) ?? {};
  const sectionsByGrade: Record<string, InvestigationSectionOption[]> = {};
  for (const [grade, sections] of Object.entries(sectionsRaw)) {
    if (!Array.isArray(sections)) continue;
    sectionsByGrade[grade] = sections
      .map((item): InvestigationSectionOption | null => {
        const section = asRecord(item);
        if (!section || typeof section.section_id !== "string") return null;
        return {
          section_id: section.section_id,
          label: typeof section.label === "string" ? section.label : section.section_id,
        };
      })
      .filter((item): item is InvestigationSectionOption => item !== null);
  }
  return {
    supported: record.supported !== false,
    topics,
    grades,
    subjects_by_grade: subjectsByGrade,
    sections_by_grade: sectionsByGrade,
  };
}

function normalizeAiCatalog(raw: unknown): InvestigationAiCatalog {
  const record = asRecord(raw);
  if (!record) throw new InvestigateApiError("INVALID_RESPONSE", 0, false);
  const grades = (stringList(record.grades) ?? []).slice();
  const subjectsRaw = asRecord(record.subjects_by_grade) ?? {};
  const subjectsByGrade: Record<string, string[]> = {};
  for (const [grade, subjects] of Object.entries(subjectsRaw)) {
    subjectsByGrade[grade] = stringList(subjects) ?? [];
  }
  const sectionsRaw = asRecord(record.sections_by_grade) ?? {};
  const sectionsByGrade: Record<string, string[]> = {};
  for (const [grade, sections] of Object.entries(sectionsRaw)) {
    if (!Array.isArray(sections)) continue;
    const labels: string[] = [];
    for (const item of sections) {
      if (typeof item === "string") labels.push(item);
      else {
        const section = asRecord(item);
        if (section && typeof section.label === "string") labels.push(section.label);
        else if (section && typeof section.section_id === "string") labels.push(section.section_id);
      }
    }
    sectionsByGrade[grade] = labels;
  }
  const topicsRaw = Array.isArray(record.topics) ? record.topics : [];
  const topics: PlannerTopic[] = topicsRaw
    .map((item): PlannerTopic | null => {
      const topic = asRecord(item);
      if (!topic || typeof topic.id !== "string") return null;
      const out: PlannerTopic = {
        id: topic.id,
        label: typeof topic.label === "string" ? topic.label : topic.id,
      };
      if (typeof topic.description === "string") out.description = topic.description;
      const required = stringList(topic.required);
      if (required) out.required = required;
      const optional = stringList(topic.optional);
      if (optional) out.optional = optional;
      return out;
    })
    .filter((item): item is PlannerTopic => item !== null);
  const capabilitiesRaw = Array.isArray(record.capabilities) ? record.capabilities : [];
  const capabilities: InvestigationCapability[] = capabilitiesRaw
    .map((item): InvestigationCapability | null => {
      const cap = asRecord(item);
      if (!cap || typeof cap.id !== "string") return null;
      const domains = stringList(cap.domains);
      return {
        id: cap.id,
        label: typeof cap.label === "string" ? cap.label : cap.id,
        description: typeof cap.description === "string" ? cap.description : "",
        mode: typeof cap.mode === "string" ? cap.mode : "records",
        available: cap.available !== false,
        ...(domains ? { domains } : {}),
      };
    })
    .filter((item): item is InvestigationCapability => item !== null);
  const assessmentsRaw = Array.isArray(record.assessments) ? record.assessments : [];
  const assessments: PlannerAssessment[] = assessmentsRaw
    .map((item): PlannerAssessment | null => {
      const assessment = asRecord(item);
      if (!assessment || typeof assessment.grade !== "string") return null;
      return {
        grade: assessment.grade,
        subject: typeof assessment.subject === "string" ? assessment.subject : "",
        unit: typeof assessment.unit === "string" ? assessment.unit : "",
        name: typeof assessment.name === "string" ? assessment.name : "",
        published: assessment.published === true,
      };
    })
    .filter((item): item is PlannerAssessment => item !== null);
  const metricsRaw = Array.isArray(record.metrics) ? record.metrics : [];
  const metrics: PlannerMetric[] = metricsRaw
    .map((item): PlannerMetric | null => {
      const metric = asRecord(item);
      if (!metric || typeof metric.id !== "string") return null;
      return {
        id: metric.id,
        title: typeof metric.title === "string" ? metric.title : metric.id,
        definition: typeof metric.definition === "string" ? metric.definition : "",
        unit: typeof metric.unit === "string" ? metric.unit : "",
      };
    })
    .filter((item): item is PlannerMetric => item !== null);
  const maxWeek =
    typeof record.max_week === "number" && Number.isFinite(record.max_week)
      ? record.max_week
      : 0;
  return {
    supported: record.supported === true,
    ai_enabled: record.ai_enabled === true,
    skills_enabled: record.skills_enabled === true,
    policy_available: record.policy_available === true,
    grades,
    sections_by_grade: sectionsByGrade,
    subjects_by_grade: subjectsByGrade,
    assessments,
    max_week: maxWeek,
    topics,
    metrics,
    examples: stringList(record.examples) ?? [],
    capabilities,
  };
}

function defaultReadCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) return null;
  for (const part of document.cookie.split(";")) {
    const idx = part.indexOf("=");
    if (idx < 0) continue;
    if (part.slice(0, idx).trim() === name) {
      const raw = part.slice(idx + 1).trim();
      try {
        return decodeURIComponent(raw);
      } catch {
        return raw;
      }
    }
  }
  return null;
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
}

function safeIdPart(value: string): string {
  const cleaned = value.replace(/[^A-Za-z0-9._-]/g, "_");
  return cleaned || "investigation";
}

function errorFromPayload(payload: unknown, status: number): InvestigateApiError {
  const root = asRecord(payload);
  const detail = asRecord(root?.detail);
  const source = detail ?? root ?? {};
  const codeValue = source.code ?? root?.code;
  const code =
    typeof codeValue === "string" && codeValue.trim()
      ? codeValue.trim().toUpperCase()
      : status === 401
        ? "AUTH_REQUIRED"
        : status === 403
          ? "FORBIDDEN"
          : status === 404
            ? "NOT_FOUND"
            : status === 429
              ? "RATE_LIMITED"
              : status === 422
                ? "NO_EVIDENCE"
                : "REQUEST_FAILED";
  const statusLabel = typeof root?.status === "string" ? root.status : "";
  const refusal = statusLabel === "refused" || status === 422;
  const missing = stringList(source.missing ?? root?.missing);
  const nextSteps = stringList(source.next_steps ?? root?.next_steps);
  const requestIdValue = source.request_id ?? root?.request_id;
  const requestId = typeof requestIdValue === "string" ? requestIdValue : undefined;
  return new InvestigateApiError(code, status, refusal, {
    ...(missing ? { missing } : {}),
    ...(nextSteps ? { nextSteps } : {}),
    ...(requestId ? { requestId } : {}),
  });
}

export interface InvestigationApi {
  listInvestigations(): Promise<InvestigationRecord[]>;
  getInvestigationOptions(): Promise<InvestigationOptions>;
  getInvestigationCatalog(): Promise<InvestigationAiCatalog>;
  runAiInvestigation(
    question: string,
    overrides?: InvestigationOverride,
  ): Promise<UniversalAnswer>;
  getInvestigation(recordId: string): Promise<InvestigationRecord>;
  createInvestigation(input: InvestigationCreateInput): Promise<InvestigationRecord>;
  subscribeInvestigation(recordId: string, followUpDays?: number): Promise<InvestigationRecord>;
  exportInvestigation(recordId: string, format?: "json" | "html"): Promise<InvestigationExport>;
}

export function createInvestigationApi(options: {
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
} = {}): InvestigationApi {
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const baseUrl = (options.baseUrl ?? "/api/enterprise/v1").replace(/\/+$/, "");
  const readCsrf = options.readCsrf ?? (() => defaultReadCookie("alan_csrf"));

  function headersFor(method: string, hasBody: boolean): Record<string, string> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (hasBody) headers["Content-Type"] = "application/json";
    if (method !== "GET") {
      const token = readCsrf();
      if (token) headers["X-CSRF-Token"] = token;
    }
    return headers;
  }

  async function readPayload(response: Response): Promise<unknown> {
    try {
      const text = await response.text();
      return text ? JSON.parse(text) : null;
    } catch {
      return null;
    }
  }

  async function requestJson<T>(
    path: string,
    method: "GET" | "POST",
    body?: unknown,
  ): Promise<T> {
    const url = `${baseUrl}${path}`;
    const init: RequestInit = {
      method,
      credentials: "include",
      headers: headersFor(method, body !== undefined),
    };
    if (body !== undefined) init.body = JSON.stringify(body);
    let response: Response;
    try {
      response = await fetchImpl(url, init);
    } catch {
      throw new InvestigateApiError("NETWORK_ERROR", 0, false);
    }
    const payload = await readPayload(response);
    if (!response.ok || asRecord(payload)?.status === "refused") {
      throw errorFromPayload(payload, response.status);
    }
    return payload as T;
  }

  async function exportFile(
    recordId: string,
    format: "json" | "html",
  ): Promise<InvestigationExport> {
    const fmt = format === "html" ? "html" : "json";
    const url = `${baseUrl}/investigations/${encodeURIComponent(recordId)}/export?format=${fmt}`;
    let response: Response;
    try {
      response = await fetchImpl(url, {
        method: "GET",
        credentials: "include",
        headers: { Accept: fmt === "html" ? "text/html" : "application/json" },
      });
    } catch {
      throw new InvestigateApiError("NETWORK_ERROR", 0, false);
    }
    const text = await response.text();
    if (!response.ok) {
      let payload: unknown = null;
      try {
        payload = text ? JSON.parse(text) : null;
      } catch {
        payload = null;
      }
      throw errorFromPayload(payload, response.status);
    }
    const contentType = response.headers.get("content-type") ?? `application/${fmt}`;
    return {
      filename: `investigation-${safeIdPart(recordId)}.${fmt}`,
      contentType,
      text,
      format: fmt,
    };
  }

  return {
    async listInvestigations(): Promise<InvestigationRecord[]> {
      const payload = await requestJson<unknown>("/investigations", "GET");
      const root = asRecord(payload);
      const rawList = Array.isArray(payload) ? payload : root?.investigations;
      if (!Array.isArray(rawList)) throw new InvestigateApiError("INVALID_RESPONSE", 0, false);
      return rawList.map(normalizeRecord);
    },
    async getInvestigationOptions(): Promise<InvestigationOptions> {
      const payload = await requestJson<unknown>("/investigations/options", "GET");
      return normalizeOptions(payload);
    },
    async getInvestigationCatalog(): Promise<InvestigationAiCatalog> {
      const payload = await requestJson<unknown>("/investigations/ai/catalog", "GET");
      return normalizeAiCatalog(payload);
    },
    async runAiInvestigation(
      question: string,
      overrides: InvestigationOverride = {},
    ): Promise<UniversalAnswer> {
      const payload = await requestJson<unknown>("/investigations/ai/run", "POST", {
        question,
        overrides,
      });
      const root = asRecord(payload);
      if (!root || typeof root.status !== "string") {
        throw new InvestigateApiError("INVALID_RESPONSE", 0, false);
      }
      return payload as UniversalAnswer;
    },
    async getInvestigation(recordId: string): Promise<InvestigationRecord> {
      const payload = await requestJson<unknown>(
        `/investigations/${encodeURIComponent(recordId)}`,
        "GET",
      );
      return normalizeRecord(payload);
    },
    async createInvestigation(input: InvestigationCreateInput): Promise<InvestigationRecord> {
      const payload = await requestJson<unknown>("/investigations", "POST", {
        topic: input.topic,
        pattern: input.pattern ?? "root_cause_case_file",
        scope: input.scope ?? {},
        comparator: input.comparator ?? "",
        follow_up_days: input.follow_up_days ?? 14,
        trigger_source: input.trigger_source ?? "human_question",
      });
      return normalizeRecord(payload);
    },
    async subscribeInvestigation(
      recordId: string,
      followUpDays = 14,
    ): Promise<InvestigationRecord> {
      const payload = await requestJson<unknown>(
        `/investigations/${encodeURIComponent(recordId)}/subscribe`,
        "POST",
        { follow_up_days: followUpDays },
      );
      return normalizeRecord(payload);
    },
    exportInvestigation(recordId: string, format: "json" | "html" = "json") {
      return exportFile(recordId, format);
    },
  };
}

function uniqueStrings(values: string[]): string[] {
  return [...new Set(values)];
}

function sectionsAvailableAi(
  catalog: InvestigationAiCatalog | null,
  grade?: string,
): string[] {
  if (!catalog) return [];
  if (grade && catalog.sections_by_grade[grade]) {
    return [...catalog.sections_by_grade[grade]];
  }
  return uniqueStrings(Object.values(catalog.sections_by_grade).flat());
}

function subjectsAvailableAi(
  catalog: InvestigationAiCatalog | null,
  grade?: string,
): string[] {
  if (!catalog) return [];
  if (grade && catalog.subjects_by_grade[grade]) {
    return [...catalog.subjects_by_grade[grade]];
  }
  return uniqueStrings(Object.values(catalog.subjects_by_grade).flat()).sort();
}

function withOverride(
  catalog: InvestigationAiCatalog | null,
  current: InvestigationOverride,
  key: keyof InvestigationOverride,
  value: string | undefined,
): InvestigationOverride {
  const next: InvestigationOverride = { ...current };
  const mutable = next as unknown as Record<string, unknown>;
  if (!value || value === "all") {
    delete mutable[key];
  } else {
    mutable[key] = value;
  }
  if (key === "topic" && next.topic === "attendance") {
    delete next.subject;
    delete next.assessment_unit;
  }
  if (key === "subject" && next.subject && !next.topic) {
    next.topic = "assessment";
  }
  if (key === "grade") {
    if (next.section_label) {
      const allowed = sectionsAvailableAi(catalog, next.grade);
      if (!allowed.includes(next.section_label)) delete next.section_label;
    }
    if (next.subject) {
      const allowed = subjectsAvailableAi(catalog, next.grade);
      if (!allowed.includes(next.subject)) delete next.subject;
    }
  }
  if (key === "section_label" && next.section_label && catalog) {
    for (const [grade, labels] of Object.entries(catalog.sections_by_grade)) {
      if (labels.includes(next.section_label)) {
        next.grade = grade;
        break;
      }
    }
  }
  return next;
}

const RECORD_FACT_LABELS: Record<string, string> = {
  active_students: "Active students",
  sections: "Sections",
  staff: "Staff",
  assessments_published: "Published assessments",
  clinic_visits: "Clinic visits",
  fee_invoices: "Fee invoices",
  fees_outstanding_aed: "Outstanding fees (AED)",
  outstanding_count: "Outstanding invoices",
  outstanding_aed: "Outstanding amount (AED)",
  overdue_count: "Overdue invoices",
  overdue_aed: "Overdue amount (AED)",
  currency: "Currency",
  by_status: "By status",
  by_category: "By category",
  finance_definition: "Overdue meaning",
  caveat: "Caveat",
  consents: "Consents",
  policy_note: "Policy note",
  sync_status: "Sync status",
  attendance_rate: "Attendance rate",
  absences: "Absences",
  chronic_absences: "Chronic absences",
  average_score: "Average score",
  entry_count: "Entry count",
  withdrawn: "Withdrawn",
  granted: "Granted",
  expired: "Expired",
  active: "Active",
  total: "Total",
  count: "Count",
  amount_aed: "Amount (AED)",
  source_system: "Source system",
  dataset: "Dataset",
  rows: "Rows",
  last_success_at: "Last successful sync",
};

function humanizeKey(key: string): string {
  if (RECORD_FACT_LABELS[key]) return RECORD_FACT_LABELS[key];
  const words = key.replace(/_/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

function FactValue({
  value,
  unavailable,
}: {
  value: unknown;
  unavailable: string;
}): ReactNode {
  if (value === null || value === undefined || value === "") return unavailable;
  if (typeof value === "number") {
    return Number.isInteger(value)
      ? value.toLocaleString("en-US")
      : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") return plainText(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return unavailable;
    return (
      <ul className="alan-investigate-ai-fact-list">
        {value.map((item, index) => (
          <li key={index}>
            <FactValue value={item} unavailable={unavailable} />
          </li>
        ))}
      </ul>
    );
  }
  const record = asRecord(value);
  if (record) {
    const entries = Object.entries(record);
    if (entries.length === 0) return unavailable;
    return (
      <dl className="alan-investigate-ai-fact-grid">
        {entries.map(([key, nested]) => (
          <div key={key} className="alan-investigate-ai-fact-row">
            <dt>{humanizeKey(key)}</dt>
            <dd>
              <FactValue value={nested} unavailable={unavailable} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return String(value);
}

export function RecordsResultCard({
  item,
  locale,
}: {
  item: InvestigationResultItem;
  locale: Locale;
}) {
  const c = copy(locale);
  const ac = aiCopy(locale);
  const data = asRecord(item.data) ?? {};
  const facts = asRecord(data.facts) ?? {};
  const source = typeof data.source === "string" ? plainText(data.source) : "";
  const asOf = typeof data.as_of === "string" ? data.as_of.slice(0, 10) : "";
  return (
    <article
      className="alan-investigate-ai-result is-records"
      data-result-kind="school_records"
    >
      <div className="alan-investigate-ai-result-head">
        <span className="alan-investigate-ai-result-label">{ac.recordsDomain}</span>
        <h3>{item.scope_summary || ac.recordsDomain}</h3>
      </div>
      <div className="alan-investigate-ai-result-body">
        {Object.keys(facts).length > 0 ? (
          <dl className="alan-investigate-ai-fact-grid is-top">
            {Object.entries(facts).map(([key, value]) => (
              <div key={key} className="alan-investigate-ai-fact-row">
                <dt>{humanizeKey(key)}</dt>
                <dd>
                  <FactValue value={value} unavailable={ac.unavailableValue} />
                </dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="alan-investigate-muted">{ac.unavailableValue}</p>
        )}
        {source || asOf ? (
          <p className="alan-investigate-ai-result-meta">
            {source ? (
              <span>
                {ac.source}: {source}
              </span>
            ) : null}
            {asOf ? (
              <span>
                {ac.asOf}: {asOf}
              </span>
            ) : null}
          </p>
        ) : null}
      </div>
      <span className="alan-investigate-sr-only">{c.badgeEvidence}</span>
    </article>
  );
}

export function PolicyResultCard({
  item,
  locale,
}: {
  item: InvestigationResultItem;
  locale: Locale;
}) {
  const ac = aiCopy(locale);
  const data = asRecord(item.data) ?? {};
  const citation = asRecord(data.citation) ?? {};
  const title =
    typeof data.title === "string" && data.title.trim()
      ? plainText(data.title)
      : item.scope_summary || ac.officialPolicy;
  const source = typeof data.source === "string" ? plainText(data.source) : "";
  const revision =
    typeof data.revision === "string" || typeof data.revision === "number"
      ? String(data.revision)
      : "";
  const effectiveDate =
    typeof data.effective_date === "string" ? data.effective_date : "";
  const clauseId = typeof data.clause_id === "string" ? data.clause_id : "";
  const heading = typeof data.heading === "string" ? plainText(data.heading) : "";
  const text =
    typeof data.text === "string"
      ? plainText(data.text)
      : typeof data.content === "string"
        ? plainText(data.content)
        : "";
  const clausesRaw = Array.isArray(data.clauses) ? data.clauses : [];
  const clauses = clausesRaw
    .map((entry) => {
      const clause = asRecord(entry);
      if (!clause) return null;
      const id = typeof clause.clause_id === "string" ? clause.clause_id : "";
      const clauseHeading =
        typeof clause.heading === "string" ? plainText(clause.heading) : "";
      const clauseText = typeof clause.text === "string" ? plainText(clause.text) : "";
      if (!id && !clauseHeading && !clauseText) return null;
      return { id, heading: clauseHeading, text: clauseText };
    })
    .filter((item): item is { id: string; heading: string; text: string } => item !== null);
  const caveat = typeof data.caveat === "string" ? plainText(data.caveat) : "";
  const citationSource =
    typeof citation.source === "string" ? plainText(citation.source) : "";
  const citationRevision =
    typeof citation.revision === "string" || typeof citation.revision === "number"
      ? String(citation.revision)
      : revision;
  const citationDate =
    typeof citation.effective_date === "string"
      ? citation.effective_date
      : effectiveDate;
  const citationClause =
    typeof citation.clause_id === "string" ? citation.clause_id : clauseId;
  return (
    <article
      className="alan-investigate-ai-result is-policy"
      data-result-kind="policy"
    >
      <div className="alan-investigate-ai-result-head">
        <span className="alan-investigate-ai-result-label">
          {ac.policyBasis}
        </span>
        <h3>{title}</h3>
      </div>
      <div className="alan-investigate-ai-result-body">
        <p className="alan-investigate-ai-result-meta">
          {source && !citationSource ? <span>{source}</span> : null}
          {citationSource ? <span>{citationSource}</span> : null}
          {citationRevision ? (
            <span>
              {ac.revision}: {citationRevision}
            </span>
          ) : null}
          {citationDate ? (
            <span>
              {ac.effectiveDate}: {citationDate}
            </span>
          ) : null}
          {citationClause ? (
            <span>
              {ac.clause}: {citationClause}
            </span>
          ) : null}
        </p>
        {heading ? <h4>{heading}</h4> : null}
        {text ? <p className="alan-investigate-ai-policy-text">{text}</p> : null}
        {clauses.length > 0 ? (
          <ul className="alan-investigate-ai-policy-clauses">
            {clauses.map((clause, index) => (
              <li key={`${clause.id}-${index}`}>
                <strong>
                  {clause.id ? `${ac.clause} ${clause.id}` : ac.clause}
                  {clause.heading ? ` · ${clause.heading}` : ""}
                </strong>
                {clause.text ? <p>{clause.text}</p> : null}
              </li>
            ))}
          </ul>
        ) : null}
        {caveat ? <p className="alan-investigate-ai-caveat">{caveat}</p> : null}
      </div>
    </article>
  );
}

function ClarifyChips({
  label,
  choices,
  selected,
  onPick,
  locale,
}: {
  label: string;
  choices: { value: string; label: string }[];
  selected?: string;
  onPick: (value: string) => void;
  locale: Locale;
}) {
  if (choices.length === 0) return null;
  const ac = aiCopy(locale);
  return (
    <div className="alan-investigate-ai-clarify-group">
      <span className="alan-investigate-ai-clarify-label">
        {label}
        {selected ? (
          <span className="alan-investigate-ai-chosen"> · {ac.chosen}</span>
        ) : null}
      </span>
      <div className="alan-investigate-ai-chips">
        {choices.map((choice) => (
          <button
            type="button"
            className={
              selected === choice.value
                ? "alan-investigate-ai-chip is-selected"
                : "alan-investigate-ai-chip"
            }
            key={choice.value}
            aria-pressed={selected === choice.value}
            onClick={() => onPick(choice.value)}
          >
            {choice.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function AiInvestigationSection({
  api,
  locale,
}: {
  api: InvestigationApi;
  locale: Locale;
}) {
  const ac = aiCopy(locale);
  const [catalog, setCatalog] = useState<InvestigationAiCatalog | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [overrides, setOverrides] = useState<InvestigationOverride>({});
  const [answer, setAnswer] = useState<UniversalAnswer | null>(null);
  const [clarifyChoices, setClarifyChoices] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openCanvases, setOpenCanvases] = useState<Record<number, boolean>>({});
  const requestSeq = useRef(0);

  useEffect(() => {
    let active = true;
    api
      .getInvestigationCatalog()
      .then((loaded) => {
        if (!active) return;
        setCatalog(loaded);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setCatalogError(
          err instanceof InvestigateApiError
            ? err.userMessage(locale)
            : "The AI investigation service isn't available right now. The scoped investigations below still work.",
        );
      });
    return () => {
      active = false;
    };
  }, [api, locale]);

  useEffect(
    () => () => {
      requestSeq.current += 1;
    },
    [],
  );

  function run(text: string, nextOverrides: InvestigationOverride) {
    const trimmed = text.trim();
    if (!trimmed) return;
    setQuestion(trimmed);
    setOverrides(nextOverrides);
    setLoading(true);
    setError(null);
    setAnswer(null);
    setClarifyChoices({});
    setOpenCanvases({});
    const seq = ++requestSeq.current;
    api
      .runAiInvestigation(trimmed, nextOverrides)
      .then((result) => {
        if (seq !== requestSeq.current) return;
        setAnswer(result);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) return;
        setLoading(false);
        setError(
          err instanceof InvestigateApiError
            ? err.userMessage(locale)
            : "Alan couldn't start that investigation just now. Please try again.",
        );
      });
  }

  function pickOverride(key: keyof InvestigationOverride, value: string | undefined) {
    setOverrides((current) => withOverride(catalog, current, key, value));
  }

  function toggleClarifyChoice(key: string, value: string) {
    setClarifyChoices((current) => {
      if (current[key] === value) {
        const next = { ...current };
        delete next[key];
        return next;
      }
      return { ...current, [key]: value };
    });
  }

  function applyClarifyChoices() {
    let next: InvestigationOverride = { ...overrides };
    for (const key of ["topic", "grade", "subject", "section_label"] as const) {
      const choice = clarifyChoices[key];
      if (choice) next = withOverride(catalog, next, key, choice);
    }
    const periodChoice = clarifyChoices.period;
    if (periodChoice === "full term") {
      delete next.baseline_weeks;
      delete next.current_weeks;
    } else if (periodChoice === "compare first weeks with latest weeks") {
      const maxWeek =
        catalog?.max_week ?? Math.max(...(answer?.options?.weeks ?? []), 4);
      if (maxWeek >= 4) {
        const half = Math.max(1, Math.floor(maxWeek / 2));
        const start = Math.max(1, maxWeek - 2);
        next = {
          ...next,
          baseline_weeks: [1, half],
          current_weeks: [start, maxWeek],
        };
      }
    }
    run(question, next);
  }

  const gradeOptions = catalog?.grades ?? [];
  const sections = sectionsAvailableAi(catalog, overrides.grade);
  const subjects = subjectsAvailableAi(catalog, overrides.grade);
  const hasOverrides = Object.keys(overrides).length > 0;
  const model = answer?.planner?.used_model ?? answer?.planner?.model;
  const skillCommand = answer?.skill_command ?? null;
  const nonInvokedSkill = Boolean(
    skillCommand && !skillCommand.invoked && skillCommand.kind !== "skill_invoked",
  );

  function renderClarify(data: UniversalAnswer): ReactNode {
    const options: ClarifyOptions = data.options ?? {};
    const needs = data.needs ?? [];
    const chosenGrade = clarifyChoices.grade ?? overrides.grade;
    const clarifySections =
      chosenGrade && options.sections_by_grade?.[chosenGrade]
        ? options.sections_by_grade[chosenGrade]
        : uniqueStrings(Object.values(options.sections_by_grade ?? {}).flat());
    const clarifySubjects =
      chosenGrade && options.subjects_by_grade?.[chosenGrade]
        ? options.subjects_by_grade[chosenGrade]
        : uniqueStrings(Object.values(options.subjects_by_grade ?? {}).flat()).sort();
    const topicChoices = (options.topics ?? catalog?.topics ?? []).map((topic) => ({
      value: topic.id,
      label: topic.label,
    }));
    const weeks = options.weeks ?? [];
    const maxWeek = weeks.length > 0 ? Math.max(...weeks) : 0;
    const requiredNeeds = needs.length > 0 ? needs : ["topic"];
    const answeredCount = requiredNeeds.filter((need) =>
      Boolean(clarifyChoices[need]),
    ).length;
    const allAnswered = requiredNeeds.every((need) =>
      Boolean(clarifyChoices[need]),
    );
    return (
      <section className="alan-investigate-ai-clarify" aria-live="polite">
        <div className="alan-investigate-ai-plan-head">
          <span className="alan-investigate-ai-label">Alan</span>
          <span className="alan-investigate-ai-chip is-static">
            {requiredNeeds.length}{" "}
            {requiredNeeds.length === 1 ? ac.choiceNeeded : ac.choicesNeeded}
          </span>
        </div>
        <h3>{data.message}</h3>
        <p className="alan-investigate-muted">{ac.clarifyHint}</p>
        <div className="alan-investigate-ai-clarify-groups">
          {requiredNeeds.includes("topic") ? (
            <ClarifyChips
              label={ac.topic}
              choices={topicChoices}
              selected={clarifyChoices.topic}
              onPick={(value) => toggleClarifyChoice("topic", value)}
              locale={locale}
            />
          ) : null}
          {requiredNeeds.includes("grade") ? (
            <ClarifyChips
              label={ac.grade}
              choices={(options.grades ?? gradeOptions).map((item) => ({
                value: item,
                label: `${ac.grade} ${item}`,
              }))}
              selected={clarifyChoices.grade}
              onPick={(value) => toggleClarifyChoice("grade", value)}
              locale={locale}
            />
          ) : null}
          {requiredNeeds.includes("subject") ? (
            <ClarifyChips
              label={ac.subject}
              choices={clarifySubjects.map((item) => ({ value: item, label: item }))}
              selected={clarifyChoices.subject}
              onPick={(value) => toggleClarifyChoice("subject", value)}
              locale={locale}
            />
          ) : null}
          {requiredNeeds.includes("section") ? (
            <ClarifyChips
              label={ac.section}
              choices={clarifySections.map((item) => ({
                value: item,
                label: `${ac.section} ${item}`,
              }))}
              selected={clarifyChoices.section_label}
              onPick={(value) => toggleClarifyChoice("section_label", value)}
              locale={locale}
            />
          ) : null}
          {requiredNeeds.includes("period") ? (
            <ClarifyChips
              label={ac.weeksPeriod}
              choices={[
                { value: "full term", label: ac.fullTerm },
                ...(maxWeek >= 4
                  ? [
                      {
                        value: "compare first weeks with latest weeks",
                        label: ac.compareWeeks,
                      },
                    ]
                  : []),
              ]}
              selected={clarifyChoices.period}
              onPick={(value) => toggleClarifyChoice("period", value)}
              locale={locale}
            />
          ) : null}
        </div>
        <div className="alan-investigate-ai-clarify-foot">
          <span className="alan-investigate-muted">
            {answeredCount} / {requiredNeeds.length} {ac.chosenCount}
          </span>
          <button
            type="button"
            className="alan-investigate-button is-primary"
            disabled={!allAnswered || loading}
            onClick={applyClarifyChoices}
          >
            {ac.continueChoices}
          </button>
        </div>
      </section>
    );
  }

  function renderFollowUps(followUps: string[]): ReactNode {
    if (followUps.length === 0) return null;
    return (
      <div className="alan-investigate-ai-followups">
        <span className="alan-investigate-ai-followups-label">{ac.askNext}</span>
        {followUps.map((followUp) => (
          <button
            type="button"
            className="alan-investigate-ai-chip"
            key={followUp}
            onClick={() => run(followUp, overrides)}
          >
            {followUp}
          </button>
        ))}
      </div>
    );
  }

  function renderResults(data: UniversalAnswer): ReactNode {
    const results = data.results ?? [];
    const artifactResults = results.filter(
      (result) => result.kind === "artifact" && result.artifact,
    );
    const firstArtifactIndex = results.findIndex(
      (result) => result.kind === "artifact" && Boolean(result.artifact),
    );
    const dataModel = data.planner?.used_model ?? data.planner?.model;
    return (
      <>
        <section className="alan-investigate-ai-plan">
          <div className="alan-investigate-ai-plan-head">
            <span className="alan-investigate-ai-label">Alan</span>
            {dataModel ? (
              <span
                className="alan-investigate-ai-chip is-static"
                data-planner-model={dataModel}
              >
                Planned with AI · {plainModelName(dataModel)}
              </span>
            ) : null}
            <span className="alan-investigate-ai-plan-scope">
              {artifactResults.length > 1
                ? `${artifactResults.length} ${ac.connectedInvestigations}`
                : ac.grounded}
            </span>
          </div>
          {data.interpretation ? (
            <p className="alan-investigate-ai-interpretation">
              {plainText(data.interpretation)}
            </p>
          ) : null}
          {(data.steps ?? []).length > 0 ? (
            <ol className="alan-investigate-ai-steps">
              {(data.steps ?? []).map((step, idx) => (
                <li key={`${step}-${idx}`}>{plainText(step)}</li>
              ))}
            </ol>
          ) : null}
        </section>
        <div className="alan-investigate-ai-results" aria-live="polite">
          {results.map((result, index) => {
            if (result.kind === "artifact" && result.artifact) {
              const isFirstArtifact = index === firstArtifactIndex;
              const canvasOpen = Boolean(openCanvases[index]);
              return (
                <article
                  className="alan-investigate-ai-result is-artifact"
                  key={`artifact-${index}`}
                  data-result-kind="artifact"
                >
                  <div className="alan-investigate-ai-result-scope">
                    <span className="alan-investigate-ai-result-label">
                      {results.length > 1
                        ? `${ac.investigationN} ${index + 1}`
                        : ac.scope}
                    </span>
                    <span>{result.scope_summary}</span>
                  </div>
                  <AnswerView
                    artifact={result.artifact}
                    createdAt={result.artifact.as_of}
                    steps={data.steps ?? []}
                    plannerMeta={data.planner}
                    followUps={isFirstArtifact ? data.follow_ups ?? [] : []}
                    onFollowUp={(followUp) => run(followUp, overrides)}
                    onOpenCanvas={() =>
                      setOpenCanvases((current) => ({
                        ...current,
                        [index]: !current[index],
                      }))
                    }
                    canvasOpen={canvasOpen}
                  />
                  {canvasOpen ? (
                    <div className="alan-investigate-ai-canvas">
                      <InvestigationCanvas artifact={result.artifact} />
                    </div>
                  ) : null}
                </article>
              );
            }
            if (result.kind === "refusal" && result.refusal) {
              return (
                <article
                  className="alan-investigate-ai-result is-refusal"
                  key={`refusal-${index}`}
                  data-result-kind="refusal"
                >
                  <div className="alan-investigate-ai-result-scope">
                    <span className="alan-investigate-ai-result-label">
                      {ac.couldNotAnswer}
                    </span>
                    <span>{result.scope_summary}</span>
                  </div>
                  <RefusalNotice refusal={result.refusal} />
                </article>
              );
            }
            if (result.kind === "school_records") {
              return <RecordsResultCard key={`records-${index}`} item={result} locale={locale} />;
            }
            if (result.kind === "policy") {
              return <PolicyResultCard key={`policy-${index}`} item={result} locale={locale} />;
            }
            return null;
          })}
        </div>
        {firstArtifactIndex === -1 ? renderFollowUps(data.follow_ups ?? []) : null}
      </>
    );
  }

  function renderAnswer(data: UniversalAnswer): ReactNode {
    return (
      <div className="alan-investigate-ai-answer">
        {skillCommand ? (
          skillCommand.invoked || skillCommand.kind === "skill_invoked" ? (
            <SkillUsedBadge name={skillCommand.skill?.name ?? "Approved skill"} />
          ) : (
            <SkillCommandPanel
              payload={skillCommand}
              mode="ask"
              onRunCommand={(command) => run(command, overrides)}
              disabled={loading}
            />
          )
        ) : null}
        {data.status === "clarify" ? renderClarify(data) : null}
        {data.status === "refusal" ? (
          <>
            {skillCommand && data.refusal ? (
              <RefusalNotice refusal={data.refusal} />
            ) : skillCommand ? null : (
              <div className="alan-investigate-ai-result is-refusal">
                {model && data.planner?.provider !== "skill_commands" ? (
                  <div className="alan-investigate-ai-plan-head">
                    <span className="alan-investigate-ai-label">Alan</span>
                    <span
                      className="alan-investigate-ai-chip is-static"
                      data-planner-model={model}
                    >
                      Planned with AI · {plainModelName(model)}
                    </span>
                  </div>
                ) : null}
                <RefusalNotice
                  refusal={
                    data.refusal ?? {
                      code: "NO_EVIDENCE",
                      message: data.message || ac.noAnswer,
                    }
                  }
                />
              </div>
            )}
            {renderFollowUps(data.follow_ups ?? [])}
          </>
        ) : null}
        {data.status === "artifact" || data.status === "mixed"
          ? nonInvokedSkill
            ? null
            : renderResults(data)
          : null}
        {data.status !== "artifact" &&
        data.status !== "mixed" &&
        data.status !== "refusal" &&
        data.status !== "clarify"
          ? renderFollowUps(data.follow_ups ?? [])
          : null}
      </div>
    );
  }

  return (
    <section
      className="alan-investigate-ai"
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
      aria-label={ac.title}
      data-ai-supported={catalog ? (catalog.supported ? "true" : "false") : undefined}
      data-ai-enabled={catalog ? (catalog.ai_enabled ? "true" : "false") : undefined}
    >
      <div className="alan-investigate-ai-intro">
        <div>
          <p className="alan-investigate-eyebrow">Investigate with AI</p>
          <h2>{ac.title}</h2>
          <p className="alan-investigate-muted">{ac.subtitle}</p>
        </div>
      </div>
      {catalog && !catalog.supported ? (
        <div className="alan-investigate-ai-notice is-warning" role="status">
          <strong>{ac.noRecordsTitle}</strong>
          <span>{ac.noRecordsHint}</span>
        </div>
      ) : null}
      {catalog && !catalog.ai_enabled ? (
        <div className="alan-investigate-ai-notice" role="status">
          <strong>{ac.offlineTitle}</strong>
          <span>{ac.offlineHint}</span>
        </div>
      ) : null}
      <form
        className="alan-investigate-ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          run(question, overrides);
        }}
      >
        <label className="alan-investigate-sr-only" htmlFor="alan-investigate-ai-question">
          {ac.askLabel}
        </label>
        <div className="alan-investigate-ai-input-wrap">
          <span className="alan-investigate-ai-spark" aria-hidden="true">
            ✦
          </span>
          <input
            id="alan-investigate-ai-question"
            className="alan-investigate-ai-input"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder={
              catalog?.examples?.[0]
                ? `Try: ${catalog.examples[0]}`
                : ac.placeholder
            }
            disabled={loading}
            autoComplete="off"
          />
          <button
            type="submit"
            className="alan-investigate-button is-primary"
            disabled={!question.trim() || loading}
          >
            {loading ? ac.investigating : ac.investigate}
          </button>
        </div>
      </form>
      {catalog && catalog.examples.length > 0 ? (
        <div className="alan-investigate-ai-examples">
          <span className="alan-investigate-ai-examples-label">{ac.tryOne}</span>
          <div className="alan-investigate-ai-chips">
            {catalog.examples.map((example) => (
              <button
                type="button"
                className="alan-investigate-ai-chip"
                key={example}
                disabled={loading}
                onClick={() => run(example, overrides)}
              >
                {example}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <div className="alan-investigate-ai-tools">
        <button
          type="button"
          className="alan-investigate-ai-skill-btn"
          disabled={loading}
          onClick={() => run("/skills", overrides)}
        >
          {ac.skillsShortcut}
        </button>
        <span className="alan-investigate-muted">{ac.composerNote}</span>
      </div>
      {catalogError ? (
        <div className="alan-investigate-ai-notice is-warning" role="status">
          {catalogError}
        </div>
      ) : null}
      <details className="alan-investigate-ai-scope">
        <summary>
          {ac.refineScope}
          {hasOverrides ? (
            <span className="alan-investigate-ai-scope-active">{ac.scopeApplied}</span>
          ) : (
            <span className="alan-investigate-ai-scope-hint">{ac.scopeHint}</span>
          )}
        </summary>
        <div className="alan-investigate-ai-scope-body">
          <div className="alan-investigate-ai-scope-row">
            <span className="alan-investigate-ai-scope-label">{ac.topic}</span>
            <div className="alan-investigate-ai-chips">
              <button
                type="button"
                className={
                  !overrides.topic
                    ? "alan-investigate-ai-chip is-selected"
                    : "alan-investigate-ai-chip"
                }
                onClick={() => pickOverride("topic", undefined)}
              >
                {ac.anyTopic}
              </button>
              {[
                { value: "attendance", label: "Attendance" },
                { value: "assessment", label: "Assessment" },
              ].map((topic) => (
                <button
                  type="button"
                  key={topic.value}
                  className={
                    overrides.topic === topic.value
                      ? "alan-investigate-ai-chip is-selected"
                      : "alan-investigate-ai-chip"
                  }
                  onClick={() => pickOverride("topic", topic.value)}
                >
                  {topic.label}
                </button>
              ))}
            </div>
          </div>
          {gradeOptions.length > 0 ? (
            <div className="alan-investigate-ai-scope-row">
              <span className="alan-investigate-ai-scope-label">{ac.grade}</span>
              <div className="alan-investigate-ai-chips">
                <button
                  type="button"
                  className={
                    !overrides.grade
                      ? "alan-investigate-ai-chip is-selected"
                      : "alan-investigate-ai-chip"
                  }
                  onClick={() => pickOverride("grade", undefined)}
                >
                  {ac.anyGrade}
                </button>
                {gradeOptions.map((grade) => (
                  <button
                    type="button"
                    key={grade}
                    className={
                      overrides.grade === grade
                        ? "alan-investigate-ai-chip is-selected"
                        : "alan-investigate-ai-chip"
                    }
                    onClick={() => pickOverride("grade", grade)}
                  >
                    {ac.grade} {grade}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {overrides.topic !== "attendance" && subjects.length > 0 ? (
            <div className="alan-investigate-ai-scope-row">
              <span className="alan-investigate-ai-scope-label">{ac.subject}</span>
              <div className="alan-investigate-ai-chips">
                <button
                  type="button"
                  className={
                    !overrides.subject
                      ? "alan-investigate-ai-chip is-selected"
                      : "alan-investigate-ai-chip"
                  }
                  onClick={() => pickOverride("subject", undefined)}
                >
                  {ac.anySubject}
                </button>
                {subjects.map((subject) => (
                  <button
                    type="button"
                    key={subject}
                    className={
                      overrides.subject === subject
                        ? "alan-investigate-ai-chip is-selected"
                        : "alan-investigate-ai-chip"
                    }
                    onClick={() => pickOverride("subject", subject)}
                  >
                    {subject}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {sections.length > 0 ? (
            <div className="alan-investigate-ai-scope-row">
              <span className="alan-investigate-ai-scope-label">{ac.section}</span>
              <div className="alan-investigate-ai-chips">
                <button
                  type="button"
                  className={
                    !overrides.section_label
                      ? "alan-investigate-ai-chip is-selected"
                      : "alan-investigate-ai-chip"
                  }
                  onClick={() => pickOverride("section_label", undefined)}
                >
                  {ac.allSections}
                </button>
                {sections.map((section) => (
                  <button
                    type="button"
                    key={section}
                    className={
                      overrides.section_label === section
                        ? "alan-investigate-ai-chip is-selected"
                        : "alan-investigate-ai-chip"
                    }
                    onClick={() => pickOverride("section_label", section)}
                  >
                    {ac.section} {section}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {hasOverrides ? (
            <button
              type="button"
              className="alan-investigate-ai-clear"
              onClick={() => setOverrides({})}
            >
              {ac.clearScope}
            </button>
          ) : null}
        </div>
      </details>

      {loading ? (
        <div className="alan-investigate-ai-loading" role="status" aria-busy="true">
          <span className="alan-investigate-spinner" aria-hidden="true" />
          <div>
            <strong>{ac.planningTitle}</strong>
            <p className="alan-investigate-muted">{ac.planningHint}</p>
          </div>
        </div>
      ) : null}

      {error && !loading ? (
        <div className="alan-investigate-ai-error" role="alert">
          <h3>{ac.errorTitle}</h3>
          <p>{error}</p>
          <button
            type="button"
            className="alan-investigate-button"
            onClick={() => run(question, overrides)}
          >
            {ac.tryAgain}
          </button>
        </div>
      ) : null}

      {answer && !loading ? renderAnswer(answer) : null}

      {!answer && !loading && !error && catalog && catalog.capabilities.length > 0 ? (
        <div className="alan-investigate-ai-capabilities" aria-label={ac.title}>
          {catalog.capabilities.map((capability) => (
            <article
              className={
                capability.available
                  ? "alan-investigate-ai-capability"
                  : "alan-investigate-ai-capability is-unavailable"
              }
              key={capability.id}
              data-capability-id={capability.id}
            >
              <strong>{capability.label}</strong>
              <p>{capability.description}</p>
            </article>
          ))}
        </div>
      ) : null}
    </section>
  );
}

export function InvestigationRefusal({
  code,
  message,
  missing,
  nextSteps,
  locale = "en",
}: {
  code: string;
  message?: string;
  missing?: string[];
  nextSteps?: string[];
  locale?: Locale;
}) {
  const c = copy(locale);
  const text = localizedInvestigateError(code, locale, message ?? null);
  return (
    <section
      className="alan-investigate-refusal"
      role="status"
      data-refusal-code={code}
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
      data-refusal-code-mode="trace"
    >
      <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
      <h2>{c.refusalTitle}</h2>
      <p>{text}</p>
      {missing && missing.length > 0 ? (
        <div>
          <h3>{c.missing}</h3>
          <ul>
            {missing.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {nextSteps && nextSteps.length > 0 ? (
        <div>
          <h3>{c.nextSteps}</h3>
          <ul>
            {nextSteps.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

export function InvestigationList({
  records,
  locale,
  onOpen,
  onCreate,
  loading,
  busy = false,
  error,
  refusal,
  options,
  aiPanel,
}: {
  records: InvestigationRecord[];
  locale: Locale;
  onOpen: (recordId: string) => void;
  onCreate: (input: InvestigationCreateInput) => void;
  loading: boolean;
  busy?: boolean;
  error?: InvestigateApiError | null;
  refusal?: RefusalPayload | null;
  options?: InvestigationOptions | null;
  aiPanel?: ReactNode;
}) {
  const c = copy(locale);
  const [topic, setTopic] = useState("attendance");
  const [pattern, setPattern] = useState("root_cause_case_file");
  const [gradeChoice, setGradeChoice] = useState("");
  const [subject, setSubject] = useState("");
  const [sectionId, setSectionId] = useState("");

  const topicOptions: InvestigationTopicOption[] = options?.topics?.length
    ? options.topics
    : Object.keys(c.topics).map((id) => ({
        id,
        required:
          id === "assessment" ? ["grade", "subject"] : id === "attendance" ? ["grade"] : [],
        available: true,
      }));
  const activeTopic = topicOptions.find((item) => item.id === topic) ?? topicOptions[0];
  const activeId = activeTopic?.id ?? "attendance";
  const requiresGrade = activeId === "attendance" || activeId === "assessment";
  const requiresSubject = activeId === "assessment";
  const optionalGrade = activeId === "clinic" || activeId === "finance";
  const grades = options?.grades ?? [];
  const effectiveGrade = requiresGrade
    ? gradeChoice || grades[0] || ""
    : optionalGrade
      ? gradeChoice
      : "";
  const subjects = effectiveGrade
    ? options?.subjects_by_grade?.[effectiveGrade] ?? []
    : [];
  const effectiveSubject = requiresSubject
    ? subjects.includes(subject)
      ? subject
      : subjects[0] ?? ""
    : "";
  const sectionOptions = effectiveGrade
    ? options?.sections_by_grade?.[effectiveGrade] ?? []
    : [];
  const effectiveSection = sectionOptions.some((item) => item.section_id === sectionId)
    ? sectionId
    : "";
  const topicAvailable = activeTopic?.available !== false;
  const canSubmit =
    !busy &&
    topicAvailable &&
    (!requiresGrade || Boolean(effectiveGrade)) &&
    (!requiresSubject || Boolean(effectiveSubject));

  function handleTopicChange(next: string) {
    setTopic(next);
    setGradeChoice("");
    setSubject("");
    setSectionId("");
  }

  function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit) return;
    const scope: Record<string, unknown> = {};
    if (activeId === "attendance" || activeId === "assessment") {
      scope.grade = effectiveGrade;
      if (effectiveSection) scope.section_id = effectiveSection;
    } else if (activeId === "clinic" || activeId === "finance") {
      if (effectiveGrade) scope.grade = effectiveGrade;
    }
    if (requiresSubject && effectiveSubject) scope.subject = effectiveSubject;
    onCreate({ topic: activeId, pattern, scope });
  }

  return (
    <section
      className="alan-investigate-list"
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
    >
      <header className="alan-investigate-header">
        <div className="alan-investigate-header-mark" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <div className="alan-investigate-header-copy">
          <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
          <h1>{c.heading}</h1>
          <p className="alan-investigate-subtitle">{c.subtitle}</p>
        </div>
        <div className="alan-investigate-header-badges" aria-hidden="true">
          <span className="alan-investigate-badge">{c.badgeEvidence}</span>
          <span className="alan-investigate-badge is-soft">{c.badgeReplay}</span>
        </div>
      </header>
      {refusal ? (
        <InvestigationRefusal
          code={refusal.code}
          message={refusal.message}
          missing={refusal.missing}
          nextSteps={refusal.next_steps}
          locale={locale}
        />
      ) : null}
      {error ? (
        <InvestigationRefusal
          code={error.code}
          message={error.userMessage(locale)}
          missing={error.missing}
          nextSteps={error.nextSteps}
          locale={locale}
        />
      ) : null}
      {aiPanel}
      <div className="alan-investigate-body">
        <div className="alan-investigate-records-panel">
          <div className="alan-investigate-section-head">
            <div>
              <p className="alan-investigate-eyebrow">{c.recent}</p>
              <h2>{c.heading}</h2>
            </div>
            <span className="alan-investigate-count">{records.length}</span>
          </div>
          {loading ? (
            <p className="alan-investigate-loading" data-state="loading" role="status">
              <span className="alan-investigate-spinner" aria-hidden="true" />
              {c.loading}
            </p>
          ) : null}
          {!loading ? (
            records.length === 0 ? (
              <div className="alan-investigate-empty" data-state="empty">
                <div className="alan-investigate-empty-mark" aria-hidden="true">
                  ⌕
                </div>
                <p>{c.empty}</p>
                <p className="alan-investigate-muted">{c.emptyHint}</p>
              </div>
            ) : (
              <ul className="alan-investigate-records">
                {records.map((record) => (
                  <li key={record.record_id} data-record-id={record.record_id}>
                    <div className="alan-investigate-record-main">
                      <div className="alan-investigate-record-chips">
                        <span className="alan-investigate-chip is-topic">
                          {c.topics[record.topic ?? ""] ?? record.topic ?? "—"}
                        </span>
                        <span className="alan-investigate-chip">
                          {c.patterns[record.pattern ?? ""] ?? record.pattern ?? "—"}
                        </span>
                      </div>
                      <h2>{record.title ?? record.topic ?? record.record_id}</h2>
                      <p className="alan-investigate-meta-line">
                        {c.createdAt}: {record.created_at ? record.created_at.slice(0, 10) : "—"}
                        <span aria-hidden="true"> · </span>
                        {c.replayHash}: <code>{record.replay_hash?.slice(0, 12) ?? "—"}</code>
                      </p>
                    </div>
                    <button
                      type="button"
                      className="alan-investigate-button is-primary"
                      data-action="open"
                      data-record-id={record.record_id}
                      onClick={() => onOpen(record.record_id)}
                    >
                      {c.open}
                      <span aria-hidden="true"> →</span>
                    </button>
                  </li>
                ))}
              </ul>
            )
          ) : null}
        </div>
        <form
          className="alan-investigate-create"
          onSubmit={handleCreate}
          aria-label={c.newInvestigation}
        >
          <div className="alan-investigate-create-head">
            <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
            <h2>{c.newInvestigation}</h2>
            <p className="alan-investigate-muted">{c.newInvestigationHint}</p>
          </div>
          <div className="alan-investigate-fields">
            <label className="alan-investigate-field">
              <span>{c.topic}</span>
              <select
                name="topic"
                value={activeId}
                onChange={(event) => handleTopicChange(event.target.value)}
              >
                {topicOptions.map((item) => (
                  <option
                    key={item.id}
                    value={item.id}
                    disabled={item.available === false}
                    title={item.note || undefined}
                  >
                    {c.topics[item.id] ?? item.id}
                    {item.available === false ? ` — ${c.unavailable}` : ""}
                  </option>
                ))}
              </select>
            </label>
            <p className="alan-investigate-topic-hint">
              {c.topicHints[activeId] ?? ""}
              {activeTopic?.note && activeTopic.available === false ? (
                <span className="alan-investigate-note"> {activeTopic.note}</span>
              ) : null}
            </p>
            {requiresGrade || optionalGrade ? (
              <label className="alan-investigate-field">
                <span>{c.grade}</span>
                <select
                  name="grade"
                  value={effectiveGrade}
                  onChange={(event) => {
                    setGradeChoice(event.target.value);
                    setSubject("");
                    setSectionId("");
                  }}
                >
                  {optionalGrade ? <option value="">{c.allGrades}</option> : null}
                  {grades.length === 0 && requiresGrade ? (
                    <option value="">{c.chooseGrade}</option>
                  ) : null}
                  {grades.map((grade) => (
                    <option key={grade} value={grade}>
                      {grade}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {requiresSubject ? (
              <label className="alan-investigate-field">
                <span>{c.subject}</span>
                <select
                  name="subject"
                  value={effectiveSubject}
                  onChange={(event) => {
                    setSubject(event.target.value);
                    setSectionId("");
                  }}
                  disabled={subjects.length === 0}
                >
                  {subjects.length === 0 ? (
                    <option value="">{c.noSubjects}</option>
                  ) : null}
                  {subjects.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {(activeId === "attendance" || activeId === "assessment") &&
            sectionOptions.length > 0 ? (
              <label className="alan-investigate-field">
                <span>{c.section}</span>
                <select
                  name="section_id"
                  value={effectiveSection}
                  onChange={(event) => setSectionId(event.target.value)}
                >
                  <option value="">{c.allSections}</option>
                  {sectionOptions.map((item) => (
                    <option key={item.section_id} value={item.section_id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label className="alan-investigate-field">
              <span>{c.pattern}</span>
              <select
                name="pattern"
                value={pattern}
                onChange={(event) => setPattern(event.target.value)}
              >
                {Object.entries(c.patterns).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p className="alan-investigate-start-hint">{c.startHint}</p>
          <button
            type="submit"
            className="alan-investigate-button is-primary is-wide"
            disabled={!canSubmit}
          >
            {busy ? c.working : c.create}
          </button>
        </form>
      </div>
    </section>
  );
}

export function InvestigationDetail({
  record,
  locale,
  onSubscribe,
  onExport,
  busy = false,
  notice,
  refusal,
  onBack,
}: {
  record: InvestigationRecord;
  locale: Locale;
  onSubscribe: () => void;
  onExport: (format: "json" | "html") => void;
  busy?: boolean;
  notice?: string | null;
  refusal?: RefusalPayload | null;
  onBack?: () => void;
}) {
  const c = copy(locale);
  return (
    <section
      className="alan-investigate-detail"
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
      data-record-id={record.record_id}
      data-replay-hash={record.replay_hash ?? ""}
    >
      <header className="alan-investigate-toolbar">
        <div className="alan-investigate-toolbar-top">
          {onBack ? (
            <button
              type="button"
              className="alan-investigate-back"
              data-action="back"
              onClick={onBack}
            >
              <span aria-hidden="true">←</span> {c.back}
            </button>
          ) : (
            <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
          )}
          <div className="alan-investigate-actions">
            <button
              type="button"
              className="alan-investigate-button"
              data-action="subscribe"
              disabled={busy}
              onClick={onSubscribe}
            >
              {busy ? c.subscribing : c.subscribe}
            </button>
            <button
              type="button"
              className="alan-investigate-button"
              data-action="export-json"
              disabled={busy}
              onClick={() => onExport("json")}
            >
              {c.exportJson}
            </button>
            <button
              type="button"
              className="alan-investigate-button"
              data-action="export-html"
              disabled={busy}
              onClick={() => onExport("html")}
            >
              {c.exportHtml}
            </button>
          </div>
        </div>
        <div className="alan-investigate-detail-title">
          <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
          <h1>{record.title ?? c.heading}</h1>
          <p className="alan-investigate-meta">
            <span>
              {c.patternLabel}: {c.patterns[record.pattern ?? ""] ?? record.pattern ?? "—"}
            </span>
            <span>
              {c.comparator}: {record.comparator || "—"}
            </span>
            <span>
              {c.replayHash}: <code>{record.replay_hash ?? "—"}</code>
            </span>
            <span>
              {c.recordVersion}: {record.record_version ?? 1}
            </span>
          </p>
        </div>
      </header>
      {refusal ? (
        <InvestigationRefusal
          code={refusal.code}
          message={refusal.message}
          missing={refusal.missing}
          nextSteps={refusal.next_steps}
          locale={locale}
        />
      ) : null}
      {notice ? (
        <p className="alan-investigate-notice" role="status">
          {notice}
        </p>
      ) : null}
      <InvestigationCanvas artifact={record.artifact} />
    </section>
  );
}

export function InvestigateSurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: InvestigateSurfaceProps) {
  const c = copy(locale);
  const api = useMemo(
    () => createInvestigationApi({ fetchImpl, baseUrl, readCsrf }),
    [fetchImpl, baseUrl, readCsrf],
  );
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [records, setRecords] = useState<InvestigationRecord[]>([]);
  const [selected, setSelected] = useState<InvestigationRecord | null>(null);
  const [error, setError] = useState<InvestigateApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [options, setOptions] = useState<InvestigationOptions | null>(null);

  useEffect(() => {
    let active = true;
    api
      .listInvestigations()
      .then((items) => {
        if (!active) return;
        setRecords(items);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(err instanceof InvestigateApiError ? err : new InvestigateApiError("UNKNOWN_ERROR", 0, false));
        setLoading(false);
      });
    api
      .getInvestigationOptions()
      .then((loaded) => {
        if (!active) return;
        setOptions(loaded);
      })
      .catch(() => {
        if (!active) return;
        setOptions(null);
      });
    return () => {
      active = false;
    };
  }, [api]);

  async function handleCreate(input: InvestigationCreateInput) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.createInvestigation(input);
      setSelected(created);
      setRecords((prev) => [created, ...prev.filter((item) => item.record_id !== created.record_id)]);
    } catch (err: unknown) {
      setError(err instanceof InvestigateApiError ? err : new InvestigateApiError("UNKNOWN_ERROR", 0, false));
    } finally {
      setBusy(false);
    }
  }

  async function handleOpen(recordId: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const record = await api.getInvestigation(recordId);
      setSelected(record);
    } catch (err: unknown) {
      setError(err instanceof InvestigateApiError ? err : new InvestigateApiError("UNKNOWN_ERROR", 0, false));
    } finally {
      setBusy(false);
    }
  }

  async function handleSubscribe() {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.subscribeInvestigation(selected.record_id, 14);
      setSelected(updated);
      setRecords((prev) => prev.map((item) => (item.record_id === updated.record_id ? updated : item)));
      setNotice(c.subscribed);
    } catch (err: unknown) {
      setError(err instanceof InvestigateApiError ? err : new InvestigateApiError("UNKNOWN_ERROR", 0, false));
    } finally {
      setBusy(false);
    }
  }

  async function handleExport(format: "json" | "html") {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const exported = await api.exportInvestigation(selected.record_id, format);
      if (
        typeof document !== "undefined" &&
        typeof URL !== "undefined" &&
        typeof URL.createObjectURL === "function"
      ) {
        const blob = new Blob([exported.text], { type: exported.contentType });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = exported.filename;
        link.click();
        URL.revokeObjectURL(url);
      }
      setNotice(c.exportReady);
    } catch (err: unknown) {
      setError(err instanceof InvestigateApiError ? err : new InvestigateApiError("UNKNOWN_ERROR", 0, false));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="alan-investigate-surface" data-actor={actor.actorId}>
      {selected ? (
        <InvestigationDetail
          record={selected}
          locale={locale}
          busy={busy}
          notice={notice}
          refusal={error?.refusal ? { code: error.code, message: error.userMessage(locale), missing: error.missing, next_steps: error.nextSteps } : null}
          onSubscribe={() => {
            void handleSubscribe();
          }}
          onExport={(format) => {
            void handleExport(format);
          }}
          onBack={() => {
            setSelected(null);
            setError(null);
            setNotice(null);
          }}
        />
      ) : (
        <>
          {busy ? (
            <p className="alan-investigate-working" role="status" data-state="loading">
              <span className="alan-investigate-spinner" aria-hidden="true" />
              {c.working}
            </p>
          ) : null}
          <InvestigationList
            records={records}
            locale={locale}
            loading={loading}
            busy={busy}
            error={error}
            refusal={null}
            options={options}
            aiPanel={<AiInvestigationSection api={api} locale={locale} />}
            onOpen={(id) => {
              void handleOpen(id);
            }}
            onCreate={(input) => {
              void handleCreate(input);
            }}
          />
        </>
      )}
    </div>
  );
}
