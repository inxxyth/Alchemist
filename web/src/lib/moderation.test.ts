import { describe, expect, it } from "vitest";
import {
  MODERATION_UNAVAILABLE,
  anomalyRows,
  moderationEvidenceText,
  moderationNextAction,
  queueRows,
  refusalRows,
  twoKeyRule,
  type ModerationSummary,
} from "./moderation";

function summary(partial: Partial<ModerationSummary> = {}): ModerationSummary {
  return {
    status: "OK",
    school_id: "default",
    as_of: "2026-11-15T10:00:00+00:00",
    policy_pack_version: "sha256:" + "a".repeat(32),
    queue: {
      NEEDS_REVIEW: 4,
      READY: 2,
      PENDING_APPROVAL: 1,
      PUBLISHED: 7,
      REFUSED: 0,
    },
    total: 14,
    anomalies: [
      { code: "SCORE_OUTLIER", count: 2 },
      { code: "ARABIC_CER_HIGH_RISK", count: 1 },
    ],
    unresolved_answers: 4,
    two_key: {
      unmoderated: 4,
      moderated_unpublished: 2,
      pending_approval: 1,
      published: 7,
      rule: "Publishing is two-key: teacher moderation, then approval.",
    },
    refusals: [
      { code: "GRADING_NEEDS_REVIEW", count: 4, reason: "Teacher review." },
      { code: "GRADING_NOT_READY", count: 4, reason: "Unresolved answer." },
    ],
    next_action: "4 submission(s) need a teacher's moderation decision.",
    evidence: {
      source: "grading_submissions",
      as_of: "2026-11-15T10:00:00+00:00",
      query_hash: "abc123",
      row_count: 14,
    },
    alan_can_write: false,
    ...partial,
  };
}

describe("queueRows", () => {
  it("renders the five statuses in order with the API counts", () => {
    expect(queueRows(summary())).toEqual([
      { key: "NEEDS_REVIEW", label: "Needs review", count: 4 },
      { key: "READY", label: "Ready to stage", count: 2 },
      { key: "PENDING_APPROVAL", label: "Pending approval", count: 1 },
      { key: "PUBLISHED", label: "Published", count: 7 },
      { key: "REFUSED", label: "Refused", count: 0 },
    ]);
  });

  it("keeps an all-zero queue and drops a malformed count", () => {
    const empty = summary({
      queue: {
        NEEDS_REVIEW: 0,
        READY: 0,
        PENDING_APPROVAL: 0,
        PUBLISHED: 0,
        REFUSED: 0,
      },
    });
    expect(queueRows(empty)).toHaveLength(5);
    expect(queueRows(empty).every((row) => row.count === 0)).toBe(true);

    const malformed = {
      ...summary(),
      queue: { ...summary().queue, READY: "two" },
    } as unknown as ModerationSummary;
    expect(queueRows(malformed).map((row) => row.key)).not.toContain("READY");
    expect(queueRows(malformed)).toHaveLength(4);
  });
});

describe("anomalyRows and refusalRows", () => {
  it("drops rows without a code, count or reason", () => {
    const malformed = {
      ...summary(),
      anomalies: [{ code: "OK_CODE", count: 1 }, { code: "", count: 2 }, null],
      refusals: [
        { code: "GRADING_NOT_READY", count: 2, reason: "Still unresolved." },
        { code: "BROKEN" },
      ],
    } as unknown as ModerationSummary;
    expect(anomalyRows(malformed)).toEqual([{ code: "OK_CODE", count: 1 }]);
    expect(refusalRows(malformed)).toEqual([
      { code: "GRADING_NOT_READY", count: 2, reason: "Still unresolved." },
    ]);
  });
});

describe("moderation text", () => {
  it("names the next human action and the two-key rule", () => {
    expect(moderationNextAction(summary())).toBe(
      "4 submission(s) need a teacher's moderation decision.",
    );
    expect(twoKeyRule(summary())).toContain("two-key");
    expect(moderationEvidenceText(summary())).toBe(
      "Source grading_submissions · 14 submission row(s) · query abc123",
    );
  });

  it("falls back honestly when the payload is missing", () => {
    expect(moderationNextAction(null)).toBe(MODERATION_UNAVAILABLE);
    expect(twoKeyRule(null)).toContain("two-key");
    expect(moderationEvidenceText(null)).toBe("");
  });
});
