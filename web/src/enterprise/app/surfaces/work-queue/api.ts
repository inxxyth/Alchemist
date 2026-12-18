import {
  EnterpriseApiError,
  plainErrorMessage,
  type EnterpriseErrorKind,
} from "../../api";
import type {
  ApprovalItem,
  ApprovalsResponse,
  CompleteTaskInput,
  CreateHandoffInput,
  CreateHandoffResponse,
  CreateTaskInput,
  DecisionResponse,
  DecisionsResponse,
  ExecuteApprovalResponse,
  HandoffsResponse,
  NotificationActionResponse,
  NotificationsResponse,
  StageApprovalInput,
  TasksResponse,
  WorkItem,
  WorkQueueApiOptions,
} from "./types";

export const WORK_QUEUE_API_BASE = "/api/enterprise/v1";
export const CSRF_COOKIE_NAME = "alan_csrf";
export const CSRF_HEADER_NAME = "X-CSRF-Token";

const PROTECTED_PAYLOAD_KEYS = new Set([
  "group_id",
  "tenant_id",
  "school_id",
  "actor_id",
  "actor_type",
  "role_ids",
  "roles",
  "scopes",
]);

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
}

function defaultReadCsrf(): string | null {
  if (typeof document === "undefined" || !document.cookie) return null;
  for (const part of document.cookie.split(";")) {
    const idx = part.indexOf("=");
    if (idx < 0) continue;
    if (part.slice(0, idx).trim() !== CSRF_COOKIE_NAME) continue;
    const raw = part.slice(idx + 1).trim();
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }
  return null;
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
  const list = value.filter(
    (entry): entry is string => typeof entry === "string" && entry.trim() !== "",
  );
  return list.length > 0 ? list : undefined;
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

function classify(code: string, status: number, statusLabel?: string): EnterpriseErrorKind {
  const upper = code.toUpperCase();
  if (upper.includes("CSRF")) return "csrf";
  if (upper.includes("TENANT")) return "tenant";
  if (
    status === 401 ||
    upper === "AUTH_REQUIRED" ||
    upper === "UNAUTHENTICATED" ||
    upper.includes("SESSION_EXPIRED")
  ) {
    return "auth_required";
  }
  if (statusLabel === "refused" || statusLabel === "refusal") return "refusal";
  if (status === 403 || upper === "FORBIDDEN" || upper === "ACL_DENIED") return "forbidden";
  if (upper === "TIMEOUT") return "timeout";
  if (upper === "NETWORK_ERROR") return "network";
  return "http";
}

function normalizeError(payload: unknown, status: number): EnterpriseApiError {
  const root = asRecord(payload);
  const detailRecord = root ? asRecord(root.detail) : null;
  const detailString = root && typeof root.detail === "string" ? root.detail : undefined;
  const source = detailRecord ?? root;
  const code = firstString(
    source?.code,
    source?.error_code,
    source?.error,
    root?.code,
    root?.error_code,
    root?.error,
  );
  const message = firstString(
    source?.message,
    source?.detail,
    detailString,
    source?.reason,
    root?.message,
    root?.reason,
  );
  const requestId = firstString(
    source?.request_id,
    source?.requestId,
    root?.request_id,
    root?.requestId,
  );
  const statusLabel = firstString(root?.status, source?.status);
  const isRefusal = statusLabel === "refused" || statusLabel === "refusal";
  let fallbackCode = "HTTP_ERROR";
  if (status === 0) fallbackCode = "NETWORK_ERROR";
  else if (status === 401) fallbackCode = "AUTH_REQUIRED";
  else if (status === 403) fallbackCode = "FORBIDDEN";
  else if (status === 408) fallbackCode = "TIMEOUT";
  else if (status === 429) fallbackCode = "RATE_LIMITED";
  const resolvedCode =
    code ?? (isRefusal || statusLabel === "error" ? "NO_EVIDENCE" : fallbackCode);
  return new EnterpriseApiError(
    resolvedCode,
    status,
    classify(resolvedCode, status, statusLabel),
    message,
    requestId,
    {
      missing: stringList(source?.missing ?? root?.missing),
      nextSteps: stringList(source?.next_steps ?? root?.next_steps),
    },
  );
}

function compactBody(body: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(body)) {
    if (value === undefined) continue;
    out[key] = value;
  }
  return out;
}

export interface WorkQueueApi {
  listTasks(params?: { status?: string; ownerId?: string }): Promise<TasksResponse>;
  createTask(input: CreateTaskInput): Promise<WorkItem>;
  completeTask(itemId: string, input?: CompleteTaskInput): Promise<WorkItem>;
  listHandoffs(): Promise<HandoffsResponse>;
  createHandoff(input: CreateHandoffInput): Promise<CreateHandoffResponse>;
  listDecisions(): Promise<DecisionsResponse>;
  listApprovals(): Promise<ApprovalsResponse>;
  getApproval(approvalId: string): Promise<ApprovalItem>;
  stageApproval(input: StageApprovalInput): Promise<ApprovalItem>;
  approveApproval(
    approvalId: string,
    reason?: string,
    expectedContentHash?: string,
  ): Promise<DecisionResponse>;
  rejectApproval(approvalId: string, reason: string): Promise<DecisionResponse>;
  requestChanges(approvalId: string, reason: string): Promise<DecisionResponse>;
  executeApproval(approvalId: string, approvalToken?: string): Promise<ExecuteApprovalResponse>;
  retryApproval(approvalId: string, approvalToken?: string): Promise<ExecuteApprovalResponse>;
  listNotifications(): Promise<NotificationsResponse>;
  dismissNotification(notificationId: string): Promise<NotificationActionResponse>;
  acknowledgeNotification(notificationId: string): Promise<NotificationActionResponse>;
}

export function createWorkQueueApi(options: WorkQueueApiOptions = {}): WorkQueueApi {
  const baseUrl = (options.baseUrl ?? WORK_QUEUE_API_BASE).replace(/\/+$/, "");
  const fetchImpl: FetchLike = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? defaultReadCsrf;

  async function request<T>(
    method: "GET" | "POST",
    path: string,
    body?: Record<string, unknown>,
  ): Promise<T> {
    const url = `${baseUrl}${path}`;
    const headers: Record<string, string> = { Accept: "application/json" };
    const init: RequestInit = { method, credentials: "include", headers };
    if (method !== "GET") {
      const token = readCsrf();
      if (token) headers[CSRF_HEADER_NAME] = token;
    }
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }

    let response: Response;
    try {
      response = await fetchImpl(url, init);
    } catch {
      throw new EnterpriseApiError("NETWORK_ERROR", 0, "network");
    }

    const payload = await readJson(response);
    const status = typeof response.status === "number" ? response.status : 0;
    const ok = typeof response.ok === "boolean" ? response.ok : status >= 200 && status < 300;
    const root = asRecord(payload);
    const label = root ? firstString(root.status) : undefined;
    const refused = label === "refused" || label === "refusal" || label === "error";
    if (!ok || refused) throw normalizeError(payload, status);
    if (payload === undefined || payload === null) return {} as T;
    return payload as T;
  }

  function enc(value: string): string {
    return encodeURIComponent(value);
  }

  return {
    listTasks(params) {
      const query: string[] = [];
      if (params?.status) query.push(`status=${enc(params.status)}`);
      if (params?.ownerId) query.push(`owner_id=${enc(params.ownerId)}`);
      const suffix = query.length > 0 ? `?${query.join("&")}` : "";
      return request<TasksResponse>("GET", `/work-queue/tasks${suffix}`);
    },

    createTask(input) {
      const body = compactBody({
        title: input.title,
        source: input.source,
        owner_id: input.owner_id,
        due_at: input.due_at,
        evidence_refs: input.evidence_refs,
        approval_id: input.approval_id,
        requires_gate: input.requires_gate,
        note: input.note,
      });
      return request<WorkItem>("POST", "/work-queue/tasks", body);
    },

    completeTask(itemId, input) {
      const body = compactBody({
        note: input?.note,
        outcome_ref: input?.outcome_ref,
      });
      return request<WorkItem>("POST", `/work-queue/tasks/${enc(itemId)}/complete`, body);
    },

    listHandoffs() {
      return request<HandoffsResponse>("GET", "/work-queue/handoffs");
    },

    createHandoff(input) {
      return request<CreateHandoffResponse>("POST", "/work-queue/handoffs", {
        item_id: input.item_id,
        to_owner_id: input.to_owner_id,
        reason: input.reason,
      });
    },

    listDecisions() {
      return request<DecisionsResponse>("GET", "/work-queue/decisions");
    },

    listApprovals() {
      return request<ApprovalsResponse>("GET", "/approvals");
    },

    getApproval(approvalId) {
      return request<ApprovalItem>("GET", `/approvals/${enc(approvalId)}`);
    },

    async stageApproval(input) {
      const badKeys = Object.keys(input.payload ?? {}).filter((key) =>
        PROTECTED_PAYLOAD_KEYS.has(key),
      );
      if (badKeys.length > 0) {
        throw new EnterpriseApiError(
          "UNTRUSTED_CONTEXT",
          403,
          "forbidden",
          "School, role and identity details come from your signed-in session and cannot be supplied in the approval payload.",
        );
      }
      const body = compactBody({
        action_type: input.action_type,
        action_class: input.action_class,
        autonomy_level: input.autonomy_level,
        payload: input.payload,
        destination: input.destination,
        recipients: input.recipients ?? [],
        idempotency_key: input.idempotency_key,
        expires_at: input.expires_at,
        expires_in_minutes: input.expires_in_minutes,
        recommendation: input.recommendation,
        risk_notes: input.risk_notes,
        evidence_ids: input.evidence_ids,
        metric_definitions: input.metric_definitions,
        policy_checks: input.policy_checks,
      });
      return request<ApprovalItem>("POST", "/approvals", body);
    },

    approveApproval(approvalId, reason, expectedContentHash) {
      const body = compactBody({
        reason: reason ?? "",
        expected_content_hash: expectedContentHash,
      });
      return request<DecisionResponse>(
        "POST",
        `/approvals/${enc(approvalId)}/approve`,
        body,
      );
    },

    rejectApproval(approvalId, reason) {
      return request<DecisionResponse>(
        "POST",
        `/approvals/${enc(approvalId)}/reject`,
        { reason },
      );
    },

    requestChanges(approvalId, reason) {
      return request<DecisionResponse>(
        "POST",
        `/approvals/${enc(approvalId)}/request-changes`,
        { reason },
      );
    },

    executeApproval(approvalId, approvalToken) {
      const body = compactBody({ approval_token: approvalToken });
      return request<ExecuteApprovalResponse>(
        "POST",
        `/approvals/${enc(approvalId)}/execute`,
        body,
      );
    },

    retryApproval(approvalId, approvalToken) {
      const body = compactBody({ approval_token: approvalToken });
      return request<ExecuteApprovalResponse>(
        "POST",
        `/approvals/${enc(approvalId)}/retry`,
        body,
      );
    },

    listNotifications() {
      return request<NotificationsResponse>("GET", "/notifications");
    },

    dismissNotification(notificationId) {
      return request<NotificationActionResponse>(
        "POST",
        `/notifications/${enc(notificationId)}/dismiss`,
        {},
      );
    },

    acknowledgeNotification(notificationId) {
      return request<NotificationActionResponse>(
        "POST",
        `/notifications/${enc(notificationId)}/acknowledge`,
        {},
      );
    },
  };
}

export function queueErrorCode(error: unknown): string {
  if (error instanceof EnterpriseApiError) return error.code;
  return "UNKNOWN_ERROR";
}

export function queueErrorText(error: unknown, locale?: string | null): string {
  if (error instanceof EnterpriseApiError) return error.userMessage(locale);
  if (error instanceof Error) {
    const cleaned = error.message.trim();
    if (cleaned && !/^[A-Z][A-Z0-9_]+$/.test(cleaned)) return cleaned;
  }
  return plainErrorMessage("UNKNOWN_ERROR", locale);
}

export function isRefusalError(error: unknown): boolean {
  if (!(error instanceof EnterpriseApiError)) return false;
  if (error.kind === "refusal") return true;
  return /^(NO_EVIDENCE|REFUSAL|REFUSED|POLICY_|NOT_ALLOWED|BLOCKED)/.test(error.code);
}
