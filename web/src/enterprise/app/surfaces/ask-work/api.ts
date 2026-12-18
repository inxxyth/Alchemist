import { plainErrorMessage } from "../../api";
import { resolveLocale } from "../../../i18n/i18n";
import {
  DEFAULT_API_BASE,
  buildThreadEventsRequest,
  type ThreadEventsRequest,
} from "./sse";
import type {
  AskWorkFetch,
  AskWorkMode,
  CreateThreadInput,
  CreateWorkTaskInput,
  DecisionLogEntry,
  HandoffWorkTaskInput,
  MessageSendResponse,
  RefusalPayload,
  WorkTask,
  WorkspaceCitation,
  WorkspaceMessage,
  WorkspaceOutput,
  WorkspaceSource,
  WorkspaceThread,
  WorkspaceToolTrace,
} from "./types";

export const CSRF_COOKIE_NAME = "alan_csrf";
export const CSRF_HEADER_NAME = "X-CSRF-Token";
export const DEFAULT_TIMEOUT_MS = 20000;

export interface AskWorkApiOptions {
  baseUrl?: string;
  fetchImpl?: AskWorkFetch;
  readCsrf?: () => string | null;
  timeoutMs?: number;
}

export class AskWorkApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly fallbackMessage?: string;
  readonly missing?: string[];
  readonly nextSteps?: string[];

  constructor(
    code: string,
    status: number,
    fallbackMessage?: string,
    extras?: { missing?: string[]; nextSteps?: string[] },
  ) {
    super(fallbackMessage || code);
    this.name = "AskWorkApiError";
    this.code = code;
    this.status = status;
    this.fallbackMessage = fallbackMessage;
    this.missing = extras?.missing;
    this.nextSteps = extras?.nextSteps;
  }

  userMessage(locale?: string | null): string {
    const loc = resolveLocale(locale);
    return plainErrorMessage(this.code, loc, this.fallbackMessage);
  }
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

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string");
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function optionalNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : undefined;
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

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
}

function isAbortError(error: unknown): boolean {
  return (
    error instanceof Error &&
    (error.name === "AbortError" || error.message === "The operation was aborted.")
  );
}

function normalizeMode(value: unknown): AskWorkMode {
  return typeof value === "string" && value.trim().toLowerCase() === "work"
    ? "work"
    : "chat_research";
}

function normalizeCitation(raw: unknown): WorkspaceCitation | null {
  const record = asRecord(raw);
  if (!record) return null;
  const citation: WorkspaceCitation = {};
  const source = optionalString(record.source);
  if (source) citation.source = source;
  const revision = optionalString(record.revision);
  if (revision) citation.revision = revision;
  const effective = optionalString(record.effective_date);
  if (effective) citation.effective_date = effective;
  const documentId = optionalString(record.document_id);
  if (documentId) citation.document_id = documentId;
  const clauseId = optionalString(record.clause_id);
  if (clauseId) citation.clause_id = clauseId;
  const snapshotId = optionalString(record.snapshot_id);
  if (snapshotId) citation.snapshot_id = snapshotId;
  return citation;
}

function normalizeToolTrace(raw: unknown): WorkspaceToolTrace {
  const record = asRecord(raw) ?? {};
  return {
    tool_name: optionalString(record.tool_name) ?? "",
    kind: optionalString(record.kind) ?? "",
    status: optionalString(record.status) ?? "",
    detail: optionalString(record.detail) ?? "",
  };
}

export function normalizeMessage(raw: unknown): WorkspaceMessage | null {
  const record = asRecord(raw);
  if (!record) return null;
  const citations = Array.isArray(record.citations)
    ? record.citations
        .map(normalizeCitation)
        .filter((item): item is WorkspaceCitation => item !== null)
    : [];
  const toolTrace = Array.isArray(record.tool_trace)
    ? record.tool_trace.map(normalizeToolTrace)
    : [];
  const message: WorkspaceMessage = {
    message_id: optionalString(record.message_id) ?? "",
    role: optionalString(record.role) ?? "assistant",
    content: optionalString(record.content) ?? "",
    citations,
    evidence_ids: stringList(record.evidence_ids),
    approval_ids: stringList(record.approval_ids),
    tool_trace: toolTrace,
    follow_ups: stringList(record.follow_ups),
  };
  const createdAt = optionalString(record.created_at);
  if (createdAt) message.created_at = createdAt;
  const duration = optionalNumber(
    record.duration_ms ?? record.elapsed_ms ?? record.worked_ms,
  );
  if (duration !== undefined) message.duration_ms = duration;
  return message;
}

export function normalizeOutput(raw: unknown): WorkspaceOutput | null {
  const record = asRecord(raw);
  if (!record) return null;
  return {
    output_id: optionalString(record.output_id) ?? "",
    title: optionalString(record.title) ?? "",
    kind: optionalString(record.kind) ?? "",
    evidence_ids: stringList(record.evidence_ids),
    created_at: optionalString(record.created_at) ?? "",
  };
}

export function normalizeSource(raw: unknown): WorkspaceSource | null {
  const record = asRecord(raw);
  if (!record) return null;
  return {
    source_id: optionalString(record.source_id) ?? "",
    kind: optionalString(record.kind) ?? "",
    ref: optionalString(record.ref) ?? "",
    title: optionalString(record.title) ?? "",
    as_of: optionalString(record.as_of) ?? "",
  };
}

export function normalizeThread(raw: unknown): WorkspaceThread {
  const record = asRecord(raw);
  if (!record) {
    throw new AskWorkApiError("INVALID_RESPONSE", 0);
  }
  const threadId = firstString(record.thread_id);
  if (!threadId) {
    throw new AskWorkApiError("INVALID_RESPONSE", 0);
  }
  const projectId = firstString(record.project_id);
  const messages = Array.isArray(record.messages)
    ? record.messages
        .map(normalizeMessage)
        .filter((item): item is WorkspaceMessage => item !== null)
    : [];
  const outputs = Array.isArray(record.outputs)
    ? record.outputs
        .map(normalizeOutput)
        .filter((item): item is WorkspaceOutput => item !== null)
    : [];
  const sources = Array.isArray(record.sources)
    ? record.sources
        .map(normalizeSource)
        .filter((item): item is WorkspaceSource => item !== null)
    : [];
  const thread: WorkspaceThread = {
    thread_id: threadId,
    mode: normalizeMode(record.mode),
    title: optionalString(record.title) ?? "",
    project_id: projectId ?? null,
    messages,
    outputs,
    sources,
    approval_ids: stringList(record.approval_ids),
  };
  const space = asRecord(record.space);
  if (space) thread.space = space;
  const createdAt = optionalString(record.created_at);
  if (createdAt) thread.created_at = createdAt;
  const updatedAt = optionalString(record.updated_at);
  if (updatedAt) thread.updated_at = updatedAt;
  return thread;
}

function normalizeDecisionEntry(raw: unknown): DecisionLogEntry | null {
  const record = asRecord(raw);
  if (!record) return null;
  const entry: DecisionLogEntry = {};
  const sequence = optionalNumber(record.sequence);
  if (sequence !== undefined) entry.sequence = sequence;
  const at = optionalString(record.at);
  if (at) entry.at = at;
  const actorId = optionalString(record.actor_id);
  if (actorId) entry.actor_id = actorId;
  const event = optionalString(record.event);
  if (event) entry.event = event;
  const note = optionalString(record.note);
  if (note) entry.note = note;
  if (typeof record.approval_id === "string" || record.approval_id === null) {
    entry.approval_id = record.approval_id;
  }
  if (typeof record.outbox_id === "string" || record.outbox_id === null) {
    entry.outbox_id = record.outbox_id;
  }
  if (typeof record.outcome_ref === "string" || record.outcome_ref === null) {
    entry.outcome_ref = record.outcome_ref;
  }
  return entry;
}

export function normalizeWorkTask(raw: unknown): WorkTask {
  const record = asRecord(raw);
  if (!record) throw new AskWorkApiError("INVALID_RESPONSE", 0);
  const itemId = firstString(record.item_id);
  if (!itemId) throw new AskWorkApiError("INVALID_RESPONSE", 0);
  const task: WorkTask = {
    item_id: itemId,
    title: optionalString(record.title) ?? "",
    source: optionalString(record.source) ?? "",
    owner_id: optionalString(record.owner_id) ?? "",
    status: optionalString(record.status) ?? "",
    due_at:
      typeof record.due_at === "string" || record.due_at === null
        ? (record.due_at as string | null)
        : null,
    evidence_refs: stringList(record.evidence_refs),
    approval_id:
      typeof record.approval_id === "string" || record.approval_id === null
        ? (record.approval_id as string | null)
        : null,
    requires_gate: record.requires_gate === true,
    created_at: optionalString(record.created_at) ?? "",
    updated_at: optionalString(record.updated_at) ?? "",
    decision_log: Array.isArray(record.decision_log)
      ? record.decision_log
          .map(normalizeDecisionEntry)
          .filter((item): item is DecisionLogEntry => item !== null)
      : [],
  };
  const groupId = optionalString(record.group_id);
  if (groupId) task.group_id = groupId;
  const schoolId = optionalString(record.school_id);
  if (schoolId) task.school_id = schoolId;
  return task;
}

function normalizeRefusal(raw: unknown): RefusalPayload | undefined {
  const record = asRecord(raw);
  if (!record) return undefined;
  const refusal: RefusalPayload = {};
  const status = optionalString(record.status);
  if (status) refusal.status = status;
  const code = optionalString(record.code);
  if (code) refusal.code = code;
  const message = optionalString(record.message);
  if (message) refusal.message = message;
  if (Array.isArray(record.missing)) refusal.missing = stringList(record.missing);
  if (Array.isArray(record.next_steps)) {
    refusal.next_steps = stringList(record.next_steps);
  }
  if (typeof record.audit_id === "string" || record.audit_id === null) {
    refusal.audit_id = record.audit_id;
  }
  return refusal;
}

function normalizeMessageResponse(raw: unknown): MessageSendResponse {
  const root = asRecord(raw);
  if (!root) throw new AskWorkApiError("INVALID_RESPONSE", 0);
  const thread = normalizeThread(root.thread);
  const response: MessageSendResponse = { thread };
  const assistantId = optionalString(root.assistant_message_id);
  if (assistantId) response.assistant_message_id = assistantId;
  const status = optionalString(root.status);
  if (status) response.status = status;
  const refusal = normalizeRefusal(root.refusal);
  if (refusal) response.refusal = refusal;
  const message = optionalString(root.message);
  if (message) response.message = message;
  if (asRecord(root.staged_work)) {
    response.staged_work = normalizeWorkTask(root.staged_work);
  }
  return response;
}

function fallbackCodeForStatus(status: number): string {
  switch (status) {
    case 0:
      return "NETWORK_ERROR";
    case 401:
      return "AUTH_REQUIRED";
    case 403:
      return "FORBIDDEN";
    case 408:
      return "TIMEOUT";
    case 429:
      return "RATE_LIMITED";
    default:
      return "HTTP_ERROR";
  }
}

function errorFromPayload(payload: unknown, status: number): AskWorkApiError {
  const root = asRecord(payload);
  const detailRecord = root ? asRecord(root.detail) : null;
  const detailString =
    root && typeof root.detail === "string" ? root.detail : undefined;
  const source = detailRecord ?? root;
  const code =
    firstString(
      source?.code,
      source?.error_code,
      root?.code,
      root?.error_code,
      root?.error,
    ) ?? fallbackCodeForStatus(status);
  const message = firstString(
    source?.message,
    source?.detail,
    detailString,
    root?.message,
    root?.detail,
  );
  const missing = stringList(source?.missing ?? root?.missing);
  const nextSteps = stringList(source?.next_steps ?? root?.next_steps);
  return new AskWorkApiError(code, status, message, {
    missing: missing.length > 0 ? missing : undefined,
    nextSteps: nextSteps.length > 0 ? nextSteps : undefined,
  });
}

export interface AskWorkApi {
  listThreads: (mode?: AskWorkMode) => Promise<WorkspaceThread[]>;
  createThread: (input: CreateThreadInput) => Promise<WorkspaceThread>;
  getThread: (threadId: string) => Promise<WorkspaceThread>;
  sendMessage: (
    threadId: string,
    content: string,
    options?: { stageWork?: boolean },
  ) => Promise<MessageSendResponse>;
  listWorkTasks: () => Promise<WorkTask[]>;
  createWorkTask: (input: CreateWorkTaskInput) => Promise<WorkTask>;
  handoffWorkTask: (
    taskId: string,
    input: HandoffWorkTaskInput,
  ) => Promise<WorkTask>;
  eventsUrl: (threadId: string) => string;
  eventsRequest: (
    threadId: string,
    lastEventId?: string | number | null,
  ) => ThreadEventsRequest;
}

export function createAskWorkApi(
  options: AskWorkApiOptions = {},
): AskWorkApi {
  const baseUrl = (options.baseUrl ?? DEFAULT_API_BASE).replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? defaultReadCsrf;
  const timeoutMs =
    typeof options.timeoutMs === "number" &&
    Number.isFinite(options.timeoutMs) &&
    options.timeoutMs > 0
      ? options.timeoutMs
      : DEFAULT_TIMEOUT_MS;

  const request = async <T>(
    method: "GET" | "POST",
    path: string,
    body?: unknown,
  ): Promise<T> => {
    if (!path.startsWith("/")) {
      throw new AskWorkApiError("INVALID_REQUEST", 0);
    }
    const url = `${baseUrl}${path}`;
    const headers: Record<string, string> = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (method !== "GET") {
      const token = readCsrf();
      if (typeof token === "string" && token.trim() !== "") {
        headers[CSRF_HEADER_NAME] = token.trim();
      }
    }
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
    const timeoutPromise = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        try {
          controller?.abort();
        } catch {
          /* abort is best-effort */
        }
        reject(new AskWorkApiError("TIMEOUT", 0));
      }, timeoutMs);
    });
    let response: Response;
    try {
      response = await Promise.race([fetchImpl(url, init), timeoutPromise]);
    } catch (error) {
      if (error instanceof AskWorkApiError) throw error;
      if (isAbortError(error)) throw new AskWorkApiError("TIMEOUT", 0);
      throw new AskWorkApiError("OFFLINE", 0);
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }

    const status = typeof response.status === "number" ? response.status : 0;
    const ok =
      typeof response.ok === "boolean"
        ? response.ok
        : status >= 200 && status < 300;
    let payload: unknown = undefined;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    if (!ok) throw errorFromPayload(payload, status);
    const root = asRecord(payload);
    if (root && (root.status === "error" || root.status === "refusal")) {
      throw errorFromPayload(payload, status);
    }
    if (payload === undefined || payload === null) return {} as T;
    return payload as T;
  };

  const listThreads = async (mode?: AskWorkMode): Promise<WorkspaceThread[]> => {
    const query =
      mode === "work"
        ? "?mode=work"
        : mode === "chat_research"
          ? "?mode=chat_research"
          : "";
    const payload = await request<unknown>("GET", `/threads${query}`);
    const root = asRecord(payload);
    if (!root || !Array.isArray(root.threads)) {
      throw new AskWorkApiError("INVALID_RESPONSE", 0);
    }
    return root.threads.map((item) => normalizeThread(item));
  };

  const createThread = async (
    input: CreateThreadInput,
  ): Promise<WorkspaceThread> => {
    const body: Record<string, unknown> = { mode: input.mode };
    const title = (input.title ?? "").trim();
    if (title) body.title = title;
    const projectId = (input.project_id ?? "").trim();
    if (projectId) body.project_id = projectId;
    if (input.space && Object.keys(input.space).length > 0) {
      body.space = input.space;
    }
    const payload = await request<unknown>("POST", "/threads", body);
    return normalizeThread(payload);
  };

  const getThread = async (threadId: string): Promise<WorkspaceThread> => {
    const payload = await request<unknown>(
      "GET",
      `/threads/${encodeURIComponent(threadId)}`,
    );
    return normalizeThread(payload);
  };

  const sendMessage = async (
    threadId: string,
    content: string,
    sendOptions?: { stageWork?: boolean },
  ): Promise<MessageSendResponse> => {
    const body: Record<string, unknown> = { content };
    if (sendOptions?.stageWork === true) body.stage_work = true;
    const payload = await request<unknown>(
      "POST",
      `/threads/${encodeURIComponent(threadId)}/messages`,
      body,
    );
    return normalizeMessageResponse(payload);
  };

  const listWorkTasks = async (): Promise<WorkTask[]> => {
    const payload = await request<unknown>("GET", "/work/tasks");
    const root = asRecord(payload);
    if (!root || !Array.isArray(root.tasks)) {
      throw new AskWorkApiError("INVALID_RESPONSE", 0);
    }
    return root.tasks.map((item) => normalizeWorkTask(item));
  };

  const createWorkTask = async (
    input: CreateWorkTaskInput,
  ): Promise<WorkTask> => {
    const body: Record<string, unknown> = {
      title: input.title.trim(),
      source: (input.source ?? "workspace").trim() || "workspace",
    };
    const note = (input.note ?? "").trim();
    if (note) body.note = note;
    if (input.thread_id) body.thread_id = input.thread_id;
    if (input.owner_id) body.owner_id = input.owner_id;
    if (input.due_at) body.due_at = input.due_at;
    if (input.evidence_refs && input.evidence_refs.length > 0) {
      body.evidence_refs = input.evidence_refs;
    }
    const payload = await request<unknown>("POST", "/work/tasks", body);
    return normalizeWorkTask(payload);
  };

  const handoffWorkTask = async (
    taskId: string,
    input: HandoffWorkTaskInput,
  ): Promise<WorkTask> => {
    const payload = await request<unknown>(
      "POST",
      `/work/tasks/${encodeURIComponent(taskId)}/handoff`,
      {
        to_owner_id: input.to_owner_id.trim(),
        reason: input.reason.trim(),
      },
    );
    return normalizeWorkTask(payload);
  };

  const eventsUrl = (threadId: string): string =>
    buildThreadEventsRequest(threadId, { baseUrl }).url;

  const eventsRequest = (
    threadId: string,
    lastEventId?: string | number | null,
  ): ThreadEventsRequest =>
    buildThreadEventsRequest(threadId, { baseUrl, lastEventId });

  return {
    listThreads,
    createThread,
    getThread,
    sendMessage,
    listWorkTasks,
    createWorkTask,
    handoffWorkTask,
    eventsUrl,
    eventsRequest,
  };
}
