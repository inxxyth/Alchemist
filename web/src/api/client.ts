import type { AuthResponse, HostConfig, MeResponse } from "./types";
import { parseSseBuffer } from "../lib/chat";
import {
  parseGoalEventBuffer,
  type GoalStreamFrame,
} from "../lib/agentEvents";
import type {
  ChatEvent,
  ChatMessage,
  ChatOverview,
  ChatRun,
  ChatThread,
} from "../lib/chat";
import type { MorningBrief } from "../lib/brief";
import type {
  AgentEffort,
  AgentGoal,
  AgentGoalDetail,
  AgentHome,
  AgentMode,
  AgentPulse,
  AgentStatus,
} from "../lib/agentHome";
import type { CaughtThreadResponse } from "../lib/caught";
import type { ProactiveLatest } from "../lib/proactive";
import type { DataHealth, WelfareScan } from "../lib/welfare";
import type { FamilyShield, OutreachSummary } from "../lib/shield";
import type { ModerationSummary } from "../lib/moderation";
import type { CosignReadiness } from "../lib/cosign";
import type {
  ArtifactEditResponse,
  ArtifactListResponse,
  ArtifactPageList,
  ArtifactPreview,
} from "../lib/artifact";
import type {
  ConnectorAccount,
  ConnectorHealthResponse,
  ConnectorReadResponse,
} from "../lib/connectors";
import type { TemplateListResponse, TemplateRow } from "../lib/template";
import type {
  WhatsAppInboundSummary,
  WhatsAppOverview,
  WhatsAppPreview,
  WhatsAppReceiptSummary,
} from "../lib/whatsapp";
import type {
  TeamsBrief,
  TeamsNotes as TeamsNotesPreview,
  TeamsOverview,
  TeamsStaged,
} from "../lib/teams";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, detail: unknown, message?: string) {
    const wrapper =
      detail && typeof detail === "object" && "detail" in detail
        ? (detail as { detail: unknown }).detail
        : undefined;
    const nested =
      wrapper && typeof wrapper === "object" && "message" in wrapper
        ? String((wrapper as { message: unknown }).message)
        : undefined;
    const detailMessage =
      typeof wrapper === "string" ? wrapper : nested;
    // Password-auth errors may carry the plain-English text as a top-level
    // `message` (or a raw text body) instead of under `detail`.
    const topLevelMessage =
      detail && typeof detail === "object" && "message" in detail
        ? String((detail as { message: unknown }).message)
        : undefined;
    const rawText = typeof detail === "string" && detail ? detail : undefined;
    super(message ?? detailMessage ?? topLevelMessage ?? rawText ?? `Request failed (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

let sessionToken: string | null = null;
let serviceKey: string | null = null;
let csrfToken: string | null = null;

export function setSessionToken(token: string | null): void {
  sessionToken = token;
}

export function getSessionToken(): string | null {
  return sessionToken;
}

export function clearSession(): void {
  sessionToken = null;
  serviceKey = null;
  csrfToken = null;
}

function notifyAuthExpired(status: number, path: string): void {
  // Password login/change 401s are credential errors (wrong password, wrong
  // current password), not an expired session — signing the tab out for a
  // typo'd current password would lose the change-password card entirely.
  if (
    status !== 401 ||
    path.includes("/auth/session") ||
    path.includes("/auth/password")
  )
    return;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("msoe:auth-expired"));
  }
}

/** SPA mount prefix, derived at runtime so one build serves /app and /alchemist/app. */
export function appBase(): string {
  if (typeof window === "undefined") return "";
  const match = window.location.pathname.match(/^(.*?\/app)(?:\/|$)/);
  return match?.[1] ?? "";
}

export function apiRoot(): string {
  const configured = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");
  if (configured) return configured;
  if (typeof window !== "undefined" && window.location.pathname.startsWith("/alchemist/")) {
    return "/alchemist";
  }
  return "";
}

export function apiUrl(path: string): string {
  return `${apiRoot()}${path.startsWith("/") ? path : `/${path}`}`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
  else if (serviceKey) headers.set("X-API-Key", serviceKey);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  const method = (init.method ?? "GET").toUpperCase();
  if (csrfToken && !["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("X-MSOE-CSRF", csrfToken);
  }

  const response = await fetch(apiUrl(path), {
    ...init,
    headers,
    credentials: "same-origin",
  });
  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }
  if (!response.ok) {
    notifyAuthExpired(response.status, path);
    throw new ApiError(response.status, body);
  }
  return body as T;
}

function query(
  params: Record<string, string | number | boolean | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

function applyAuth(auth: AuthResponse): AuthResponse {
  sessionToken = auth.token;
  csrfToken = auth.csrf_token ?? null;
  return auth;
}

/**
 * Read the chat SSE stream with `fetch`, not `EventSource`.
 *
 * The plugin authenticates with an in-memory bearer token; `EventSource`
 * cannot send an `Authorization` header (PLAN §11.11).  Events are parsed by
 * the pure helper in `lib/chat.ts` so reconnect/replay is unit-tested.
 */
export async function streamChatEvents(
  threadId: string,
  after: string | null,
  signal: AbortSignal,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  const headers = new Headers({ Accept: "text/event-stream" });
  if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
  else if (serviceKey) headers.set("X-API-Key", serviceKey);
  const search = after ? `?after=${encodeURIComponent(after)}` : "";
  const response = await fetch(
    apiUrl(
      `/api/v1/chat/threads/${encodeURIComponent(threadId)}/events${search}`,
    ),
    { headers, credentials: "same-origin", signal },
  );
  if (!response.ok || !response.body) {
    notifyAuthExpired(response.status, `/events/${threadId}`);
    throw new ApiError(response.status, await response.text());
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;
  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSseBuffer(buffer);
      buffer = parsed.rest;
      for (const event of parsed.events) {
        onEvent(event);
        if (event.type === "done") {
          finished = true;
          break;
        }
      }
    }
    if (!finished && buffer.trim()) {
      for (const event of parseSseBuffer(`${buffer}\n\n`).events) onEvent(event);
    }
  } finally {
    if (finished) await reader.cancel().catch(() => undefined);
  }
}

/**
 * Read the durable goal-event SSE stream. The server emits `event`, `done`
 * and `error` frames (see `alan/agent_api.py`); a caller reconnects with
 * `after=nextAfter(state)` when the 120s server window closes.
 */
export async function streamAgentGoalEvents(
  goalId: string,
  after: number,
  signal: AbortSignal,
  onFrame: (frame: GoalStreamFrame) => void,
): Promise<void> {
  const headers = new Headers({ Accept: "text/event-stream" });
  if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
  else if (serviceKey) headers.set("X-API-Key", serviceKey);
  const search = after > 0 ? `?after=${Math.trunc(after)}` : "";
  const response = await fetch(
    apiUrl(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}/events${search}`,
    ),
    { headers, credentials: "same-origin", signal },
  );
  if (!response.ok || !response.body) {
    notifyAuthExpired(response.status, `/events/${goalId}`);
    throw new ApiError(response.status, await response.text());
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;
  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseGoalEventBuffer(buffer);
      buffer = parsed.rest;
      for (const frame of parsed.frames) {
        onFrame(frame);
        if (frame.type === "done") {
          finished = true;
          break;
        }
      }
    }
    if (!finished && buffer.trim()) {
      for (const frame of parseGoalEventBuffer(`${buffer}\n\n`).frames) {
        onFrame(frame);
      }
    }
  } finally {
    if (finished) await reader.cancel().catch(() => undefined);
  }
}

/** Morning register (Teacher Sector Spec Step 1, §4). Frozen contract. */
export type RegisterStatus = "present" | "absent" | "late" | "excused";

export interface RegisterStudent {
  student_id: number;
  name: string;
  grade_level?: number;
  status: RegisterStatus | null;
  source?: string | null;
}

export interface RegisterDiscrepancy {
  student_id: number;
  teacher_status: RegisterStatus | null;
  system_status: RegisterStatus | null;
}

export interface RegisterResponse {
  status: string;
  date: string;
  editable: boolean;
  lock_at: string | null;
  classes: string[];
  students: RegisterStudent[];
  marked_count: number;
  total_count: number;
  discrepancies: RegisterDiscrepancy[];
}

export interface RegisterEntry {
  student_id: number;
  status: RegisterStatus;
}

export interface RegisterSaveResponse {
  status: string;
  date: string;
  saved_count: number;
  skipped: Array<{ student_id: number; reason: string }>;
  discrepancies: RegisterDiscrepancy[];
}

/** Daily class update (Teacher Sector Spec Step 3, §6). Frozen contract. */
export type ClassUpdateChannel = "email" | "whatsapp";

export interface ClassUpdateStageRequest {
  grade_level: string;
  bullets: string[];
  channel: ClassUpdateChannel;
}

export interface ClassUpdateStageResponse {
  status: string;
  approval_id: string;
  domain: string;
  channel: ClassUpdateChannel;
  recipient_count: number;
  student_count: number;
  message: string;
}

/** Mark Book (Teacher Sector Spec Step 2a, §5.1–5.3/§7). Frozen contract. */
export interface MarkBookMapping {
  name_column: number | null;
  id_column: number | null;
  mark_column_ids: number[];
}

export interface MarkBookPreviewRequest {
  filename: string;
  file_base64: string;
}

export interface MarkBookPreviewRow {
  row_index: number;
  student_name: string;
  student_id: number | string | null;
  marks: Record<string, string>;
}

export interface MarkBookPreviewResponse {
  status: string;
  filename: string;
  headers: string[];
  suggested_mapping: MarkBookMapping;
  mapping_applied: boolean;
  rows: MarkBookPreviewRow[];
  errors: Array<{ row_index: number; message: string }>;
}

export interface MarkBookConfirmRow {
  student_name: string;
  student_id: number | string | null;
  marks: Record<string, string>;
}

export interface MarkBookConfirmRequest {
  filename: string;
  headers: string[];
  mapping: MarkBookMapping;
  rows: MarkBookConfirmRow[];
  save_mapping: boolean;
}

export interface MarkBookConfirmResponse {
  status: string;
  created_submissions: number;
  created_answers: number;
  skipped: Array<{ student_name: string; reason: string }>;
  unmatched: Array<
    string | { student_name?: string; name?: string; reason?: string }
  >;
  mapping_saved: boolean;
}

export interface MarkBookAssessment {
  assessment_id: number;
  title: string;
  max_marks: number | null;
}

export interface MarkBookCell {
  score: number | string | null;
  status: string | null;
  submission_id: number | null;
  answer_id: number | null;
}

export interface MarkBookGridStudent {
  student_id: number;
  name: string;
  cells: Record<string, MarkBookCell>;
}

export interface MarkBookCheck {
  code: string;
  message: string;
  student_id: number | null;
  assessment_id: number | null;
}

export interface MarkBookGridResponse {
  status: string;
  grade_level: string | number | null;
  classes?: string[];
  assessments: MarkBookAssessment[];
  students: MarkBookGridStudent[];
  checks: MarkBookCheck[];
}

/** Mark Book moderation (Teacher Sector Spec Step 2b, §5.5–5.6). Frozen contract. */
export type MarkBookModerationReason = "flagged" | "random" | "extreme";
export type MarkBookExportFormat = "csv" | "xlsx";

export interface MarkBookModerationSampleItem {
  submission_id: number;
  answer_id: number;
  student_id: number;
  assessment_id: number;
  score: number | string | null;
  reason: MarkBookModerationReason | string;
  student_name?: string | null;
}

export interface MarkBookModerationCreateRequest {
  grade_level: string;
  assessment_ids: number[];
}

export interface MarkBookModerationCreateResponse {
  batch_id: string;
  status: string;
  seed?: string | number | null;
  total_submissions: number;
  sample_size: number;
  reviewed_count: number;
  sample: MarkBookModerationSampleItem[];
}

export interface MarkBookModerationBatch {
  batch_id: string;
  status: string;
  grade_level: string | number | null;
  created_by?: string | null;
  total_submissions: number;
  sample_size: number;
  reviewed_count: number;
  created_at?: string | null;
}

export interface MarkBookModerationListResponse {
  batches: MarkBookModerationBatch[];
}

export interface MarkBookModerationItem extends MarkBookModerationSampleItem {
  reviewer_id?: string | null;
  decision?: string | null;
  adjusted_score?: number | string | null;
  review_note?: string | null;
  reviewed_at?: string | null;
}

export interface MarkBookModerationDetailResponse extends MarkBookModerationBatch {
  items: MarkBookModerationItem[];
}

export interface MarkBookModerationReviewRequest {
  answer_id: number;
  decision: "confirm" | "adjust";
  new_score?: number;
  note?: string;
}

export interface MarkBookModerationReviewResponse {
  status?: string;
  item?: MarkBookModerationItem;
  reviewed_count?: number;
  sample_size?: number;
  batch_id?: string;
  [key: string]: unknown;
}

export interface MarkBookModerationPublishResponse {
  status: string;
  approval_ids: string[];
  count: number;
}

/**
 * Download filename for a mark book export. A server-provided
 * Content-Disposition filename wins; otherwise fall back to a stable
 * grade-shaped name so the file is recognisable in downloads.
 */
export function markBookExportFilename(
  gradeLevel: string | number | null | undefined,
  format: MarkBookExportFormat,
  contentDisposition?: string | null,
): string {
  const fromHeader = contentDisposition
    ?.match(/filename\*?=(?:UTF-8''|")?([^";\n]+)"?/i)?.[1]
    ?.trim();
  const cleaned = fromHeader
    ?.replace(/["\\]/g, "")
    .split(/[\\/]/)
    .pop()
    ?.trim();
  if (cleaned) return cleaned;
  const grade = String(gradeLevel ?? "")
    .trim()
    .replace(/[^A-Za-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return grade
    ? `markbook-grade-${grade}.${format}`
    : `markbook-export.${format}`;
}

/** Save a Blob as a browser download, revoking the object URL afterwards. */
export function saveBlobDownload(blob: Blob, filename: string): string {
  const url = URL.createObjectURL(blob);
  try {
    if (typeof document !== "undefined" && document.createElement) {
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body?.appendChild(anchor);
      anchor.click();
      anchor.remove();
    }
  } finally {
    URL.revokeObjectURL(url);
  }
  return filename;
}

export const api = {
  hostConfig: async (): Promise<HostConfig> => {
    const host = await request<HostConfig>("/api/v1/host");
    const primary = host.theme?.primary;
    if (primary) {
      document.documentElement.style.setProperty("--accent", primary);
    }
    return host;
  },
  exchangeLaunch: async (
    assertion: string,
    path = "/api/v1/auth/launch",
  ): Promise<AuthResponse> => {
    const auth = await request<AuthResponse>(path, {
      method: "POST",
      body: JSON.stringify({ assertion }),
    });
    return applyAuth(auth);
  },
  createSession: async (apiKey: string): Promise<AuthResponse> => {
    serviceKey = apiKey.trim();
    try {
      const auth = await request<AuthResponse>("/api/v1/auth/session", {
        method: "POST",
      });
      return applyAuth(auth);
    } finally {
      serviceKey = null;
    }
  },
  loginWithPassword: async (input: {
    school_id?: string;
    person_id: string;
    password: string;
  }): Promise<AuthResponse> => {
    const schoolId = input.school_id?.trim();
    const auth = await request<AuthResponse>("/api/v1/auth/password", {
      method: "POST",
      body: JSON.stringify({
        ...(schoolId ? { school_id: schoolId } : {}),
        person_id: input.person_id.trim(),
        password: input.password,
      }),
    });
    return applyAuth(auth);
  },
  changePassword: (input: {
    current_password: string;
    new_password: string;
  }) =>
    request<Record<string, unknown>>("/api/v1/auth/password/change", {
      method: "POST",
      body: JSON.stringify({
        current_password: input.current_password,
        new_password: input.new_password,
      }),
    }),
  logout: async (): Promise<void> => {
    try {
      await request<Record<string, unknown>>("/api/v1/auth/logout", { method: "POST" });
    } finally {
      clearSession();
    }
  },
  voiceStatus: () =>
    request<import("../lib/voice").VoiceStatus>("/api/v1/plugin/voice/status"),
  voiceStart: (
    threadId?: string | null,
    mode: "push_to_talk" | "hands_free" | "call_assist" = "push_to_talk",
  ) =>
    request<import("../lib/voice").VoiceSession>(
      "/api/v1/plugin/voice/sessions",
      {
        method: "POST",
        body: JSON.stringify({
          mode,
          thread_id: threadId ?? null,
          consent: {
            transcription: true,
            call_assist: mode === "call_assist",
          },
        }),
      },
    ),
  voiceTurn: (
    voiceId: string,
    payload: {
      audio_b64?: string;
      transcript?: string;
      wake_word?: boolean;
      locale?: "en" | "ar";
    },
  ) =>
    request<import("../lib/voice").VoiceTurn>(
      `/api/v1/plugin/voice/sessions/${encodeURIComponent(voiceId)}/turns`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  voiceEnd: (voiceId: string) =>
    request<{ status: string; voice_id: string; state: string; turns: number }>(
      `/api/v1/plugin/voice/sessions/${encodeURIComponent(voiceId)}/end`,
      { method: "POST", body: JSON.stringify({}) },
    ),
  pluginHost: () =>
    request<import("./types").HostIntegrationCard>("/api/v1/plugin/host"),
  reportBridgeEvent: (payload: {
    kind: "origin_rejected" | "message_refused";
    origin: string;
    reason: string;
  }) =>
    request<{ status: string; audited: boolean }>(
      "/api/v1/plugin/host/bridge-event",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  me: async (): Promise<MeResponse> => {
    const me = await request<MeResponse>("/api/v1/me");
    if (me.csrf_token) csrfToken = me.csrf_token;
    return me;
  },
  health: () => request<import("./types").Health>("/health"),
  sisStatus: () =>
    request<import("./types").SisStatus>("/api/v1/sis/status"),
  approvals: (params: {
    action?: string;
    outreach_kind?: string;
    batch_id?: string;
    limit?: number;
    offset?: number;
  } = {}) =>
    request<import("./types").ApprovalsResponse>(
      `/api/v1/approvals/pending${query(params)}`,
    ),
  executeApprovalBatch: (body: {
    batch_id: string;
    decision: "approve" | "reject";
    reviewer?: string;
    note?: string;
    force?: boolean;
  }) =>
    request<import("./types").ApprovalBatchResponse>(
      "/api/v1/approvals/execute-batch",
      { method: "POST", body: JSON.stringify(body) },
    ),
  approval: (actionId: string) =>
    request<import("./types").ApprovalDetail>(
      `/api/v1/approvals/${encodeURIComponent(actionId)}`,
    ),
  rejectedApprovals: (limit = 10) =>
    request<import("./types").RejectedActionsResponse>(
      `/api/v1/approvals/rejected${query({ limit })}`,
    ),
  /**
   * Stage a rejected action again. This creates a pending row and nothing
   * else; it never executes, sends or approves.
   */
  restageApproval: (actionId: string, note = "", reviewer = "principal") =>
    request<import("./types").RestageResponse>(
      `/api/v1/approvals/${encodeURIComponent(actionId)}/restage`,
      { method: "POST", body: JSON.stringify({ note, reviewer }) },
    ),
  executeApproval: (
    actionId: string,
    decision: "approve" | "reject",
    reviewer = "principal",
    note = "",
    force = false,
  ) =>
    request<import("./types").ExecuteResponse>(
      `/api/v1/approvals/${encodeURIComponent(actionId)}/execute`,
      { method: "POST", body: JSON.stringify({ decision, reviewer, note, force }) },
    ),
  compliance: (payload: Record<string, unknown>) =>
    request<import("./types").ComplianceResponse>("/api/v1/audit/compliance", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  harmonize: (payload: Record<string, unknown>) =>
    request<import("./types").CurriculumResponse>("/api/v1/curriculum/harmonize", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  substitute: (payload: Record<string, unknown>) =>
    request<import("./types").SubstituteResponse>(
      "/api/v1/operations/substitute-dispatch",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  substituteProgress: (params: { limit?: number } = {}) =>
    request<import("./types").SubstituteProgressResponse>(
      `/api/v1/operations/substitute-progress${query(params)}`,
    ),
  executive: (payload: Record<string, unknown>) =>
    request<import("./types").ExecutiveResponse>("/api/v1/executive/query", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  roi: (engagementId = "default") =>
    request<import("./types").RoiResponse>(
      `/api/v1/roi/report${query({ engagement_id: engagementId })}`,
    ),
  assumptions: () => request<Record<string, unknown>>("/api/v1/roi/assumptions"),
  auditLog: (params: { school_id?: string; since?: string; limit?: number } = {}) =>
    request<import("./types").AuditResponse>(
      `/api/v1/audit/log${query(params)}`,
    ),
  graphPaths: (schoolId?: string, limit = 150) =>
    request<import("./types").GraphResponse>(
      `/api/v1/graph/paths${query({ school_id: schoolId, limit })}`,
    ),
  runAgent: (goal: string) =>
    request<import("./types").AgentRun>("/api/v1/agent/run", {
      method: "POST",
      body: JSON.stringify({ goal }),
    }),
  agentRun: (runId: string) =>
    request<import("./types").AgentRun>(
      `/api/v1/agent/runs/${encodeURIComponent(runId)}`,
    ),
  agentRuns: (limit = 10) =>
    request<import("./types").AgentRunList>(
      `/api/v1/agent/runs${query({ limit })}`,
    ),
  agentTools: () =>
    request<import("./types").AgentToolList>("/api/v1/agent/tools"),
  sinkerPreview: (approvalId: string, drift?: string) =>
    request<import("./types").SinkerPreview>(
      `/api/v1/sinker/preview${query({ approval_id: approvalId, drift })}`,
    ),
  sinkerExecute: (body: import("./types").SinkerExecuteBody) =>
    request<import("./types").SinkerExecuteResult>(
      "/api/v1/sinker/execute",
      { method: "POST", body: JSON.stringify(body) },
    ),

  // Attendance outreach
  attendanceIssues: (params: {
    since?: string;
    until?: string;
    grade_level?: number;
    min_stage?: string;
    channel?: string;
    language?: string;
    include_sen_support?: boolean;
    limit?: number;
  } = {}) =>
    request<import("./types").AttendanceScanResponse>(
      `/api/v1/attendance/issues${query(params)}`,
    ),
  stageAttendance: (body: import("./types").AttendanceStageBody) =>
    request<import("./types").AttendanceStageResponse>(
      "/api/v1/attendance/stage-outreach",
      { method: "POST", body: JSON.stringify(body) },
    ),
  attendanceOutreach: (params: {
    status?: string;
    student_id?: number;
    batch_id?: string;
    limit?: number;
  } = {}) =>
    request<import("./types").AttendanceOutreachResponse>(
      `/api/v1/attendance/outreach${query(params)}`,
    ),
  attendanceCalendar: (params: {
    since?: string;
    until?: string;
    kind?: string;
    limit?: number;
  } = {}) =>
    request<import("./types").AttendanceCalendarResponse>(
      `/api/v1/attendance/calendar${query(params)}`,
    ),
  attendanceCalendarUpdate: (
    body: import("./types").AttendanceCalendarUpdateBody,
  ) =>
    request<{ status: string; school_id: string; updated?: number;
              removed?: number; dates?: string[] }>(
      "/api/v1/attendance/calendar",
      { method: "POST", body: JSON.stringify(body) },
    ),

  // Clinic (CLINIC-1)
  clinicCatalog: () =>
    request<import("./types").ClinicCatalogResponse>("/api/v1/clinic/catalog"),
  signConsent: (token: string, consentGiven = true, signerName = "Parent") =>
    request<Record<string, unknown>>(
      `/api/v1/consent/${encodeURIComponent(token)}/sign`,
      { method: "POST", body: JSON.stringify({ consent_given: consentGiven, signer_name: signerName }) },
    ),
  clinicStudents: (params: { query?: string; grade_level?: number; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; students: import("./types").ClinicStudent[] }>(
      `/api/v1/clinic/students${query(params)}`,
    ),
  clinicStudent: (studentId: number) =>
    request<import("./types").ClinicStudentSummaryResponse>(
      `/api/v1/clinic/students/${studentId}`,
    ),
  clinicProfileUpdate: (studentId: number, body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; profile: import("./types").ClinicProfile }>(
      `/api/v1/clinic/students/${studentId}/profile`,
      { method: "PUT", body: JSON.stringify(body) },
    ),
  clinicConsentIssue: (studentId: number, body: { medication_code: string; ttl_hours?: number }) =>
    request<import("./types").ClinicIssueConsentResponse>(
      `/api/v1/clinic/students/${studentId}/consents`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicConsents: (studentId: number, includeInvalid = true) =>
    request<{ status: string; school_id: string; count: number; consents: import("./types").ClinicConsent[] }>(
      `/api/v1/clinic/students/${studentId}/consents${query({ include_invalid: includeInvalid ? "true" : "false" })}`,
    ),
  clinicEpisodes: (params: { student_id?: number; status?: string; since?: string; until?: string; complaint?: string; limit?: number; offset?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; episodes: import("./types").ClinicEpisode[] }>(
      `/api/v1/clinic/episodes${query(params)}`,
    ),
  clinicEpisode: (episodeId: number) =>
    request<{ status: string; school_id: string; episode: import("./types").ClinicEpisode }>(
      `/api/v1/clinic/episodes/${episodeId}`,
    ),
  clinicEpisodeOpen: (body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; episode: import("./types").ClinicEpisode }>(
      "/api/v1/clinic/episodes",
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicObservationAdd: (episodeId: number, body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; observation: import("./types").ClinicObservation }>(
      `/api/v1/clinic/episodes/${episodeId}/observations`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicActionAdd: (episodeId: number, body: Record<string, unknown>) =>
    request<Record<string, unknown>>(
      `/api/v1/clinic/episodes/${episodeId}/actions`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicAttendanceStage: (episodeId: number, body: Record<string, unknown>) =>
    request<Record<string, unknown>>(
      `/api/v1/clinic/episodes/${episodeId}/attendance`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicNotifyStage: (episodeId: number, body: Record<string, unknown>) =>
    request<Record<string, unknown>>(
      `/api/v1/clinic/episodes/${episodeId}/notify`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicClose: (episodeId: number, body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; episode: import("./types").ClinicEpisode }>(
      `/api/v1/clinic/episodes/${episodeId}/close`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicMarkIncomplete: (episodeId: number, reason: string) =>
    request<{ status: string; school_id: string; episode: import("./types").ClinicEpisode }>(
      `/api/v1/clinic/episodes/${episodeId}/mark-incomplete`,
      { method: "POST", body: JSON.stringify({ reason }) },
    ),
  clinicReopen: (episodeId: number) =>
    request<{ status: string; school_id: string; episode: import("./types").ClinicEpisode }>(
      `/api/v1/clinic/episodes/${episodeId}/reopen`,
      { method: "POST" },
    ),
  clinicPatterns: (params: { days?: number; limit?: number } = {}) =>
    request<import("./types").ClinicPatternResponse>(
      `/api/v1/clinic/patterns${query(params)}`,
    ),
  clinicFollowups: (params: { status?: string; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; followups: import("./types").ClinicFollowup[] }>(
      `/api/v1/clinic/followups${query(params)}`,
    ),
  clinicFollowupCreate: (body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; followup: import("./types").ClinicFollowup }>(
      "/api/v1/clinic/followups",
      { method: "POST", body: JSON.stringify(body) },
    ),
  clinicFollowupComplete: (followupId: number) =>
    request<{ status: string; school_id: string; followup: import("./types").ClinicFollowup }>(
      `/api/v1/clinic/followups/${followupId}/complete`,
      { method: "POST" },
    ),
  clinicEvidencePack: (params: { since?: string; until?: string; student_id?: number } = {}) =>
    request<import("./types").ClinicEvidencePack>(
      `/api/v1/clinic/evidence-pack${query(params)}`,
    ),
  clinicIncident: (episodeId: number) =>
    request<import("./types").ClinicIncidentReport>(
      `/api/v1/clinic/incidents/${episodeId}`,
    ),
  clinicMar: (params: { since?: string; until?: string; student_id?: number; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; records: import("./types").ClinicMedication[] }>(
      `/api/v1/clinic/mar${query(params)}`,
    ),
  gradingAssessments: (params: { subject?: string; status?: string; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; assessments: import("./types").GradingAssessment[] }>(
      `/api/v1/grading/assessments${query(params)}`,
    ),
  gradingAssessment: (assessmentId: number) =>
    request<{
      status: string;
      school_id: string;
      assessment: import("./types").GradingAssessment;
      submission_count: number;
      submissions: import("./types").GradingSubmission[];
    }>(`/api/v1/grading/assessments/${assessmentId}`),
  gradingAssessmentCreate: (body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; assessment: import("./types").GradingAssessment }>(
      "/api/v1/grading/assessments",
      { method: "POST", body: JSON.stringify(body) },
    ),
  gradingSubmissions: (assessmentId: number, params: { status?: string; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; submissions: import("./types").GradingSubmission[] }>(
      `/api/v1/grading/assessments/${assessmentId}/submissions${query(params)}`,
    ),
  gradingSubmissionIngest: (assessmentId: number, body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; submission: import("./types").GradingSubmission }>(
      `/api/v1/grading/assessments/${assessmentId}/submissions`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  gradingCsvImport: (assessmentId: number, csvText: string) =>
    request<{
      status: string;
      school_id: string;
      assessment_id: number;
      imported: number;
      idempotent: number;
      rejected: Record<string, unknown>[];
      submissions: import("./types").GradingSubmission[];
    }>(`/api/v1/grading/assessments/${assessmentId}/import/csv`, {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText }),
    }),
  gradingSubmission: (submissionId: number) =>
    request<{ status: string; school_id: string; submission: import("./types").GradingSubmission }>(
      `/api/v1/grading/submissions/${submissionId}`,
    ),
  gradingGrade: (submissionId: number, force = false) =>
    request<{ status: string; school_id: string; submission: import("./types").GradingSubmission }>(
      `/api/v1/grading/submissions/${submissionId}/grade${query({ force: force ? "true" : undefined })}`,
      { method: "POST" },
    ),
  gradingReview: (submissionId: number, body: Record<string, unknown>) =>
    request<{ status: string; school_id: string; submission: import("./types").GradingSubmission }>(
      `/api/v1/grading/submissions/${submissionId}/review`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  gradingPublish: (submissionId: number) =>
    request<{
      status: string;
      school_id: string;
      approval_id?: string | null;
      idempotent?: boolean;
      submission: import("./types").GradingSubmission;
    }>(`/api/v1/grading/submissions/${submissionId}/publish`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  gradingQueue: (params: { status?: string; limit?: number } = {}) =>
    request<{ status: string; school_id: string; count: number; queue: import("./types").GradingQueueItem[] }>(
      `/api/v1/grading/queue${query(params)}`,
    ),
  gradingAnalytics: (params: { assessment_id?: number } = {}) =>
    request<import("./types").GradingAnalytics>(
      `/api/v1/grading/analytics${query(params)}`,
    ),
  // Morning register. Omitting `date` asks the backend for today (GST).
  getRegister: (date?: string) =>
    request<RegisterResponse>(`/api/v1/grading/register${query({ date })}`),
  saveRegister: (date: string, entries: RegisterEntry[]) =>
    request<RegisterSaveResponse>("/api/v1/grading/register", {
      method: "POST",
      body: JSON.stringify({ date, entries }),
    }),
  // Daily class update: stages ONE pending family-domain approval and sends
  // nothing. Typed 4xx detail/message text surfaces verbatim via ApiError.
  stageClassUpdate: (body: ClassUpdateStageRequest) =>
    request<ClassUpdateStageResponse>("/api/v1/grading/class-update/stage", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Mark Book import/grid. Preview reads the file only; confirm ingests it.
  previewMarkBook: (body: MarkBookPreviewRequest) =>
    request<MarkBookPreviewResponse>(
      "/api/v1/grading/markbook/import/preview",
      { method: "POST", body: JSON.stringify(body) },
    ),
  confirmMarkBook: (body: MarkBookConfirmRequest) =>
    request<MarkBookConfirmResponse>(
      "/api/v1/grading/markbook/import/confirm",
      { method: "POST", body: JSON.stringify(body) },
    ),
  getMarkBookGrid: (gradeLevel?: string) =>
    request<MarkBookGridResponse>(
      `/api/v1/grading/markbook/grid${query({ grade_level: gradeLevel })}`,
    ),
  dismissMarkBookCheck: (body: {
    code: string;
    student_id?: number | null;
    assessment_id?: number | null;
  }) =>
    request<Record<string, unknown>>(
      "/api/v1/grading/markbook/checks/dismiss",
      { method: "POST", body: JSON.stringify(body) },
    ),
  editMarkBookCell: (body: {
    submission_id: number;
    answer_id: number;
    score: number;
  }) =>
    request<Record<string, unknown>>("/api/v1/grading/markbook/cell", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  // Mark Book moderation (Step 2b): sample a batch, review per row, then
  // request publish — publish still executes only through Approvals.
  createMarkBookModerationBatch: (body: MarkBookModerationCreateRequest) =>
    request<MarkBookModerationCreateResponse>(
      "/api/v1/grading/markbook/moderation/batches",
      { method: "POST", body: JSON.stringify(body) },
    ),
  listMarkBookModerationBatches: (gradeLevel?: string) =>
    request<MarkBookModerationListResponse>(
      `/api/v1/grading/markbook/moderation/batches${query({ grade_level: gradeLevel })}`,
    ),
  getMarkBookModerationBatch: (batchId: string | number) =>
    request<MarkBookModerationDetailResponse>(
      `/api/v1/grading/markbook/moderation/batches/${encodeURIComponent(String(batchId))}`,
    ),
  reviewMarkBookModerationItem: (
    batchId: string | number,
    body: MarkBookModerationReviewRequest,
  ) =>
    request<MarkBookModerationReviewResponse>(
      `/api/v1/grading/markbook/moderation/batches/${encodeURIComponent(String(batchId))}/reviews`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  requestMarkBookModerationPublish: (batchId: string | number) =>
    request<MarkBookModerationPublishResponse>(
      `/api/v1/grading/markbook/moderation/batches/${encodeURIComponent(String(batchId))}/publish-request`,
      { method: "POST", body: JSON.stringify({}) },
    ),
  /**
   * Download the mark book export for a grade as a file. Auth matches the
   * JSON client; a typed plain-English error body still surfaces as ApiError.
   */
  downloadMarkBookExport: async (
    gradeLevel: string,
    format: MarkBookExportFormat,
  ): Promise<string> => {
    const headers = new Headers();
    if (sessionToken) headers.set("Authorization", `Bearer ${sessionToken}`);
    else if (serviceKey) headers.set("X-API-Key", serviceKey);
    headers.set("Accept", "*/*");
    const path = "/api/v1/grading/markbook/export";
    const response = await fetch(
      apiUrl(`${path}${query({ grade_level: gradeLevel, format })}`),
      { headers, credentials: "same-origin" },
    );
    if (!response.ok) {
      notifyAuthExpired(response.status, path);
      const text = await response.text().catch(() => "");
      let body: unknown = text || null;
      if (text) {
        try {
          body = JSON.parse(text);
        } catch {
          body = text;
        }
      }
      throw new ApiError(response.status, body);
    }
    const blob = await response.blob();
    const filename = markBookExportFilename(
      gradeLevel,
      format,
      response.headers?.get?.("content-disposition") ?? null,
    );
    return saveBlobDownload(blob, filename);
  },

  // Alan chat (ALAN-1 Day 2)
  chatThreads: () =>
    request<{ status: string; school_id: string; count: number; threads: ChatThread[] }>(
      "/api/v1/chat/threads",
    ),
  chatCreateThread: (title?: string) =>
    request<{ status: string; thread: ChatThread }>("/api/v1/chat/threads", {
      method: "POST",
      body: JSON.stringify({ title }),
    }),
  chatThread: (threadId: string) =>
    request<{
      status: string;
      thread: ChatThread;
      messages: ChatMessage[];
      run: ChatRun | null;
    }>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}`),
  chatSend: (
    threadId: string,
    content: string,
    options: {
      mode?: AgentMode;
      effort?: AgentEffort;
      goalId?: string | null;
      context?: string;
    } = {},
  ) =>
    request<{
      status: string;
      thread: ChatThread;
      message: ChatMessage;
      run: ChatRun;
      goal?: AgentGoal;
    }>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}/messages`, {
      method: "POST",
      body: JSON.stringify({
        content,
        mode: options.mode ?? "chat",
        effort: options.effort ?? "high",
        goal_id: options.goalId ?? undefined,
        context: options.context,
      }),
    }),
  agentHome: () => request<AgentHome>("/api/v1/agent/home"),
  agentGoals: (params: { status?: string; limit?: number } = {}) =>
    request<{
      status: string;
      school_id: string;
      count: number;
      goals: AgentGoal[];
    }>(`/api/v1/agent/goals${query(params)}`),
  agentGoal: (goalId: string) =>
    request<AgentGoalDetail>(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}`,
    ),
  agentPulse: (limit = 50) =>
    request<AgentPulse>(`/api/v1/agent/pulse${query({ limit })}`),
  agentCaughtThread: (eventId: number) =>
    request<CaughtThreadResponse>(
      `/api/v1/agent/pulse/${encodeURIComponent(String(eventId))}/thread`,
      { method: "POST" },
    ),
  agentStatus: () => request<AgentStatus>("/api/v1/agent/status"),
  agentAnswer: (goalId: string, content: string) =>
    request<{ status: string; goal: AgentGoal }>(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}/answer`,
      { method: "POST", body: JSON.stringify({ content }) },
    ),
  agentPause: (goalId: string) =>
    request<{ status: string; goal: AgentGoal }>(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}/pause`,
      { method: "POST" },
    ),
  agentResume: (goalId: string) =>
    request<{ status: string; goal: AgentGoal }>(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}/resume`,
      { method: "POST" },
    ),
  agentCancel: (goalId: string) =>
    request<{ status: string; goal: AgentGoal }>(
      `/api/v1/agent/goals/${encodeURIComponent(goalId)}/cancel`,
      { method: "POST" },
    ),
  chatCancel: (threadId: string) =>
    request<{
      status: string;
      cancelled: boolean;
      reason: string;
      run: ChatRun | null;
    }>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}/cancel`, {
      method: "POST",
    }),
  chatOverview: () => request<ChatOverview>("/api/v1/chat/overview"),
  // Day 10 artifact viewer: the registry list is read-only and school-scoped.
  chatArtifacts: (limit = 50) =>
    request<ArtifactListResponse>(
      `/api/v1/chat/artifacts${query({ limit })}`,
    ),
  chatArtifactPreview: (artifactId: string) =>
    request<ArtifactPreview>(
      `/api/v1/chat/artifacts/${encodeURIComponent(artifactId)}/preview`,
    ),
  chatArtifactPages: (artifactId: string) =>
    request<ArtifactPageList>(
      `/api/v1/chat/artifacts/${encodeURIComponent(artifactId)}/pages`,
    ),
  chatArtifactEdit: (
    artifactId: string,
    edits: Array<{ find: string; replace: string }>,
  ) =>
    request<ArtifactEditResponse>(
      `/api/v1/chat/artifacts/${encodeURIComponent(artifactId)}/edit`,
      { method: "POST", body: JSON.stringify({ edits }) },
    ),
  // Alan morning brief (ALAN-1 Day 4). Both calls are read-only: the run
  // produces a brief and stages nothing.
  briefLatest: () => request<MorningBrief>("/api/v1/chat/briefs/latest"),
  briefRun: (force = false) =>
    request<{
      status: string;
      school_id: string;
      created: boolean;
      idempotent: boolean;
      run_id: string;
      brief: MorningBrief;
    }>("/api/v1/chat/briefs/run", {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
  // Brain v2.1 Phase 5: the latest scheduled scans and task proposals. Read-only.
  proactiveLatest: () =>
    request<ProactiveLatest>("/api/v1/chat/proactive/latest"),
  // Day 5 case cards. Read-only, tenant-scoped, chat permission.
  welfareCases: () => request<WelfareScan>("/api/v1/chat/welfare/cases"),
  dataHealth: (gradeLevel?: number) =>
    request<DataHealth>(
      `/api/v1/chat/data-health${query({ grade_level: gradeLevel })}`,
    ),
  // Day 6: family anti-fatigue preview and attendance outreach counts.
  familyDigests: () => request<FamilyShield>("/api/v1/chat/families/digests"),
  chatAttendanceOutreach: (channel = "email") =>
    request<OutreachSummary>(
      `/api/v1/chat/attendance/outreach${query({ channel })}`,
    ),
  // Day 7: grading moderation counts and the read-only portal co-sign matrix.
  chatGradingModeration: () =>
    request<ModerationSummary>("/api/v1/chat/grading/moderation"),
  chatSinkerReadiness: (portalTarget?: string, drift?: string) =>
    request<CosignReadiness>(
      `/api/v1/chat/sinker/readiness${query({
        portal_target: portalTarget,
        drift,
      })}`,
    ),
  // Day 11 template management. These are settings mutations, audited by the
  // API; they never send, approve or execute an external action.
  templates: (kind?: string) =>
    request<TemplateListResponse>(
      `/api/v1/plugin/templates${query({ kind })}`,
    ),
  createTemplate: (body: {
    kind: string;
    name: string;
    spec_markdown: string;
    sample_base64?: string;
    sample_filename?: string;
  }) =>
    request<{ status: string; school_id: string; template: TemplateRow }>(
      "/api/v1/plugin/templates",
      { method: "POST", body: JSON.stringify(body) },
    ),
  activateTemplate: (kind: string, version: number) =>
    request<{ status: string; school_id: string; template: TemplateRow }>(
      `/api/v1/plugin/templates/${encodeURIComponent(kind)}/${version}/activate`,
      { method: "POST" },
    ),
  rollbackTemplate: (kind: string) =>
    request<{ status: string; school_id: string; template: TemplateRow }>(
      `/api/v1/plugin/templates/${encodeURIComponent(kind)}/rollback`,
      { method: "POST" },
    ),
  resetTemplate: (kind: string) =>
    request<{
      status: string;
      school_id: string;
      kind: string;
      deactivated: number;
      active: null;
      source: string;
    }>(
      `/api/v1/plugin/templates/${encodeURIComponent(kind)}/active`,
      { method: "DELETE" },
    ),
  // Day 14: per-person Gmail/Calendar accounts. Connect/revoke only record the
  // person's own account pointer; there is no send, draft or approval here.
  connectors: () =>
    request<ConnectorHealthResponse>("/api/v1/plugin/connectors"),
  connectConnector: (connector: string) =>
    request<{ status: string; school_id: string; account: ConnectorAccount }>(
      `/api/v1/plugin/connectors/${encodeURIComponent(connector)}/connect`,
      { method: "POST" },
    ),
  revokeConnector: (connector: string) =>
    request<{ status: string; school_id: string; account: ConnectorAccount }>(
      `/api/v1/plugin/connectors/${encodeURIComponent(connector)}/revoke`,
      { method: "POST" },
    ),
  connectorConnectUrl: (connector: string) =>
    request<{
      connector: string;
      status: string;
      url?: string | null;
      source: string;
      steps?: string[];
      note?: string;
    }>(
      `/api/v1/plugin/connectors/${encodeURIComponent(connector)}/connect-url`,
    ),
  connectorInbox: (limit = 5) =>
    request<ConnectorReadResponse>(
      `/api/v1/plugin/connectors/inbox${query({ limit })}`,
    ),
  connectorCalendar: (limit = 5) =>
    request<ConnectorReadResponse>(
      `/api/v1/plugin/connectors/calendar${query({ limit })}`,
    ),
  // ALAN-1 Day 15: WhatsApp Business read-only surfaces. No stage, no send.
  whatsappOverview: () =>
    request<WhatsAppOverview>("/api/v1/plugin/whatsapp"),
  whatsappInbound: (limit = 5) =>
    request<WhatsAppInboundSummary>(
      `/api/v1/plugin/whatsapp/inbound${query({ limit })}`,
    ),
  whatsappReceipts: () =>
    request<WhatsAppReceiptSummary>("/api/v1/plugin/whatsapp/receipts"),
  whatsappPreview: (studentId: number, options: {
    minStage?: string;
    language?: string;
  } = {}) =>
    request<WhatsAppPreview>(
      `/api/v1/plugin/whatsapp/preview${query({
        student_id: studentId,
        min_stage: options.minStage,
        language: options.language,
      })}`,
    ),
  // ALAN-1 Day 16: Teams read + staged send. Only `stageTeamsMessage` mutates,
  // and it creates exactly one approval — never an outbox row or a send.
  teamsOverview: () => request<TeamsOverview>("/api/v1/plugin/teams"),
  teamsStaged: (limit = 5) =>
    request<TeamsStaged>(`/api/v1/plugin/teams/staged${query({ limit })}`),
  teamsBrief: (day?: string, channelId?: string) =>
    request<TeamsBrief>(
      `/api/v1/plugin/teams/meeting-brief${query({ day, channel_id: channelId })}`,
    ),
  teamsChannelContext: (channelId: string, limit = 5) =>
    request<{ status: string; count: number; items: unknown[] }>(
      `/api/v1/plugin/teams/channel-context${query({
        channel_id: channelId,
        limit,
      })}`,
    ),
  // Parses a shared transcript into proposals. Writes nothing, assigns nothing.
  teamsNotesPreview: (transcript: string, channelId?: string) =>
    request<TeamsNotesPreview>("/api/v1/plugin/teams/notes/preview", {
      method: "POST",
      body: JSON.stringify({ transcript, channel_id: channelId }),
    }),
  stageTeamsMessage: (payload: {
    channel_id: string;
    channel_name?: string;
    body: string;
  }) =>
    request<{ status: string; approval_id: string; nothing_sent: boolean }>(
      "/api/v1/plugin/teams/stage",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  streamChat: streamChatEvents,
  streamAgentGoalEvents,
};
