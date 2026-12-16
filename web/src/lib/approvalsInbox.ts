// Approvals inbox grouping — pure helpers, no React, no network.
//
// The inbox shows a principal (or any approver) only what a person needs to
// decide: what Alan prepared, why, who it is for, and when. Identifiers,
// payloads, emails and phone numbers are deliberately not surfaced here.

import type { PendingAction } from "../api/types";
import { humanize } from "./format";

export interface ApprovalGroup {
  /** Stable key: the raw action code, so grouping never merges unknowns. */
  key: string;
  /** Plain label for a person, e.g. "Send parent notification". */
  label: string;
  items: PendingAction[];
}

/**
 * Group pending actions by what Alan wants to do, in first-seen order.
 * An action with no code lands in one "Other" group rather than vanishing.
 */
export function groupPendingByAction(
  actions: readonly PendingAction[],
): ApprovalGroup[] {
  const groups: ApprovalGroup[] = [];
  const byKey = new Map<string, ApprovalGroup>();
  for (const item of actions) {
    const key = (item.action ?? "").trim() || "OTHER";
    let group = byKey.get(key);
    if (!group) {
      group = {
        key,
        label: key === "OTHER" ? "Other" : humanize(key),
        items: [],
      };
      byKey.set(key, group);
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}

/**
 * The plain title of an inbox item: the staging reason a human wrote,
 * falling back to the humanised action code. Never an identifier.
 */
export function approvalTitle(action: PendingAction): string {
  const reason = (action.reason ?? "").trim();
  if (reason) return reason;
  const code = (action.action ?? "").trim();
  const label = code ? humanize(code) : "";
  return label && label !== "—" ? label : "Something Veylora prepared";
}

/**
 * Who the prepared action is for, as a name only.
 *
 * Contact details (emails, phones) are never returned: the inbox is a
 * decision surface, not a directory, and anything it renders may be
 * screenshotted or shared in a meeting.
 */
export function recipientName(
  source: PendingAction | { payload?: Record<string, unknown> } | null | undefined,
): string | null {
  const payload = source?.payload ?? {};
  for (const key of ["parent_full_name", "teacher_name", "student_name"]) {
    const value = payload[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return null;
}

/** The student named in the payload, when there is one. */
export function studentName(
  action: PendingAction | { payload?: Record<string, unknown> } | null | undefined,
): string | null {
  const value = action?.payload?.student_name;
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/**
 * A readiness check sentence with its machine code removed.
 *
 * Backend details sometimes append the rule code in parentheses
 * ("… held until 07:00 GST (UAE_SCHOOL_CURFEW_2000_0700_GST)"). A person
 * deciding what to approve does not need the code; the sentence is enough.
 */
export function cleanCheckDetail(detail: string): string {
  return detail.replace(/\s*\([A-Z][A-Z0-9_]{3,}\)/g, "").trim();
}
