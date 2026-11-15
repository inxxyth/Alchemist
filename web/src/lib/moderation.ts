// Pure helpers for the Day 7 grading moderation card.
//
// The card renders what the API counted. A malformed row (a missing or
// non-numeric count, an anomaly without a code) is dropped, never rendered
// with a guessed number. No helper here stages, approves or publishes.

export interface ModerationQueue {
  NEEDS_REVIEW: number;
  READY: number;
  PENDING_APPROVAL: number;
  PUBLISHED: number;
  REFUSED: number;
}

export interface ModerationAnomaly {
  code: string;
  count: number;
}

export interface ModerationRefusal {
  code: string;
  count: number;
  reason: string;
}

export interface ModerationEvidence {
  source: string;
  as_of: string;
  query_hash: string;
  row_count: number;
}

export interface ModerationSummary {
  status: string;
  school_id: string;
  as_of: string;
  timezone?: string;
  policy_pack_version?: string | null;
  queue: ModerationQueue;
  total: number;
  anomalies: ModerationAnomaly[];
  unresolved_answers: number;
  two_key: {
    unmoderated: number;
    moderated_unpublished: number;
    pending_approval: number;
    published: number;
    rule: string;
  };
  refusals: ModerationRefusal[];
  next_action: string;
  evidence: ModerationEvidence;
  alan_can_write: boolean;
}

export const QUEUE_LABELS: { key: keyof ModerationQueue; label: string }[] = [
  { key: "NEEDS_REVIEW", label: "Needs review" },
  { key: "READY", label: "Ready to stage" },
  { key: "PENDING_APPROVAL", label: "Pending approval" },
  { key: "PUBLISHED", label: "Published" },
  { key: "REFUSED", label: "Refused" },
];

export const MODERATION_UNAVAILABLE =
  "The grading moderation summary is unavailable.";

function finiteCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

export function queueRows(
  summary: ModerationSummary | null | undefined,
): { key: string; label: string; count: number }[] {
  const queue = summary?.queue;
  if (!queue || typeof queue !== "object") return [];
  const rows: { key: string; label: string; count: number }[] = [];
  for (const item of QUEUE_LABELS) {
    const count = finiteCount(queue[item.key]);
    if (count === null) continue;
    rows.push({ key: item.key, label: item.label, count });
  }
  return rows;
}

export function anomalyRows(
  summary: ModerationSummary | null | undefined,
): ModerationAnomaly[] {
  const raw = Array.isArray(summary?.anomalies) ? summary.anomalies : [];
  return raw.filter((item): item is ModerationAnomaly => {
    if (!item || typeof item !== "object") return false;
    if (typeof item.code !== "string" || !item.code.trim()) return false;
    return finiteCount(item.count) !== null;
  });
}

export function refusalRows(
  summary: ModerationSummary | null | undefined,
): ModerationRefusal[] {
  const raw = Array.isArray(summary?.refusals) ? summary.refusals : [];
  return raw.filter((item): item is ModerationRefusal => {
    if (!item || typeof item !== "object") return false;
    if (typeof item.code !== "string" || !item.code.trim()) return false;
    if (finiteCount(item.count) === null) return false;
    return typeof item.reason === "string";
  });
}

export function moderationNextAction(
  summary: ModerationSummary | null | undefined,
): string {
  const sentence = summary?.next_action;
  return typeof sentence === "string" && sentence.trim()
    ? sentence
    : MODERATION_UNAVAILABLE;
}

export function twoKeyRule(summary: ModerationSummary | null | undefined): string {
  const rule = summary?.two_key?.rule;
  return typeof rule === "string" && rule.trim()
    ? rule
    : "Publishing is two-key: teacher moderation, then human approval.";
}

export function moderationEvidenceText(
  summary: ModerationSummary | null | undefined,
): string {
  const evidence = summary?.evidence;
  if (!evidence || typeof evidence.source !== "string" || !evidence.source) {
    return "";
  }
  const rows = finiteCount(evidence.row_count);
  const rowText = rows === null ? "" : ` · ${rows} submission row(s)`;
  const hash =
    typeof evidence.query_hash === "string" && evidence.query_hash
      ? ` · query ${evidence.query_hash}`
      : "";
  return `Source ${evidence.source}${rowText}${hash}`;
}
