// Pure helpers for the proactive scans (Brain v2.1 Phase 5).
//
// The card renders exactly what the worker counted. A malformed row is
// dropped; a refusal keeps its reason; a scan that has not run is an honest
// empty state, never a zero. No helper here stages, sends or approves.

export const PROACTIVE_TIME_LABEL = "07:30 / 10:00 / 15:00 / 17:00 GST";

export interface ProactiveLine {
  key: string;
  label: string;
  count: number;
  unit: string;
  source: string;
  as_of?: string;
  query_hash?: string;
}

export interface ProactiveTask {
  proposal: string;
  reason: string;
  priority: string;
}

export interface ProactiveScan {
  workflow: string;
  label: string;
  status: string;
  school_id?: string;
  as_of?: string | null;
  local_date?: string | null;
  summary?: string;
  detail?: string;
  answer?: string;
  run_id?: string | null;
  run_status?: string | null;
  stale?: boolean;
  total?: number;
  lines?: ProactiveLine[];
  tasks?: ProactiveTask[];
  unavailable?: string[];
}

export interface ProactiveLatest {
  status: string;
  school_id?: string;
  as_of?: string;
  local_date?: string;
  workflows?: ProactiveScan[];
}

export function proactiveScans(
  data: ProactiveLatest | null | undefined,
): ProactiveScan[] {
  const raw = Array.isArray(data?.workflows) ? data.workflows : [];
  return raw.filter((scan): scan is ProactiveScan => {
    if (!scan || typeof scan !== "object") return false;
    return (
      typeof scan.workflow === "string" &&
      scan.workflow.length > 0 &&
      typeof scan.label === "string" &&
      scan.label.length > 0 &&
      typeof scan.status === "string" &&
      scan.status.length > 0
    );
  });
}

export function proactiveLines(
  scan: ProactiveScan | null | undefined,
): ProactiveLine[] {
  const raw = Array.isArray(scan?.lines) ? scan.lines : [];
  return raw.filter((line): line is ProactiveLine => {
    if (!line || typeof line !== "object") return false;
    if (typeof line.key !== "string" || !line.key) return false;
    if (typeof line.label !== "string" || !line.label) return false;
    if (typeof line.source !== "string" || !line.source) return false;
    if (typeof line.unit !== "string" || !line.unit) return false;
    // A proactive line is a real row count, including a real zero (the wrap
    // reports zero messages and zero clinic episodes). A negative or
    // fractional value is malformed and is not drawn.
    return (
      typeof line.count === "number" &&
      Number.isInteger(line.count) &&
      line.count >= 0
    );
  });
}

export function proactiveTasks(
  scan: ProactiveScan | null | undefined,
): ProactiveTask[] {
  const raw = Array.isArray(scan?.tasks) ? scan.tasks : [];
  return raw.filter((task): task is ProactiveTask => {
    if (!task || typeof task !== "object") return false;
    return (
      typeof task.proposal === "string" &&
      task.proposal.length > 0 &&
      typeof task.reason === "string" &&
      task.reason.length > 0 &&
      typeof task.priority === "string" &&
      task.priority.length > 0
    );
  });
}

export function proactiveIsRefused(scan: ProactiveScan | null | undefined): boolean {
  return scan?.status === "REFUSED";
}

export function proactiveIsNotYet(scan: ProactiveScan | null | undefined): boolean {
  return scan?.status === "NOT_YET";
}

export function proactiveSummary(scan: ProactiveScan | null | undefined): string {
  const text = scan?.summary || scan?.detail || scan?.answer || "";
  return String(text).trim();
}
