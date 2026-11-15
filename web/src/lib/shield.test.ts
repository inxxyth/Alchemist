import { describe, expect, it } from "vitest";
import {
  OUTREACH_EMPTY,
  SHIELD_EMPTY,
  curfewText,
  familyDigests,
  outreachText,
  redactionText,
  reductionText,
  stageRows,
  type FamilyDigest,
  type FamilyShield,
  type OutreachSummary,
} from "./shield";

function digest(overrides: Partial<FamilyDigest> = {}): FamilyDigest {
  return {
    family_id: "FAM-1",
    raw_count: 18,
    digest_count: 1,
    reduction_ratio: 0.944,
    sibling_count: 3,
    subject: "Family digest for FAM-1",
    preview: "Dear family,",
    allowed_now: true,
    release_at_utc: null,
    redaction_count: 1,
    redacted_types: ["student_name"],
    as_of: "2026-11-15T08:00:00+00:00",
    ...overrides,
  };
}

function shield(overrides: Partial<FamilyShield> = {}): FamilyShield {
  return {
    status: "OK",
    school_id: "default",
    as_of: "2026-11-15T08:00:00+00:00",
    families: [digest()],
    counts: {
      families: 1,
      raw_alerts: 18,
      digests: 1,
      held_by_curfew: 0,
      redactions: 1,
      reduction_ratio: 0.944,
    },
    ...overrides,
  };
}

describe("family shield", () => {
  it("reports 18 alerts to 1 digest", () => {
    expect(reductionText(shield().counts)).toBe("18 raw alerts → 1 digest (94% fewer)");
  });

  it("says there is nothing to consolidate when there are no alerts", () => {
    expect(
      reductionText({ families: 0, raw_alerts: 0, digests: 0, held_by_curfew: 0, redactions: 0, reduction_ratio: 0 }),
    ).toBe(SHIELD_EMPTY);
    expect(reductionText(null)).toBe(SHIELD_EMPTY);
  });

  it("drops a malformed digest instead of rendering a guessed number", () => {
    const kept = familyDigests(
      shield({
        families: [
          digest(),
          { family_id: "", raw_count: 3, digest_count: 1 } as never,
          { family_id: "x", raw_count: 0, digest_count: 1 } as never,
          { family_id: "y", raw_count: 3, digest_count: 0 } as never,
          null as never,
        ],
      }),
    );
    expect(kept.map((item) => item.family_id)).toEqual(["FAM-1"]);
    expect(familyDigests(null)).toEqual([]);
  });

  it("shows the 07:00 GST release for a held digest", () => {
    const held = digest({
      allowed_now: false,
      release_at_utc: "2026-11-16T03:00:00+00:00",
    });
    expect(curfewText(held)).toBe("Held by curfew until 07:00 GST");
    expect(curfewText(digest())).toBe("Within the sending window");
    // A held digest with no timestamp still names the release time.
    expect(curfewText(digest({ allowed_now: false }))).toBe(
      "Held by curfew until 07:00 GST",
    );
  });

  it("names the redaction that scrubbed the preview", () => {
    expect(redactionText(digest())).toBe("1 redaction: student_name");
    expect(redactionText(digest({ redaction_count: 0 }))).toBe(
      "No redaction needed",
    );
  });
});

function outreach(overrides: Partial<OutreachSummary> = {}): OutreachSummary {
  return {
    status: "OK",
    school_id: "default",
    as_of: "2026-11-15T08:00:00+00:00",
    window: { since: "2026-11-01", until: "2026-11-15" },
    channel: "email",
    count: 12,
    counts_by_stage: { DAY_1_NOTICE: 8, DAY_3_FIRST_WARNING: 4 },
    counts_by_status: { ELIGIBLE: 9, SUPPRESSED_WELFARE: 1, DUPLICATE: 2 },
    eligible: 9,
    suppressed_welfare: 1,
    duplicate_or_cooldown: 2,
    staging_requires_human: true,
    ...overrides,
  };
}

describe("attendance outreach counts", () => {
  it("summarises the queue and names the human gate", () => {
    const text = outreachText(outreach());
    expect(text).toContain("12 issues");
    expect(text).toContain("9 eligible");
    expect(text).toContain("1 suppressed by a welfare case");
    expect(text).toContain("2 duplicate or cooling down");
    expect(text).toContain("staging needs a human");
  });

  it("says a real sentence when the window is empty", () => {
    expect(outreachText(outreach({ count: 0 }))).toBe(OUTREACH_EMPTY);
    expect(outreachText(null)).toBe("");
  });

  it("lists stages by count and hides empty ones", () => {
    expect(stageRows(outreach())).toEqual([
      { label: "DAY_1_NOTICE", count: 8 },
      { label: "DAY_3_FIRST_WARNING", count: 4 },
    ]);
    expect(
      stageRows(outreach({ counts_by_stage: { DAY_1_NOTICE: 0 } })),
    ).toEqual([]);
    expect(stageRows(null)).toEqual([]);
  });
});
