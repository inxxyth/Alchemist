import { describe, expect, it } from "vitest";
import {
  COSIGN_UNAVAILABLE,
  cosignCounts,
  cosignEvidenceText,
  cosignRefusalDetail,
  cosignRows,
  cosignSummary,
  cosignTargetText,
  type CosignReadiness,
  type CosignRow,
} from "./cosign";

function row(field: string, status = "VERIFIED"): CosignRow {
  return {
    field,
    expected_selector: `input[name='${field}']`,
    selector: `input[name='${field}']`,
    found: true,
    value_sha256: status === "VERIFIED" ? "a".repeat(16) : null,
    observed_sha256: status === "VERIFIED" ? null : "b".repeat(16),
    status,
  };
}

function readiness(partial: Partial<CosignReadiness> = {}): CosignReadiness {
  const rows = [
    row("student_id"),
    row("source_student_id"),
    row("attendance_date"),
    row("status"),
    row("minutes_present"),
    row("grade_level"),
    row("course_code"),
    row("raw_score"),
    row("max_score"),
    row("notes"),
  ];
  return {
    status: "OK",
    school_id: "default",
    as_of: "2026-11-15T10:00:00+00:00",
    portal_target: "adek_esis",
    profile_version: "2026.1",
    snapshot: "reviewed-fixture",
    verified: 10,
    total: 10,
    rows,
    drifted_selectors: [],
    save_clicked: false,
    submit_clicked: false,
    export_pack: false,
    credentials_included: false,
    evidence: {
      source: "fixtures/portals/adek_esis.html",
      as_of: "2026-11-15T10:00:00+00:00",
      query_hash: "abc123",
      row_count: 10,
    },
    alan_can_write: false,
    ...partial,
  };
}

describe("cosignRows", () => {
  it("keeps every verified row in the reviewed matrix", () => {
    expect(cosignRows(readiness())).toHaveLength(10);
    expect(cosignRows(readiness()).every((item) => item.status === "VERIFIED")).toBe(
      true,
    );
  });

  it("drops a malformed row instead of rendering a guessed one", () => {
    const malformed = {
      ...readiness(),
      rows: [
        row("student_id"),
        { field: "", selector: "input", found: true, status: "VERIFIED" },
        { field: "notes", selector: "", found: true, status: "VERIFIED" },
        { ...row("status"), status: "OK" },
        { ...row("grade_level"), value_sha256: null },
      ],
    } as unknown as CosignReadiness;
    expect(cosignRows(malformed).map((item) => item.field)).toEqual([
      "student_id",
    ]);
  });
});

describe("cosignSummary", () => {
  it("shows the verified count out of the real total", () => {
    expect(cosignSummary(readiness())).toBe("10 / 10 fields verified");
  });

  it("names the refusal code and the drifted selector", () => {
    const drifted = readiness({
      status: "REFUSED",
      refusal_code: "PORTAL_SCHEMA_MISMATCH",
      verified: 9,
      refusal: {
        code: "PORTAL_SCHEMA_MISMATCH",
        message: "The portal snapshot no longer matches the profile.",
        selectors: ["input[name='minutesPresent']"],
      },
      drifted_selectors: ["input[name='minutesPresent']"],
    });
    expect(cosignSummary(drifted)).toBe(
      "REFUSED: PORTAL_SCHEMA_MISMATCH · input[name='minutesPresent']",
    );
    expect(cosignRefusalDetail(drifted)).toContain("no longer matches");
  });

  it("does not invent a count when the totals are malformed", () => {
    expect(cosignSummary(null)).toBe(COSIGN_UNAVAILABLE);
    expect(
      cosignSummary({ ...readiness(), verified: 12, total: 10 }),
    ).toBe(COSIGN_UNAVAILABLE);
    expect(cosignCounts({ ...readiness(), verified: 12, total: 10 })).toBeNull();
  });
});

describe("cosign evidence and target", () => {
  it("labels the snapshot, profile and evidence source", () => {
    expect(cosignTargetText(readiness())).toBe(
      "adek_esis · profile v2026.1 · reviewed snapshot",
    );
    expect(cosignEvidenceText(readiness())).toBe(
      "Source fixtures/portals/adek_esis.html · 10 target field(s) · query abc123",
    );
    expect(
      cosignTargetText(readiness({ snapshot: "demo-drift:rename-field" })),
    ).toBe("adek_esis · profile v2026.1 · drift: rename-field");
  });
});
