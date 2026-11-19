import { describe, expect, it } from "vitest";
import {
  HEALTH_OK,
  WELFARE_CANCELLED,
  WELFARE_EMPTY,
  WELFARE_UNCITED,
  healthBlockerText,
  healthBlockers,
  healthSectionText,
  healthSections,
  healthSummary,
  isCited,
  sisText,
  welfareCases,
  welfareClauseText,
  welfareSignalText,
  welfareSummary,
  type DataHealth,
  type WelfareCase,
  type WelfareScan,
} from "./welfare";

function welfareCase(overrides: Partial<WelfareCase> = {}): WelfareCase {
  return {
    case_ref: "wf-1-2026-11-15",
    student_id: 1,
    student_name: "Synthetic Pupil",
    grade_level: 9,
    status: "OK",
    signals: {
      clinic_visits: 2,
      absent_days: 2,
      friday_or_holiday: true,
      grade_delta_pct: -22,
      sen_tier: 2,
    },
    policy: {
      clause_id: "khda_adek_health_safety_protocols.md:7",
      clause_number: "7",
      policy_title: "KD/ADEK Health and Safety Protocols",
      policy_pack_version: "sha256:" + "a".repeat(64),
    },
    recommended_action: "SAFEGUARDING_INTERVENTION",
    truancy_suppressed: true,
    family_draft: { subject: "Attendance support", body: "Dear Parent" },
    as_of: "2026-11-15T08:00:00+00:00",
    ...overrides,
  };
}

function scan(overrides: Partial<WelfareScan> = {}): WelfareScan {
  return {
    status: "OK",
    school_id: "default",
    generated_at: "2026-11-15T08:00:00+00:00",
    window: { since: "2026-11-01", until: "2026-11-15", days: 14 },
    thresholds: { clinic_visits: 2, grade_delta_pct: -15, window_days: 14 },
    count: 1,
    suppressed_count: 1,
    cases: [welfareCase()],
    ...overrides,
  };
}

describe("welfare cases", () => {
  it("keeps a well-formed case and describes its signals", () => {
    const cases = welfareCases(scan());
    expect(cases).toHaveLength(1);
    const text = welfareSignalText(cases[0].signals);
    expect(text).toContain("2 clinic visits");
    expect(text).toContain("2 absent days");
    expect(text).toContain("Friday");
    expect(text).toContain("-22 points");
    expect(text).toContain("SEN tier 2");
  });

  it("drops a malformed case instead of rendering a guessed number", () => {
    const cases = welfareCases(
      scan({
        cases: [
          welfareCase(),
          { case_ref: "", student_id: 1 } as never,
          { case_ref: "x", student_id: "no", grade_level: 9 } as never,
          { case_ref: "y", student_id: 2, grade_level: 9 } as never,
          null as never,
        ],
      }),
    );
    expect(cases).toHaveLength(1);
    expect(welfareCases(null)).toEqual([]);
  });

  it("marks a cited case as cancelling the punitive notice", () => {
    const [cited] = welfareCases(scan());
    expect(isCited(cited)).toBe(true);
    expect(welfareClauseText(cited.policy)).toBe(
      "Clause 7 · KD/ADEK Health and Safety Protocols",
    );
    expect(WELFARE_CANCELLED).toBe("Truancy notice cancelled");
  });

  it("does not treat an uncited case as a cancellation", () => {
    const uncited = welfareCase({
      status: "NO_EVIDENCE",
      policy: null,
      truancy_suppressed: false,
      reason: "no clause",
    });
    expect(isCited(uncited)).toBe(false);
    expect(welfareClauseText(uncited.policy)).toBe("");
    expect(WELFARE_UNCITED).toContain("attendance notice stands");
  });

  it("says a real sentence when there is no case", () => {
    expect(welfareSummary(scan({ cases: [], count: 0, suppressed_count: 0 })))
      .toBe(WELFARE_EMPTY);
    expect(welfareSummary(null)).toBe("");
  });

  it("counts the cases and cancellations in the summary", () => {
    const summary = welfareSummary(scan());
    expect(summary).toContain("1 case in the last 14 days");
    expect(summary).toContain("1 punitive notice cancelled");
  });
});

function health(overrides: Partial<DataHealth> = {}): DataHealth {
  return {
    status: "BLOCKED",
    school_id: "default",
    date: "2026-11-15",
    generated_at: "2026-11-15T08:00:00+00:00",
    register_pct: 80,
    sections: [
      {
        grade_level: 9,
        active: 28,
        present: 0,
        marked: 0,
        completeness_pct: 0,
        status: "INCOMPLETE",
        reason_code: "UPSTREAM_REGISTER_INCOMPLETE",
      },
      {
        grade_level: 10,
        active: 10,
        present: 10,
        marked: 10,
        completeness_pct: 100,
        status: "OK",
      },
    ],
    sis: { status: "OK", age_hours: 0.5, max_age_hours: 4 },
    blockers: [
      {
        reason_code: "UPSTREAM_REGISTER_INCOMPLETE",
        scope: "grade",
        grade_level: 9,
        detail: "0/28 present (0.0% < 80.0%)",
      },
    ],
    ...overrides,
  };
}

describe("data health", () => {
  it("names the blocked grade and its closed reason code", () => {
    const blockers = healthBlockers(health());
    expect(blockers).toHaveLength(1);
    expect(healthBlockerText(blockers[0])).toBe(
      "Grade 9 · UPSTREAM_REGISTER_INCOMPLETE · 0/28 present (0.0% < 80.0%)",
    );
    expect(healthSummary(health())).toContain("Grade 9 blocked");
    expect(healthSummary(health())).toContain("Other grades still process");
  });

  it("reports a complete register set as sendable", () => {
    const clean = health({ status: "OK", blockers: [] });
    expect(healthSummary(clean)).toBe(HEALTH_OK);
    expect(healthBlockers(clean)).toEqual([]);
  });

  it("formats a section's completeness", () => {
    const sections = healthSections(health());
    expect(sections.map((section) => healthSectionText(section))).toEqual([
      "Grade 9 · 0/28 present (0%)",
      "Grade 10 · 10/10 present (100%)",
    ]);
    expect(healthSections(null)).toEqual([]);
  });

  it("distinguishes an unknown sync from a stale one", () => {
    expect(sisText(health({ sis: { status: "UNKNOWN" } }))).toContain(
      "no timestamp recorded",
    );
    expect(
      sisText(health({ sis: { status: "STALE", age_hours: 5, max_age_hours: 4 } })),
    ).toContain("stale");
    expect(
      sisText(health({ sis: { status: "OK", age_hours: 0.5, max_age_hours: 4 } })),
    ).toContain("fresh");
    expect(sisText(null)).toBe("");
  });

  it("says the SIS is stale when that is the only blocker", () => {
    const stale = health({
      blockers: [
        {
          reason_code: "SIS_SYNC_STALE",
          scope: "school",
          detail: "last sync 5h ago (> 4h)",
        },
      ],
    });
    expect(healthSummary(stale)).toContain("SIS sync is stale");
    expect(healthBlockerText(healthBlockers(stale)[0])).toContain("School");
  });
});
