import { DEFAULT_ENTERPRISE_FLAGS } from "../features";
import { direction, resolveLocale, type Locale } from "../i18n/i18n";
import {
  EnterpriseApiError,
  errorCodeFor,
  type EnterpriseHost,
  type EnterpriseMeta,
  type HostEmbedInfo,
  type MessagePair,
  type ThemeInfo,
} from "./api";

export interface SessionActor {
  actorId: string;
  actorType: string;
  groupId?: string;
  schoolId: string;
  roles: string[];
  scopes: string[];
}

export type SessionPhase =
  | "booting"
  | "anonymous"
  | "authenticated"
  | "expired"
  | "error";

export type SessionNotice = "signed_out" | "signed_in" | "session_verified";

export interface SessionState {
  phase: SessionPhase;
  actor: SessionActor | null;
  authMethod: string | null;
  expiresAt: string | null;
  meta: EnterpriseMeta | null;
  host: EnterpriseHost | null;
  hostEmbed: HostEmbedInfo | null;
  flags: Record<string, boolean>;
  locale: Locale;
  direction: "rtl" | "ltr";
  timezone: string | null;
  busy: boolean;
  notice: SessionNotice | null;
  errorCode: string | null;
}

export interface SessionApi {
  getMeta(): Promise<EnterpriseMeta>;
  getHost(): Promise<EnterpriseHost>;
  whoami(): Promise<unknown>;
  launch(assertion: string): Promise<unknown>;
  verify(): Promise<unknown>;
  revoke(): Promise<unknown>;
  configureSession?(config: {
    csrfCookieName?: string | null;
    csrfHeader?: string | null;
  }): void;
}

export interface SessionStoreDeps {
  api: SessionApi;
  initialLocale?: string | null;
  now?: () => number;
}

export type HostLaunchOutcome = "ignored" | "launched" | "failed";

export const HOST_LAUNCH_MESSAGE_TYPE = "alan:host-launch";
export const HOST_LAUNCH_MESSAGE_TYPES: readonly string[] = [
  HOST_LAUNCH_MESSAGE_TYPE,
  "alan.launch",
  "alan:launch",
];

export interface SessionStore {
  getState(): SessionState;
  subscribe(listener: (state: SessionState) => void): () => void;
  bootstrap(): Promise<SessionState>;
  launch(assertion: string): Promise<boolean>;
  verify(): Promise<boolean>;
  revoke(): Promise<boolean>;
  handleHostMessage(origin: string, data: unknown): Promise<HostLaunchOutcome>;
  setLocale(locale: string): void;
  clearNotice(): void;
  checkExpiry(): boolean;
}

export const APP_MESSAGE_PAIR_FALLBACK: MessagePair = {
  en: "I can't complete that request right now; please review the details and try again.",
  ar: "لا أستطيع إكمال هذا الطلب الآن؛ يرجى مراجعة التفاصيل والمحاولة مرة أخرى.",
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string" && item.trim() !== "");
}

export function normalizeActor(payload: unknown): SessionActor | null {
  const root = asRecord(payload);
  if (!root) return null;
  const actorSource = asRecord(root.actor) ?? root;
  const actorId = asString(actorSource.actor_id) ?? asString(actorSource.id);
  const schoolId = asString(actorSource.school_id);
  if (!actorId || !schoolId) return null;
  const groupId = asString(actorSource.group_id);
  return {
    actorId,
    actorType: asString(actorSource.actor_type) ?? "user",
    ...(groupId ? { groupId } : {}),
    schoolId,
    roles: asStringArray(actorSource.roles),
    scopes: asStringArray(actorSource.scopes),
  };
}

function extractAuthMethod(payload: unknown): string | null {
  const root = asRecord(payload);
  if (!root) return null;
  const actor = asRecord(root.actor);
  return asString(root.auth_method) ?? asString(actor?.auth_method);
}

function extractExpiresAt(payload: unknown): string | null {
  const root = asRecord(payload);
  if (!root) return null;
  return asString(root.expires_at);
}

function extractTheme(payload: unknown): ThemeInfo | null {
  const root = asRecord(payload);
  if (!root) return null;
  const theme = asRecord(root.theme);
  if (!theme) return null;
  const locale = asString(theme.locale);
  const timezone = asString(theme.timezone);
  if (!locale && !timezone) return null;
  return { ...(locale ? { locale } : {}), ...(timezone ? { timezone } : {}) };
}

export function mergeEnterpriseFlags(
  metaFlags: Record<string, boolean> | null | undefined,
): Record<string, boolean> {
  const merged: Record<string, boolean> = { ...DEFAULT_ENTERPRISE_FLAGS };
  if (metaFlags && typeof metaFlags === "object") {
    for (const [key, value] of Object.entries(metaFlags)) {
      if (typeof value === "boolean") merged[key] = value;
    }
  }
  return merged;
}

export function isExpiredAt(expiresAt: string | null | undefined, nowMs: number): boolean {
  if (!expiresAt) return false;
  const parsed = Date.parse(expiresAt);
  if (Number.isNaN(parsed)) return false;
  return parsed <= nowMs;
}

function isAnonymousCode(code: string): boolean {
  const upper = code.toUpperCase();
  return upper === "AUTH_REQUIRED" || upper === "UNAUTHENTICATED";
}

function isExpiredCode(code: string): boolean {
  const upper = code.toUpperCase();
  return (
    upper.includes("EXPIRED") ||
    upper === "INVALID_SESSION" ||
    upper === "INVALID_TOKEN"
  );
}

function toApiError(error: unknown): EnterpriseApiError {
  if (error instanceof EnterpriseApiError) return error;
  const code = errorCodeFor(error);
  return new EnterpriseApiError(code, 0, "http");
}

function createInitialState(initialLocale?: string | null): SessionState {
  const locale = resolveLocale(initialLocale);
  return {
    phase: "booting",
    actor: null,
    authMethod: null,
    expiresAt: null,
    meta: null,
    host: null,
    hostEmbed: null,
    flags: mergeEnterpriseFlags(undefined),
    locale,
    direction: direction(locale),
    timezone: null,
    busy: false,
    notice: null,
    errorCode: null,
  };
}

function normalizeAncestors(ancestors: unknown): string[] {
  if (Array.isArray(ancestors)) {
    return ancestors
      .filter((item): item is string => typeof item === "string")
      .map((item) => item.trim())
      .filter(Boolean);
  }
  if (typeof ancestors === "string") {
    return ancestors
      .split(/[\s,]+/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [];
}

/** Strict origin allowlist check for host-embedded postMessage launches. */
export function isAllowedHostOrigin(
  origin: string | null | undefined,
  ancestors: unknown,
): boolean {
  const value = (origin ?? "").trim();
  if (!value || value === "null") return false;
  let parsedOrigin: string;
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") return false;
    if (url.origin !== value) return false;
    parsedOrigin = url.origin;
  } catch {
    return false;
  }
  const allowlist = normalizeAncestors(ancestors);
  if (allowlist.length === 0) return false;
  for (const entry of allowlist) {
    if (entry === "*") return true;
    if (entry === parsedOrigin) return true;
    try {
      const candidate = new URL(entry);
      if (
        (candidate.protocol === "http:" || candidate.protocol === "https:") &&
        candidate.origin === parsedOrigin
      ) {
        return true;
      }
    } catch {
      /* Ignore malformed allowlist entries. */
    }
  }
  return false;
}

export function createSessionStore(deps: SessionStoreDeps): SessionStore {
  const api = deps.api;
  const now = deps.now ?? (() => Date.now());
  let state = createInitialState(deps.initialLocale);
  const listeners = new Set<(state: SessionState) => void>();
  let bootstrapInFlight: Promise<SessionState> | null = null;

  const emit = (): void => {
    for (const listener of [...listeners]) listener(state);
  };

  const setState = (patch: Partial<SessionState>): void => {
    state = { ...state, ...patch };
    emit();
  };

  const localePatch = (nextLocale: Locale): Pick<SessionState, "locale" | "direction"> => ({
    locale: nextLocale,
    direction: direction(nextLocale),
  });

  const runBootstrap = async (): Promise<SessionState> => {
    setState({ phase: "booting", busy: true, errorCode: null, notice: null });
    try {
      const [meta, host] = await Promise.all([api.getMeta(), api.getHost()]);
      const flags = mergeEnterpriseFlags(meta?.feature_flags);
      const initialLocale = resolveLocale(host?.theme?.locale ?? state.locale);
      api.configureSession?.({
        csrfCookieName: host?.session?.csrf_cookie_name ?? null,
        csrfHeader: host?.session?.csrf_header ?? null,
      });
      setState({
        meta,
        host,
        hostEmbed: host?.host_embed ?? null,
        flags,
        ...localePatch(initialLocale),
        timezone: host?.theme?.timezone ?? null,
        authMethod: null,
        expiresAt: null,
        errorCode: null,
        notice: null,
      });

      try {
        const who = await api.whoami();
        const actor = normalizeActor(who);
        if (!actor) {
          setState({
            phase: "error",
            actor: null,
            authMethod: null,
            expiresAt: null,
            busy: false,
            errorCode: "INVALID_SESSION_RESPONSE",
          });
          return state;
        }
        const expiresAt = extractExpiresAt(who);
        const authMethod = extractAuthMethod(who) ?? "session";
        if (expiresAt && isExpiredAt(expiresAt, now())) {
          setState({
            phase: "expired",
            actor: null,
            authMethod,
            expiresAt,
            busy: false,
            errorCode: null,
            notice: null,
          });
          return state;
        }
        const whoTheme = extractTheme(who);
        const locale = resolveLocale(whoTheme?.locale ?? initialLocale);
        setState({
          phase: "authenticated",
          actor,
          authMethod,
          expiresAt,
          ...localePatch(locale),
          timezone: whoTheme?.timezone ?? host?.theme?.timezone ?? null,
          busy: false,
          errorCode: null,
          notice: null,
        });
      } catch (error) {
        const apiError = toApiError(error);
        if (apiError.kind === "auth_required" && isAnonymousCode(apiError.code)) {
          setState({
            phase: "anonymous",
            actor: null,
            authMethod: null,
            expiresAt: null,
            busy: false,
            errorCode: null,
            notice: null,
          });
        } else if (apiError.kind === "auth_required" || isExpiredCode(apiError.code)) {
          setState({
            phase: "expired",
            actor: null,
            authMethod: null,
            expiresAt: null,
            busy: false,
            errorCode: null,
            notice: null,
          });
        } else {
          setState({
            phase: "error",
            actor: null,
            authMethod: null,
            expiresAt: null,
            busy: false,
            errorCode: apiError.code,
            notice: null,
          });
        }
      }
    } catch (error) {
      const apiError = toApiError(error);
      setState({
        phase: "error",
        actor: null,
        authMethod: null,
        expiresAt: null,
        busy: false,
        errorCode: apiError.code,
        notice: null,
      });
    }
    return state;
  };

  const bootstrap = (): Promise<SessionState> => {
    if (!bootstrapInFlight) {
      bootstrapInFlight = runBootstrap().finally(() => {
        bootstrapInFlight = null;
      });
    }
    return bootstrapInFlight;
  };

  const launch = async (assertion: string): Promise<boolean> => {
    const raw = typeof assertion === "string" ? assertion : "";
    if (raw.trim() === "") {
      setState({ busy: false, notice: null, errorCode: "AUTH_REQUIRED" });
      return false;
    }
    setState({ busy: true, notice: null, errorCode: null });
    try {
      const response = await api.launch(raw);
      const actor = normalizeActor(response);
      if (!actor) {
        setState({
          busy: false,
          notice: null,
          errorCode: "INVALID_SESSION_RESPONSE",
          phase: state.actor ? "authenticated" : "error",
        });
        return false;
      }
      const expiresAt = extractExpiresAt(response);
      const authMethod = extractAuthMethod(response) ?? "host_launch";
      const theme = extractTheme(response);
      const locale = resolveLocale(theme?.locale ?? state.locale);
      if (expiresAt && isExpiredAt(expiresAt, now())) {
        setState({
          phase: "expired",
          actor: null,
          authMethod,
          expiresAt,
          timezone: theme?.timezone ?? state.timezone,
          ...localePatch(locale),
          busy: false,
          notice: null,
          errorCode: null,
        });
        return false;
      }
      setState({
        phase: "authenticated",
        actor,
        authMethod,
        expiresAt,
        timezone: theme?.timezone ?? state.timezone,
        ...localePatch(locale),
        busy: false,
        notice: "signed_in",
        errorCode: null,
      });
      return true;
    } catch (error) {
      const apiError = toApiError(error);
      setState({
        phase: state.actor ? "authenticated" : "error",
        busy: false,
        notice: null,
        errorCode: apiError.code,
      });
      return false;
    }
  };

  const verify = async (): Promise<boolean> => {
    if (!state.actor) return false;
    setState({ busy: true, notice: null, errorCode: null });
    try {
      const raw = asRecord(await api.verify());
      if (!raw || raw.ok !== true) {
        const code = asString(raw?.code) ?? "INVALID_SESSION";
        const status = (asString(raw?.status) ?? "").toLowerCase();
        if (
          isExpiredCode(code) ||
          isAnonymousCode(code) ||
          status.includes("expired") ||
          status.includes("invalid") ||
          status.includes("unauth") ||
          status.includes("anonymous")
        ) {
          setState({
            phase: "expired",
            actor: null,
            authMethod: null,
            expiresAt: null,
            busy: false,
            notice: null,
            errorCode: null,
          });
        } else {
          setState({ busy: false, notice: null, errorCode: code });
        }
        return false;
      }
      const actor = normalizeActor(raw) ?? state.actor;
      const expiresAt = extractExpiresAt(raw) ?? state.expiresAt;
      if (expiresAt && isExpiredAt(expiresAt, now())) {
        setState({
          phase: "expired",
          actor: null,
          authMethod: null,
          expiresAt,
          busy: false,
          notice: null,
          errorCode: null,
        });
        return false;
      }
      setState({
        phase: "authenticated",
        actor,
        authMethod: extractAuthMethod(raw) ?? state.authMethod,
        expiresAt,
        busy: false,
        notice: "session_verified",
        errorCode: null,
      });
      return true;
    } catch (error) {
      const apiError = toApiError(error);
      if (apiError.kind === "auth_required") {
        setState({
          phase: "expired",
          actor: null,
          authMethod: null,
          expiresAt: null,
          busy: false,
          notice: null,
          errorCode: null,
        });
        return false;
      }
      setState({ busy: false, notice: null, errorCode: apiError.code });
      return false;
    }
  };

  const revoke = async (): Promise<boolean> => {
    setState({ busy: true, notice: null, errorCode: null });
    try {
      await api.revoke();
      setState({
        phase: "anonymous",
        actor: null,
        authMethod: null,
        expiresAt: null,
        busy: false,
        notice: "signed_out",
        errorCode: null,
      });
      return true;
    } catch (error) {
      const apiError = toApiError(error);
      if (apiError.kind === "auth_required") {
        setState({
          phase: "anonymous",
          actor: null,
          authMethod: null,
          expiresAt: null,
          busy: false,
          notice: "signed_out",
          errorCode: null,
        });
        return true;
      }
      setState({ busy: false, notice: null, errorCode: apiError.code });
      return false;
    }
  };

  const handleHostMessage = async (
    origin: string,
    data: unknown,
  ): Promise<HostLaunchOutcome> => {
    const embed = state.hostEmbed;
    if (!embed || embed.enabled !== true) return "ignored";
    if (!isAllowedHostOrigin(origin, embed.frame_ancestors)) return "ignored";
    const record = asRecord(data);
    if (!record) return "ignored";
    const type = asString(record.type);
    if (!type || !HOST_LAUNCH_MESSAGE_TYPES.includes(type)) return "ignored";
    const assertion = asString(record.assertion);
    if (!assertion) return "ignored";
    const ok = await launch(assertion);
    return ok ? "launched" : "failed";
  };

  const setLocale = (locale: string): void => {
    setState(localePatch(resolveLocale(locale)));
  };

  const clearNotice = (): void => {
    if (state.notice !== null) setState({ notice: null });
  };

  const checkExpiry = (): boolean => {
    if (state.phase !== "authenticated" || !state.expiresAt) return false;
    if (!isExpiredAt(state.expiresAt, now())) return false;
    setState({
      phase: "expired",
      actor: null,
      authMethod: null,
      expiresAt: state.expiresAt,
      busy: false,
      notice: null,
      errorCode: null,
    });
    return true;
  };

  return {
    getState: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    bootstrap,
    launch,
    verify,
    revoke,
    handleHostMessage,
    setLocale,
    clearNotice,
    checkExpiry,
  };
}

export interface HostMessageWindowLike {
  addEventListener(
    type: "message",
    listener: (event: MessageEvent) => void,
  ): void;
  removeEventListener(
    type: "message",
    listener: (event: MessageEvent) => void,
  ): void;
  parent?: unknown;
}

export function attachHostMessageListener(
  store: SessionStore,
  win?: HostMessageWindowLike | null,
): () => void {
  const target =
    win ?? (typeof window !== "undefined" ? (window as unknown as HostMessageWindowLike) : null);
  if (!target || typeof target.addEventListener !== "function") return () => {};
  const listener = (event: MessageEvent): void => {
    if (target.parent && event.source !== undefined && event.source !== target.parent) {
      return;
    }
    void store.handleHostMessage(event.origin, event.data);
  };
  target.addEventListener("message", listener);
  return () => {
    target.removeEventListener("message", listener);
  };
}
