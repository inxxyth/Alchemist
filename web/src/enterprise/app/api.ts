import { ENTERPRISE_API_PREFIX } from "../api/client";
import {
  isMachineCodeHeadline,
  refusalHeadline,
  resolveLocale,
} from "../i18n/i18n";
import { plainRefusalText } from "../plain";

export interface EnterpriseMeta {
  api_version: string;
  service: string;
  environment: string;
  feature_flags: Record<string, boolean>;
}

export interface HostEmbedInfo {
  enabled: boolean;
  frame_ancestors?: string[];
  csp_frame_ancestors?: string;
  x_frame_options?: string;
}

export interface HostSessionInfo {
  cookie_name: string;
  cookie_http_only: boolean;
  cookie_same_site: string;
  cookie_secure: boolean;
  csrf_cookie_name: string;
  csrf_header: string;
  session_ttl_seconds: number;
}

export interface ThemeInfo {
  locale?: string;
  timezone?: string;
}

export interface EnterpriseHost {
  host_embed?: HostEmbedInfo;
  session: HostSessionInfo;
  theme: ThemeInfo | null;
  launch_endpoint: string;
}

export interface ActorFields {
  actor_id: string;
  actor_type: string;
  group_id?: string;
  school_id: string;
  roles: string[];
  scopes: string[];
}

export interface WhoamiResponse extends Partial<ActorFields> {
  actor?: Partial<ActorFields> & { auth_method?: string };
  auth_method?: string;
  expires_at?: string | null;
  theme?: ThemeInfo | null;
}

export interface LaunchResponse extends ActorFields {
  status: "authenticated";
  theme: ThemeInfo | null;
  expires_at: string;
  auth_method?: string;
}

export interface VerifyResponse extends Partial<ActorFields> {
  ok: boolean;
  status?: string;
  actor?: Partial<ActorFields>;
  auth_method?: string;
  expires_at?: string | null;
  code?: string;
}

export interface RevokeResponse {
  status: "revoked";
  actor_id: string;
}

export interface GroupSsoResponse extends Partial<ActorFields> {
  status: "selected";
  actor?: Partial<ActorFields>;
  auth_method?: string;
  expires_at?: string | null;
  theme?: ThemeInfo | null;
}

export interface ErrorEnvelope {
  status: "error";
  code: string;
  message: string;
  request_id?: string;
  details?: unknown;
}

export type EnterpriseErrorKind =
  | "auth_required"
  | "forbidden"
  | "tenant"
  | "csrf"
  | "timeout"
  | "network"
  | "http"
  | "refusal";

export type MessagePair = { en: string; ar: string };

const SYSTEM_MESSAGES: Record<string, MessagePair> = {
  AUTH_REQUIRED: {
    en: "You're not signed in yet. Open this page from your school workspace or sign in again.",
    ar: "لم تسجل الدخول بعد. افتح هذه الصفحة من مساحة عمل مدرستك أو سجّل الدخول مرة أخرى.",
  },
  UNAUTHENTICATED: {
    en: "You're not signed in yet. Open this page from your school workspace or sign in again.",
    ar: "لم تسجل الدخول بعد. افتح هذه الصفحة من مساحة عمل مدرستك أو سجّل الدخول مرة أخرى.",
  },
  INVALID_SESSION: {
    en: "Your session is no longer valid. Please sign in again.",
    ar: "لم تعد جلسة الدخول صالحة. يرجى تسجيل الدخول مرة أخرى.",
  },
  INVALID_TOKEN: {
    en: "Your sign-in could not be confirmed. Please sign in again.",
    ar: "تعذر تأكيد تسجيل الدخول. يرجى تسجيل الدخول مرة أخرى.",
  },
  SESSION_EXPIRED: {
    en: "Your session has expired. Please sign in again from your school workspace.",
    ar: "انتهت صلاحية جلسة الدخول. يرجى تسجيل الدخول مرة أخرى من مساحة عمل مدرستك.",
  },
  CSRF_MISSING: {
    en: "Your session needs a security check. Refresh the page and try again.",
    ar: "تحتاج جلسة الدخول إلى فحص أمني. حدّث الصفحة وحاول مرة أخرى.",
  },
  CSRF_INVALID: {
    en: "Your session needs a security check. Refresh the page and try again.",
    ar: "تحتاج جلسة الدخول إلى فحص أمني. حدّث الصفحة وحاول مرة أخرى.",
  },
  CSRF_FAILED: {
    en: "Your session needs a security check. Refresh the page and try again.",
    ar: "تحتاج جلسة الدخول إلى فحص أمني. حدّث الصفحة وحاول مرة أخرى.",
  },
  FORBIDDEN: {
    en: "Your role or scope does not allow that action in this workspace.",
    ar: "دورك أو نطاق صلاحياتك لا يسمح بهذا الإجراء في مساحة العمل هذه.",
  },
  HOST_EMBED_DENIED: {
    en: "This page can only be opened from inside your school workspace.",
    ar: "يمكن فتح هذه الصفحة فقط من داخل مساحة عمل مدرستك.",
  },
  TIMEOUT: {
    en: "The school service took too long to answer. Please try again.",
    ar: "استغرق نظام المدرسة وقتاً طويلاً للرد. يرجى المحاولة مرة أخرى.",
  },
  NETWORK_ERROR: {
    en: "I can't reach the school service right now. Check your connection and try again.",
    ar: "لا أستطيع الوصول إلى نظام المدرسة الآن. تحقق من اتصالك وحاول مرة أخرى.",
  },
  HTTP_ERROR: {
    en: "I can't complete that request right now. Please try again.",
    ar: "لا أستطيع إكمال هذا الطلب الآن. يرجى المحاولة مرة أخرى.",
  },
  RATE_LIMITED: {
    en: "There are too many requests right now. Wait a moment and try again.",
    ar: "هناك طلبات كثيرة الآن. انتظر قليلاً وحاول مرة أخرى.",
  },
  INVALID_RESPONSE: {
    en: "The school service sent a reply I couldn't read. Please try again.",
    ar: "أرسل نظام المدرسة رداً تعذرت قراءته. يرجى المحاولة مرة أخرى.",
  },
  INVALID_SESSION_RESPONSE: {
    en: "I couldn't read your sign-in details from the school service. Please try again.",
    ar: "تعذرت قراءة تفاصيل تسجيل الدخول من نظام المدرسة. يرجى المحاولة مرة أخرى.",
  },
  UNKNOWN_ERROR: {
    en: "I can't complete that request right now; please review the details and try again.",
    ar: "لا أستطيع إكمال هذا الطلب الآن؛ يرجى مراجعة التفاصيل والمحاولة مرة أخرى.",
  },
};

const MACHINE_CODE_RE = /^[A-Z][A-Z0-9_]+$/;

/**
 * Translate any API/refusal code into a plain-language sentence.
 * Machine codes are never returned as the headline.
 */
export function plainErrorMessage(
  code: string | null | undefined,
  locale?: string | null,
  fallbackMessage?: string | null,
): string {
  const loc = resolveLocale(locale);
  const normalized = (code ?? "").trim().toUpperCase();
  if (normalized) {
    const system = SYSTEM_MESSAGES[normalized];
    if (system) return system[loc];
    if (isMachineCodeHeadline(normalized) || MACHINE_CODE_RE.test(normalized)) {
      return refusalHeadline(normalized, loc);
    }
  }
  const cleaned = fallbackMessage ? plainRefusalText(fallbackMessage) : "";
  if (cleaned && !isMachineCodeHeadline(cleaned) && !MACHINE_CODE_RE.test(cleaned)) {
    return cleaned;
  }
  return refusalHeadline(normalized || "UNKNOWN_ERROR", loc);
}

export class EnterpriseApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly kind: EnterpriseErrorKind;
  readonly requestId?: string;
  readonly missing?: string[];
  readonly nextSteps?: string[];
  private readonly fallbackMessage?: string | null;

  constructor(
    code: string,
    status: number,
    kind: EnterpriseErrorKind,
    fallbackMessage?: string | null,
    requestId?: string,
    extras?: { missing?: string[]; nextSteps?: string[] },
  ) {
    super(plainErrorMessage(code, "en", fallbackMessage));
    this.name = "EnterpriseApiError";
    this.code = code;
    this.status = status;
    this.kind = kind;
    this.fallbackMessage = fallbackMessage;
    this.requestId = requestId;
    this.missing = extras?.missing?.map(plainRefusalText);
    this.nextSteps = extras?.nextSteps?.map(plainRefusalText);
  }

  userMessage(locale?: string | null): string {
    return plainErrorMessage(this.code, locale, this.fallbackMessage);
  }
}

export function errorCodeFor(error: unknown): string {
  return error instanceof EnterpriseApiError ? error.code : "UNKNOWN_ERROR";
}

export function plainErrorMessageFor(error: unknown, locale?: string | null): string {
  if (error instanceof EnterpriseApiError) return error.userMessage(locale);
  if (error instanceof Error) {
    const cleaned = plainRefusalText(error.message);
    if (cleaned && !isMachineCodeHeadline(cleaned) && !MACHINE_CODE_RE.test(cleaned)) {
      return cleaned;
    }
  }
  return plainErrorMessage("UNKNOWN_ERROR", locale);
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface EnterpriseApiOptions {
  baseUrl?: string;
  fetchImpl?: FetchLike;
  timeoutMs?: number;
  csrfCookieName?: string;
  csrfHeader?: string;
  readCookie?: (name: string) => string | null;
  /** Kept in memory only; never persisted to storage, URLs or logs. */
  bearerToken?: string | null;
  /** Kept in memory only; never persisted to storage, URLs or logs. */
  apiKey?: string | null;
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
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

function isAbortError(error: unknown): boolean {
  return (
    error instanceof Error &&
    (error.name === "AbortError" || error.message === "The operation was aborted.")
  );
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function firstString(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === "string" && value.trim() !== "") return value;
  }
  return undefined;
}

function stringList(value: unknown): string[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const items = value.filter((item): item is string => typeof item === "string");
  return items.length > 0 ? items : undefined;
}

async function readResponseJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

function extractErrorPayload(payload: unknown): {
  code?: string;
  message?: string;
  requestId?: string;
  missing?: string[];
  nextSteps?: string[];
  status?: string;
} {
  const root = asRecord(payload);
  if (!root) return {};
  const detailRecord = asRecord(root.detail);
  const detailString = typeof root.detail === "string" ? root.detail : undefined;
  const source = detailRecord ?? root;
  const code = firstString(
    source.code,
    root.code,
    source.error_code,
    root.error_code,
    source.error,
    root.error,
  );
  const message = firstString(
    source.message,
    root.message,
    source.detail,
    detailString,
    source.reason,
    root.reason,
  );
  const requestId = firstString(
    source.request_id,
    root.request_id,
    source.requestId,
    root.requestId,
  );
  const missing = stringList(source.missing ?? root.missing);
  const nextSteps = stringList(source.next_steps ?? root.next_steps);
  const status = firstString(root.status, source.status);
  return { code, message, requestId, missing, nextSteps, status };
}

function classifyError(
  code: string,
  status: number,
  statusLabel: string | undefined,
): EnterpriseErrorKind {
  const upper = code.toUpperCase();
  if (upper.includes("CSRF")) return "csrf";
  if (upper.includes("TENANT")) return "tenant";
  if (
    upper === "AUTH_REQUIRED" ||
    upper === "UNAUTHENTICATED" ||
    upper.includes("SESSION_EXPIRED") ||
    upper === "INVALID_TOKEN" ||
    status === 401
  ) {
    return "auth_required";
  }
  if (statusLabel === "refused" || statusLabel === "refusal") return "refusal";
  if (status === 403 || upper === "ACL_DENIED" || upper === "FORBIDDEN") {
    return "forbidden";
  }
  if (upper === "TIMEOUT") return "timeout";
  if (upper === "NETWORK_ERROR") return "network";
  return "http";
}

export class EnterpriseApi {
  private readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;
  private readonly timeoutMs: number;
  private readonly readCookie: (name: string) => string | null;
  private csrfCookieName: string;
  private csrfHeader: string;
  private bearerToken: string | null;
  private apiKey: string | null;

  constructor(options: EnterpriseApiOptions = {}) {
    this.baseUrl = (options.baseUrl ?? ENTERPRISE_API_PREFIX).replace(/\/+$/, "");
    this.fetchImpl = options.fetchImpl ?? defaultFetch;
    this.timeoutMs = options.timeoutMs ?? 15000;
    this.readCookie = options.readCookie ?? defaultReadCookie;
    this.csrfCookieName = options.csrfCookieName ?? "alan_csrf";
    this.csrfHeader = options.csrfHeader ?? "X-CSRF-Token";
    this.bearerToken = options.bearerToken ?? null;
    this.apiKey = options.apiKey ?? null;
  }

  /** Adopt cookie/header names published by GET /host. Values are read per request. */
  configureSession(config: { csrfCookieName?: string | null; csrfHeader?: string | null }): void {
    if (config.csrfCookieName) this.csrfCookieName = config.csrfCookieName;
    if (config.csrfHeader) this.csrfHeader = config.csrfHeader;
  }

  /** Optional memory-only credentials; never written to storage or URLs. */
  setMemoryCredentials(credentials: { bearerToken?: string | null; apiKey?: string | null }): void {
    if (credentials.bearerToken !== undefined) this.bearerToken = credentials.bearerToken;
    if (credentials.apiKey !== undefined) this.apiKey = credentials.apiKey;
  }

  clearMemoryCredentials(): void {
    this.bearerToken = null;
    this.apiKey = null;
  }

  getMeta(): Promise<EnterpriseMeta> {
    return this.request<EnterpriseMeta>("GET", "/meta");
  }

  getHost(): Promise<EnterpriseHost> {
    return this.request<EnterpriseHost>("GET", "/host");
  }

  launch(assertion: string): Promise<LaunchResponse> {
    return this.request<LaunchResponse>("POST", "/auth/launch", { assertion });
  }

  whoami(): Promise<WhoamiResponse> {
    return this.request<WhoamiResponse>("GET", "/auth/whoami");
  }

  verify(): Promise<VerifyResponse> {
    return this.request<VerifyResponse>("POST", "/auth/verify");
  }

  revoke(): Promise<RevokeResponse> {
    return this.request<RevokeResponse>("POST", "/auth/revoke");
  }

  groupSso(assertion: string, schoolId: string): Promise<GroupSsoResponse> {
    return this.request<GroupSsoResponse>("POST", "/auth/group-sso", {
      assertion,
      school_id: schoolId,
    });
  }

  private async request<T>(
    method: "GET" | "POST",
    path: string,
    body?: unknown,
  ): Promise<T> {
    if (!path.startsWith("/")) {
      throw new EnterpriseApiError("INVALID_RESPONSE", 0, "http");
    }
    const url = `${this.baseUrl}${path}`;
    const headers: Record<string, string> = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (method !== "GET") {
      const csrfToken = this.readCookie(this.csrfCookieName);
      if (csrfToken) headers[this.csrfHeader] = csrfToken;
    }
    if (this.bearerToken) headers["Authorization"] = `Bearer ${this.bearerToken}`;
    if (this.apiKey) headers["X-API-Key"] = this.apiKey;

    const controller =
      typeof AbortController !== "undefined" ? new AbortController() : null;
    const init: RequestInit = {
      method,
      credentials: "include",
      headers,
    };
    if (controller) init.signal = controller.signal;
    if (body !== undefined) init.body = JSON.stringify(body);

    let timer: ReturnType<typeof setTimeout> | undefined;
    const timeoutMs = Math.max(1, this.timeoutMs);
    try {
      const timeoutPromise = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          controller?.abort();
          reject(new EnterpriseApiError("TIMEOUT", 0, "timeout"));
        }, timeoutMs);
      });
      const response = await Promise.race([
        this.fetchImpl(url, init),
        timeoutPromise,
      ]);
      return await this.handleResponse<T>(response);
    } catch (error) {
      if (error instanceof EnterpriseApiError) throw error;
      if (isAbortError(error)) {
        throw new EnterpriseApiError("TIMEOUT", 0, "timeout");
      }
      throw new EnterpriseApiError("NETWORK_ERROR", 0, "network");
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }

  private async handleResponse<T>(response: Response): Promise<T> {
    const status = typeof response.status === "number" ? response.status : 0;
    const ok =
      typeof response.ok === "boolean"
        ? response.ok
        : status >= 200 && status < 300;
    const payload = await readResponseJson(response);
    const extracted = extractErrorPayload(payload);
    const envelope = asRecord(payload);
    const isRefusalStatus =
      extracted.status === "refused" ||
      extracted.status === "refusal" ||
      extracted.status === "error";

    if (!ok || isRefusalStatus) {
      let fallbackCode = "HTTP_ERROR";
      if (status === 401) fallbackCode = "AUTH_REQUIRED";
      else if (status === 403) fallbackCode = "FORBIDDEN";
      else if (status === 408) fallbackCode = "TIMEOUT";
      else if (status === 429) fallbackCode = "RATE_LIMITED";
      else if (status === 0) fallbackCode = "INVALID_RESPONSE";
      const code =
        extracted.code ??
        (isRefusalStatus && extracted.status !== "error" ? "NO_EVIDENCE" : fallbackCode);
      const kind = classifyError(code, status, extracted.status);
      const requestId =
        extracted.requestId ??
        (envelope ? firstString(envelope.request_id) : undefined);
      throw new EnterpriseApiError(
        code,
        status,
        kind,
        extracted.message,
        requestId,
        { missing: extracted.missing, nextSteps: extracted.nextSteps },
      );
    }
    if (payload === undefined || payload === null) return {} as T;
    return payload as T;
  }
}
