import type { GradingAnswer, Tone } from "../api/types";

/** Pure presentation helpers for the Grading desk. */

export function submissionStatusTone(status: string): Tone {
  switch (status) {
    case "PUBLISHED":
      return "good";
    case "READY":
      return "good";
    case "NEEDS_REVIEW":
    case "PENDING_APPROVAL":
      return "warning";
    case "REFUSED":
      return "critical";
    case "DRAFT":
      return "serious";
    default:
      return "neutral";
  }
}

export function confidenceTone(confidence?: number | null): Tone {
  if (confidence === null || confidence === undefined) return "neutral";
  if (confidence >= 0.8) return "good";
  if (confidence >= 0.6) return "warning";
  return "critical";
}

const REVIEW_LABELS: Record<string, string> = {
  LOW_CONFIDENCE: "Low confidence",
  BOUNDARY_SCORE: "Grade boundary",
  BLANK_RESPONSE: "Blank answer",
  SCAN_TRIAGE_MANUAL: "Scan triage",
  NO_TRANSCRIPT: "No transcript",
  DETERMINISTIC_FALLBACK: "Offline fallback",
  ARABIC_LOW_CONFIDENCE: "Arabic OCR confidence",
  PARTIAL_CREDIT_MANUAL: "Partial credit",
  ANOMALY_FLAGGED: "Anomaly flagged",
  TEACHER_REQUESTED: "Teacher requested",
};

export function reviewReasonLabel(code: string): string {
  return REVIEW_LABELS[code] ?? code.replaceAll("_", " ").toLowerCase();
}

export function evidenceSummary(answer: Pick<GradingAnswer, "evidence" | "confidence" | "engine">): string {
  const count = answer.evidence?.length ?? 0;
  const engine = answer.engine ? answer.engine.replaceAll("_", " ") : "ungraded";
  const confidence =
    answer.confidence === null || answer.confidence === undefined
      ? "no confidence"
      : `${Math.round(answer.confidence * 100)}% confidence`;
  return `${count} evidence item(s) · ${confidence} · ${engine}`;
}

export function boundaryLabel(
  percentage: number | null | undefined,
  boundaries: Record<string, number> | undefined,
): string | null {
  if (percentage === null || percentage === undefined || !boundaries) return null;
  const ordered = Object.entries(boundaries).sort((a, b) => b[1] - a[1]);
  for (const [label, threshold] of ordered) {
    if (percentage >= threshold) return label;
  }
  return null;
}

export function gradingApprovalHref(approvalId?: string | null): string | null {
  return approvalId ? `/approvals#${approvalId}` : null;
}

export function unresolvedAnswers(submission: { answers?: GradingAnswer[] }): GradingAnswer[] {
  return (submission.answers ?? []).filter(
    (answer) => answer.score === null || answer.requires_human_review,
  );
}
