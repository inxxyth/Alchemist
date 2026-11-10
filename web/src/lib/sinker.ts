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

export interface DriftOption {
  value: string;
  label: string;
}

/** Demo drift mutations (M7.2): applied to an in-memory copy of the
 *  reviewed snapshot; the committed fixture is never touched. */
export const DRIFT_OPTIONS: DriftOption[] = [
  { value: "", label: "No drift (reviewed snapshot)" },
  { value: "remove-field", label: "Drift: field removed upstream" },
  { value: "rename-field", label: "Drift: field renamed upstream" },
  { value: "stale-value", label: "Drift: stale pre-filled value" },
];

export interface Mismatch {
  field: string;
  reason: string;
  expected?: string;
  observed?: string;
}

/** The refusal detail inside a FastAPI error body (`{detail: {...}}`).
 *  `ApiError.detail` carries the whole parsed body, so unwrap one level. */
export function errorDetail(body: unknown): Record<string, unknown> {
  if (!body || typeof body !== "object") return {};
  const wrapper = (body as Record<string, unknown>).detail;
  if (wrapper && typeof wrapper === "object") {
    return wrapper as Record<string, unknown>;
  }
  return body as Record<string, unknown>;
}

/** One-line summary of a 409 DOM_PARITY_MISMATCH detail for the demo panel. */
export function parity409Summary(detail: Record<string, unknown>): string {
  const mismatches = Array.isArray(detail.mismatches)
    ? (detail.mismatches as Mismatch[])
    : [];
  const first = mismatches[0];
  const reason =
    first?.reason === "FIELD_NOT_FOUND"
      ? `field '${first.field}' not found on the drifted snapshot`
      : first?.reason === "READBACK_VALUE_MISMATCH"
        ? `field '${first.field}' read back '${first.observed ?? "?"}' instead of '${first.expected ?? "?"}'`
        : "read-back mismatch";
  return `409 DOM_PARITY_MISMATCH — ${reason} — save_clicked: FALSE`;
}

/** One-line summary of a successful execute (VERIFIED read-back). */
export function executedSummary(body: Record<string, unknown>): string {
  const sha = typeof body.evidence_sha256 === "string"
    ? body.evidence_sha256.slice(0, 12)
    : "—";
  return `EXECUTED (${String(body.sink_status ?? "VERIFIED")} read-back) — evidence ${sha}… — outbox #${String(body.outbox_id ?? "—")} — save_clicked: FALSE`;
}
