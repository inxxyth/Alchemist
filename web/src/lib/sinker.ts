import type { SinkerField, SinkerPreview } from "../api/types";

/** The scripted M7.0 portal goal, reused by the runbook and the E2E. */
export const PORTAL_GOAL =
  "Fill the ADEK eSIS attendance excusal form in the portal for the top Grade 7 case.";

export interface SinkerRow {
  key: string;
  label: string;
  selector: string;
  value: string;
  expected: string;
  observed: string;
  wouldMatch: boolean;
  matchStrategy: string;
  /** 1-based position in the fixture's DOM order (the visible fill order). */
  position: number;
}

export function sinkerRows(preview: SinkerPreview): SinkerRow[] {
  return preview.fields.map((field: SinkerField, index: number) => ({
    key: field.key,
    label: field.label || field.key,
    selector: field.selector,
    value: field.value,
    expected: field.expected,
    observed: field.observed,
    wouldMatch: field.would_match,
    matchStrategy: field.match_strategy,
    position: index + 1,
  }));
}

/** "6/6 fields resolved" — or the unresolved remainder when drift lands. */
export function fieldsSummary(preview: SinkerPreview): string {
  const resolved = preview.fields.length;
  const total = resolved + preview.unresolved.length;
  const unresolved =
    preview.unresolved.length > 0
      ? ` — unresolved: ${preview.unresolved.join(", ")}`
      : "";
  return `${resolved}/${total} fields resolved${unresolved}`;
}

export function snapshotLabel(preview: SinkerPreview): string {
  if (preview.snapshot === "reviewed-fixture") {
    return `reviewed snapshot (profile v${preview.profile_version})`;
  }
  return String(preview.snapshot).replace("demo-drift:", "drift: ");
}

/** The mock form never submits from the preview: Save stays disabled. */
export function saveLabel(preview: SinkerPreview): string {
  return preview.save_clicked
    ? "Save enabled"
    : "Save disabled — awaiting human approval";
}
