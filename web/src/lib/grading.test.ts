import { describe, expect, it } from "vitest";
import {
  boundaryLabel,
  confidenceTone,
  evidenceSummary,
  gradingApprovalHref,
  reviewReasonLabel,
  submissionStatusTone,
  unresolvedAnswers,
} from "./grading";

describe("grading helpers", () => {
  it("tones submission statuses", () => {
    expect(submissionStatusTone("PUBLISHED")).toBe("good");
    expect(submissionStatusTone("NEEDS_REVIEW")).toBe("warning");
    expect(submissionStatusTone("REFUSED")).toBe("critical");
    expect(submissionStatusTone("DRAFT")).toBe("serious");
    expect(submissionStatusTone("RECEIVED")).toBe("neutral");
  });

  it("tones confidence thresholds", () => {
    expect(confidenceTone(0.91)).toBe("good");
    expect(confidenceTone(0.72)).toBe("warning");
    expect(confidenceTone(0.41)).toBe("critical");
    expect(confidenceTone(null)).toBe("neutral");
  });

  it("labels review reasons", () => {
    expect(reviewReasonLabel("LOW_CONFIDENCE")).toBe("Low confidence");
    expect(reviewReasonLabel("CUSTOM_REASON")).toBe("custom reason");
  });

  it("summarises answer evidence", () => {
    expect(
      evidenceSummary({ evidence: [{}, {}], confidence: 0.78, engine: "fast_json_model" }),
    ).toBe("2 evidence item(s) · 78% confidence · fast json model");
    expect(evidenceSummary({ evidence: [], confidence: null, engine: null })).toBe(
      "0 evidence item(s) · no confidence · ungraded",
    );
  });

  it("resolves the grade boundary", () => {
    expect(boundaryLabel(84, { A: 80, B: 70 })).toBe("A");
    expect(boundaryLabel(69.9, { A: 80, B: 70 })).toBeNull();
    expect(boundaryLabel(null, { A: 80 })).toBeNull();
  });

  it("lists unresolved answers", () => {
    const answers = [
      { score: 1, requires_human_review: false },
      { score: null, requires_human_review: false },
      { score: 2, requires_human_review: true },
    ] as never;
    expect(unresolvedAnswers({ answers })).toHaveLength(2);
  });

  it("links only to an approval id", () => {
    expect(gradingApprovalHref("ACT-00042")).toBe("/approvals#ACT-00042");
    expect(gradingApprovalHref(null)).toBeNull();
  });
});
