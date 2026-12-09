// Pure chat helpers: SSE parsing, the reducer, evidence formatting and
// refusal/staleness rules.
//
// No React, no DOM, no fetch: the transport lives in `api/client.ts` and the
// components only render what this module returns.  The node-env vitest suite
// pins the reducer so reconnect/replay is testable without a browser.

import type { MorningBrief } from "./brief";
import type { ConnectorHealthRow } from "./connectors";
import { translate, type Locale } from "./branding";

export type ChatRole = "user" | "assistant" | "system" | "tool";

export interface EvidencePill {
  kind: string;
  // Refusal pills carry the human explanation, not just the machine code.
  title?: string;
  try_next?: string[];
  detail?: string;
  source?: string;
  as_of?: string;
  query_hash?: string;
  row_count?: number;
  policy_pack_version?: string;
  clause_id?: string;
  clause_number?: string;
  policy_title?: string;
  heading?: string;
  title_ar?: string;
  heading_ar?: string;
  graph_path?: string;
  grade_level?: number;
  student_id?: number;
  effective_days?: number;
  stage?: string;
  risk_type?: string;
  last_absence_date?: string;
  code?: string;
  reason?: string;
  action_id?: string;
  id?: string;
  status?: string;
  sha256?: string;
  bytes?: number;
  minutes_total?: number;
  hours_total?: number;
}

export interface AnswerBlock {
  kind: string;
  label?: string;
  value?: number;
  unit?: string;
  title?: string;
  heading?: string;
  columns?: string[];
  rows?: (string | number)[][];
  clause_id?: string;
  clause_number?: string;
  path?: string;
  path_count?: number;
  risk_type?: string;
  source?: string;
  as_of?: string;
  policy_pack_version?: string;
  title_ar?: string;
  heading_ar?: string;
}

export interface ChatMessage {
  message_id: string;
  thread_id: string;
  school_id?: string;
  role: ChatRole | string;
  content: string;
  run_id?: string | null;
  evidence: EvidencePill[];
  blocks: AnswerBlock[];
  created_at?: string | null;
}

export interface ChatPlanStep {
  step?: number;
  tool?: string;
  args?: Record<string, unknown>;
  why?: string;
}

export interface ChatRunStep {
  step_no?: number;
  phase?: string;
  tool?: string | null;
  status?: string;
  error_code?: string | null;
}

export interface ChatSubagentRun {
  run_id: string;
  agent_name?: string | null;
  status?: string | null;
  intent?: string | null;
  steps_used?: number | null;
  refusal_code?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
}

export interface ChatRun {
  run_id: string;
  status: string;
  intent?: string | null;
  steps_used?: number | null;
  refusal_code?: string | null;
  refusal_reason?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  plan?: ChatPlanStep[] | null;
  steps?: ChatRunStep[] | null;
  subagents?: ChatSubagentRun[] | null;
}

export interface RunProgress {
  current: number;
  total: number;
  tool: string | null;
}

export interface PlanRow {
  step: number;
  tool: string;
  why: string;
  status: string;
}

export type FollowUpKey =
  | "clinic"
  | "attendance"
  | "staffing"
  | "grading"
  | "brief"
  | "approvals"
  | "roi";

export interface ChatThread {
  thread_id: string;
  title: string;
  status: string;
  last_message_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ChatOverviewTile {
  count?: number;
  hours?: number;
  detail?: string;
}

export interface ChatOverview {
  status: string;
  as_of: string;
  timezone: string;
  policy_pack_version?: string | null;
  tiles: {
    work_today: ChatOverviewTile;
    needs_you: ChatOverviewTile;
    files: ChatOverviewTile;
    hours_returned: ChatOverviewTile;
  };
  workflows: { workflow: string; count: number }[];
  week: { date: string; count: number }[];
  approvals: {
    approved: number;
    rejected: number;
    pending: number;
    total: number;
    window: string;
  };
  brief: MorningBrief;
  connectors?: ConnectorHealthRow[];
  alan_can_write: boolean;
}

// ---------------------------------------------------------------------------
// Events and reducer
// ---------------------------------------------------------------------------

export type ChatEvent =
  | { type: "reset"; messages: ChatMessage[]; run: ChatRun | null }
  | { type: "message"; message: ChatMessage }
  | { type: "run"; run: ChatRun }
  | { type: "done"; reason?: string }
  | { type: "error"; message: string };

export interface ChatState {
  messages: ChatMessage[];
  run: ChatRun | null;
  done: boolean;
  error: string | null;
}

export const initialChatState: ChatState = {
  messages: [],
  run: null,
  done: false,
  error: null,
};

function isMessage(value: unknown): value is ChatMessage {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<ChatMessage>;
  return (
    typeof candidate.message_id === "string" &&
    typeof candidate.role === "string" &&
    typeof candidate.content === "string"
  );
}

function normaliseMessage(message: ChatMessage): ChatMessage {
  return {
    ...message,
    evidence: Array.isArray(message.evidence) ? message.evidence : [],
    blocks: Array.isArray(message.blocks) ? message.blocks : [],
  };
}

/** Append, or replace in place when the same message id arrives again. */
export function upsertMessage(
  messages: ChatMessage[],
  incoming: ChatMessage,
): ChatMessage[] {
  const message = normaliseMessage(incoming);
  const index = messages.findIndex((item) => item.message_id === message.message_id);
  if (index < 0) return [...messages, message];
  const next = messages.slice();
  next[index] = message;
  return next;
}

export function chatReducer(state: ChatState, event: ChatEvent): ChatState {
  switch (event.type) {
    case "reset": {
      let messages: ChatMessage[] = [];
      for (const message of event.messages ?? []) {
        if (isMessage(message)) messages = upsertMessage(messages, message);
      }
      return { messages, run: event.run ?? null, done: false, error: null };
    }
    case "message": {
      if (!isMessage(event.message)) return state;
      return { ...state, messages: upsertMessage(state.messages, event.message) };
    }
    case "run":
      return { ...state, run: event.run, done: false };
    case "done":
      return { ...state, done: true };
    case "error":
      return { ...state, error: event.message };
    default:
      return state;
  }
}

// ---------------------------------------------------------------------------
// SSE parsing
// ---------------------------------------------------------------------------

function toEvent(name: string, payload: unknown): ChatEvent | null {
  if (!payload || typeof payload !== "object") return null;
  const body = payload as Record<string, unknown>;
  switch (name) {
    case "reset":
      return {
        type: "reset",
        messages: Array.isArray(body.messages)
          ? (body.messages as ChatMessage[])
          : [],
        run: (body.run as ChatRun | null) ?? null,
      };
    case "message":
      return isMessage(body) ? { type: "message", message: body } : null;
    case "run": {
      const run = body.run_id
        ? (body as unknown as ChatRun)
        : (body.run as ChatRun | undefined);
      return run && run.run_id ? { type: "run", run } : null;
    }
    case "done":
      return { type: "done", reason: typeof body.reason === "string" ? body.reason : undefined };
    case "error":
      return {
        type: "error",
        message: typeof body.message === "string" ? body.message : "Stream error",
      };
    default:
      return null;
  }
}

/**
 * Split one SSE chunk into complete frames, returning the unfinished tail.
 *
 * Handles CRLF, comment lines and multi-line ``data:`` fields.  A frame whose
 * JSON is malformed is dropped rather than thrown: one bad frame must not
 * kill the transcript.
 */
export function parseSseBuffer(buffer: string): {
  events: ChatEvent[];
  rest: string;
} {
  const normalised = buffer.replace(/\r\n/g, "\n");
  const frames = normalised.split("\n\n");
  const rest = frames.pop() ?? "";
  const events: ChatEvent[] = [];
  for (const frame of frames) {
    let name = "message";
    const data: string[] = [];
    for (const line of frame.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) name = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (data.length === 0) continue;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join("\n"));
    } catch {
      continue;
    }
    const event = toEvent(name, payload);
    if (event) events.push(event);
  }
  return { events, rest };
}

// ---------------------------------------------------------------------------
// Evidence formatting
// ---------------------------------------------------------------------------

function countLabel(count: number | undefined, locale: Locale = "en"): string {
  if (typeof count !== "number" || !Number.isFinite(count)) return "";
  if (locale === "ar") return translate("ar", "pillRosterCount", { count });
  return `${count} row${count === 1 ? "" : "s"}`;
}

export function pillLabel(pill: EvidencePill, locale: Locale = "en"): string {
  const arabic = locale === "ar";
  switch (pill.kind) {
    case "roster": {
      const where =
        typeof pill.grade_level === "number"
          ? arabic
            ? translate("ar", "pillRosterGrade", { grade: pill.grade_level })
            : `Grade ${pill.grade_level}`
          : arabic
            ? translate("ar", "pillRoster")
            : "Roster";
      return `${where} · ${countLabel(pill.row_count, locale) || (arabic ? translate("ar", "pillDefault") : "count")}`;
    }
    case "policy": {
      const clause = pill.clause_number ?? pill.clause_id ?? (arabic ? "—" : "clause");
      return arabic
        ? translate("ar", "pillPolicy", { clause })
        : `Clause ${clause}`;
    }
    case "attendance": {
      if (typeof pill.effective_days === "number") {
        return arabic
          ? translate("ar", "pillAttendanceDays", { count: pill.effective_days })
          : `Attendance · ${pill.effective_days} effective day${pill.effective_days === 1 ? "" : "s"}`;
      }
      return arabic
        ? translate("ar", "pillAttendance")
        : "Attendance";
    }
    case "graph":
      return arabic ? translate("ar", "pillGraph") : "Graph path";
    case "refusal":
      // The code is a diagnostic key, never the label a person reads.
      return translate(locale, "pillRefusal");
    case "cancelled":
      return arabic ? translate("ar", "pillStopped") : "Stopped";
    default:
      return pill.kind || (arabic ? translate("ar", "pillDefault") : "Evidence");
  }
}

export function pillDetail(pill: EvidencePill, locale: Locale = "en"): string {
  const arabic = locale === "ar";
  const parts: string[] = [];
  if (pill.source) parts.push(pill.source);
  if (pill.clause_id && pill.clause_id !== pill.clause_number) parts.push(pill.clause_id);
  if (pill.policy_title) parts.push(pill.policy_title);
  if (pill.graph_path) parts.push(pill.graph_path);
  if (pill.as_of) {
    const asOf = formatAsOf(pill.as_of);
    parts.push(
      arabic
        ? translate("ar", "asOf", { as_of: asOf })
        : `as of ${asOf}`,
    );
  }
  if (pill.query_hash) {
    parts.push(
      arabic
        ? translate("ar", "hashPrefix", { hash: pill.query_hash })
        : `hash ${pill.query_hash}`,
    );
  }
  if (pill.policy_pack_version) {
    const pack = shortHash(pill.policy_pack_version);
    parts.push(
      arabic
        ? translate("ar", "packPrefixShort", { pack })
        : `pack ${pack}`,
    );
  }
  return parts.join(" · ");
}

export function shortHash(value: string | undefined): string {
  if (!value) return "";
  // A pack version is displayed as its algorithm plus twelve hex characters:
  // enough to compare two screenshots, never mistaken for the full digest.
  if (value.startsWith("sha256:")) return `sha256:${value.slice(7, 19)}…`;
  return value;
}

/**
 * Keep only well-formed blocks. A malformed block is dropped rather than
 * rendered as a half-empty card: the transcript still has the text answer.
 */
export function blocksOf(message: ChatMessage): AnswerBlock[] {
  const raw = Array.isArray(message.blocks) ? message.blocks : [];
  return raw.filter((block): block is AnswerBlock => {
    if (!block || typeof block !== "object") return false;
    switch (block.kind) {
      case "metric":
        return typeof block.value === "number" && typeof block.label === "string";
      case "table":
        return Array.isArray(block.columns) && Array.isArray(block.rows);
      case "clause":
        return typeof block.clause_id === "string";
      case "graph":
        return typeof block.path === "string";
      default:
        return false;
    }
  });
}

export function refusalOf(message: ChatMessage): EvidencePill | null {
  return message.evidence.find((pill) => pill.kind === "refusal") ?? null;
}

export function cancelledOf(message: ChatMessage): EvidencePill | null {
  return message.evidence.find((pill) => pill.kind === "cancelled") ?? null;
}

export function clarificationOf(message: ChatMessage): EvidencePill | null {
  return message.evidence.find((pill) => pill.kind === "clarification") ?? null;
}

// ---------------------------------------------------------------------------
// Status, time and staleness
// ---------------------------------------------------------------------------

export function runStatusText(status: string | null | undefined): string {
  switch (status) {
    case "PLANNING":
    case "RUNNING":
      return "Running";
    case "SUCCEEDED":
      return "Answered";
    case "REFUSED":
      return "Refused";
    case "NEEDS_INPUT":
      return "Needs input";
    case "CANCELLED":
      return "Stopped";
    case "FAILED":
    case "BUDGET_EXCEEDED":
      return "Stopped before an answer";
    default:
      return "Ready";
  }
}

export function subagentsOf(run: ChatRun | null | undefined): ChatSubagentRun[] {
  const rows = Array.isArray(run?.subagents) ? run?.subagents : [];
  return rows.filter(
    (row): row is ChatSubagentRun =>
      !!row && typeof row === "object" && typeof row.run_id === "string",
  );
}

/**
 * Pair each plan step with the trace row that executed it.
 *
 * A direct plan pairs with ACT rows; a specialist plan (tools named
 * ``subagent.*``) pairs with SUBAGENT rows. Missing rows stay PENDING rather
 * than being guessed as successful.
 */
export function planRows(run: ChatRun | null | undefined): PlanRow[] {
  const plan = Array.isArray(run?.plan) ? run.plan : [];
  if (plan.length === 0) return [];
  const steps = Array.isArray(run?.steps) ? run.steps : [];
  const specialistPlan = plan.some((step) =>
    String(step.tool ?? "").startsWith("subagent."),
  );
  const executed = steps.filter((step) =>
    specialistPlan ? step.phase === "SUBAGENT" : step.phase === "ACT",
  );
  return plan.map((step, index) => ({
    step: typeof step.step === "number" ? step.step : index + 1,
    tool: String(step.tool ?? "step"),
    why: String(step.why ?? ""),
    status: String(executed[index]?.status ?? "PENDING"),
  }));
}

/** Deterministic follow-up prompts for the intent that just answered. */
export function followUpKeysFor(
  intent: string | null | undefined,
): FollowUpKey[] {
  const keys: Record<string, FollowUpKey[]> = {
    clinic: ["clinic", "attendance"],
    clinic_visits: ["clinic", "attendance"],
    clinic_medication: ["clinic", "attendance"],
    attendance: ["attendance", "brief"],
    compliance: ["attendance", "brief"],
    staff_leave: ["staffing", "brief"],
    timetable: ["staffing", "brief"],
    coverage: ["staffing", "brief"],
    grading: ["grading", "brief"],
    curriculum: ["grading", "brief"],
    approvals: ["approvals", "roi"],
    audit: ["approvals", "roi"],
    artifacts: ["approvals", "roi"],
    worklog: ["approvals", "roi"],
    roi: ["roi", "approvals"],
    overview_brief: ["brief", "attendance"],
    policy: ["brief", "attendance"],
  };
  return Array.from(new Set(keys[String(intent ?? "")] ?? ["brief"]));
}

export function runStatusTone(
  status: string | null | undefined,
): "neutral" | "good" | "warning" | "critical" {
  switch (status) {
    case "RUNNING":
    case "PLANNING":
      return "warning";
    case "SUCCEEDED":
      return "good";
    case "REFUSED":
      return "critical";
    case "NEEDS_INPUT":
      return "warning";
    default:
      return "neutral";
  }
}

const DONE_STEP_STATUSES = new Set([
  "EXECUTED",
  "PROPOSED",
  "ERROR",
  "REFUSED",
  "REJECTED",
  "SKIPPED",
]);

/**
 * Live plan progress for the running turn.
 *
 * The row only appears while a run is PLANNING or RUNNING; terminal runs keep
 * their answer and evidence instead. `current` is 1-based (the step being
 * executed), so the bar renders `current - 1` completed steps.
 */
export function runProgress(
  run: ChatRun | null | undefined,
): RunProgress | null {
  if (!run || (run.status !== "PLANNING" && run.status !== "RUNNING")) {
    return null;
  }
  const plan = Array.isArray(run.plan) ? run.plan : [];
  const steps = Array.isArray(run.steps) ? run.steps : [];
  const acts = steps.filter(
    (step) =>
      step.phase === "ACT" && DONE_STEP_STATUSES.has(String(step.status)),
  );
  const total = Math.max(
    plan.length,
    acts.length,
    Number(run.steps_used ?? 0),
  );
  if (run.status === "PLANNING" || total === 0) {
    return { current: 0, total, tool: null };
  }
  const done = Math.min(acts.length, total);
  if (done >= total) {
    return {
      current: total,
      total,
      tool: acts[done - 1]?.tool ?? plan[total - 1]?.tool ?? null,
    };
  }
  return {
    current: done + 1,
    total,
    tool: plan[done]?.tool ?? acts[done]?.tool ?? null,
  };
}

const GST_TIME = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "Asia/Dubai",
});

const GST_DATE = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  timeZone: "Asia/Dubai",
});

/** A time in the school's timezone; an invalid input renders as an em dash. */
export function formatAsOf(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return `${GST_DATE.format(date)} ${GST_TIME.format(date)} GST`;
}

/**
 * A number without an as-of is treated as stale: unknown age is not fresh.
 */
export function isStale(
  asOf: string | null | undefined,
  nowMs: number,
  maxAgeMs = 24 * 60 * 60 * 1000,
): boolean {
  if (!asOf) return true;
  const parsed = new Date(asOf).getTime();
  if (Number.isNaN(parsed)) return true;
  return nowMs - parsed > maxAgeMs;
}

export function threadLabel(thread: ChatThread): string {
  const title = (thread.title ?? "").trim();
  return title || "New conversation";
}
