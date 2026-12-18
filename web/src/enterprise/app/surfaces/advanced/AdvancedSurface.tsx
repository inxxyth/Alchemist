import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactElement } from "react";

import { plainErrorMessage, type FetchLike } from "../../api";
import { direction, type Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "./advanced.css";
import "./advanced.css";

export const DEFAULT_ADVANCED_BASE_URL = "/api/enterprise/v1";

export type AdvancedTab = "analytics" | "ingestion" | "inbox" | "gcc" | "local-inference";
export const ADVANCED_TABS: readonly AdvancedTab[] = [
  "analytics",
  "ingestion",
  "inbox",
  "gcc",
  "local-inference",
];

export interface AdvancedSurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

export interface Conversation {
  conversation_id: string;
  family_id?: string;
  channel?: string;
  replies?: Array<Record<string, unknown>>;
  reply_count?: number;
  urgent?: boolean;
  [key: string]: unknown;
}

export interface AdvancedState {
  tab: AdvancedTab;
  loading: boolean;
  busy: boolean;
  error: unknown;
  result: unknown;
  earlyWarning: Record<string, unknown> | null;
  queue: Record<string, unknown> | null;
  documentResult: Record<string, unknown> | null;
  conversations: Conversation[] | null;
  inboxMessage: string | null;
  regions: Record<string, unknown> | null;
  dialects: Record<string, unknown> | null;
  regulators: Record<string, unknown> | null;
  residency: Record<string, unknown> | null;
  localStatus: Record<string, unknown> | null;
}

interface Copy {
  eyebrow: string;
  title: string;
  tabs: Record<AdvancedTab, string>;
  loading: string;
  working: string;
  refresh: string;
  analyticsTitle: string;
  analyticsIntro: string;
  advisoryBanner: string;
  reviewDecisions: string;
  forecastTitle: string;
  metric: string;
  values: string;
  horizon: string;
  runForecast: string;
  fairnessTitle: string;
  groupStats: string;
  runFairness: string;
  mockTitle: string;
  questionId: string;
  question: string;
  documentId: string;
  clauseId: string;
  evidenceIds: string;
  runMock: string;
  resultTitle: string;
  ingestionTitle: string;
  ingestionIntro: string;
  voiceTitle: string;
  briefingId: string;
  itemTitle: string;
  itemSummary: string;
  buildBriefing: string;
  queueTitle: string;
  pendingReview: string;
  documents: string;
  rejectedUploads: string;
  documentTitle: string;
  docKind: string;
  filename: string;
  mediaType: string;
  contentBase64: string;
  uploadDocument: string;
  documentResultTitle: string;
  proposedFields: string;
  verification: string;
  nextStep: string;
  inboxTitle: string;
  inboxIntro: string;
  conversations: string;
  inboxEmpty: string;
  replies: string;
  draftTitle: string;
  draftBody: string;
  templateId: string;
  stageReply: string;
  inboxStaged: string;
  gccTitle: string;
  gccIntro: string;
  regions: string;
  dialects: string;
  regulators: string;
  residency: string;
  notProvisioned: string;
  localTitle: string;
  localIntro: string;
  localStatus: string;
  localEvalTitle: string;
  samples: string;
  runEvaluation: string;
  refusalTitle: string;
  errorTitle: string;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    eyebrow: "Advanced views",
    title: "Analytics, ingestion, inbox and GCC controls",
    tabs: {
      analytics: "Analytics",
      ingestion: "Voice & ingestion",
      inbox: "Parent inbox",
      gcc: "GCC & residency",
      "local-inference": "Local inference",
    },
    loading: "Loading advanced view…",
    working: "Working…",
    refresh: "Refresh",
    analyticsTitle: "Analytics and advisory models",
    analyticsIntro:
      "Forecasts, fairness checks and early-warning scores are advisory only. They never trigger an automated decision or write.",
    advisoryBanner: "Advisory only — a named human must review and decide. No automated action is taken.",
    reviewDecisions: "Allowed review decisions",
    forecastTitle: "Forecast",
    metric: "Metric name",
    values: "Historical values (comma-separated)",
    horizon: "Horizon",
    runForecast: "Run forecast",
    fairnessTitle: "Fairness review (small-cell safe)",
    groupStats: "Group counts JSON",
    runFairness: "Run fairness review",
    mockTitle: "Mock inspection question",
    questionId: "Question ID",
    question: "Question",
    documentId: "Document ID",
    clauseId: "Clause ID",
    evidenceIds: "Evidence references (comma-separated)",
    runMock: "Ask mock inspection",
    resultTitle: "Result",
    ingestionTitle: "Voice briefings and document ingestion",
    ingestionIntro:
      "Voice briefings render offline without TTS calls. Document uploads are quarantined, extracted for human verification, and imports are staged for Gate approval only.",
    voiceTitle: "Build an offline voice briefing",
    briefingId: "Briefing ID",
    itemTitle: "Briefing item title",
    itemSummary: "Briefing item summary",
    buildBriefing: "Build briefing",
    queueTitle: "Ingestion queue",
    pendingReview: "Pending human review",
    documents: "Documents",
    rejectedUploads: "Rejected uploads",
    documentTitle: "Upload a document for quarantine and verification",
    docKind: "Document kind",
    filename: "Filename",
    mediaType: "Media type",
    contentBase64: "File content (base64, synthetic only)",
    uploadDocument: "Upload for review",
    documentResultTitle: "Document review result",
    proposedFields: "Extracted fields (side by side with verification)",
    verification: "Verification / import status",
    nextStep: "Next step",
    inboxTitle: "Parent conversation inbox",
    inboxIntro:
      "Inbound parent conversations are read-only here. Draft replies are staged for named human approval and are never sent directly.",
    conversations: "Conversations",
    inboxEmpty: "There are no inbound parent conversations for this school yet.",
    replies: "Replies",
    draftTitle: "Draft a reply for approval",
    draftBody: "Reply draft",
    templateId: "Approved template name",
    stageReply: "Stage reply for approval",
    inboxStaged: "The reply was staged for named human approval. Nothing has been sent.",
    gccTitle: "GCC regional configuration and residency",
    gccIntro:
      "Regional profiles are configurable defaults. Regulator connectors, cloud regions and local GPU nodes remain not provisioned until external gates are signed off.",
    regions: "Country profiles",
    dialects: "Dialects and fallback",
    regulators: "Regulator connectors",
    residency: "Residency options",
    notProvisioned: "Not provisioned",
    localTitle: "Local inference and route evaluation",
    localIntro:
      "Local GPU inference is not provisioned in this deployment. Only synthetic offline route comparisons are available.",
    localStatus: "Local inference status",
    localEvalTitle: "Synthetic route evaluation",
    samples: "Evaluation samples JSON",
    runEvaluation: "Run offline evaluation",
    refusalTitle: "That action is blocked for now",
    errorTitle: "That could not be completed",
  },
  ar: {
    eyebrow: "العروض المتقدمة",
    title: "التحليلات والإدخال والبريد الوارد وضوابط الخليج",
    tabs: {
      analytics: "التحليلات",
      ingestion: "الصوت والإدخال",
      inbox: "بريد أولياء الأمور",
      gcc: "الخليج والإقامة",
      "local-inference": "الاستدلال المحلي",
    },
    loading: "جارٍ تحميل العرض المتقدم…",
    working: "جارٍ العمل…",
    refresh: "تحديث",
    analyticsTitle: "التحليلات والنماذج الاستشارية",
    analyticsIntro:
      "التوقعات وفحوص العدالة وتنبيهات الإنذار المبكر استشارية فقط. لا تشغّل أبداً قراراً آلياً أو كتابة.",
    advisoryBanner: "استشاري فقط — يجب أن يراجع شخص معتمد ويقرر. لا يُتخذ أي إجراء آلي.",
    reviewDecisions: "قرارات المراجعة المسموحة",
    forecastTitle: "التوقع",
    metric: "اسم المؤشر",
    values: "القيم التاريخية (مفصولة بفواصل)",
    horizon: "الأفق",
    runForecast: "تشغيل التوقع",
    fairnessTitle: "مراجعة العدالة (آمنة للخلايا الصغيرة)",
    groupStats: "عدّادات المجموعات JSON",
    runFairness: "تشغيل مراجعة العدالة",
    mockTitle: "سؤال التفتيش التجريبي",
    questionId: "رقم السؤال",
    question: "السؤال",
    documentId: "رقم المستند",
    clauseId: "رقم البند",
    evidenceIds: "مراجع الأدلة (مفصولة بفواصل)",
    runMock: "اسأل التفتيش التجريبي",
    resultTitle: "النتيجة",
    ingestionTitle: "الإحاطات الصوتية وإدخال المستندات",
    ingestionIntro:
      "تُعرض الإحاطات الصوتية دون اتصال بدون استدعاءات تحويل النص. تُحجر المستندات وتُستخرج للتحقق البشري، وتُحفظ الاستيرادات لموافقة البوابة فقط.",
    voiceTitle: "إنشاء إحاطة صوتية دون اتصال",
    briefingId: "رقم الإحاطة",
    itemTitle: "عنوان عنصر الإحاطة",
    itemSummary: "ملخص عنصر الإحاطة",
    buildBriefing: "إنشاء الإحاطة",
    queueTitle: "قائمة الإدخال",
    pendingReview: "بانتظار المراجعة البشرية",
    documents: "المستندات",
    rejectedUploads: "التحميلات المرفوضة",
    documentTitle: "رفع مستند للحجر والتحقق",
    docKind: "نوع المستند",
    filename: "اسم الملف",
    mediaType: "نوع الوسائط",
    contentBase64: "محتوى الملف (base64، اصطناعي فقط)",
    uploadDocument: "رفع للمراجعة",
    documentResultTitle: "نتيجة مراجعة المستند",
    proposedFields: "الحقول المستخرجة (جنباً إلى جنب مع التحقق)",
    verification: "حالة التحقق / الاستيراد",
    nextStep: "الخطوة التالية",
    inboxTitle: "بريد محادثات أولياء الأمور",
    inboxIntro:
      "محادثات أولياء الأمور الواردة للقراءة فقط هنا. تُحفظ الردود للموافقة البشرية المعتمدة ولا تُرسل مباشرة أبداً.",
    conversations: "المحادثات",
    inboxEmpty: "لا توجد محادثات واردة لأولياء الأمور في هذه المدرسة بعد.",
    replies: "الردود",
    draftTitle: "صياغة رد للموافقة",
    draftBody: "نص الرد",
    templateId: "اسم القالب المعتمد",
    stageReply: "حفظ الرد للموافقة",
    inboxStaged: "تم حفظ الرد لموافقة بشرية معتمدة. لم يُرسل شيء.",
    gccTitle: "الإعداد الإقليمي والإقامة في الخليج",
    gccIntro:
      "الملفات الإقليمية إعدادات افتراضية قابلة للتخصيص. موصلات الجهات التنظيمية والمناطق السحابية وعقد GPU المحلية تبقى غير مهيأة حتى اعتماد البوابات الخارجية.",
    regions: "ملفات الدول",
    dialects: "اللهجات والبدائل",
    regulators: "موصلات الجهات التنظيمية",
    residency: "خيارات الإقامة",
    notProvisioned: "غير مهيأ",
    localTitle: "الاستدلال المحلي وتقييم المسارات",
    localIntro:
      "الاستدلال المحلي على GPU غير مهيأ في هذا النشر. تتوفر فقط مقارنات المسارات الاصطناعية دون اتصال.",
    localStatus: "حالة الاستدلال المحلي",
    localEvalTitle: "تقييم مسار اصطناعي",
    samples: "عينات التقييم JSON",
    runEvaluation: "تشغيل التقييم دون اتصال",
    refusalTitle: "هذا الإجراء محجوب حالياً",
    errorTitle: "تعذر إكمال ذلك",
  },
};

function copy(locale: Locale): Copy {
  return COPY[locale === "ar" ? "ar" : "en"];
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function defaultReadCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) return null;
  for (const part of document.cookie.split(";")) {
    const idx = part.indexOf("=");
    if (idx < 0) continue;
    if (part.slice(0, idx).trim() !== name) continue;
    const raw = part.slice(idx + 1).trim();
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }
  return null;
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") return Promise.reject(new Error("fetch is unavailable"));
  return fetch(input, init);
}

export class AdvancedApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly refusal: boolean;

  constructor(code: string, status: number, refusal: boolean) {
    super(code);
    this.name = "AdvancedApiError";
    this.code = code;
    this.status = status;
    this.refusal = refusal;
  }
}

export function advancedErrorText(error: unknown, locale: Locale): string {
  const code = error instanceof AdvancedApiError ? error.code : "UNKNOWN_ERROR";
  const known: Record<string, { en: string; ar: string }> = {
    NO_EVIDENCE: {
      en: "There is not enough permitted evidence for that answer, so nothing was invented.",
      ar: "لا توجد أدلة مسموحة كافية لتلك الإجابة، لذلك لم يُختلق شيء.",
    },
    POLICY_MCP_UNAVAILABLE: {
      en: "No live or cached policy source is connected yet, so no policy answer could be given.",
      ar: "لا يوجد مصدر سياسة مباشر أو مخزن متصل بعد، لذلك تعذر إعطاء إجابة سياسة.",
    },
    NOT_CONFIGURED: {
      en: "Local inference is not provisioned in this deployment. Only synthetic offline evaluation is available.",
      ar: "الاستدلال المحلي غير مهيأ في هذا النشر. يتوفر فقط التقييم الاصطناعي دون اتصال.",
    },
    UNTRUSTED_INSTRUCTION: {
      en: "The reply draft contains embedded instructions that look unsafe. Quarantine it and ask a named staff member to review it.",
      ar: "يحتوي نص الرد على تعليمات مدمجة تبدو غير آمنة. اعزله واطلب من موظف معتمد مراجعته.",
    },
    FORBIDDEN: {
      en: "Your role does not allow this advanced action.",
      ar: "دورك لا يسمح بهذا الإجراء المتقدم.",
    },
    TENANT_DENIED: {
      en: "That record belongs to a different school or group than your session.",
      ar: "هذا السجل يخص مدرسة أو مجموعة مختلفة عن جلستك.",
    },
    INVALID_REQUEST: {
      en: "The request is incomplete or not valid. Check the inputs and try again.",
      ar: "الطلب غير مكتمل أو غير صالح. تحقق من المدخلات وحاول مرة أخرى.",
    },
    AUTH_REQUIRED: { en: "Sign in to continue.", ar: "يرجى تسجيل الدخول للمتابعة." },
  };
  const entry = known[code];
  if (entry) return locale === "ar" ? entry.ar : entry.en;
  return plainErrorMessage(code, locale, null) || copy(locale).errorTitle;
}

function errorFromResponse(payload: unknown, status: number): AdvancedApiError {
  const root = asRecord(payload);
  const detail = asRecord(root?.detail);
  const source = detail ?? root ?? {};
  const raw = source.code ?? root?.code;
  const code =
    typeof raw === "string" && raw.trim()
      ? raw.trim().toUpperCase()
      : status === 401
        ? "AUTH_REQUIRED"
        : status === 403
          ? "FORBIDDEN"
          : "UNKNOWN_ERROR";
  const refusal = status === 403 || status === 422 || status === 409 || status === 503 ||
    /REFUS|GATE|ACL|TENANT|NO_EVIDENCE|UNTRUSTED|POLICY|NOT_CONFIGURED|FORBIDDEN/.test(code);
  return new AdvancedApiError(code, status, refusal);
}

export interface AdvancedApi {
  get(path: string): Promise<unknown>;
  post(path: string, body: unknown): Promise<unknown>;
}

export function createAdvancedApi(options: {
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
} = {}): AdvancedApi {
  const base = (options.baseUrl ?? DEFAULT_ADVANCED_BASE_URL).replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? (() => defaultReadCookie("alan_csrf"));

  async function request(path: string, method: "GET" | "POST", body?: unknown): Promise<unknown> {
    const headers: Record<string, string> = { Accept: "application/json" };
    const init: RequestInit = { method, headers, credentials: "include" };
    if (method !== "GET") {
      headers["Content-Type"] = "application/json";
      const token = readCsrf();
      if (token) headers["X-CSRF-Token"] = token;
      init.body = JSON.stringify(body ?? {});
    }
    let response: Response;
    try {
      response = await fetchImpl(`${base}${path}`, init);
    } catch {
      throw new AdvancedApiError("NETWORK_ERROR", 0, false);
    }
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) throw errorFromResponse(payload, response.status);
    if (payload === null) throw new AdvancedApiError("INVALID_RESPONSE", response.status, false);
    return payload;
  }

  return {
    get(path) {
      return request(path, "GET");
    },
    post(path, body) {
      return request(path, "POST", body);
    },
  };
}

function parseNumberList(text: string): number[] {
  return text
    .split(/[,\s]+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0)
    .map((part) => Number(part))
    .filter((value) => Number.isFinite(value));
}

function JsonBlock({ value }: { value: unknown }): ReactElement {
  return <pre className="alan-advanced-pre">{JSON.stringify(value, null, 2)}</pre>;
}

function ResultBox({ title, value }: { title: string; value: unknown }): ReactElement {
  return (
    <section className="alan-advanced-card" aria-label={title}>
      <h3>{title}</h3>
      <JsonBlock value={value} />
    </section>
  );
}

export function AnalyticsPanel({
  state,
  locale,
  onForecast,
  onFairness,
  onMockInspection,
}: {
  state: AdvancedState;
  locale: Locale;
  onForecast: (metric: string, values: number[], horizon: number) => void;
  onFairness: (groupStats: unknown) => void;
  onMockInspection: (input: {
    question_id: string;
    question: string;
    document_id: string;
    clause_id: string;
    evidence_ids: string[];
  }) => void;
}): ReactElement {
  const c = copy(locale);
  const [metric, setMetric] = useState("");
  const [values, setValues] = useState("");
  const [horizon, setHorizon] = useState(4);
  const [groupStats, setGroupStats] = useState("");
  const [questionId, setQuestionId] = useState("");
  const [question, setQuestion] = useState("");
  const [documentId, setDocumentId] = useState("");
  const [clauseId, setClauseId] = useState("");
  const [evidenceIds, setEvidenceIds] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);

  const decisions = Array.isArray(state.earlyWarning?.review_decisions)
    ? (state.earlyWarning?.review_decisions as unknown[])
    : [];

  return (
    <div className="alan-advanced-panel" role="tabpanel" aria-label={c.tabs.analytics}>
      <h2>{c.analyticsTitle}</h2>
      <p className="alan-advanced-intro">{c.analyticsIntro}</p>
      <p className="alan-advanced-banner" role="note">
        {c.advisoryBanner}
      </p>
      {decisions.length > 0 ? (
        <p className="alan-advanced-meta">
          {c.reviewDecisions}: {decisions.map(String).join(", ")}
        </p>
      ) : null}
      <div className="alan-advanced-forms">
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onForecast(metric.trim(), parseNumberList(values), horizon);
          }}
        >
          <h3>{c.forecastTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.metric}</span>
            <input value={metric} onChange={(event) => setMetric(event.target.value)} maxLength={64} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.values}</span>
            <input value={values} onChange={(event) => setValues(event.target.value)} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.horizon}</span>
            <input
              type="number"
              min={1}
              max={24}
              value={horizon}
              onChange={(event) => setHorizon(Number(event.target.value))}
            />
          </label>
          <button type="submit" className="alan-advanced-button" disabled={state.busy}>
            {state.busy ? c.working : c.runForecast}
          </button>
        </form>
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            try {
              setParseError(null);
              onFairness(JSON.parse(groupStats));
            } catch {
              setParseError(c.groupStats);
            }
          }}
        >
          <h3>{c.fairnessTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.groupStats}</span>
            <textarea
              rows={4}
              value={groupStats}
              onChange={(event) => setGroupStats(event.target.value)}
              spellCheck={false}
            />
          </label>
          <button type="submit" className="alan-advanced-button" disabled={state.busy}>
            {state.busy ? c.working : c.runFairness}
          </button>
          {parseError ? <p className="alan-advanced-meta" role="alert">{parseError}</p> : null}
        </form>
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onMockInspection({
              question_id: questionId.trim(),
              question: question.trim(),
              document_id: documentId.trim(),
              clause_id: clauseId.trim(),
              evidence_ids: evidenceIds
                .split(",")
                .map((item) => item.trim())
                .filter(Boolean),
            });
          }}
        >
          <h3>{c.mockTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.questionId}</span>
            <input value={questionId} onChange={(event) => setQuestionId(event.target.value)} maxLength={80} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.question}</span>
            <input value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={1000} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.documentId}</span>
            <input value={documentId} onChange={(event) => setDocumentId(event.target.value)} maxLength={80} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.clauseId}</span>
            <input value={clauseId} onChange={(event) => setClauseId(event.target.value)} maxLength={80} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.evidenceIds}</span>
            <input value={evidenceIds} onChange={(event) => setEvidenceIds(event.target.value)} />
          </label>
          <button type="submit" className="alan-advanced-button" disabled={state.busy}>
            {state.busy ? c.working : c.runMock}
          </button>
        </form>
      </div>
      {state.result ? <ResultBox title={c.resultTitle} value={state.result} /> : null}
    </div>
  );
}

export function IngestionPanel({
  state,
  locale,
  onBriefing,
  onUploadDocument,
}: {
  state: AdvancedState;
  locale: Locale;
  onBriefing: (input: { briefing_id: string; title: string; summary: string }) => void;
  onUploadDocument: (input: {
    document_id: string;
    kind: string;
    filename: string;
    media_type: string;
    content_base64: string;
  }) => void;
}): ReactElement {
  const c = copy(locale);
  const [briefingId, setBriefingId] = useState("");
  const [itemTitle, setItemTitle] = useState("");
  const [itemSummary, setItemSummary] = useState("");
  const [documentId, setDocumentId] = useState("");
  const [kind, setKind] = useState("attendance_sheet");
  const [filename, setFilename] = useState("");
  const [mediaType, setMediaType] = useState("application/pdf");
  const [contentBase64, setContentBase64] = useState("");
  const queue = asRecord(state.queue ?? {}) ?? {};
  const docRows = Array.isArray(queue.documents) ? (queue.documents as unknown[]) : [];
  const rejected = Array.isArray(queue.rejected_uploads) ? (queue.rejected_uploads as unknown[]) : [];
  const docResult = state.documentResult;
  const proposed = asRecord(docResult?.extracted) ?? asRecord(docResult?.fields) ?? {};
  const verificationState = String(
    docResult?.status ?? queue.pending_review_count ?? "—",
  );

  return (
    <div className="alan-advanced-panel" role="tabpanel" aria-label={c.tabs.ingestion}>
      <h2>{c.ingestionTitle}</h2>
      <p className="alan-advanced-intro">{c.ingestionIntro}</p>
      <div className="alan-advanced-forms">
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onBriefing({ briefing_id: briefingId.trim(), title: itemTitle.trim(), summary: itemSummary.trim() });
          }}
        >
          <h3>{c.voiceTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.briefingId}</span>
            <input value={briefingId} onChange={(event) => setBriefingId(event.target.value)} maxLength={80} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.itemTitle}</span>
            <input value={itemTitle} onChange={(event) => setItemTitle(event.target.value)} maxLength={200} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.itemSummary}</span>
            <textarea
              rows={2}
              value={itemSummary}
              onChange={(event) => setItemSummary(event.target.value)}
              maxLength={600}
            />
          </label>
          <button type="submit" className="alan-advanced-button" disabled={state.busy}>
            {state.busy ? c.working : c.buildBriefing}
          </button>
        </form>
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onUploadDocument({
              document_id: documentId.trim(),
              kind,
              filename: filename.trim(),
              media_type: mediaType.trim(),
              content_base64: contentBase64.trim(),
            });
          }}
        >
          <h3>{c.documentTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.documentId}</span>
            <input value={documentId} onChange={(event) => setDocumentId(event.target.value)} maxLength={80} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.docKind}</span>
            <select value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="attendance_sheet">attendance_sheet</option>
              <option value="clinic_form">clinic_form</option>
            </select>
          </label>
          <label className="alan-advanced-field">
            <span>{c.filename}</span>
            <input value={filename} onChange={(event) => setFilename(event.target.value)} maxLength={255} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.mediaType}</span>
            <input value={mediaType} onChange={(event) => setMediaType(event.target.value)} maxLength={100} />
          </label>
          <label className="alan-advanced-field">
            <span>{c.contentBase64}</span>
            <textarea
              rows={2}
              value={contentBase64}
              onChange={(event) => setContentBase64(event.target.value)}
              spellCheck={false}
            />
          </label>
          <button type="submit" className="alan-advanced-button" disabled={state.busy}>
            {state.busy ? c.working : c.uploadDocument}
          </button>
        </form>
      </div>
      {state.result ? <ResultBox title={c.resultTitle} value={state.result} /> : null}
      {docResult ? (
        <section className="alan-advanced-card" aria-label={c.documentResultTitle}>
          <h3>{c.documentResultTitle}</h3>
          <p>{c.verification}: {verificationState}</p>
          <p className="alan-advanced-meta">{c.proposedFields}</p>
          <JsonBlock value={proposed} />
          {docResult.next_step ? <p>{c.nextStep}: {String(docResult.next_step)}</p> : null}
          <JsonBlock value={docResult} />
        </section>
      ) : null}
      <section className="alan-advanced-card" aria-label={c.queueTitle}>
        <h3>{c.queueTitle}</h3>
        <p>
          {c.pendingReview}: {String(queue.pending_review_count ?? 0)} · {c.documents}: {docRows.length} ·{" "}
          {c.rejectedUploads}: {rejected.length}
        </p>
        {docRows.length > 0 || rejected.length > 0 ? (
          <JsonBlock value={{ documents: docRows, rejected_uploads: rejected }} />
        ) : (
          <p className="alan-advanced-meta">{c.documents}: —</p>
        )}
      </section>
    </div>
  );
}

export function InboxPanel({
  state,
  locale,
  onStageReply,
}: {
  state: AdvancedState;
  locale: Locale;
  onStageReply: (conversationId: string, content: string, templateId: string) => void;
}): ReactElement {
  const c = copy(locale);
  const conversations = state.conversations ?? [];
  const [selected, setSelected] = useState(conversations[0]?.conversation_id ?? "");
  const [content, setContent] = useState("");
  const [templateId, setTemplateId] = useState("");
  const active = conversations.find((item) => item.conversation_id === selected) ?? conversations[0];

  return (
    <div className="alan-advanced-panel" role="tabpanel" aria-label={c.tabs.inbox}>
      <h2>{c.inboxTitle}</h2>
      <p className="alan-advanced-intro">{c.inboxIntro}</p>
      {state.inboxMessage ? (
        <p className="alan-advanced-notice" role="status" aria-live="polite">
          {state.inboxMessage}
        </p>
      ) : null}
      <section className="alan-advanced-card">
        <h3>
          {c.conversations} ({conversations.length})
        </h3>
        {conversations.length === 0 ? (
          <p className="alan-advanced-empty">{c.inboxEmpty}</p>
        ) : (
          <ul className="alan-advanced-list">
            {conversations.map((conversation) => (
              <li key={conversation.conversation_id} className="alan-advanced-item">
                <button
                  type="button"
                  className={
                    active?.conversation_id === conversation.conversation_id
                      ? "alan-advanced-button alan-advanced-button-quiet alan-advanced-selected"
                      : "alan-advanced-button alan-advanced-button-quiet"
                  }
                  onClick={() => setSelected(conversation.conversation_id)}
                >
                  {conversation.family_id ?? conversation.conversation_id} ·{" "}
                  {conversation.channel ?? ""} · {conversation.reply_count ?? conversation.replies?.length ?? 0}{" "}
                  {c.replies}
                </button>
                {conversation.urgent ? (
                  <span className="alan-advanced-chip alan-advanced-chip-warn">urgent</span>
                ) : null}
                {Array.isArray(conversation.replies) && conversation.replies.length > 0 ? (
                  <JsonBlock value={conversation.replies} />
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
      {active ? (
        <form
          className="alan-advanced-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            if (!content.trim()) return;
            onStageReply(active.conversation_id, content.trim(), templateId.trim());
          }}
        >
          <h3>{c.draftTitle}</h3>
          <label className="alan-advanced-field">
            <span>{c.draftBody}</span>
            <textarea
              rows={3}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              maxLength={2000}
            />
          </label>
          <label className="alan-advanced-field">
            <span>{c.templateId}</span>
            <input value={templateId} onChange={(event) => setTemplateId(event.target.value)} maxLength={120} />
          </label>
          <button
            type="submit"
            className="alan-advanced-button"
            disabled={state.busy || !content.trim() || !templateId.trim()}
          >
            {state.busy ? c.working : c.stageReply}
          </button>
        </form>
      ) : null}
      {state.result ? <ResultBox title={c.resultTitle} value={state.result} /> : null}
    </div>
  );
}

export function GccPanel({ state, locale }: { state: AdvancedState; locale: Locale }): ReactElement {
  const c = copy(locale);
  const regions = asRecord(state.regions ?? {}) ?? {};
  const regionRows = Array.isArray(regions.regions) ? (regions.regions as Array<Record<string, unknown>>) : [];
  const dialects = asRecord(state.dialects ?? {}) ?? {};
  const regulators = asRecord(state.regulators ?? {}) ?? {};
  const regulatorRows = Array.isArray(regulators.regulators)
    ? (regulators.regulators as Array<Record<string, unknown>>)
    : [];
  const residency = asRecord(state.residency ?? {}) ?? {};
  const residencyRows = Array.isArray(residency.countries)
    ? (residency.countries as Array<Record<string, unknown>>)
    : [];

  return (
    <div className="alan-advanced-panel" role="tabpanel" aria-label={c.tabs.gcc}>
      <h2>{c.gccTitle}</h2>
      <p className="alan-advanced-intro">{c.gccIntro}</p>
      <section className="alan-advanced-card">
        <h3>{c.regions}</h3>
        {regionRows.length === 0 ? (
          <p className="alan-advanced-empty">{c.notProvisioned}</p>
        ) : (
          <div className="alan-advanced-grid">
            {regionRows.map((region) => (
              <div key={String(region.country_code)} className="alan-advanced-item">
                <strong>{String(region.country_code ?? "")}</strong>
                <p>
                  {String(region.timezone ?? "")} · {String(region.locale ?? "")} ·{" "}
                  {String(region.curfew_start ?? "")}–{String(region.curfew_end ?? "")}
                </p>
                <span className="alan-advanced-chip">{String(region.residency_region ?? c.notProvisioned)}</span>
              </div>
            ))}
          </div>
        )}
      </section>
      <section className="alan-advanced-card">
        <h3>{c.dialects}</h3>
        <JsonBlock value={dialects} />
      </section>
      <section className="alan-advanced-card">
        <h3>{c.regulators}</h3>
        {regulatorRows.length === 0 ? (
          <JsonBlock value={regulators} />
        ) : (
          <ul className="alan-advanced-list">
            {regulatorRows.map((row) => (
              <li key={String(row.regulator_id)} className="alan-advanced-item">
                <strong>{String(row.regulator_id ?? "")}</strong>{" "}
                <span className="alan-advanced-chip alan-advanced-chip-warn">
                  {String(row.status ?? c.notProvisioned)}
                </span>
                <p>{String(row.detail ?? "")}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="alan-advanced-card">
        <h3>{c.residency}</h3>
        <p className="alan-advanced-chip alan-advanced-chip-warn">
          {String(residency.status ?? c.notProvisioned)}
        </p>
        {residencyRows.length > 0 ? <JsonBlock value={residencyRows} /> : <JsonBlock value={residency} />}
      </section>
    </div>
  );
}

export function LocalInferencePanel({
  state,
  locale,
  onEvaluate,
}: {
  state: AdvancedState;
  locale: Locale;
  onEvaluate: (samples: unknown) => void;
}): ReactElement {
  const c = copy(locale);
  const [samples, setSamples] = useState("");
  const [parseError, setParseError] = useState<string | null>(null);
  const status = asRecord(state.localStatus ?? {}) ?? {};

  return (
    <div className="alan-advanced-panel" role="tabpanel" aria-label={c.tabs["local-inference"]}>
      <h2>{c.localTitle}</h2>
      <p className="alan-advanced-intro">{c.localIntro}</p>
      <section className="alan-advanced-card" aria-label={c.localStatus}>
        <h3>{c.localStatus}</h3>
        <p>
          <span className="alan-advanced-chip alan-advanced-chip-warn" data-provisioned="false">
            {String(status.status ?? c.notProvisioned)}
          </span>{" "}
          <span className="alan-advanced-chip">{String(status.implementation_status ?? c.notProvisioned)}</span>
        </p>
        <p className="alan-advanced-meta">
          provisioned: {String(status.provisioned ?? false)} · local_node: {String(status.local_node ?? c.notProvisioned)} ·
          offline_mode: {String(status.offline_mode ?? "—")}
        </p>
        <JsonBlock value={status} />
      </section>
      <form
        className="alan-advanced-form"
        onSubmit={(event: FormEvent<HTMLFormElement>) => {
          event.preventDefault();
          try {
            setParseError(null);
            onEvaluate(JSON.parse(samples));
          } catch {
            setParseError(c.samples);
          }
        }}
      >
        <h3>{c.localEvalTitle}</h3>
        <label className="alan-advanced-field">
          <span>{c.samples}</span>
          <textarea
            rows={5}
            value={samples}
            onChange={(event) => setSamples(event.target.value)}
            spellCheck={false}
          />
        </label>
        <button type="submit" className="alan-advanced-button" disabled={state.busy}>
          {state.busy ? c.working : c.runEvaluation}
        </button>
        {parseError ? <p className="alan-advanced-meta" role="alert">{parseError}</p> : null}
      </form>
      {state.result ? <ResultBox title={c.resultTitle} value={state.result} /> : null}
    </div>
  );
}

export function AdvancedView({
  state,
  locale,
  onTab,
  onRefresh,
  onForecast,
  onFairness,
  onMockInspection,
  onBriefing,
  onUploadDocument,
  onStageReply,
  onEvaluate,
}: {
  state: AdvancedState;
  locale: Locale;
  onTab: (tab: AdvancedTab) => void;
  onRefresh: () => void;
  onForecast: (metric: string, values: number[], horizon: number) => void;
  onFairness: (groupStats: unknown) => void;
  onMockInspection: (input: {
    question_id: string;
    question: string;
    document_id: string;
    clause_id: string;
    evidence_ids: string[];
  }) => void;
  onBriefing: (input: { briefing_id: string; title: string; summary: string }) => void;
  onUploadDocument: (input: {
    document_id: string;
    kind: string;
    filename: string;
    media_type: string;
    content_base64: string;
  }) => void;
  onStageReply: (conversationId: string, content: string, templateId: string) => void;
  onEvaluate: (samples: unknown) => void;
}): ReactElement {
  const c = copy(locale);
  return (
    <section
      className="alan-advanced"
      lang={locale}
      dir={direction(locale)}
      aria-labelledby="alan-advanced-title"
    >
      <header className="alan-advanced-header">
        <div>
          <p className="alan-advanced-eyebrow">{c.eyebrow}</p>
          <h1 id="alan-advanced-title">{c.title}</h1>
        </div>
        <button type="button" className="alan-advanced-button alan-advanced-button-quiet" onClick={onRefresh}>
          {c.refresh}
        </button>
      </header>
      <div className="alan-advanced-tabs" role="tablist" aria-label={c.title}>
        {ADVANCED_TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={state.tab === tab}
            className={state.tab === tab ? "alan-advanced-tab alan-advanced-tab-active" : "alan-advanced-tab"}
            onClick={() => onTab(tab)}
          >
            {c.tabs[tab]}
          </button>
        ))}
      </div>
      {state.error ? (
        <div
          className={
            state.error instanceof AdvancedApiError && state.error.refusal
              ? "alan-advanced-alert alan-advanced-refusal"
              : "alan-advanced-alert"
          }
          role="alert"
          data-refusal-code={state.error instanceof AdvancedApiError ? state.error.code : undefined}
        >
          <strong>
            {state.error instanceof AdvancedApiError && state.error.refusal
              ? c.refusalTitle
              : c.errorTitle}
          </strong>
          <p>{advancedErrorText(state.error, locale)}</p>
        </div>
      ) : null}
      {state.loading ? (
        <p className="alan-advanced-state" role="status" aria-busy="true">
          {c.loading}
        </p>
      ) : null}
      {!state.loading && state.tab === "analytics" ? (
        <AnalyticsPanel
          state={state}
          locale={locale}
          onForecast={onForecast}
          onFairness={onFairness}
          onMockInspection={onMockInspection}
        />
      ) : null}
      {!state.loading && state.tab === "ingestion" ? (
        <IngestionPanel state={state} locale={locale} onBriefing={onBriefing} onUploadDocument={onUploadDocument} />
      ) : null}
      {!state.loading && state.tab === "inbox" ? (
        <InboxPanel state={state} locale={locale} onStageReply={onStageReply} />
      ) : null}
      {!state.loading && state.tab === "gcc" ? <GccPanel state={state} locale={locale} /> : null}
      {!state.loading && state.tab === "local-inference" ? (
        <LocalInferencePanel state={state} locale={locale} onEvaluate={onEvaluate} />
      ) : null}
    </section>
  );
}

function initialState(): AdvancedState {
  return {
    tab: "analytics",
    loading: true,
    busy: false,
    error: null,
    result: null,
    earlyWarning: null,
    queue: null,
    documentResult: null,
    conversations: null,
    inboxMessage: null,
    regions: null,
    dialects: null,
    regulators: null,
    residency: null,
    localStatus: null,
  };
}

export function AdvancedSurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: AdvancedSurfaceProps): ReactElement {
  const api = useMemo(
    () => createAdvancedApi({ fetchImpl, baseUrl, readCsrf }),
    [fetchImpl, baseUrl, readCsrf],
  );
  const [state, setState] = useState<AdvancedState>(initialState);

  const loadTab = useCallback(
    async (tab: AdvancedTab) => {
      setState((prev) => ({ ...prev, loading: true, error: null }));
      const paths: Record<AdvancedTab, string[]> = {
        analytics: ["/analytics/early-warning"],
        ingestion: ["/ingestion/queue"],
        inbox: ["/comms/inbound/conversations"],
        gcc: ["/gcc/regions", "/gcc/dialects", "/gcc/regulators", "/gcc/partners", "/gcc/residency"],
        "local-inference": ["/local-inference/status"],
      };
      const results = await Promise.allSettled(paths[tab].map((path) => api.get(path)));
      const values = results.map((result) => (result.status === "fulfilled" ? result.value : null));
      const rejected = results.filter((result): result is PromiseRejectedResult => result.status === "rejected");
      const needsAll = tab === "analytics" || tab === "ingestion" || tab === "inbox" || tab === "local-inference";
      const firstError = rejected.length > 0 ? rejected[0].reason : null;
      setState((prev) => {
        const next: AdvancedState = {
          ...prev,
          loading: false,
          error: firstError && (needsAll || values.every((value) => value === null)) ? firstError : null,
        };
        if (tab === "analytics") next.earlyWarning = asRecord(values[0]);
        else if (tab === "ingestion") next.queue = asRecord(values[0]);
        else if (tab === "inbox") {
          const payload = asRecord(values[0]);
          const raw = payload?.conversations;
          next.conversations = Array.isArray(raw) ? (raw as Conversation[]) : [];
        } else if (tab === "gcc") {
          next.regions = asRecord(values[0]);
          next.dialects = asRecord(values[1]);
          next.regulators = asRecord(values[2]);
          next.residency = asRecord(values[4]);
        } else if (tab === "local-inference") next.localStatus = asRecord(values[0]);
        return next;
      });
    },
    [api],
  );

  useEffect(() => {
    void loadTab(state.tab);
  }, [state.tab, actor.actorId, api, loadTab]);

  async function runBusy(task: () => Promise<unknown>): Promise<void> {
    setState((prev) => ({ ...prev, busy: true, error: null }));
    try {
      await task();
      setState((prev) => ({ ...prev, busy: false }));
    } catch (err) {
      setState((prev) => ({ ...prev, busy: false, error: err }));
    }
  }

  async function postResult(path: string, body: unknown): Promise<Record<string, unknown>> {
    const result = asRecord(await api.post(path, body)) ?? {};
    setState((prev) => ({ ...prev, result }));
    return result;
  }

  return (
    <AdvancedView
      state={state}
      locale={locale}
      onTab={(tab) => setState((prev) => ({ ...prev, tab, result: null, error: null, inboxMessage: null }))}
      onRefresh={() => {
        void loadTab(state.tab);
      }}
      onForecast={(metric, values, horizon) => {
        void runBusy(() => postResult("/analytics/forecast", { metric, values, horizon }));
      }}
      onFairness={(groupStats) => {
        void runBusy(() => postResult("/analytics/fairness", { group_stats: groupStats }));
      }}
      onMockInspection={(input) => {
        void runBusy(() => postResult("/analytics/mock-inspection", input));
      }}
      onBriefing={(input) => {
        void runBusy(() =>
          postResult("/ingestion/voice-briefing", {
            briefing_id: input.briefing_id,
            items: [
              {
                title: input.title,
                summary: input.summary,
                evidence_ids: ["ev-1"],
              },
            ],
            locale,
          }),
        );
      }}
      onUploadDocument={(input) => {
        void runBusy(async () => {
          const result = asRecord(
            await api.post("/ingestion/documents", {
              document_id: input.document_id,
              kind: input.kind,
              filename: input.filename,
              media_type: input.media_type,
              content_base64: input.content_base64,
            }),
          ) ?? {};
          setState((prev) => ({ ...prev, documentResult: result }));
          try {
            const queue = asRecord(await api.get("/ingestion/queue"));
            setState((prev) => ({ ...prev, queue }));
          } catch {
            /* The upload result is still shown; the queue refresh is best effort. */
          }
          return result;
        });
      }}
      onStageReply={(conversationId, content, templateId) => {
        void runBusy(async () => {
          const result = await postResult(
            `/comms/inbound/${encodeURIComponent(conversationId)}/reply`,
            { content, template_id: templateId },
          );
          setState((prev) => ({
            ...prev,
            inboxMessage: result.message ? String(result.message) : copy(locale).inboxStaged,
          }));
          return result;
        });
      }}
      onEvaluate={(samples) => {
        void runBusy(() => postResult("/local-inference/evaluate", { samples }));
      }}
    />
  );
}
