import { describe, expect, it } from "vitest";
import {
  BRIEF_EMPTY_TEXT,
  BRIEF_NO_ROWS_TEXT,
  briefAsOf,
  briefEmptyText,
  briefIsRefused,
  briefIsStale,
  briefLines,
  briefRefusalText,
  briefUnavailable,
  briefUnavailableText,
  dubaiDate,
  type MorningBrief,
} from "./brief";

function brief(overrides: Partial<MorningBrief> = {}): MorningBrief {
  return {
    status: "OK",
    workflow: "morning_brief",
    brief_date: "2026-11-15",
    as_of: "2026-11-15T02:30:00+00:00",
    generated_at: "2026-11-15T02:30:00+00:00",
    lines: [],
    unavailable: [],
    ...overrides,
  };
}

describe("brief lines", () => {
  it("keeps a counted line with its source and unit", () => {
    const lines = briefLines(
      brief({
        lines: [
          {
            key: "approvals_pending",
            label: "Actions waiting for a human approval",
            count: 4,
            unit: "approvals",
            source: "approval_actions",
            as_of: "2026-11-15T02:30:00+00:00",
          },
        ],
      }),
    );
    expect(lines).toHaveLength(1);
    expect(lines[0].count).toBe(4);
    expect(lines[0].source).toBe("approval_actions");
  });

  it("drops a malformed line instead of rendering a guessed number", () => {
    const raw = [
      {
        key: "ok",
        label: "Kept",
        count: 2,
        unit: "cases",
        source: "sen_profiles",
      },
      { key: "no-count", label: "No count", unit: "cases", source: "x" },
      { key: "zero", label: "Zero", count: 0, unit: "cases", source: "x" },
      { key: "negative", label: "Neg", count: -1, unit: "cases", source: "x" },
      { key: "float", label: "Float", count: 1.5, unit: "cases", source: "x" },
      { key: "no-label", count: 3, unit: "cases", source: "x" },
      { key: "no-source", label: "No source", count: 3, unit: "cases" },
      { key: "no-unit", label: "No unit", count: 3, source: "x" },
      null,
      "line",
    ] as unknown as MorningBrief["lines"];
    const kept = briefLines(brief({ lines: raw }));
    expect(kept.map((line) => line.key)).toEqual(["ok"]);
  });

  it("returns no lines for a brief that has none", () => {
    expect(briefLines(brief())).toEqual([]);
    expect(briefLines(brief({ lines: undefined }))).toEqual([]);
    expect(briefLines(null)).toEqual([]);
  });
});

describe("brief empty and refusal states", () => {
  it("says a real sentence before the first run", () => {
    const empty = brief({ status: "NOT_YET", as_of: null, brief_date: null });
    expect(briefEmptyText(empty)).toBe(BRIEF_EMPTY_TEXT);
    expect(briefEmptyText(null)).toBe(BRIEF_EMPTY_TEXT);
  });

  it("says so when every source returned zero rows", () => {
    expect(briefEmptyText(brief({ status: "OK" }))).toBe(BRIEF_NO_ROWS_TEXT);
  });

  it("uses the API's real sentence when the empty state carries one", () => {
    const empty = brief({
      status: "NOT_YET",
      detail: "No brief yet. It runs at 06:30 GST and appears here.",
    });
    expect(briefEmptyText(empty)).toBe(
      "No brief yet. It runs at 06:30 GST and appears here.",
    );
  });

  it("keeps a refusal's reason and names the unreadable source", () => {
    const refused = brief({
      status: "REFUSED",
      detail: "No source could be read for this brief: clinic_episodes.",
      unavailable: [
        { key: "clinic_followups_overdue", source: "clinic_episodes" },
      ],
    });
    expect(briefIsRefused(refused)).toBe(true);
    expect(briefRefusalText(refused)).toContain("clinic_episodes");
    expect(briefEmptyText(refused)).toBe("");
    const unavailable = briefUnavailable(refused);
    expect(unavailable).toHaveLength(1);
    expect(briefUnavailableText(unavailable[0])).toBe(
      "Source not readable: clinic_episodes.",
    );
  });

  it("falls back to a real refusal sentence when no detail arrived", () => {
    expect(briefRefusalText(brief({ status: "REFUSED" }))).toBe(
      "Brief refused: no readable source for this brief.",
    );
    expect(briefUnavailable(brief({ unavailable: [{ key: "x" } as never] })))
      .toEqual([]);
  });

  it("prefers the payload's as-of over its generated-at", () => {
    expect(briefAsOf(brief())).toBe("2026-11-15T02:30:00+00:00");
    expect(briefAsOf(brief({ as_of: null }))).toBe(
      "2026-11-15T02:30:00+00:00",
    );
    expect(briefAsOf(null)).toBe("");
  });
});

describe("brief staleness", () => {
  const now = Date.parse("2026-11-15T12:00:00Z");

  it("derives the Dubai date without the host locale", () => {
    expect(dubaiDate(now)).toBe("2026-11-15");
    // 21:00 UTC is already the next school-day in Dubai (UTC+4).
    expect(dubaiDate(Date.parse("2026-11-15T21:00:00Z"))).toBe("2026-11-16");
  });

  it("treats today's brief as fresh and yesterday's as stale", () => {
    expect(briefIsStale(brief({ brief_date: "2026-11-15" }), now)).toBe(false);
    expect(briefIsStale(brief({ brief_date: "2026-11-14" }), now)).toBe(true);
  });

  it("treats a missing date as stale", () => {
    expect(briefIsStale(brief({ brief_date: null }), now)).toBe(true);
    expect(briefIsStale(brief({ brief_date: undefined }), now)).toBe(true);
    expect(briefIsStale(null, now)).toBe(true);
  });

  it("marks a brief from yesterday stale when today has rolled over", () => {
    const tomorrow = Date.parse("2026-11-16T06:30:00Z");
    expect(briefIsStale(brief({ brief_date: "2026-11-15" }), tomorrow)).toBe(
      true,
    );
  });
});
