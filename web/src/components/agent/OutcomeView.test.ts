import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { OutcomeView } from "./OutcomeView";

function render(outcome: Parameters<typeof OutcomeView>[0]["outcome"]) {
  return renderToStaticMarkup(createElement(OutcomeView, { outcome }));
}

describe("OutcomeView", () => {
  it("renders structured sections and per-finding evidence", () => {
    const html = render({
      completion: "partial",
      findings: [
        { text: "Grade 8 attendance is 92%.", evidence_ids: ["ev-att-1"] },
      ],
      interpretations: ["The gap is concentrated on Sundays."],
      recommendations: ["Review the Sunday register."],
      assumptions: ["Attendance rows are current."],
      gaps: ["No clinic join was available."],
      follow_ups: ["Ask the registrar for the absent list."],
      artifact_ids: ["artifact-1"],
      proposal_ids: ["approval-9"],
    });
    expect(html).toContain("Findings");
    expect(html).toContain("Grade 8 attendance is 92%.");
    expect(html).toContain("ev-att-1");
    expect(html).toContain("Interpretation");
    expect(html).toContain("Recommended next steps");
    expect(html).toContain("Evidence gaps");
    expect(html).toContain("Partial result");
    expect(html).toContain("1 file prepared");
    expect(html).toContain("1 proposal staged");
    expect(html).toContain("Nothing was sent");
  });

  it("omits empty sections and never fabricates an evidence id", () => {
    const html = render({
      findings: [{ text: "Enrollment changed.", evidence_ids: [] }],
      recommendations: [],
      gaps: [],
    });
    expect(html).toContain("Enrollment changed.");
    expect(html).toContain("No evidence reference was returned");
    expect(html).not.toContain("Recommended next steps");
    expect(html).not.toContain("Evidence gaps");
    expect(html).not.toContain("file prepared");
  });

  it("renders nothing when no structured outcome exists", () => {
    expect(render(null)).toBe("");
    expect(render({})).toBe("");
  });
});
