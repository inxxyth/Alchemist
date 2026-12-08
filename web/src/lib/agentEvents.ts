// Pure goal-event plumbing for the agent-first surface.
//
// The backend persists a monotonic `seq` per goal and mirrors safe run activity
// (plan, tool, observation, proposal, artifact, terminal status) into that
// feed. This module keeps the client honest across a reload: it dedupes on both
// `seq` and `event_key`, ignores stale plan versions without ever hiding a
// terminal/safety event, and exposes the cursor used to resume the SSE stream.
//
// Nothing here interprets school facts; it only orders and filters envelopes.

import type { AgentEvent, AgentGoalStatus } from "./agentHome";

export const GOAL_EVENT_STATUSES: ReadonlySet<AgentGoalStatus> = new Set([
  "ACTIVE",
  "WAITING_INPUT",
  "WAITING_APPROVAL",
  "WAITING_EVENT",
  "SCHEDULED",
  "PAUSED",
  "SUCCEEDED",
  "CANCELLED",
  "FAILED",
]);

export const TERMINAL_STATUSES: ReadonlySet<AgentGoalStatus> = new Set([
  "SUCCEEDED",
  "CANCELLED",
  "FAILED",
]);

export interface GoalEventState {
  goalId: string | null;
  events: AgentEvent[];
  lastSeq: number;
  seenSeqs: number[];
  seenKeys: string[];
  planVersion: number;
  status: AgentGoalStatus | null;
  waitingReason: string | null;
  statusSeq: number;
}

export const initialGoalEventState: GoalEventState = {
  goalId: null,
  events: [],
  lastSeq: 0,
  seenSeqs: [],
  seenKeys: [],
  planVersion: 1,
  status: null,
  waitingReason: null,
  statusSeq: 0,
};

export type GoalEventAction =
  | {
      type: "snapshot";
      goalId: string;
      status?: string | null;
      waitingReason?: string | null;
      planVersion?: number | null;
      events?: AgentEvent[];
    }
  | { type: "receive"; event: AgentEvent }
  | { type: "reset" };

export type GoalStreamFrame =
  | { type: "event"; event: AgentEvent }
  | { type: "done"; reason?: string }
  | { type: "error"; message: string };

function asStatus(value: unknown): AgentGoalStatus | null {
  return typeof value === "string" && GOAL_EVENT_STATUSES.has(value as AgentGoalStatus)
    ? (value as AgentGoalStatus)
    : null;
}

export function isGoalEvent(value: unknown): value is AgentEvent {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<AgentEvent>;
  return (
    typeof candidate.seq === "number" &&
    Number.isFinite(candidate.seq) &&
    typeof candidate.type === "string" &&
    typeof candidate.goal_id === "string"
  );
}

export function eventKey(event: AgentEvent): string {
  return event.event_key?.trim() || `${event.seq}:${event.type}`;
}

function isPlanScoped(type: string): boolean {
  return type.startsWith("plan.") || type.startsWith("task.");
}

function waitingReasonFor(event: AgentEvent): string | null {
  const payload = event.payload ?? {};
  const reason = payload["waiting_reason"];
  if (typeof reason === "string" && reason.trim()) return reason.trim();
  if (event.type === "goal.waiting" && event.summary?.trim()) {
    return event.summary.trim();
  }
  return null;
}

function applyEvent(state: GoalEventState, event: AgentEvent): GoalEventState {
  const seq = Math.trunc(event.seq);
  const key = eventKey(event);
  const nextSeq = Math.max(state.lastSeq, seq);
  if (state.seenSeqs.includes(seq) || state.seenKeys.includes(key)) {
    // A reconnect may replay the overlapping frame. The cursor still moves so
    // the next request does not ask for the same row forever.
    return {
      ...state,
      lastSeq: nextSeq,
      seenSeqs: state.seenSeqs.includes(seq)
        ? state.seenSeqs
        : [...state.seenSeqs, seq],
      seenKeys: state.seenKeys.includes(key)
        ? state.seenKeys
        : [...state.seenKeys, key],
    };
  }

  const seen = {
    lastSeq: nextSeq,
    seenSeqs: [...state.seenSeqs, seq],
    seenKeys: [...state.seenKeys, key],
  };

  const version =
    typeof event.plan_version === "number" && Number.isFinite(event.plan_version)
      ? Math.trunc(event.plan_version)
      : null;

  let planVersion = state.planVersion;
  let events = state.events;
  if (isPlanScoped(event.type) && version !== null) {
    if (version < state.planVersion) {
      // Stale plan/task activity is hidden, but its cursor is consumed.
      return { ...state, ...seen };
    }
    planVersion = Math.max(state.planVersion, version);
  }
  events = [...events, event];

  let status = state.status;
  let waitingReason = state.waitingReason;
  let statusSeq = state.statusSeq;
  if (event.type.startsWith("goal.") && seq >= statusSeq) {
    const reported = asStatus(event.status);
    if (reported) {
      status = reported;
      statusSeq = seq;
      if (reported === "WAITING_INPUT" ||
          reported === "WAITING_APPROVAL" ||
          reported === "WAITING_EVENT" ||
          reported === "SCHEDULED" ||
          reported === "PAUSED") {
        waitingReason = waitingReasonFor(event) ?? state.waitingReason;
      } else {
        waitingReason = null;
      }
    }
  }

  return {
    ...state,
    ...seen,
    events: events.sort((a, b) => a.seq - b.seq),
    planVersion,
    status,
    waitingReason,
    statusSeq,
  };
}

export function goalEventReducer(
  state: GoalEventState,
  action: GoalEventAction,
): GoalEventState {
  switch (action.type) {
    case "reset":
      return initialGoalEventState;
    case "snapshot": {
      let next: GoalEventState = {
        ...initialGoalEventState,
        goalId: action.goalId,
        planVersion:
          typeof action.planVersion === "number" && action.planVersion > 0
            ? Math.trunc(action.planVersion)
            : 1,
        status: asStatus(action.status),
        waitingReason: action.waitingReason?.trim() || null,
      };
      const ordered = [...(action.events ?? [])]
        .filter(isGoalEvent)
        .sort((a, b) => a.seq - b.seq);
      for (const event of ordered) next = applyEvent(next, event);
      // The snapshot's goal row is the source of truth for the current status,
      // even when the last 100 events do not include the latest transition.
      const snapshotStatus = asStatus(action.status);
      if (snapshotStatus) {
        const waiting = new Set([
          "WAITING_INPUT",
          "WAITING_APPROVAL",
          "WAITING_EVENT",
          "SCHEDULED",
          "PAUSED",
        ]);
        next = {
          ...next,
          status: snapshotStatus,
          waitingReason: waiting.has(snapshotStatus)
            ? action.waitingReason?.trim() || next.waitingReason
            : null,
        };
      }
      return next;
    }
    case "receive":
      if (!isGoalEvent(action.event)) return state;
      if (state.goalId && action.event.goal_id !== state.goalId) return state;
      return applyEvent(state, action.event);
  }
}

/** Cursor for `GET /api/v1/agent/goals/{id}/events?after=`. */
export function nextAfter(state: GoalEventState): number {
  return Math.max(0, state.lastSeq);
}

/**
 * Parse the goal SSE buffer. Goal frames are named `event`, `done` and
 * `error`; a malformed frame is dropped instead of failing the stream.
 */
export function parseGoalEventBuffer(buffer: string): {
  frames: GoalStreamFrame[];
  rest: string;
} {
  const normalised = buffer.replace(/\r\n/g, "\n");
  const rawFrames = normalised.split("\n\n");
  const rest = rawFrames.pop() ?? "";
  const frames: GoalStreamFrame[] = [];
  for (const frame of rawFrames) {
    let name = "event";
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
    if (name === "done") {
      const reason =
        payload && typeof payload === "object"
          ? (payload as Record<string, unknown>)["reason"]
          : undefined;
      frames.push({
        type: "done",
        ...(typeof reason === "string" ? { reason } : {}),
      });
      continue;
    }
    if (name === "error") {
      const record = (payload && typeof payload === "object"
        ? payload
        : {}) as Record<string, unknown>;
      const message =
        record["message"] ?? record["code"] ?? "Goal stream error";
      frames.push({ type: "error", message: String(message) });
      continue;
    }
    if (isGoalEvent(payload)) frames.push({ type: "event", event: payload });
  }
  return { frames, rest };
}
