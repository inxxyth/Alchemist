// Pure helpers for the morning brief (ALAN-1 Day 4).
//
// The card renders exactly what the API counted: no line is invented, no zero
// is substituted for a missing source and a refusal keeps its reason.  Keeping
// the validation here (no React, no DOM) lets the node-env vitest suite pin the
// stale, empty, missing-line and refusal cases without a browser.

import type { AnswerBlock, EvidencePill } from "./chat";
import { translate, type Locale } from "./branding";

/** The schedule the payload advertises; the card labels it exactly. */
export const BRIEF_TIME_LABEL = "06:30 GST";

export const BRIEF_EMPTY_TEXT = "No brief yet. It runs at 06:30 GST.";

export const BRIEF_NO_ROWS_TEXT =
  "Every source returned zero rows today. Nothing needs you.";

export const BRIEF_STALE_TEXT = "Stale";

export const BRIEF_UNREADABLE_PREFIX = "Source not readable: ";

export const BRIEF_REFUSED_PREFIX = "Brief refused: ";

export interface BriefLine {
  key: string;
  label: string;
  count: number;
  unit: string;
  domain?: string;
  source: string;
  as_of?: string;
  query_hash?: string;
}

export interface BriefSource {
  key: string;
  source: string;
  domain?: string;
  status: string;
  row_count?: number | null;
  query_hash?: string;
  reason?: string;
}

export interface BriefUnavailable {
  key: string;
  source: string;
  reason?: string;
}

export interface MorningBrief {
  status: string;
  workflow?: string;
  school_id?: string;
  brief_date?: string | null;
  as_of?: string | null;
  generated_at?: string | null;
  timezone?: string;
  cron?: string;
  detail?: string;
  answer?: string | null;
  refusal_reason?: string | null;
  lines?: BriefLine[];
  sources?: BriefSource[];
  unavailable?: BriefUnavailable[];
  blocks?: AnswerBlock[];
  evidence?: EvidencePill[];
  policy_pack_version?: string | null;
  run_id?: string | null;
  run_status?: string | null;
}

// ---------------------------------------------------------------------------
// Validation: a malformed line is dropped, never rendered with a guess.
// ---------------------------------------------------------------------------

export function briefLines(brief: MorningBrief | null | undefined): BriefLine[] {
  const raw = Array.isArray(brief?.lines) ? brief.lines : [];
  return raw.filter((line): line is BriefLine => {
    if (!line || typeof line !== "object") return false;
    if (typeof line.key !== "string" || !line.key) return false;
    if (typeof line.label !== "string" || !line.label) return false;
    if (typeof line.source !== "string" || !line.source) return false;
    if (typeof line.unit !== "string" || !line.unit) return false;
    // A brief line is a positive row count. Zero rows are omitted by the API;
    // a zero here would be a fabricated line and is not rendered.
    return typeof line.count === "number" && Number.isInteger(line.count)
      && line.count > 0;
  });
}

export function briefUnavailable(
  brief: MorningBrief | null | undefined,
): BriefUnavailable[] {
  const raw = Array.isArray(brief?.unavailable) ? brief.unavailable : [];
  return raw.filter((item): item is BriefUnavailable => {
    if (!item || typeof item !== "object") return false;
    return typeof item.source === "string" && item.source.length > 0;
  });
}

export function briefAsOf(brief: MorningBrief | null | undefined): string {
  return brief?.as_of ?? brief?.generated_at ?? "";
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

export function briefIsRefused(brief: MorningBrief | null | undefined): boolean {
  return brief?.status === "REFUSED";
}

export function briefIsNotYet(brief: MorningBrief | null | undefined): boolean {
  return !brief || brief.status === "NOT_YET";
}

/** The honest sentence for the empty state; never a zero. */
export function briefEmptyText(
  brief: MorningBrief | null | undefined,
  locale: Locale = "en",
): string {
  if (briefIsNotYet(brief)) {
    return brief?.detail || translate(locale, "briefEmptyText");
  }
  if (briefLines(brief).length === 0 && !briefIsRefused(brief)) {
    return translate(locale, "briefNoRows");
  }
  return "";
}

export function briefRefusalText(
  brief: MorningBrief | null | undefined,
  locale: Locale = "en",
): string {
  const reason = brief?.detail || brief?.refusal_reason
    || translate(locale, "briefNoReason");
  return `${translate(locale, "briefRefusedPrefix")}${reason}`;
}

export function briefUnavailableText(
  item: BriefUnavailable,
  locale: Locale = "en",
): string {
  return `${translate(locale, "briefUnreadablePrefix")}${item.source}.`;
}

// ---------------------------------------------------------------------------
// Staleness
// ---------------------------------------------------------------------------

/** YYYY-MM-DD in the school's timezone, locale-independent. */
export function dubaiDate(nowMs: number): string {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Dubai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(nowMs));
  const value = (type: string) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

/**
 * A brief is stale when it is not for today's Dubai school-day.  An unknown
 * date is stale: an absent as-of is not fresh.
 */
export function briefIsStale(
  brief: MorningBrief | null | undefined,
  nowMs: number,
): boolean {
  const day = brief?.brief_date;
  if (!day || typeof day !== "string") return true;
  return day !== dubaiDate(nowMs);
}
