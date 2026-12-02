import { describe, expect, it } from "vitest";
import {
  proactiveIsNotYet,
  proactiveIsRefused,
  proactiveLines,
  proactiveScans,
  proactiveSummary,
  proactiveTasks,
  type ProactiveLatest,
  type ProactiveScan,
} from "./proactive";

function scan(overrides: Partial<ProactiveScan> = {}): ProactiveScan {
  return {
    workflow: "attendance_scan",
    label: "Attendance scan",
    status: "OK",
    summary: "2 attendance case(s) in the last 7 days.",
    lines: [],
    tasks: [],
    ...overrides,
  };
}

function latest(overrides: Partial<ProactiveLatest> = {}): ProactiveLatest {
  return {
    status: "OK",
    local_date: "2026-12-02",
    workflows: [],
    ...overrides,
  };
}

describe("proactive scans", () => {
  it("keeps a well-formed scan and drops a malformed one", () => {
    const raw = [
      scan(),
      scan({ workflow: "", label: "No workflow" }),
      scan({ workflow: "clinic_scan", label: "" }),
      scan({ workflow: "grading_scan", label: "Grading", status: "" }),
      null,
      "scan",
    ] as unknown as ProactiveLatest["workflows"];
    const kept = proactiveScans(latest({ workflows: raw }));
    expect(kept.map((item) => item.workflow)).toEqual(["attendance_scan"]);
  });

  it("keeps a real zero line but drops a malformed count", () => {
    const raw = [
      {
        key: "outreach",
        label: "Attendance messages sent",
        count: 0,
        unit: "messages",
        source: "attendance_outreach",
      },
      {
        key: "ok",
        label: "Cases",
        count: 2,
        unit: "cases",
        source: "attendance_logs",
      },
      { key: "negative", label: "Neg", count: -1, unit: "cases", source: "x" },
      { key: "float", label: "Float", count: 1.5, unit: "cases", source: "x" },
      { key: "no-count", label: "No count", unit: "cases", source: "x" },
      { key: "no-label", count: 2, unit: "cases", source: "x" },
      { key: "no-source", label: "No source", count: 2, unit: "cases" },
      { key: "no-unit", label: "No unit", count: 2, source: "x" },
    ] as unknown as ProactiveScan["lines"];
    const kept = proactiveLines(scan({ lines: raw }));
    expect(kept.map((line) => line.key)).toEqual(["outreach", "ok"]);
  });

  it("keeps a complete task proposal and drops an incomplete one", () => {
    const raw = [
      {
        proposal: "Review 2 attendance case(s).",
        reason: "The scanner found a pattern.",
        priority: "high",
      },
      { proposal: "No reason", priority: "normal" },
      { reason: "No proposal", priority: "normal" },
      { proposal: "No priority", reason: "Why" },
      null,
    ] as unknown as ProactiveScan["tasks"];
    const kept = proactiveTasks(scan({ tasks: raw }));
    expect(kept).toHaveLength(1);
    expect(kept[0].priority).toBe("high");
  });

  it("distinguishes a refusal and a scan that has not run", () => {
    expect(proactiveIsRefused(scan({ status: "REFUSED" }))).toBe(true);
    expect(proactiveIsRefused(scan())).toBe(false);
    expect(proactiveIsNotYet(scan({ status: "NOT_YET" }))).toBe(true);
    expect(proactiveIsNotYet(scan())).toBe(false);
  });

  it("falls back from summary to detail without inventing text", () => {
    expect(proactiveSummary(scan({ summary: "Counted." }))).toBe("Counted.");
    expect(proactiveSummary(scan({ summary: "", detail: "Detail." }))).toBe(
      "Detail.",
    );
    expect(proactiveSummary(scan({ summary: "", detail: "" }))).toBe("");
    expect(proactiveSummary(null)).toBe("");
  });
});
