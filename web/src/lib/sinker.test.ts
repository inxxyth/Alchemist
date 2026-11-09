import { describe, expect, it } from "vitest";
import type { SinkerPreview } from "../api/types";
import {
  PORTAL_GOAL,
  fieldsSummary,
  saveLabel,
  sinkerRows,
  snapshotLabel,
} from "./sinker";

function preview(partial: Partial<SinkerPreview> = {}): SinkerPreview {
  return {
    status: "OK",
    approval_id: "ACT-00001",
    action: "UPDATE_ATTENDANCE_EXCUSED",
    approval_status: "PENDING_HUMAN_APPROVAL",
    portal_target: "adek_esis",
    snapshot: "reviewed-fixture",
    profile_version: "2026.1",
    fields: [
      {
        key: "student_id",
        label: "Student EMIS ID",
        selector: "input[name='studentId']",
        value: "S-1",
        expected: "S-1",
        observed: "S-1",
        would_match: true,
        match_strategy: "exact_selector",
        element_tag: "input",
        dom_name: "studentId",
        dom_id: "studentId",
      },
      {
        key: "attendance_date",
        label: "Attendance Date",
        selector: "input[name='attendanceDate']",
        value: "2026-09-11",
        expected: "2026-09-11",
        observed: "1999-12-31",
        would_match: false,
        match_strategy: "exact_selector",
        element_tag: "input",
        dom_name: "attendanceDate",
        dom_id: "attendanceDate",
      },
    ],
    unresolved: ["minutes_present"],
    field_count: 2,
    save_clicked: false,
    school_id: "default",
    ...partial,
  };
}

describe("sinkerRows", () => {
  it("maps preview fields to numbered rows in fixture order", () => {
    const rows = sinkerRows(preview());
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({
      key: "student_id",
      label: "Student EMIS ID",
      position: 1,
      wouldMatch: true,
      matchStrategy: "exact_selector",
    });
    expect(rows[1]).toMatchObject({
      key: "attendance_date",
      position: 2,
      wouldMatch: false,
      observed: "1999-12-31",
    });
  });
});

describe("fieldsSummary", () => {
  it("counts resolved fields and names unresolved ones", () => {
    expect(fieldsSummary(preview())).toBe(
      "2/3 fields resolved — unresolved: minutes_present",
    );
    expect(fieldsSummary(preview({ unresolved: [] }))).toBe(
      "2/2 fields resolved",
    );
  });
});

describe("snapshotLabel", () => {
  it("names the reviewed snapshot and demo drift", () => {
    expect(snapshotLabel(preview())).toBe(
      "reviewed snapshot (profile v2026.1)",
    );
    expect(snapshotLabel(preview({ snapshot: "demo-drift:remove-field" }))).toBe(
      "drift: remove-field",
    );
  });
});

describe("saveLabel", () => {
  it("never claims Save is enabled for a preview", () => {
    expect(saveLabel(preview())).toBe(
      "Save disabled — awaiting human approval",
    );
    expect(saveLabel(preview({ save_clicked: true }))).toBe("Save enabled");
  });
});

describe("PORTAL_GOAL", () => {
  it("is the scripted goal the runbook and E2E use", () => {
    expect(PORTAL_GOAL).toBe(
      "Fill the ADEK eSIS attendance excusal form in the portal for the top Grade 7 case.",
    );
  });
});
