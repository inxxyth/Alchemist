import { useEffect, useMemo, useState, type FormEvent } from "react";

import type { InvestigationArtifact, RefusalPayload } from "../../../types";
import { InvestigationCanvas } from "../../../canvas/InvestigationCanvas";
import { plainErrorMessage, type FetchLike } from "../../api";
import type { Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "../../../enterprise.css";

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
  loading: string;
  empty: string;
  emptyHint: string;
  newInvestigation: string;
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
  topics: Record<string, string>;
  patterns: Record<string, string>;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    heading: "Investigations",
    eyebrow: "Investigation Canvas",
    loading: "Loading investigations…",
    empty: "No investigations yet.",
    emptyHint: "Start a scoped question and the evidence will appear here when it is available.",
    newInvestigation: "New investigation",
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
    topics: {
      attendance: "Attendance",
      assessment: "Assessment",
      clinic: "Clinic",
      finance: "Finance",
      admissions: "Admissions",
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
    loading: "جارٍ تحميل التحقيقات…",
    empty: "لا توجد تحقيقات بعد.",
    emptyHint: "ابدأ سؤالاً محدد النطاق وستظهر الأدلة هنا عندما تكون متاحة.",
    newInvestigation: "تحقيق جديد",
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
    topics: {
      attendance: "الحضور",
      assessment: "التقييم",
      clinic: "العيادة",
      finance: "المالية",
      admissions: "القبول",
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
}: {
  records: InvestigationRecord[];
  locale: Locale;
  onOpen: (recordId: string) => void;
  onCreate: (input: InvestigationCreateInput) => void;
  loading: boolean;
  busy?: boolean;
  error?: InvestigateApiError | null;
  refusal?: RefusalPayload | null;
}) {
  const c = copy(locale);
  function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const topic = String(form.get("topic") ?? "attendance");
    const pattern = String(form.get("pattern") ?? "root_cause_case_file");
    onCreate({ topic, pattern, scope: {} });
  }
  return (
    <section
      className="alan-investigate-list"
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
    >
      <header className="alan-investigate-header">
        <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
        <h1>{c.heading}</h1>
      </header>
      {loading ? (
        <p data-state="loading" role="status">
          {c.loading}
        </p>
      ) : null}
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
        <InvestigationRefusal code={error.code} locale={locale} />
      ) : null}
      {!loading ? (
        records.length === 0 ? (
          <div className="alan-investigate-empty" data-state="empty">
            <p>{c.empty}</p>
            <p>{c.emptyHint}</p>
          </div>
        ) : (
          <ul className="alan-investigate-records">
            {records.map((record) => (
              <li key={record.record_id} data-record-id={record.record_id}>
                <h2>{record.title ?? record.topic ?? record.record_id}</h2>
                <p>
                  {c.topic}: {c.topics[record.topic ?? ""] ?? record.topic ?? "—"}
                </p>
                <button
                  type="button"
                  className="alan-investigate-button"
                  data-action="open"
                  data-record-id={record.record_id}
                  onClick={() => onOpen(record.record_id)}
                >
                  {c.open}
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
      <form className="alan-investigate-create" onSubmit={handleCreate} aria-label={c.newInvestigation}>
        <h2>{c.newInvestigation}</h2>
        <label>
          {c.topic}
          <select name="topic" defaultValue="attendance">
            {Object.entries(c.topics).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          {c.pattern}
          <select name="pattern" defaultValue="root_cause_case_file">
            {Object.entries(c.patterns).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className="alan-investigate-button" disabled={busy}>
          {c.create}
        </button>
      </form>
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
}: {
  record: InvestigationRecord;
  locale: Locale;
  onSubscribe: () => void;
  onExport: (format: "json" | "html") => void;
  busy?: boolean;
  notice?: string | null;
  refusal?: RefusalPayload | null;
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
        <div>
          <p className="alan-investigate-eyebrow">{c.eyebrow}</p>
          <p className="alan-investigate-meta">
            {c.patternLabel}: {c.patterns[record.pattern ?? ""] ?? record.pattern ?? "—"} ·{" "}
            {c.comparator}: {record.comparator || "—"} · {c.replayHash}:{" "}
            <code>{record.replay_hash ?? "—"}</code> · {c.recordVersion}:{" "}
            {record.record_version ?? 1}
          </p>
        </div>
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
        />
      ) : (
        <>
          {busy ? (
            <p className="alan-investigate-working" role="status" data-state="loading">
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
