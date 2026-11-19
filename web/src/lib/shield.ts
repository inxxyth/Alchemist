// Pure helpers for the Day 6 cards: the family anti-fatigue shield and the
// attendance outreach counts. The cards show what the API computed; a malformed
// row is dropped rather than rendered with a guessed number. English is the
// default; Arabic copy comes from `lib/branding.ts`.

import { translate, type Locale } from "./branding";

export interface FamilyDigest {
  family_id: string;
  language?: string;
  direction?: string;
  priority?: string;
  raw_count: number;
  digest_count: number;
  reduction_ratio?: number;
  sibling_count?: number;
  subject?: string;
  body?: string;
  preview?: string;
  allowed_now?: boolean;
  release_at_utc?: string | null;
  curfew_reason?: string;
  redaction_count?: number;
  redacted_types?: string[];
  notification_ids?: number[];
  as_of?: string;
}

export interface ShieldCounts {
  families: number;
  raw_alerts: number;
  digests: number;
  held_by_curfew: number;
  redactions: number;
  reduction_ratio: number;
}

export interface FamilyShield {
  status: string;
  school_id: string;
  as_of: string;
  families: FamilyDigest[];
  counts: ShieldCounts;
}

export interface OutreachSummary {
  status: string;
  school_id: string;
  as_of: string;
  window: { since: string; until: string };
  channel: string;
  count: number;
  counts_by_stage: Record<string, number>;
  counts_by_status: Record<string, number>;
  eligible: number;
  suppressed_welfare: number;
  duplicate_or_cooldown: number;
  staging_requires_human: boolean;
}

export const SHIELD_EMPTY =
  "No undelivered family alert. Nothing to consolidate today.";

export const OUTREACH_EMPTY =
  "No attendance issue in the current window.";

export function familyDigests(
  shield: FamilyShield | null | undefined,
): FamilyDigest[] {
  const raw = Array.isArray(shield?.families) ? shield.families : [];
  return raw.filter((item): item is FamilyDigest => {
    if (!item || typeof item !== "object") return false;
    if (typeof item.family_id !== "string" || !item.family_id) return false;
    if (typeof item.raw_count !== "number" || item.raw_count <= 0) return false;
    return typeof item.digest_count === "number" && item.digest_count > 0;
  });
}

export function reductionText(
  counts: ShieldCounts | null | undefined,
  locale: Locale = "en",
): string {
  if (!counts || !counts.raw_alerts) {
    return locale === "ar" ? translate("ar", "shieldEmpty") : SHIELD_EMPTY;
  }
  const pct = Math.round((counts.reduction_ratio ?? 0) * 100);
  if (locale === "ar") {
    return [
      translate("ar", "rawAlerts", { count: counts.raw_alerts }),
      translate("ar", "digestsLabel", { count: counts.digests }),
      translate("ar", "fewerPercent", { pct }),
    ].join(" → ");
  }
  const alerts = `${counts.raw_alerts} raw alert${counts.raw_alerts === 1 ? "" : "s"}`;
  const digest = `${counts.digests} digest${counts.digests === 1 ? "" : "s"}`;
  return `${alerts} → ${digest} (${pct}% fewer)`;
}

export function curfewText(item: FamilyDigest, locale: Locale = "en"): string {
  if (item.allowed_now === false) {
    const release = item.release_at_utc
      ? new Date(item.release_at_utc)
      : null;
    if (release && !Number.isNaN(release.getTime())) {
      const time = new Intl.DateTimeFormat("en-GB", {
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Asia/Dubai",
      }).format(release);
      return locale === "ar"
        ? translate("ar", "curfewUntil", { time })
        : `Held by curfew until ${time} GST`;
    }
    return locale === "ar"
      ? translate("ar", "curfewDefault")
      : "Held by curfew until 07:00 GST";
  }
  return locale === "ar"
    ? translate("ar", "withinWindow")
    : "Within the sending window";
}

export function redactionText(item: FamilyDigest, locale: Locale = "en"): string {
  const count = typeof item.redaction_count === "number"
    ? item.redaction_count
    : 0;
  if (count === 0) {
    return locale === "ar" ? translate("ar", "noRedaction") : "No redaction needed";
  }
  const types = (item.redacted_types ?? []).join(", ");
  if (locale === "ar") {
    return translate("ar", "redactions", {
      count,
      types: types ? `: ${types}` : "",
    });
  }
  return `${count} redaction${count === 1 ? "" : "s"}${types ? `: ${types}` : ""}`;
}

export function outreachText(
  summary: OutreachSummary | null | undefined,
  locale: Locale = "en",
): string {
  if (!summary) return "";
  if (!summary.count) {
    return locale === "ar" ? translate("ar", "outreachEmpty") : OUTREACH_EMPTY;
  }
  if (locale === "ar") {
    return translate("ar", "outreachSummary", {
      count: summary.count,
      eligible: summary.eligible,
      suppressed: summary.suppressed_welfare
        ? translate("ar", "outreachSuppressed", { count: summary.suppressed_welfare })
        : "",
      duplicate: summary.duplicate_or_cooldown
        ? translate("ar", "outreachDuplicate", { count: summary.duplicate_or_cooldown })
        : "",
    });
  }
  const parts = [
    `${summary.count} issue${summary.count === 1 ? "" : "s"}`,
    `${summary.eligible} eligible`,
  ];
  if (summary.suppressed_welfare) {
    parts.push(`${summary.suppressed_welfare} suppressed by a welfare case`);
  }
  if (summary.duplicate_or_cooldown) {
    parts.push(`${summary.duplicate_or_cooldown} duplicate or cooling down`);
  }
  parts.push("staging needs a human");
  return `${parts.join(" · ")}.`;
}

export function stageRows(
  summary: OutreachSummary | null | undefined,
): { label: string; count: number }[] {
  const counts = summary?.counts_by_stage ?? {};
  return Object.entries(counts)
    .filter(([, count]) => typeof count === "number" && count > 0)
    .map(([label, count]) => ({ label, count }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
}
