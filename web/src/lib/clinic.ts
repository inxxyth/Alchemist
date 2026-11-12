import type { Tone } from "../api/types";

/** Pure presentation helpers for the Clinic page. */

export function episodeStatusTone(status: string): Tone {
  if (status === "CLOSED") return "good";
  if (status === "INCOMPLETE") return "critical";
  if (status === "AWAITING_ATTENDANCE" || status === "AWAITING_NOTIFICATION") {
    return "warning";
  }
  return "neutral";
}

export function patternTone(severity: string): Tone {
  if (severity === "critical") return "critical";
  if (severity === "warning") return "warning";
  return "neutral";
}

export function completenessLabel(code: string): string {
  const labels: Record<string, string> = {
    OUTCOME_RECORDED: "Outcome recorded",
    COMPLAINT_CODED: "Complaint coded",
    ATTENDANCE_SETTLED: "Attendance settled",
    NOTIFICATION_SETTLED: "Parent notification settled",
    MEDICATION_SETTLED: "Medication settled",
    DISPOSITION_REASON: "Disposition reason",
  };
  return labels[code] ?? code;
}

export function clinicErrorCode(error: unknown): string | null {
  if (!error || typeof error !== "object") return null;
  const raw = (error as { detail?: unknown }).detail;
  const body =
    raw && typeof raw === "object" && "detail" in raw
      ? (raw as { detail?: unknown }).detail
      : raw;
  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    const code = record.refusal_code ?? record.code;
    if (typeof code === "string" && code.trim()) return code;
  }
  return null;
}

export function clinicErrorMessage(error: unknown): string {
  if (!error) return "Clinic request failed.";
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

export function formatClinicTime(value?: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function clinicApprovalHref(approvalId?: string | null): string | null {
  return approvalId ? `/approvals#${approvalId}` : null;
}
