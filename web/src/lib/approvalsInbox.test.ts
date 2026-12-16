// Approvals inbox helpers: grouping for a calm decision surface.
//
// Pins the plain-English contract: items group by what Alan wants to do,
// titles are reasons (never identifiers), and a recipient is a *name* only —
// contact details never leave the payload through this surface.

import { describe, expect, it } from "vitest";
import type { PendingAction } from "../api/types";
import {
  approvalTitle,
  cleanCheckDetail,
  groupPendingByAction,
  recipientName,
  studentName,
} from "./approvalsInbox";

function action(partial: Partial<PendingAction>): PendingAction {
  return { action_id: "a-1", action: "UNKNOWN", ...partial };
}

describe("groupPendingByAction", () => {
  it("groups by action in first-seen order with human labels", () => {
    const groups = groupPendingByAction([
      action({ action_id: "1", action: "SEND_PARENT_NOTIFICATION" }),
      action({ action_id: "2", action: "ASSIGN_SUBSTITUTE" }),
      action({ action_id: "3", action: "SEND_PARENT_NOTIFICATION" }),
    ]);
    expect(groups.map((g) => g.key)).toEqual([
      "SEND_PARENT_NOTIFICATION",
      "ASSIGN_SUBSTITUTE",
    ]);
    expect(groups[0].label).toBe("Send parent notification");
    expect(groups[0].items.map((i) => i.action_id)).toEqual(["1", "3"]);
    expect(groups[1].items).toHaveLength(1);
  });

  it("keeps a codeless action visible in an Other group", () => {
    const groups = groupPendingByAction([action({ action: "  " })]);
    expect(groups).toHaveLength(1);
    expect(groups[0].key).toBe("OTHER");
    expect(groups[0].label).toBe("Other");
    expect(groups[0].items).toHaveLength(1);
  });

  it("returns no groups for no actions", () => {
    expect(groupPendingByAction([])).toEqual([]);
  });
});

describe("approvalTitle", () => {
  it("uses the staging reason when a human wrote one", () => {
    expect(
      approvalTitle(
        action({
          action: "SEND_PARENT_NOTIFICATION",
          reason: "Year 4 attendance note for Friday",
        }),
      ),
    ).toBe("Year 4 attendance note for Friday");
  });

  it("falls back to the humanised action, then a plain phrase", () => {
    expect(approvalTitle(action({ action: "CREATE_LEAVE_REQUEST" }))).toBe(
      "Create leave request",
    );
    expect(approvalTitle(action({ action: " ", reason: "   " }))).toBe(
      "Something Veylora prepared",
    );
  });
});

describe("recipientName", () => {
  it("prefers a parent, then a teacher, then a student — names only", () => {
    expect(
      recipientName({
        payload: {
          parent_full_name: "Aisha K.",
          teacher_name: "Ms R.",
          student_name: "Omar",
          to: "someone@example.test",
        },
      }),
    ).toBe("Aisha K.");
    expect(
      recipientName({ payload: { teacher_name: "Ms R.", student_name: "Omar" } }),
    ).toBe("Ms R.");
    expect(recipientName({ payload: { student_name: "Omar" } })).toBe("Omar");
  });

  it("never returns a contact detail dressed as a name", () => {
    expect(
      recipientName({ payload: { to: "parent@example.test", phone: "0500000000" } }),
    ).toBeNull();
    expect(recipientName({ payload: { parent_full_name: "  " } })).toBeNull();
    expect(recipientName(null)).toBeNull();
    expect(recipientName(undefined)).toBeNull();
  });
});

describe("studentName", () => {
  it("names the student when the payload names one", () => {
    expect(studentName({ payload: { student_name: "Omar S." } })).toBe("Omar S.");
    expect(studentName({ payload: {} })).toBeNull();
  });
});

describe("cleanCheckDetail", () => {
  it("drops a trailing machine code but keeps the sentence", () => {
    expect(
      cleanCheckDetail(
        "Routine parent message held until 07:00 GST (UAE_SCHOOL_CURFEW_2000_0700_GST)",
      ),
    ).toBe("Routine parent message held until 07:00 GST");
    expect(cleanCheckDetail("No recipient email supplied.")).toBe(
      "No recipient email supplied.",
    );
  });
});
