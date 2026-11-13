import type { AuthResponse, HostConfig, MeResponse } from "./types";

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
    super(message ?? detailMessage ?? `Request failed (${status})`);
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
  if (!response.ok) throw new ApiError(response.status, body);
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
  logout: async (): Promise<void> => {
    try {
      await request<Record<string, unknown>>("/api/v1/auth/logout", { method: "POST" });
    } finally {
      clearSession();
    }
  },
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
};
