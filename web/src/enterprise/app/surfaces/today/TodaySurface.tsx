import {
  useCallback,
  useEffect,
  useState,
  type ReactElement,
} from "react";

import { plainErrorMessage } from "../../api";
import { direction, pickText, roleLabel, type Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import { formatDate, formatDateTime, plainRefusalText } from "../../../plain";
import { isMachineCodeHeadline, resolveLocale } from "../../../i18n/i18n";
import "./today.css";

type LocalizedText = { en: string; ar: string };

export type TodayBucket =
  | "DECIDE_NOW"
  | "APPROVE"
  | "REVIEW_TODAY"
  | "FYI"
  | "WATCHING";

export const TODAY_BUCKETS: readonly TodayBucket[] = [
  "DECIDE_NOW",
  "APPROVE",
  "REVIEW_TODAY",
  "FYI",
  "WATCHING",
];

const BUCKET_ORDER: Record<TodayBucket, number> = {
  DECIDE_NOW: 0,
  APPROVE: 1,
  REVIEW_TODAY: 2,
  FYI: 3,
  WATCHING: 4,
};

export type FeedbackAction = "accept" | "dismiss" | "snooze" | "correct";
export const FEEDBACK_ACTIONS: readonly FeedbackAction[] = [
  "accept",
  "dismiss",
  "snooze",
  "correct",
];

export const DEFAULT_TODAY_BASE_URL = "/api/enterprise/v1";
export const DEFAULT_SNOOZE_HOURS = 24;
const REQUEST_TIMEOUT_MS = 15000;

export type TodayFetchLike = (
  input: string,
  init?: RequestInit,
) => Promise<Response>;

const TEXT: Record<string, LocalizedText> = {
  eyebrow: { en: "Live today", ar: "اليوم المباشر" },
  title: { en: "Today", ar: "اليوم" },
  subtitle: {
    en: "What needs your attention today, scoped to your role.",
    ar: "ما يحتاج إلى انتباهك اليوم، ضمن نطاق دورك.",
  },
  loadingTitle: {
    en: "Loading today's work…",
    ar: "جارٍ تحميل أعمال اليوم…",
  },
  loadingBody: {
    en: "Checking what needs your attention and what is waiting for approval.",
    ar: "جارٍ التحقق مما يحتاج إلى انتباهك وما ينتظر الموافقة.",
  },
  errorTitle: {
    en: "I couldn't load Today",
    ar: "تعذر تحميل اليوم",
  },
  retry: { en: "Try again", ar: "المحاولة مرة أخرى" },
  emptyTitle: {
    en: "Nothing needs your attention right now",
    ar: "لا يوجد ما يحتاج إلى انتباهك الآن",
  },
  emptyBody: {
    en: "There are no items waiting for your role today. New signals will appear here when they need review.",
    ar: "لا توجد عناصر تنتظر دورك اليوم. ستظهر الإشارات الجديدة هنا عند الحاجة إلى مراجعتها.",
  },
  lowSignalTag: { en: "Low signal", ar: "إشارة منخفضة" },
  lowSignalTitle: { en: "Low-signal day", ar: "يوم منخفض الإشارات" },
  lowSignalBody: {
    en: "Nothing urgent came in for your role. You can check again later or review the counts below.",
    ar: "لم يصل شيء عاجل لدورك. يمكنك التحقق لاحقاً أو مراجعة الأعداد أدناه.",
  },
  bucketCountsLabel: {
    en: "Counts by priority bucket",
    ar: "الأعداد حسب مجموعة الأولوية",
  },
  metaLabel: { en: "Today context", ar: "سياق اليوم" },
  asOf: { en: "As of", ar: "حتى" },
  roleContext: { en: "Shown for", ar: "معروض لـ" },
  whySeeing: { en: "Why am I seeing this?", ar: "لماذا أرى هذا؟" },
  sourceLinkApproval: { en: "Review approval", ar: "مراجعة الموافقة" },
  sourceLinkDefault: { en: "Open source record", ar: "فتح السجل المصدر" },
  sourceLinkAria: {
    en: "Open source record for",
    ar: "فتح السجل المصدر لـ",
  },
  evidenceZero: {
    en: "No linked supporting records",
    ar: "لا توجد سجلات دعم مرتبطة",
  },
  priorityHigh: { en: "High priority", ar: "أولوية عالية" },
  priorityMedium: { en: "Needs attention", ar: "يحتاج إلى انتباه" },
  priorityRoutine: { en: "Routine", ar: "أولوية عادية" },
  due: { en: "Due", ar: "مستحق في" },
  pushBudget: { en: "Push budget", ar: "ميزانية الإشعارات" },
  quietHours: { en: "Quiet hours", ar: "ساعات الهدوء" },
  quietActive: {
    en: "Quiet hours are active — non-urgent notifications are held.",
    ar: "ساعات الهدوء مفعّلة — يتم إيقاف الإشعارات غير العاجلة.",
  },
  quietInactive: {
    en: "Quiet hours are off right now.",
    ar: "ساعات الهدوء غير مفعّلة الآن.",
  },
  feedbackLabel: { en: "Feedback for", ar: "تقييم لـ" },
  feedbackUnavailable: {
    en: "Feedback isn't available for this item.",
    ar: "التقييم غير متاح لهذا العنصر.",
  },
  feedbackNote: {
    en: "Feedback only records your preference; nothing is sent or changed directly.",
    ar: "تسجل التقييمات تفضيلك فقط؛ لا يُرسل أو يُغيَّر شيء مباشرة.",
  },
  feedbackBusy: { en: "Saving feedback…", ar: "جارٍ حفظ التقييم…" },
  feedbackSuccess: { en: "Feedback recorded.", ar: "تم تسجيل التقييم." },
  feedbackErrorTitle: {
    en: "Your feedback wasn't recorded",
    ar: "لم يتم تسجيل تقييمك",
  },
  actionAccept: { en: "Accept", ar: "قبول" },
  actionDismiss: { en: "Dismiss", ar: "تجاهل" },
  actionSnooze: { en: "Snooze", ar: "تأجيل" },
  actionCorrect: { en: "Correct", ar: "تصحيح" },
  missingLabel: { en: "What's missing", ar: "المطلوب" },
  nextStepsLabel: { en: "What you can try", ar: "ما يمكنك تجربته" },
  bucket_DECIDE_NOW: { en: "Decide now", ar: "قرّر الآن" },
  bucket_APPROVE: {
    en: "Waiting for approval",
    ar: "بانتظار الموافقة",
  },
  bucket_REVIEW_TODAY: { en: "Review today", ar: "راجع اليوم" },
  bucket_FYI: { en: "For your information", ar: "للعلم" },
  bucket_WATCHING: { en: "Watching", ar: "قيد المتابعة" },
};

const LOCAL_ERROR_MESSAGES: Record<string, LocalizedText> = {
  FEATURE_DISABLED: {
    en: "The Today view is not switched on for this school yet. Ask an administrator to enable it.",
    ar: "عرض اليوم غير مفعّل لهذه المدرسة بعد. اطلب من المسؤول تفعيله.",
  },
  NOT_FOUND: {
    en: "That item was not found in your school.",
    ar: "لم يتم العثور على ذلك العنصر في مدرستك.",
  },
  INVALID_REQUEST: {
    en: "That request could not be processed. Check the details and try again.",
    ar: "تعذرت معالجة ذلك الطلب. تحقق من التفاصيل وحاول مرة أخرى.",
  },
};

function tx(key: string, locale: string): string {
  const pair = TEXT[key];
  if (!pair) return key;
  return pickText(pair, locale);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== ""
    ? value.trim()
    : null;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asBoolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is string =>
      typeof item === "string" && item.trim() !== "",
  );
}

function firstString(...values: unknown[]): string | null {
  for (const value of values) {
    const text = asString(value);
    if (text) return text;
  }
  return null;
}

function isTodayBucket(value: string): value is TodayBucket {
  return (TODAY_BUCKETS as readonly string[]).includes(value);
}

export interface TodayCardModel {
  cardId: string;
  signalId: string | null;
  bucket: TodayBucket;
  title: string;
  summary: string;
  whySeeingThis: string;
  sourceType: string;
  sourceId: string;
  priority: number;
  evidenceCount: number;
  dueDate: string | null;
  approvalId: string | null;
}

export interface PushBudgetModel {
  used: number | null;
  limit: number | null;
  remaining: number | null;
}

export interface QuietHoursModel {
  active: boolean | null;
  start: string | null;
  end: string | null;
}

export interface TodayModel {
  generatedAt: string | null;
  cards: TodayCardModel[];
  counts: Record<TodayBucket, number>;
  empty: boolean;
  emptyMessage: string | null;
  lowSignal: boolean;
  lowSignalMessage: string | null;
  rhythmNote: string | null;
  schoolDay: boolean | null;
  localDate: string | null;
  pushBudget: PushBudgetModel | null;
  quietHours: QuietHoursModel | null;
}

export interface TodayPlainError {
  code: string;
  headline: string;
  detail: string | null;
  missing: string[];
  nextSteps: string[];
  requestId: string | null;
}

export type FeedbackViewState =
  | { status: "idle" }
  | { status: "pending"; action: FeedbackAction }
  | { status: "success"; action: FeedbackAction }
  | { status: "error"; action: FeedbackAction; error: TodayPlainError };

export type TodaySurfaceState =
  | { status: "loading" }
  | { status: "error"; error: TodayPlainError }
  | { status: "ready"; data: TodayModel };

export function todayEndpoint(baseUrl?: string): string {
  const base = (baseUrl ?? DEFAULT_TODAY_BASE_URL).replace(/\/+$/, "");
  return `${base}/today`;
}

export function feedbackEndpoint(signalId: string, baseUrl?: string): string {
  const base = (baseUrl ?? DEFAULT_TODAY_BASE_URL).replace(/\/+$/, "");
  return `${base}/proactive/signals/${encodeURIComponent(signalId)}/feedback`;
}

function normalizeCard(raw: unknown): TodayCardModel | null {
  const rec = asRecord(raw);
  if (!rec) return null;
  const cardId = asString(rec.card_id) ?? asString(rec.signal_id);
  if (!cardId) return null;
  const bucketRaw = (asString(rec.bucket) ?? "").toUpperCase();
  if (!isTodayBucket(bucketRaw)) return null;
  const sourceType = asString(rec.source_type) ?? "source";
  const sourceId = asString(rec.source_id) ?? cardId;
  const explicitSignalId = asString(rec.signal_id);
  const signalId =
    explicitSignalId ??
    (cardId.startsWith("sig-") || sourceType === "signal" ? cardId : null);
  const evidenceIds = asStringList(rec.evidence_ids);
  const evidenceCountRaw = asNumber(rec.evidence_count);
  const evidenceCount =
    evidenceCountRaw !== null
      ? Math.max(0, Math.trunc(evidenceCountRaw))
      : evidenceIds.length;
  return {
    cardId,
    signalId,
    bucket: bucketRaw,
    title: asString(rec.title) ?? "",
    summary: asString(rec.summary) ?? "",
    whySeeingThis: asString(rec.why_seeing_this) ?? "",
    sourceType,
    sourceId,
    priority: asNumber(rec.priority) ?? 0,
    evidenceCount,
    dueDate: asString(rec.due_date),
    approvalId: asString(rec.approval_id),
  };
}

function emptyCounts(): Record<TodayBucket, number> {
  return {
    DECIDE_NOW: 0,
    APPROVE: 0,
    REVIEW_TODAY: 0,
    FYI: 0,
    WATCHING: 0,
  };
}

function formatHour(value: unknown): string | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    const hour = Math.trunc(value);
    if (hour >= 0 && hour <= 23) return `${String(hour).padStart(2, "0")}:00`;
    return null;
  }
  return asString(value);
}

function normalizePushBudget(
  raw: Record<string, unknown>,
): PushBudgetModel | null {
  const node =
    asRecord(raw.push_budget) ??
    asRecord(raw.push) ??
    asRecord(raw.notifications);
  if (node) {
    const used = asNumber(
      node.used ?? node.used_today ?? node.count ?? node.sent,
    );
    const limit = asNumber(
      node.limit ?? node.daily_limit ?? node.max_per_day ?? node.budget ?? node.total,
    );
    const remaining = asNumber(node.remaining ?? node.left);
    if (used !== null || limit !== null || remaining !== null) {
      return { used, limit, remaining };
    }
  }
  const rawBudget = asNumber(raw.push_budget);
  if (rawBudget !== null) {
    return { used: null, limit: rawBudget, remaining: null };
  }
  const used = asNumber(raw.push_used_today ?? raw.push_used);
  const limit = asNumber(
    raw.push_limit ?? raw.push_budget_per_day ?? raw.push_budget_limit,
  );
  const remaining = asNumber(raw.push_remaining);
  if (used !== null || limit !== null || remaining !== null) {
    return { used, limit, remaining };
  }
  return null;
}

function normalizeQuietHours(
  raw: Record<string, unknown>,
): QuietHoursModel | null {
  const value = raw.quiet_hours;
  if (typeof value === "boolean") {
    return { active: value, start: null, end: null };
  }
  const node = asRecord(value);
  if (node) {
    const active = asBoolean(
      node.active ?? node.in_quiet_hours ?? node.is_active,
    );
    const start = formatHour(
      node.start ?? node.start_hour ?? node.quiet_start_hour,
    );
    const end = formatHour(node.end ?? node.end_hour ?? node.quiet_end_hour);
    if (active !== null || start !== null || end !== null) {
      return { active, start, end };
    }
  }
  const active = asBoolean(raw.in_quiet_hours ?? raw.quiet_hours_active);
  const start = formatHour(raw.quiet_start_hour ?? raw.quiet_hours_start);
  const end = formatHour(raw.quiet_end_hour ?? raw.quiet_hours_end);
  if (active !== null || start !== null || end !== null) {
    return { active, start, end };
  }
  return null;
}

export function normalizeTodayPayload(payload: unknown): TodayModel {
  const root = asRecord(payload) ?? {};
  const rawCards = Array.isArray(root.cards) ? root.cards : [];
  const cards: TodayCardModel[] = [];
  for (const item of rawCards) {
    const card = normalizeCard(item);
    if (card) cards.push(card);
  }
  cards.sort(
    (a, b) =>
      BUCKET_ORDER[a.bucket] - BUCKET_ORDER[b.bucket] ||
      b.priority - a.priority ||
      a.cardId.localeCompare(b.cardId),
  );
  const computed = emptyCounts();
  for (const card of cards) computed[card.bucket] += 1;
  const rawCounts = asRecord(root.counts);
  const counts = emptyCounts();
  for (const bucket of TODAY_BUCKETS) {
    const apiValue = rawCounts ? asNumber(rawCounts[bucket]) : null;
    counts[bucket] =
      apiValue !== null ? Math.max(0, Math.trunc(apiValue)) : computed[bucket];
  }
  const signalLevel = (asString(root.signal_level) ?? "").toLowerCase();
  const lowSignal =
    asBoolean(root.low_signal) ?? (signalLevel === "low" || signalLevel === "low_signal");
  return {
    generatedAt: asString(root.generated_at),
    cards,
    counts,
    empty: (asBoolean(root.empty) ?? false) || cards.length === 0,
    emptyMessage: asString(root.empty_message),
    lowSignal,
    lowSignalMessage: asString(
      root.low_signal_message ?? root.low_signal_note,
    ),
    rhythmNote: asString(root.rhythm_note),
    schoolDay: asBoolean(root.school_day),
    localDate: asString(root.local_date),
    pushBudget: normalizePushBudget(root),
    quietHours: normalizeQuietHours(root),
  };
}

export class TodayRequestError extends Error {
  readonly code: string;
  readonly status: number;
  readonly rawMessage: string | null;
  readonly missing: string[];
  readonly nextSteps: string[];
  readonly requestId: string | null;

  constructor(params: {
    code: string;
    status: number;
    rawMessage?: string | null;
    missing?: string[];
    nextSteps?: string[];
    requestId?: string | null;
  }) {
    super(params.rawMessage ?? params.code);
    this.name = "TodayRequestError";
    this.code = params.code;
    this.status = params.status;
    this.rawMessage = params.rawMessage ?? null;
    this.missing = params.missing ?? [];
    this.nextSteps = params.nextSteps ?? [];
    this.requestId = params.requestId ?? null;
  }
}

function extractErrorEnvelope(payload: unknown): {
  code: string | null;
  message: string | null;
  missing: string[];
  nextSteps: string[];
  requestId: string | null;
} {
  const root = asRecord(payload);
  if (!root) {
    return {
      code: null,
      message: null,
      missing: [],
      nextSteps: [],
      requestId: null,
    };
  }
  const detailRecord = asRecord(root.detail);
  const detailString = typeof root.detail === "string" ? root.detail : null;
  const source = detailRecord ?? root;
  return {
    code: firstString(
      source.code,
      root.code,
      source.error_code,
      root.error_code,
      source.error,
      root.error,
    ),
    message: firstString(
      source.message,
      root.message,
      detailString,
      source.reason,
      root.reason,
    ),
    missing: asStringList(source.missing ?? root.missing),
    nextSteps: asStringList(source.next_steps ?? root.next_steps),
    requestId: firstString(
      source.request_id,
      root.request_id,
      source.requestId,
      root.requestId,
    ),
  };
}

function errorFromPayload(payload: unknown, status: number): TodayRequestError {
  const extracted = extractErrorEnvelope(payload);
  let code = extracted.code ? extracted.code.toUpperCase() : null;
  if (!code) {
    if (status === 401) code = "AUTH_REQUIRED";
    else if (status === 403) code = "FORBIDDEN";
    else if (status === 408) code = "TIMEOUT";
    else if (status === 429) code = "RATE_LIMITED";
    else if (status >= 400) code = "HTTP_ERROR";
    else code = "UNKNOWN_ERROR";
  }
  return new TodayRequestError({
    code,
    status,
    rawMessage: extracted.message,
    missing: extracted.missing,
    nextSteps: extracted.nextSteps,
    requestId: extracted.requestId,
  });
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
}

function isAbortError(error: unknown): boolean {
  return (
    error instanceof Error &&
    (error.name === "AbortError" || error.name === "TimeoutError")
  );
}

async function parseJsonSafe(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

async function requestJson(options: {
  url: string;
  init: RequestInit;
  fetchImpl?: TodayFetchLike;
}): Promise<unknown> {
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const controller =
    typeof AbortController !== "undefined" ? new AbortController() : null;
  const init: RequestInit = {
    ...options.init,
    ...(controller ? { signal: controller.signal } : {}),
  };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeoutPromise = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      controller?.abort();
      reject(new TodayRequestError({ code: "TIMEOUT", status: 0 }));
    }, REQUEST_TIMEOUT_MS);
  });
  try {
    const response = await Promise.race([
      fetchImpl(options.url, init),
      timeoutPromise,
    ]);
    const status = typeof response.status === "number" ? response.status : 0;
    const ok =
      typeof response.ok === "boolean"
        ? response.ok
        : status >= 200 && status < 300;
    const payload = await parseJsonSafe(response);
    const root = asRecord(payload);
    const statusText = (root ? asString(root.status) : null)?.toLowerCase();
    const refusal =
      statusText === "refused" ||
      statusText === "refusal" ||
      statusText === "error";
    if (!ok || refusal) throw errorFromPayload(payload, status);
    return payload;
  } catch (error) {
    if (error instanceof TodayRequestError) throw error;
    if (isAbortError(error)) {
      throw new TodayRequestError({ code: "TIMEOUT", status: 0 });
    }
    throw new TodayRequestError({ code: "NETWORK_ERROR", status: 0 });
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

export function plainTodayError(
  code: string | null | undefined,
  locale?: string | null,
  rawMessage?: string | null,
): string {
  const loc = resolveLocale(locale);
  const normalized = (code ?? "").trim().toUpperCase();
  const local = normalized ? LOCAL_ERROR_MESSAGES[normalized] : undefined;
  if (local) return pickText(local, loc);
  if (normalized) {
    const plain = plainErrorMessage(normalized, loc, rawMessage);
    if (plain && !isMachineCodeHeadline(plain)) return plain;
    return plainErrorMessage("UNKNOWN_ERROR", loc);
  }
  const cleaned = rawMessage ? plainRefusalText(rawMessage) : "";
  if (cleaned && !isMachineCodeHeadline(cleaned)) return cleaned;
  return plainErrorMessage("UNKNOWN_ERROR", loc);
}

export function normalizeTodayError(
  error: unknown,
  locale?: string | null,
): TodayPlainError {
  const loc = resolveLocale(locale);
  if (error instanceof TodayRequestError) {
    const headline = plainTodayError(error.code, loc, error.rawMessage);
    const cleanedRaw = error.rawMessage ? plainRefusalText(error.rawMessage) : "";
    const detail =
      cleanedRaw &&
      !isMachineCodeHeadline(cleanedRaw) &&
      cleanedRaw !== headline
        ? cleanedRaw
        : null;
    return {
      code: error.code,
      headline,
      detail,
      missing: error.missing.map((item) => plainRefusalText(item)).filter(Boolean),
      nextSteps: error.nextSteps.map((item) => plainRefusalText(item)).filter(Boolean),
      requestId: error.requestId,
    };
  }
  if (error instanceof Error) {
    const cleaned = plainRefusalText(error.message);
    if (cleaned && !isMachineCodeHeadline(cleaned)) {
      return {
        code: "UNKNOWN_ERROR",
        headline: cleaned,
        detail: null,
        missing: [],
        nextSteps: [],
        requestId: null,
      };
    }
  }
  return {
    code: "UNKNOWN_ERROR",
    headline: plainErrorMessage("UNKNOWN_ERROR", loc),
    detail: null,
    missing: [],
    nextSteps: [],
    requestId: null,
  };
}

export function readCsrfToken(
  readCsrf?: () => string | null,
): string | null {
  if (readCsrf) {
    try {
      const value = readCsrf();
      return value && value.trim() ? value.trim() : null;
    } catch {
      return null;
    }
  }
  if (typeof document !== "undefined") {
    const match = document.cookie.match(/(?:^|;\s*)alan_csrf=([^;]+)/);
    if (match) {
      try {
        return decodeURIComponent(match[1]);
      } catch {
        return match[1];
      }
    }
  }
  return null;
}

export async function fetchToday(options: {
  fetchImpl?: TodayFetchLike;
  baseUrl?: string;
  locale?: string | null;
} = {}): Promise<TodayModel> {
  const payload = await requestJson({
    url: todayEndpoint(options.baseUrl),
    init: {
      method: "GET",
      credentials: "include",
      headers: { Accept: "application/json" },
    },
    fetchImpl: options.fetchImpl,
  });
  return normalizeTodayPayload(payload);
}

export interface FeedbackRequestBody {
  action: FeedbackAction;
  snooze_hours?: number;
  note?: string;
}

export function buildFeedbackBody(
  action: FeedbackAction,
  options: { snoozeHours?: number; note?: string } = {},
): FeedbackRequestBody {
  const body: FeedbackRequestBody = { action };
  if (action === "snooze") {
    body.snooze_hours =
      typeof options.snoozeHours === "number" &&
      Number.isFinite(options.snoozeHours) &&
      options.snoozeHours > 0
        ? Math.trunc(options.snoozeHours)
        : DEFAULT_SNOOZE_HOURS;
  }
  if (options.note && options.note.trim()) body.note = options.note.trim();
  return body;
}

export function buildFeedbackHeaders(
  csrfToken?: string | null,
  csrfHeader = "X-CSRF-Token",
): Record<string, string> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Content-Type": "application/json",
  };
  const token = csrfToken && csrfToken.trim() ? csrfToken.trim() : null;
  if (token) headers[csrfHeader] = token;
  return headers;
}

export async function submitSignalFeedback(options: {
  signalId: string;
  action: FeedbackAction;
  fetchImpl?: TodayFetchLike;
  baseUrl?: string;
  csrfToken?: string | null;
  readCsrf?: () => string | null;
  csrfHeader?: string;
  snoozeHours?: number;
  note?: string;
}): Promise<Record<string, unknown>> {
  const token =
    options.csrfToken !== undefined
      ? options.csrfToken
      : readCsrfToken(options.readCsrf);
  const payload = await requestJson({
    url: feedbackEndpoint(options.signalId, options.baseUrl),
    init: {
      method: "POST",
      credentials: "include",
      headers: buildFeedbackHeaders(token, options.csrfHeader),
      body: JSON.stringify(
        buildFeedbackBody(options.action, {
          snoozeHours: options.snoozeHours,
          note: options.note,
        }),
      ),
    },
    fetchImpl: options.fetchImpl,
  });
  return asRecord(payload) ?? {};
}

export function bucketLabel(
  bucket: TodayBucket,
  locale?: string | null,
): string {
  return tx(`bucket_${bucket}`, resolveLocale(locale));
}

export function feedbackActionLabel(
  action: FeedbackAction,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  switch (action) {
    case "accept":
      return tx("actionAccept", loc);
    case "dismiss":
      return tx("actionDismiss", loc);
    case "snooze":
      return tx("actionSnooze", loc);
    case "correct":
      return tx("actionCorrect", loc);
  }
}

export function priorityLabel(
  priority: number,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  if (priority >= 70) return tx("priorityHigh", loc);
  if (priority >= 40) return tx("priorityMedium", loc);
  return tx("priorityRoutine", loc);
}

export function evidenceLabel(
  count: number,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  const n = Math.max(0, Math.trunc(count));
  if (n === 0) return tx("evidenceZero", loc);
  if (loc === "ar") {
    return n === 1 ? "سجل دعم واحد" : `سجلات دعم: ${n}`;
  }
  return n === 1 ? "1 supporting record" : `${n} supporting records`;
}

export function pushBudgetLabel(
  budget: PushBudgetModel,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  if (budget.used !== null && budget.limit !== null) {
    return loc === "ar"
      ? `ميزانية الإشعارات: استُخدم ${budget.used} من ${budget.limit} اليوم`
      : `Push budget: ${budget.used} of ${budget.limit} used today`;
  }
  if (budget.remaining !== null) {
    return loc === "ar"
      ? `ميزانية الإشعارات: بقي ${budget.remaining} اليوم`
      : `Push budget: ${budget.remaining} remaining today`;
  }
  if (budget.limit !== null) {
    return loc === "ar"
      ? `ميزانية الإشعارات: ${budget.limit} يومياً`
      : `Push budget: ${budget.limit} per day`;
  }
  if (budget.used !== null) {
    return loc === "ar"
      ? `ميزانية الإشعارات: استُخدم ${budget.used} اليوم`
      : `Push budget: ${budget.used} used today`;
  }
  return loc === "ar"
    ? "ميزانية الإشعارات: قيد المتابعة"
    : "Push budget: tracking today's sends";
}

export function quietHoursLabel(
  quiet: QuietHoursModel,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  if (quiet.start && quiet.end) {
    const range = `${quiet.start}–${quiet.end}`;
    if (quiet.active === true) {
      return loc === "ar"
        ? `ساعات الهدوء مفعّلة (${range}) — يتم إيقاف الإشعارات غير العاجلة.`
        : `Quiet hours are active (${range}) — non-urgent notifications are held.`;
    }
    if (quiet.active === false) {
      return loc === "ar"
        ? `ساعات الهدوء غير مفعّلة الآن (${range}).`
        : `Quiet hours are off right now (${range}).`;
    }
    return loc === "ar" ? `ساعات الهدوء: ${range}` : `Quiet hours: ${range}`;
  }
  if (quiet.active === true) return tx("quietActive", loc);
  if (quiet.active === false) return tx("quietInactive", loc);
  return tx("quietHours", loc);
}

export function sourceHref(
  card: Pick<TodayCardModel, "sourceType" | "sourceId" | "approvalId">,
): string {
  const path = `#/source/${encodeURIComponent(card.sourceType)}/${encodeURIComponent(card.sourceId)}`;
  return card.approvalId
    ? `${path}?approval_id=${encodeURIComponent(card.approvalId)}`
    : path;
}

function sourceLinkLabel(card: TodayCardModel, locale: string): string {
  if (card.sourceType.toLowerCase() === "approval") {
    return tx("sourceLinkApproval", locale);
  }
  return tx("sourceLinkDefault", locale);
}

function rhythmText(note: string | null, locale: string): string | null {
  if (!note) return null;
  if (locale === "ar" && note.trim().toLowerCase() === "school day") {
    return "يوم دراسي";
  }
  return note;
}

function emptyBodyText(message: string | null, locale: string): string {
  if (message) {
    const cleaned = plainRefusalText(message);
    if (
      locale === "ar" &&
      /no items need your attention/i.test(cleaned)
    ) {
      return tx("emptyBody", locale);
    }
    if (cleaned) return cleaned;
  }
  return tx("emptyBody", locale);
}

function CardFeedbackControls({
  card,
  locale,
  state,
  onFeedback,
}: {
  card: TodayCardModel;
  locale: string;
  state: FeedbackViewState;
  onFeedback?: (card: TodayCardModel, action: FeedbackAction) => void;
}): ReactElement {
  const hasSignal = Boolean(card.signalId);
  const pending = state.status === "pending";
  return (
    <div
      className="alan-today-feedback"
      role="group"
      aria-label={`${tx("feedbackLabel", locale)}: ${card.title}`}
      data-signal-id={card.signalId ?? undefined}
      data-feedback-available={hasSignal ? "true" : "false"}
    >
      <div className="alan-today-feedback-actions">
        {FEEDBACK_ACTIONS.map((action) => (
          <button
            key={action}
            type="button"
            className="alan-today-action"
            data-today-action={action}
            disabled={!hasSignal || pending}
            onClick={() => {
              if (hasSignal) onFeedback?.(card, action);
            }}
            aria-label={`${feedbackActionLabel(action, locale)} — ${card.title}`}
          >
            {feedbackActionLabel(action, locale)}
          </button>
        ))}
      </div>
      {!hasSignal ? (
        <p
          className="alan-today-feedback-unavailable"
          data-feedback-unavailable="true"
        >
          {tx("feedbackUnavailable", locale)}
        </p>
      ) : (
        <p className="alan-today-feedback-note">{tx("feedbackNote", locale)}</p>
      )}
      {state.status === "pending" ? (
        <p
          className="alan-today-feedback-status"
          role="status"
          aria-live="polite"
        >
          {tx("feedbackBusy", locale)}
        </p>
      ) : null}
      {state.status === "success" ? (
        <p
          className="alan-today-feedback-ok"
          role="status"
          aria-live="polite"
        >
          {tx("feedbackSuccess", locale)}
        </p>
      ) : null}
      {state.status === "error" ? (
        <div
          className="alan-today-feedback-error"
          role="alert"
          data-refusal-code={state.error.code}
        >
          <p>{tx("feedbackErrorTitle", locale)}</p>
          <p>{state.error.headline}</p>
          {state.error.detail ? <p>{state.error.detail}</p> : null}
        </div>
      ) : null}
    </div>
  );
}

function CardItem({
  card,
  locale,
  feedback,
  onFeedback,
}: {
  card: TodayCardModel;
  locale: string;
  feedback: FeedbackViewState;
  onFeedback?: (card: TodayCardModel, action: FeedbackAction) => void;
}): ReactElement {
  return (
    <li
      className="alan-today-card"
      data-bucket={card.bucket}
      data-card-id={card.cardId}
      data-source-type={card.sourceType}
      data-source-id={card.sourceId}
      data-priority={card.priority}
      data-evidence-count={card.evidenceCount}
      data-signal-id={card.signalId ?? undefined}
      data-approval-id={card.approvalId ?? undefined}
    >
      <div className="alan-today-card-top">
        <span className="alan-today-pill" data-bucket-pill={card.bucket}>
          {bucketLabel(card.bucket, locale)}
        </span>
        <span className="alan-today-priority" data-priority-label>
          {priorityLabel(card.priority, locale)}
        </span>
      </div>
      <h3 className="alan-today-card-title">{card.title}</h3>
      {card.summary ? (
        <p className="alan-today-card-summary">{card.summary}</p>
      ) : null}
      <p className="alan-today-why">
        <strong className="alan-today-why-label">
          {tx("whySeeing", locale)}
        </strong>{" "}
        <span>{card.whySeeingThis}</span>
      </p>
      <div className="alan-today-card-foot">
        <a
          className="alan-today-source"
          href={sourceHref(card)}
          data-source-link
          data-source-type={card.sourceType}
          data-source-id={card.sourceId}
          data-approval-id={card.approvalId ?? undefined}
          aria-label={`${tx("sourceLinkAria", locale)}: ${card.title}`}
        >
          {sourceLinkLabel(card, locale)}
        </a>
        <span
          className="alan-today-evidence"
          data-evidence-count={card.evidenceCount}
        >
          {evidenceLabel(card.evidenceCount, locale)}
        </span>
        {card.dueDate ? (
          <span className="alan-today-due" data-due-date={card.dueDate}>
            {tx("due", locale)} {formatDate(card.dueDate)}
          </span>
        ) : null}
      </div>
      <CardFeedbackControls
        card={card}
        locale={locale}
        state={feedback}
        onFeedback={onFeedback}
      />
    </li>
  );
}

export interface TodaySurfaceViewProps {
  state: TodaySurfaceState;
  locale: Locale;
  actorRole?: string | null;
  feedback?: Record<string, FeedbackViewState>;
  onRetry?: () => void;
  onFeedback?: (card: TodayCardModel, action: FeedbackAction) => void;
}

export function TodaySurfaceView({
  state,
  locale,
  actorRole = null,
  feedback = {},
  onRetry,
  onFeedback,
}: TodaySurfaceViewProps): ReactElement {
  const loc = resolveLocale(locale);
  const dir = direction(loc);
  const header = (
    <header className="alan-today-head">
      <p className="alan-today-eyebrow">{tx("eyebrow", loc)}</p>
      <h1 id="alan-today-title" className="alan-today-title">
        {tx("title", loc)}
      </h1>
      <p className="alan-today-subtitle">{tx("subtitle", loc)}</p>
    </header>
  );

  if (state.status === "loading") {
    return (
      <section
        className="alan-today"
        lang={loc}
        dir={dir}
        data-locale={loc}
        data-dir={dir}
        data-state="loading"
        aria-labelledby="alan-today-title"
        aria-busy="true"
      >
        {header}
        <div
          className="alan-today-state alan-today-loading"
          role="status"
          aria-live="polite"
          data-state="loading"
        >
          <div className="alan-today-spinner" aria-hidden="true" />
          <h2 className="alan-today-state-title">
            {tx("loadingTitle", loc)}
          </h2>
          <p className="alan-today-state-body">{tx("loadingBody", loc)}</p>
        </div>
      </section>
    );
  }

  if (state.status === "error") {
    const error = state.error;
    return (
      <section
        className="alan-today"
        lang={loc}
        dir={dir}
        data-locale={loc}
        data-dir={dir}
        data-state="error"
        aria-labelledby="alan-today-title"
      >
        {header}
        <div
          className="alan-today-state alan-today-error"
          role="alert"
          data-state="error"
          data-refusal-code={error.code}
        >
          <h2 className="alan-today-state-title">
            {tx("errorTitle", loc)}
          </h2>
          <p className="alan-today-error-headline">{error.headline}</p>
          {error.detail ? (
            <p className="alan-today-error-detail">{error.detail}</p>
          ) : null}
          {error.missing.length > 0 ? (
            <div className="alan-today-error-section">
              <h3>{tx("missingLabel", loc)}</h3>
              <ul>
                {error.missing.map((item, index) => (
                  <li key={`${item}-${index}`}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {error.nextSteps.length > 0 ? (
            <div className="alan-today-error-section">
              <h3>{tx("nextStepsLabel", loc)}</h3>
              <ul>
                {error.nextSteps.map((item, index) => (
                  <li key={`${item}-${index}`}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className="alan-today-actions">
            <button
              type="button"
              className="alan-today-button"
              onClick={onRetry}
            >
              {tx("retry", loc)}
            </button>
          </div>
        </div>
      </section>
    );
  }

  const data = state.data;
  const rhythm = rhythmText(data.rhythmNote, loc);
  const metaChips: ReactElement[] = [];
  if (data.generatedAt) {
    metaChips.push(
      <span
        key="generated"
        className="alan-today-chip"
        data-generated-at={data.generatedAt}
      >
        {tx("asOf", loc)} {formatDateTime(data.generatedAt)}
      </span>,
    );
  }
  if (actorRole) {
    metaChips.push(
      <span
        key="role"
        className="alan-today-chip"
        data-actor-role={actorRole}
      >
        {tx("roleContext", loc)} {roleLabel(actorRole, loc)}
      </span>,
    );
  }
  if (rhythm) {
    metaChips.push(
      <span key="rhythm" className="alan-today-chip" data-rhythm-note>
        {rhythm}
      </span>,
    );
  }
  if (data.localDate) {
    metaChips.push(
      <span
        key="local-date"
        className="alan-today-chip"
        data-local-date={data.localDate}
      >
        {data.localDate}
      </span>,
    );
  }
  if (data.pushBudget) {
    metaChips.push(
      <span
        key="push-budget"
        className="alan-today-chip"
        data-push-budget="true"
      >
        {pushBudgetLabel(data.pushBudget, loc)}
      </span>,
    );
  }
  if (data.quietHours) {
    metaChips.push(
      <span
        key="quiet-hours"
        className="alan-today-chip"
        data-quiet-hours="true"
      >
        {quietHoursLabel(data.quietHours, loc)}
      </span>,
    );
  }

  const isEmpty = data.empty || data.cards.length === 0;

  return (
    <section
      className="alan-today"
      lang={loc}
      dir={dir}
      data-locale={loc}
      data-dir={dir}
      data-state="ready"
      aria-labelledby="alan-today-title"
    >
      {header}

      {metaChips.length > 0 ? (
        <div className="alan-today-meta" aria-label={tx("metaLabel", loc)}>
          {metaChips}
        </div>
      ) : null}

      {data.lowSignal ? (
        <div
          className="alan-today-low-signal"
          role="status"
          aria-live="polite"
          data-low-signal="true"
        >
          <span className="alan-today-tag">{tx("lowSignalTag", loc)}</span>
          <h2 className="alan-today-low-signal-title">
            {tx("lowSignalTitle", loc)}
          </h2>
          <p>
            {data.lowSignalMessage
              ? plainRefusalText(data.lowSignalMessage)
              : tx("lowSignalBody", loc)}
          </p>
        </div>
      ) : null}

      {isEmpty ? (
        <div
          className="alan-today-state alan-today-empty"
          role="status"
          aria-live="polite"
          data-empty="true"
        >
          <h2 className="alan-today-state-title">{tx("emptyTitle", loc)}</h2>
          <p className="alan-today-state-body">
            {emptyBodyText(data.emptyMessage, loc)}
          </p>
        </div>
      ) : (
        <>
          <ul
            className="alan-today-counts"
            aria-label={tx("bucketCountsLabel", loc)}
          >
            {TODAY_BUCKETS.map((bucket) => (
              <li
                key={bucket}
                className="alan-today-count"
                data-bucket={bucket}
              >
                <span className="alan-today-count-num">
                  {data.counts[bucket]}
                </span>
                <span className="alan-today-count-label">
                  {bucketLabel(bucket, loc)}
                </span>
              </li>
            ))}
          </ul>

          <div className="alan-today-buckets">
            {TODAY_BUCKETS.map((bucket) => {
              const cards = data.cards.filter(
                (card) => card.bucket === bucket,
              );
              if (cards.length === 0) return null;
              const headingId = `alan-today-bucket-${bucket}`;
              return (
                <section
                  key={bucket}
                  className="alan-today-bucket"
                  data-today-bucket={bucket}
                  aria-labelledby={headingId}
                >
                  <div className="alan-today-bucket-head">
                    <h2 id={headingId} className="alan-today-bucket-title">
                      {bucketLabel(bucket, loc)}
                    </h2>
                    <span
                      className="alan-today-bucket-count"
                      aria-label={`${cards.length} ${bucketLabel(bucket, loc)}`}
                    >
                      {cards.length}
                    </span>
                  </div>
                  <ul className="alan-today-cards">
                    {cards.map((card) => (
                      <CardItem
                        key={card.cardId}
                        card={card}
                        locale={loc}
                        feedback={
                          feedback[card.cardId] ?? { status: "idle" }
                        }
                        onFeedback={onFeedback}
                      />
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}

export interface TodaySurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: TodayFetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

export function TodaySurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: TodaySurfaceProps): ReactElement {
  const loc = resolveLocale(locale);
  const [state, setState] = useState<TodaySurfaceState>({
    status: "loading",
  });
  const [feedback, setFeedback] = useState<
    Record<string, FeedbackViewState>
  >({});
  const [reloadKey, setReloadKey] = useState(0);
  const actorKey = `${actor.groupId ?? ""}:${actor.schoolId}:${actor.actorId}`;

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });
    fetchToday({ fetchImpl, baseUrl, locale: loc })
      .then((data) => {
        if (!cancelled) setState({ status: "ready", data });
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setState({ status: "error", error: normalizeTodayError(error, loc) });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [actorKey, loc, fetchImpl, baseUrl, reloadKey]);

  const handleRetry = useCallback(() => {
    setReloadKey((value) => value + 1);
  }, []);

  const handleFeedback = useCallback(
    async (card: TodayCardModel, action: FeedbackAction) => {
      if (!card.signalId) {
        setFeedback((prev) => ({
          ...prev,
          [card.cardId]: {
            status: "error",
            action,
            error: {
              code: "FEEDBACK_UNAVAILABLE",
              headline: tx("feedbackUnavailable", loc),
              detail: null,
              missing: [],
              nextSteps: [],
              requestId: null,
            },
          },
        }));
        return;
      }
      setFeedback((prev) => ({
        ...prev,
        [card.cardId]: { status: "pending", action },
      }));
      try {
        await submitSignalFeedback({
          signalId: card.signalId,
          action,
          fetchImpl,
          baseUrl,
          csrfToken: readCsrfToken(readCsrf),
        });
        setFeedback((prev) => ({
          ...prev,
          [card.cardId]: { status: "success", action },
        }));
      } catch (error) {
        setFeedback((prev) => ({
          ...prev,
          [card.cardId]: {
            status: "error",
            action,
            error: normalizeTodayError(error, loc),
          },
        }));
      }
    },
    [baseUrl, fetchImpl, loc, readCsrf],
  );

  return (
    <TodaySurfaceView
      state={state}
      locale={loc}
      actorRole={actor.roles[0] ?? null}
      feedback={feedback}
      onRetry={handleRetry}
      onFeedback={handleFeedback}
    />
  );
}

export default TodaySurface;
