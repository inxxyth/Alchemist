// Pure helpers for the Day 7 M8 portal co-sign card.
//
// The card shows the API's field-by-field matrix: one row per target field,
// a hash of the verified value (never the value), and the named drift refusal
// when the snapshot no longer matches. A malformed row is dropped.
// English is the default; Arabic copy comes from `lib/branding.ts`.

import { translate, type Locale } from "./branding";

export interface CosignRow {
  field: string;
  expected_selector: string;
  selector: string;
  found: boolean;
  value_sha256: string | null;
  observed_sha256: string | null;
  status: string;
}

export interface CosignRefusal {
  code: string;
  message: string;
  selectors: string[];
}

export interface CosignEvidence {
  source: string;
  as_of: string;
  query_hash: string;
  row_count: number;
}

export interface CosignReadiness {
  status: string;
  school_id: string;
  as_of: string;
  timezone?: string;
  portal_target: string;
  profile_version: string;
  snapshot: string;
  verified: number;
  total: number;
  rows: CosignRow[];
  drifted_selectors?: string[];
  refusal_code?: string;
  refusal?: CosignRefusal;
  save_clicked: boolean;
  submit_clicked: boolean;
  export_pack: boolean;
  credentials_included: boolean;
  evidence: CosignEvidence;
  alan_can_write: boolean;
}

export const COSIGN_ROW_STATUSES = ["VERIFIED", "MISMATCH", "MISSING"] as const;

export const COSIGN_UNAVAILABLE = "Portal co-sign readiness is unavailable.";

function finiteCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

export function cosignRows(
  readiness: CosignReadiness | null | undefined,
): CosignRow[] {
  const raw = Array.isArray(readiness?.rows) ? readiness.rows : [];
  return raw.filter((row): row is CosignRow => {
    if (!row || typeof row !== "object") return false;
    if (typeof row.field !== "string" || !row.field.trim()) return false;
    if (typeof row.selector !== "string" || !row.selector.trim()) return false;
    if (typeof row.found !== "boolean") return false;
    if (!(COSIGN_ROW_STATUSES as readonly string[]).includes(row.status)) {
      return false;
    }
    // A "verified" row without a value hash would render an unsourced claim.
    if (row.status === "VERIFIED" &&
        (typeof row.value_sha256 !== "string" || !row.value_sha256)) {
      return false;
    }
    return true;
  });
}

export function cosignCounts(
  readiness: CosignReadiness | null | undefined,
): { verified: number; total: number } | null {
  const verified = finiteCount(readiness?.verified);
  const total = finiteCount(readiness?.total);
  if (verified === null || total === null) return null;
  if (verified > total) return null;
  return { verified, total };
}

export function cosignSummary(
  readiness: CosignReadiness | null | undefined,
  locale: Locale = "en",
): string {
  if (!readiness) {
    return locale === "ar"
      ? translate("ar", "cosignUnavailable")
      : COSIGN_UNAVAILABLE;
  }
  if (readiness.status === "REFUSED" &&
      readiness.refusal_code === "PORTAL_SCHEMA_MISMATCH") {
    const refusalSelectors = Array.isArray(readiness.refusal?.selectors)
      ? readiness.refusal.selectors.filter(
          (item): item is string => typeof item === "string" && !!item,
        )
      : [];
    const drifted = Array.isArray(readiness.drifted_selectors)
      ? readiness.drifted_selectors.filter(
          (item): item is string => typeof item === "string" && !!item,
        )
      : [];
    const selectors = refusalSelectors.length ? refusalSelectors : drifted;
    return selectors.length
      ? `REFUSED: PORTAL_SCHEMA_MISMATCH · ${selectors.join(", ")}`
      : "REFUSED: PORTAL_SCHEMA_MISMATCH";
  }
  const counts = cosignCounts(readiness);
  if (!counts) {
    return locale === "ar"
      ? translate("ar", "cosignUnavailable")
      : COSIGN_UNAVAILABLE;
  }
  return locale === "ar"
    ? translate("ar", "cosignSummary", counts)
    : `${counts.verified} / ${counts.total} fields verified`;
}

export function cosignRefusalDetail(
  readiness: CosignReadiness | null | undefined,
): string {
  const refusal = readiness?.refusal;
  if (!refusal || typeof refusal.message !== "string") return "";
  return refusal.message;
}

export function cosignEvidenceText(
  readiness: CosignReadiness | null | undefined,
  locale: Locale = "en",
): string {
  const evidence = readiness?.evidence;
  if (!evidence || typeof evidence.source !== "string" || !evidence.source) {
    return "";
  }
  const rows = finiteCount(evidence.row_count);
  const hash =
    typeof evidence.query_hash === "string" && evidence.query_hash
      ? evidence.query_hash
      : "";
  if (locale === "ar") {
    return translate("ar", "cosignEvidence", {
      source: evidence.source,
      rows: rows === null ? "" : translate("ar", "cosignEvidenceRows", { count: rows }),
      hash: hash ? ` · ${translate("ar", "hashPrefix", { hash })}` : "",
    });
  }
  const rowText = rows === null ? "" : ` · ${rows} target field(s)`;
  const hashText = hash ? ` · query ${hash}` : "";
  return `Source ${evidence.source}${rowText}${hashText}`;
}

export function cosignTargetText(
  readiness: CosignReadiness | null | undefined,
  locale: Locale = "en",
): string {
  if (!readiness) return "";
  const target =
    typeof readiness.portal_target === "string" ? readiness.portal_target : "";
  const version =
    typeof readiness.profile_version === "string"
      ? locale === "ar"
        ? translate("ar", "cosignProfile", { version: readiness.profile_version })
        : ` · profile v${readiness.profile_version}`
      : "";
  const snapshot =
    readiness.snapshot === "reviewed-fixture"
      ? locale === "ar"
        ? translate("ar", "cosignSnapshotReviewed")
        : " · reviewed snapshot"
      : typeof readiness.snapshot === "string" && readiness.snapshot
        ? locale === "ar"
          ? translate("ar", "cosignDrift", {
              snapshot: readiness.snapshot.replace("demo-drift:", ""),
            })
          : ` · ${readiness.snapshot.replace("demo-drift:", "drift: ")}`
        : "";
  return `${target}${version}${snapshot}`;
}
