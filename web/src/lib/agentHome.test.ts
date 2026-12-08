import { describe, expect, it } from "vitest";
import {
  activeGoal,
  currentTask,
  goalStatusLabel,
  goalStatusTone,
  greetingFor,
  latestGoal,
  shortGoal,
  type AgentGoal,
  type AgentHome,
} from "./agentHome";

const goal = (id: string, status: AgentGoal["status"]): AgentGoal => ({
  goal_id: id,
  status,
  goal_text: `Goal ${id}`,
  current_plan: [
    { id: "one", title: "Read evidence", status: "completed" },
    { id: "two", title: "Prepare response", status: "active" },
  ],
});

describe("agent greeting", () => {
  it("uses Dubai school-day periods", () => {
    expect(greetingFor(new Date("2026-12-02T05:00:00Z"), "en")).toBe(
      "Good morning",
    );
    expect(greetingFor(new Date("2026-12-02T10:00:00Z"), "en")).toBe(
      "Good afternoon",
    );
    expect(greetingFor(new Date("2026-12-02T16:00:00Z"), "en")).toBe(
      "Good evening",
    );
  });

  it("returns Arabic greetings and never a placeholder name", () => {
    const greeting = greetingFor(new Date("2026-12-02T10:00:00Z"), "ar");
    expect(greeting).toMatch(/^(صباح الخير|مساء الخير)$/);
  });
});

describe("goal presentation", () => {
  it("never fabricates a status label or tone", () => {
    expect(goalStatusLabel("WAITING_APPROVAL")).toBe("Waiting for approval");
    expect(goalStatusTone("FAILED")).toBe("critical");
    expect(goalStatusTone("ACTIVE")).toBe("good");
  });

  it("selects active then waiting then latest goals", () => {
    const active = goal("a", "ACTIVE");
    const waiting = goal("b", "WAITING_INPUT");
    const home: AgentHome = {
      status: "OK",
      school_id: "default",
      active_goals: [active],
      waiting_goals: [waiting],
      recent_goals: [waiting],
      needs_you: 1,
      pulse_count: 0,
      counts: {},
    };
    expect(activeGoal(home)?.goal_id).toBe("a");
    expect(latestGoal(home)?.goal_id).toBe("b");
    expect(currentTask(active)?.id).toBe("two");
  });

  it("truncates long goal text without losing a readable prefix", () => {
    const text = "a".repeat(100);
    expect(shortGoal(text, 20)).toHaveLength(20);
    expect(shortGoal(text, 20).endsWith("…")).toBe(true);
  });
});
