import { describe, expect, it } from "vitest";
import type { AgentEvent } from "./agentHome";
import {
  goalEventReducer,
  initialGoalEventState,
  nextAfter,
  parseGoalEventBuffer,
  type GoalEventState,
} from "./agentEvents";

const event = (
  seq: number,
  type: string,
  extra: Partial<AgentEvent> = {},
): AgentEvent => ({
  seq,
  event_key: `key-${seq}`,
  goal_id: "goal-1",
  type,
  summary: `event ${seq}`,
  ...extra,
});

const snapshot = (
  events: AgentEvent[],
  extra: {
    status?: string | null;
    waitingReason?: string | null;
    planVersion?: number | null;
  } = {},
) =>
  goalEventReducer(initialGoalEventState, {
    type: "snapshot",
    goalId: "goal-1",
    status: "ACTIVE",
    planVersion: 1,
    events,
    ...extra,
  });

const receive = (state: GoalEventState, item: AgentEvent) =>
  goalEventReducer(state, { type: "receive", event: item });

describe("goal event reducer", () => {
  it("dedupes a snapshot and stream overlap by seq and event_key", () => {
    const first = event(3, "tool.called");
    let state = snapshot([event(1, "plan.created"), first]);
    state = receive(state, first);
    state = receive(state, { ...first, seq: 4, event_key: "key-3" });
    expect(state.events.map((item) => item.seq)).toEqual([1, 3]);
    expect(state.lastSeq).toBe(4);
    expect(state.seenSeqs).toContain(4);
  });

  it("orders out-of-order arrivals and never regresses a status by seq", () => {
    let state = snapshot([]);
    state = receive(
      state,
      event(8, "goal.status_changed", { status: "ACTIVE" }),
    );
    state = receive(
      state,
      event(5, "goal.status_changed", { status: "PAUSED", summary: "pause" }),
    );
    expect(state.status).toBe("ACTIVE");
    state = receive(
      state,
      event(12, "goal.waiting", {
        status: "WAITING_APPROVAL",
        payload: { waiting_reason: "Approve the staged digest." },
      }),
    );
    expect(state.status).toBe("WAITING_APPROVAL");
    expect(state.waitingReason).toBe("Approve the staged digest.");
    expect(state.events.map((item) => item.seq)).toEqual([5, 8, 12]);
  });

  it("drops stale plan activity but never a terminal or safety event", () => {
    let state = snapshot([event(1, "plan.created", { plan_version: 2 })]);
    state = receive(state, event(2, "task.updated", { plan_version: 1 }));
    state = receive(state, event(3, "observation.recorded", { plan_version: 1 }));
    state = receive(
      state,
      event(4, "goal.completed", {
        status: "SUCCEEDED",
        plan_version: 1,
        summary: "Done.",
      }),
    );
    expect(state.planVersion).toBe(2);
    expect(state.events.map((item) => item.type)).toEqual([
      "plan.created",
      "observation.recorded",
      "goal.completed",
    ]);
    expect(state.status).toBe("SUCCEEDED");
  });

  it("applies a revised plan version and ignores a lower revision", () => {
    let state = snapshot([event(1, "plan.created", { plan_version: 1 })]);
    state = receive(state, event(2, "plan.revised", { plan_version: 3 }));
    state = receive(state, event(3, "plan.revised", { plan_version: 2 }));
    expect(state.planVersion).toBe(3);
    expect(state.events.map((item) => item.plan_version ?? null)).toEqual([
      1, 3,
    ]);
  });

  it("takes the snapshot goal row as the current status and resets cleanly", () => {
    const state = snapshot([event(1, "goal.created", { status: "ACTIVE" })], {
      status: "WAITING_INPUT",
      waitingReason: "Which grade?",
    });
    expect(state.status).toBe("WAITING_INPUT");
    expect(state.waitingReason).toBe("Which grade?");
    const reset = goalEventReducer(state, { type: "reset" });
    expect(reset).toEqual(initialGoalEventState);
  });

  it("exposes a monotonic reconnect cursor", () => {
    let state = snapshot([event(4, "tool.called")]);
    expect(nextAfter(state)).toBe(4);
    state = receive(state, event(9, "observation.recorded"));
    expect(nextAfter(state)).toBe(9);
    state = receive(state, event(4, "tool.called"));
    expect(nextAfter(state)).toBe(9);
  });

  it("ignores malformed or wrong-goal events", () => {
    const state = snapshot([]);
    const wrong = receive(state, { ...event(2, "tool.called"), goal_id: "g2" });
    expect(wrong.events).toEqual([]);
    const malformed = goalEventReducer(wrong, {
      type: "receive",
      event: { seq: Number.NaN, type: "tool.called", goal_id: "goal-1" },
    });
    expect(malformed.events).toEqual([]);
  });
});

describe("goal SSE parser", () => {
  it("parses event, done and error frames and tolerates malformed data", () => {
    const buffer = [
      "event: event",
      `data: ${JSON.stringify(event(1, "plan.created"))}`,
      "",
      "event: event",
      "data: {not json}",
      "",
      "event: error",
      `data: ${JSON.stringify({ code: "STREAM_FAILED" })}`,
      "",
      "event: done",
      `data: ${JSON.stringify({ reason: "TIMEOUT" })}`,
      "",
      "",
    ].join("\n");
    const { frames, rest } = parseGoalEventBuffer(buffer);
    expect(rest).toBe("");
    expect(frames[0]).toMatchObject({ type: "event", event: { seq: 1 } });
    expect(frames[1]).toEqual({ type: "error", message: "STREAM_FAILED" });
    expect(frames[2]).toEqual({ type: "done", reason: "TIMEOUT" });
  });

  it("keeps an incomplete frame in the rest buffer and handles CRLF", () => {
    const partial = `event: event\r\ndata: ${JSON.stringify(
      event(2, "tool.called"),
    )}\r\n`;
    const { frames, rest } = parseGoalEventBuffer(partial);
    expect(frames).toHaveLength(0);
    expect(rest).toContain("event: event");
    expect(parseGoalEventBuffer(`${rest}\r\n`).frames).toHaveLength(1);
  });
});
