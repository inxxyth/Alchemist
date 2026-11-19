// Bilingual clause captions.
//
// A caption is rendered only from the loaded pack/tool payload.  When a clause
// has no Arabic title, the UI shows the English caption plus an explicit
// marker — it never machine-translates, invents an Arabic heading, or calls a
// model to fill the gap.  The evidence contract (source, as_of, query_hash,
// row_count, clause_id, policy_pack_version) is unchanged.

import { translate, type Locale } from "./branding";

export interface ClauseCaptionInput {
  title?: string;
  heading?: string;
  title_ar?: string;
  heading_ar?: string;
}

export interface ClauseCaption {
  english: string;
  arabic: string | null;
  missing: boolean;
}

export function clauseCaption(input: ClauseCaptionInput): ClauseCaption {
  const english = (input.heading ?? input.title ?? "").trim();
  const arabic = (input.heading_ar ?? input.title_ar ?? "").trim() || null;
  return { english, arabic, missing: arabic === null };
}

export function clauseArabicLabel(locale: Locale = "en"): string {
  return translate(locale, "clauseArabicMissing");
}

export function clauseEnglishLabel(locale: Locale = "en"): string {
  return translate(locale, "clauseEnglishMissing");
}
