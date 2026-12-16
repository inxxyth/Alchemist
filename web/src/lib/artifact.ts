// Pure helpers for the Day 10 artifact viewer.
//
// The API returns the registry row plus the counts and flags a reopen produced.
// A malformed row is dropped rather than rendered with a guessed count, and an
// empty list keeps its real sentence. Nothing here downloads, sends or approves.
// English is the default; Arabic copy comes from `lib/branding.ts`.

import { translate, type Locale } from "./branding";

export interface ArtifactSummary {
  artifact_id: string;
  kind: string;
  filename: string;
  bytes: number;
  sha256: string;
  spec_hash?: string;
  pages: number;
  slides: number;
  sheets: number;
  headings: string[];
  sheet_names: string[];
  citations: string[];
  as_of?: string;
  footer?: string;
  has_macros: boolean;
  has_external_links: boolean;
  download_path: string;
  status: string;
  created_at?: string;
  run_id?: string;
  available: boolean;
}

export interface ArtifactListResponse {
  status: string;
  school_id: string;
  count: number;
  artifacts: ArtifactSummary[];
}

export interface ArtifactPreviewBlock {
  type: string;
  label: string;
  text: string;
}

export interface ArtifactPreview {
  status: string;
  school_id: string;
  artifact_id: string;
  filename: string;
  kind: string;
  editable: boolean;
  note: string;
  blocks: ArtifactPreviewBlock[];
}

export interface ArtifactPage {
  page: number;
  url: string;
}

export interface ArtifactPageList {
  status: string;
  artifact_id: string;
  filename: string;
  kind: string;
  count: number;
  pages: ArtifactPage[];
}

export interface ArtifactEditResponse {
  status: string;
  artifact: ArtifactSummary;
  replacements: number;
}

export const ARTIFACT_EMPTY =
  "No artifact has been generated yet. Ask Veylora to render a lesson deck, rubric or worksheet.";

export const ARTIFACT_UNAVAILABLE =
  "The artifact registry is unavailable. Nothing was downloaded.";

function finiteCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is string => typeof item === "string" && item.trim() !== "",
  );
}

function artifactRow(value: unknown): ArtifactSummary | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  if (typeof row.artifact_id !== "string" || !row.artifact_id.trim()) return null;
  if (typeof row.filename !== "string" || !row.filename.trim()) return null;
  if (typeof row.kind !== "string" || !row.kind.trim()) return null;
  const bytes = finiteCount(row.bytes);
  if (bytes === null) return null;
  if (typeof row.sha256 !== "string" || !row.sha256.trim()) return null;
  if (typeof row.download_path !== "string" || !row.download_path.trim()) {
    return null;
  }
  return {
    artifact_id: row.artifact_id,
    kind: row.kind.toUpperCase(),
    filename: row.filename,
    bytes,
    sha256: row.sha256,
    spec_hash: typeof row.spec_hash === "string" ? row.spec_hash : undefined,
    pages: finiteCount(row.pages) ?? 0,
    slides: finiteCount(row.slides) ?? 0,
    sheets: finiteCount(row.sheets) ?? 0,
    headings: stringList(row.headings),
    sheet_names: stringList(row.sheet_names),
    citations: stringList(row.citations),
    as_of: typeof row.as_of === "string" ? row.as_of : undefined,
    footer: typeof row.footer === "string" ? row.footer : undefined,
    has_macros: row.has_macros === true,
    has_external_links: row.has_external_links === true,
    download_path: row.download_path,
    status: typeof row.status === "string" ? row.status : "READY",
    created_at: typeof row.created_at === "string" ? row.created_at : undefined,
    run_id: typeof row.run_id === "string" ? row.run_id : undefined,
    available: row.available !== false,
  };
}

/** Keep only rows the viewer can describe without inventing a value. */
export function artifactRows(
  data: ArtifactListResponse | null | undefined,
): ArtifactSummary[] {
  const raw = Array.isArray(data?.artifacts) ? data.artifacts : [];
  return raw
    .map(artifactRow)
    .filter((row): row is ArtifactSummary => row !== null);
}

/** The count the viewer shows: slides, then sheets, then pages, then headings. */
export function artifactCountLabel(
  artifact: ArtifactSummary,
  locale: Locale = "en",
): string {
  if (artifact.slides > 0) {
    return locale === "ar"
      ? translate("ar", "artifactSlides", { count: artifact.slides })
      : `${artifact.slides} slides`;
  }
  if (artifact.sheets > 0) {
    return locale === "ar"
      ? translate("ar", "artifactSheets", { count: artifact.sheets })
      : `${artifact.sheets} sheets`;
  }
  if (artifact.pages > 0) {
    return locale === "ar"
      ? translate("ar", "artifactPages", { count: artifact.pages })
      : `${artifact.pages} pages`;
  }
  if (artifact.headings.length > 0) {
    return locale === "ar"
      ? translate("ar", "artifactHeadings", { count: artifact.headings.length })
      : `${artifact.headings.length} headings`;
  }
  return locale === "ar"
    ? translate("ar", "artifactNoCount")
    : "No page count";
}

export function shortSha(value: string | undefined): string {
  if (!value) return "—";
  return `${value.slice(0, 12)}…`;
}

export function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value < 1024) return `${Math.round(value)} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} kB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

export function artifactCitations(artifact: ArtifactSummary): string[] {
  return artifact.citations.filter((citation) => citation.trim() !== "");
}

/** A plain-language safety line; colour is never the only signal. */
export function artifactSafetyText(
  artifact: ArtifactSummary,
  locale: Locale = "en",
): string {
  if (artifact.has_macros) {
    return locale === "ar"
      ? translate("ar", "artifactMacro")
      : "Macro detected — do not open.";
  }
  if (artifact.has_external_links) {
    return locale === "ar"
      ? translate("ar", "artifactExternal")
      : "External link detected — inspect before opening.";
  }
  return locale === "ar"
    ? translate("ar", "artifactClean")
    : "No macros or external links.";
}

export function artifactAvailabilityText(
  artifact: ArtifactSummary,
  locale: Locale = "en",
): string {
  if (artifact.available) {
    return locale === "ar"
      ? translate("ar", "artifactPresent")
      : "File is present in the school workspace.";
  }
  return locale === "ar"
    ? translate("ar", "artifactAbsent")
    : "The registry row exists, but the file is missing.";
}
