import { describe, expect, it } from "vitest";
import { parseLessonPlan } from "./lessonPlan";

describe("parseLessonPlan", () => {
  it("separates the original plan from the generated enhancement", () => {
    const parsed = parseLessonPlan(
      [
        "Students measure plant growth over two weeks.",
        "",
        "---",
        "## AI Competency Enhancement (auto-generated draft)",
        "",
        "Integrate at least one activity per strand:",
        "",
        "  • [StrandB] Data: Collect and chart measurements.",
        "  • [StrandC] Models: Train a simple predictor.",
        "",
        "### Suggested integration points",
        "1. Warm-up: collect leaf measurements.",
        "2. Practice: classify the measurements.",
        "3. Closure: discuss privacy.",
      ].join("\n"),
    );

    expect(parsed.original.map((block) => block.kind)).toContain("paragraph");
    expect(parsed.enhancement.some((block) => block.kind === "heading")).toBe(true);
    expect(parsed.enhancement.filter((block) => block.kind === "bullet")).toHaveLength(2);
    expect(parsed.enhancement.filter((block) => block.kind === "ordered")).toHaveLength(3);
    expect(JSON.stringify(parsed)).not.toContain("##");
  });

  it("returns no enhancement when the model echoed the original plan", () => {
    const parsed = parseLessonPlan("A short original lesson.");
    expect(parsed.original).toHaveLength(1);
    expect(parsed.enhancement).toEqual([]);
  });
});
