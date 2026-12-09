// Pure types and helpers for the agent-first Alan surface. The pre-existing
// `agent.ts` module remains the Agent-page trace presentation contract; this
// module owns durable goals, the home payload and Pulse.

export type AgentMode = "chat" | "cowork";
export type AgentEffort = "quick" | "high" | "deep";
export type AgentGoalStatus =
  | "ACTIVE"
  | "WAITING_INPUT"
  | "WAITING_APPROVAL"
  | "WAITING_EVENT"
  | "SCHEDULED"
  | "PAUSED"
  | "SUCCEEDED"
  | "CANCELLED"
  | "FAILED";

export interface AgentPlanTask {
  id?: string;
  title?: string;
  step?: number;
  status?: string;
  depends_on?: string[];
  why?: string;
}

export interface AgentGoal {
  goal_id: string;
  school_id?: string;
  thread_id?: string | null;
  actor?: string;
  mode?: AgentMode;
  status: AgentGoalStatus;
  goal_text: string;
  current_plan?: AgentPlanTask[];
  plan_version?: number;
  active_run_id?: string | null;
  wake_at?: string | null;
  waiting_reason?: string | null;
  version?: number;
  created_at?: string | null;
  updated_at?: string | null;
  completed_at?: string | null;
}

export interface AgentEvent {
  seq: number;
  event_key?: string;
  goal_id: string;
  run_id?: string | null;
  type: string;
  status?: string | null;
  plan_version?: number | null;
  summary?: string;
  evidence_refs?: Array<string | Record<string, unknown>>;
  payload?: Record<string, unknown> | null;
  created_at?: string | null;
}

// The structured final result the agent loop verifies before success. Any
// field may be absent on older runs; the UI omits empty sections rather than
// rendering invented zeros.
export interface AgentOutcomeFinding {
  text: string;
  evidence_ids: string[];
}

export interface AgentOutcome {
  completion?: "complete" | "partial";
  answer?: string;
  findings?: AgentOutcomeFinding[];
  interpretations?: string[];
  recommendations?: string[];
  assumptions?: string[];
  gaps?: string[];
  follow_ups?: string[];
  artifact_ids?: string[];
  proposal_ids?: string[];
}

export interface AgentLatestRun {
  run_id: string;
  status: string;
  plan?: AgentPlanTask[];
  plan_version?: number | null;
  outcome?: AgentOutcome | null;
  refusal_code?: string | null;
  refusal_reason?: string | null;
  steps_used?: number | null;
  llm_calls?: number | null;
  evidence_ids?: string[];
  started_at?: string | null;
  ended_at?: string | null;
}

export interface AgentHomeAgent {
  execution_mode?: string;
  model_available?: boolean;
  provider_class?: string | null;
}

export interface AgentHome {
  status: string;
  school_id: string;
  active_goals: AgentGoal[];
  waiting_goals: AgentGoal[];
  recent_goals: AgentGoal[];
  needs_you: number;
  pulse_count: number;
  counts: Record<string, number>;
  agent?: AgentHomeAgent;
  worker?: {
    configured?: boolean;
    status?: string;
    detail?: string;
  };
}

export interface AgentGoalDetail {
  status: string;
  school_id: string;
  goal: AgentGoal;
  latest_run?: AgentLatestRun | null;
  events: AgentEvent[];
}

export interface AgentPulseReaction {
  summary?: string;
  findings_count?: number;
  recommendations_count?: number;
  evidence_refs?: string[];
  artifact_ids?: string[];
  proposal_ids?: string[];
  waiting_reason?: string | null;
}

export interface AgentPulseEvent {
  event_id: number;
  source: string;
  event_type: string;
  // Derived by `alan.plain_language` so the card and the caught conversation
  // use the same sentence. Older rows can omit them; the UI has fallbacks.
  headline?: string;
  detail?: string;
  domain?: string;
  tone?: string;
  occurred_at?: string | null;
  status: string;
  attempts: number;
  processed_at?: string | null;
  goal_id?: string | null;
  goal_status?: AgentGoalStatus | null;
  run_id?: string | null;
  run_status?: string | null;
  reaction?: AgentPulseReaction | null;
}

export interface AgentPulse {
  status: string;
  school_id: string;
  count: number;
  events: AgentPulseEvent[];
}

export interface AgentStatus {
  status: string;
  school_id: string;
  agent: AgentHomeAgent;
  worker: { configured?: boolean; status?: string };
  active_goals: number;
  waiting_goals: number;
  pulse_count: number;
}

export interface AgentSendOptions {
  mode?: AgentMode;
  effort?: AgentEffort;
  goalId?: string | null;
}

export const TERMINAL_GOAL_STATUSES: ReadonlySet<AgentGoalStatus> = new Set([
  "SUCCEEDED",
  "CANCELLED",
  "FAILED",
]);

export const WAITING_GOAL_STATUSES: ReadonlySet<AgentGoalStatus> = new Set([
  "WAITING_INPUT",
  "WAITING_APPROVAL",
  "WAITING_EVENT",
  "SCHEDULED",
]);

export function greetingFor(
  now: Date = new Date(),
  language: "en" | "ar" = "en",
): string {
  let hour = now.getHours();
  try {
    const part = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Dubai",
      hour: "2-digit",
      hour12: false,
    }).format(now);
    hour = Number(part) % 24;
  } catch {
    // A browser without the UAE zone still gets a sensible local greeting.
  }
  if (language === "ar") {
    if (hour < 12) return "صباح الخير";
    return "مساء الخير";
  }
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export function goalStatusLabel(status: AgentGoalStatus): string {
  switch (status) {
    case "ACTIVE":
      return "Working";
    case "WAITING_INPUT":
      return "Needs your input";
    case "WAITING_APPROVAL":
      return "Waiting for approval";
    case "WAITING_EVENT":
      return "Waiting for a school event";
    case "SCHEDULED":
      return "Scheduled";
    case "PAUSED":
      return "Paused";
    case "SUCCEEDED":
      return "Completed";
    case "CANCELLED":
      return "Stopped";
    case "FAILED":
      return "Needs attention";
  }
}

export function goalStatusTone(
  status: AgentGoalStatus,
): "good" | "warning" | "critical" | "neutral" {
  switch (status) {
    case "ACTIVE":
    case "SUCCEEDED":
      return "good";
    case "WAITING_INPUT":
    case "WAITING_APPROVAL":
    case "WAITING_EVENT":
    case "SCHEDULED":
    case "PAUSED":
      return "warning";
    case "FAILED":
      return "critical";
    case "CANCELLED":
      return "neutral";
  }
}

export function activeGoal(home: AgentHome | null): AgentGoal | null {
  if (!home) return null;
  return home.active_goals[0] ?? home.waiting_goals[0] ?? null;
}

export function latestGoal(home: AgentHome | null): AgentGoal | null {
  if (!home) return null;
  return home.recent_goals[0] ?? null;
}

export function shortGoal(text: string, limit = 88): string {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (clean.length <= limit) return clean;
  return `${clean.slice(0, Math.max(1, limit - 1))}…`;
}

export function currentTask(goal: AgentGoal | null): AgentPlanTask | null {
  const tasks = goal?.current_plan ?? [];
  return (
    tasks.find((task) => task.status === "active") ??
    tasks.find((task) => task.status === "pending") ??
    null
  );
}
