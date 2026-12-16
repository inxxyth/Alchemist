// Pure helpers for the Day 11 template settings page.
//
// A malformed row is dropped rather than rendered with a guessed version or
// hash. The active row is the one the next render will use; when there is no
// active row the shipped markdown is in force. Nothing here uploads, activates
// or sends by itself — the page calls the typed client.
// English is the default; Arabic copy comes from `lib/branding.ts`.

import { translate, type Locale } from "./branding";

export interface TemplateRow {
  template_id: number;
  kind: string;
  name: string;
  version: number;
  is_active: boolean;
  spec_hash: string;
  spec_markdown?: string;
  sample_filename?: string | null;
  sample_sha256?: string | null;
  sample_stored?: boolean;
  created_by: string;
  created_at?: string;
  updated_at?: string;
}

export interface TemplateListResponse {
  status: string;
  school_id: string;
  count: number;
  templates: TemplateRow[];
}

export const TEMPLATE_KINDS = ["DOCX", "XLSX", "PPTX", "PDF"] as const;

export const TEMPLATE_EMPTY =
  "No school template yet. Veylora uses the shipped template contract.";

export const TEMPLATE_UNAVAILABLE =
  "The template registry is unavailable. Nothing was changed.";

export function templateKindLabel(kind: string, locale: Locale = "en"): string {
  if (locale === "ar") {
    switch (kind.toUpperCase()) {
      case "DOCX":
        return "مستند DOCX";
      case "XLSX":
        return "مصنف XLSX";
      case "PPTX":
        return "عرض PPTX";
      case "PDF":
        return "PDF";
      default:
        return kind;
    }
  }
  switch (kind.toUpperCase()) {
    case "DOCX":
      return "DOCX document";
    case "XLSX":
      return "XLSX workbook";
    case "PPTX":
      return "PPTX deck";
    case "PDF":
      return "PDF";
    default:
      return kind;
  }
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function templateRow(value: unknown): TemplateRow | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  const templateId = finiteNumber(row.template_id);
  const version = finiteNumber(row.version);
  if (templateId === null || version === null || version < 1) return null;
  if (typeof row.kind !== "string" || !row.kind.trim()) return null;
  if (typeof row.name !== "string" || !row.name.trim()) return null;
  if (typeof row.spec_hash !== "string" || row.spec_hash.length !== 64) {
    return null;
  }
  return {
    template_id: templateId,
    kind: row.kind.toUpperCase(),
    name: row.name,
    version,
    is_active: row.is_active === true,
    spec_hash: row.spec_hash,
    spec_markdown:
      typeof row.spec_markdown === "string" ? row.spec_markdown : undefined,
    sample_filename:
      typeof row.sample_filename === "string" ? row.sample_filename : null,
    sample_sha256:
      typeof row.sample_sha256 === "string" ? row.sample_sha256 : null,
    sample_stored: row.sample_stored === true,
    created_by: typeof row.created_by === "string" ? row.created_by : "",
    created_at: typeof row.created_at === "string" ? row.created_at : undefined,
    updated_at: typeof row.updated_at === "string" ? row.updated_at : undefined,
  };
}

export function templateRows(
  data: TemplateListResponse | null | undefined,
): TemplateRow[] {
  const raw = Array.isArray(data?.templates) ? data.templates : [];
  return raw
    .map(templateRow)
    .filter((row): row is TemplateRow => row !== null);
}

export function templateVersions(
  rows: TemplateRow[],
  kind: string,
): TemplateRow[] {
  return rows
    .filter((row) => row.kind === kind.toUpperCase())
    .sort((left, right) => right.version - left.version);
}

export function templateActive(
  rows: TemplateRow[],
  kind: string,
): TemplateRow | null {
  return (
    rows.find(
      (row) => row.kind === kind.toUpperCase() && row.is_active,
    ) ?? null
  );
}

export function templateSourceText(
  active: TemplateRow | null,
  locale: Locale = "en",
): string {
  if (active) {
    return locale === "ar"
      ? translate("ar", "templateSourceSchool", { version: active.version })
      : `School template v${active.version}`;
  }
  return locale === "ar"
    ? translate("ar", "templateShipped")
    : "Shipped template";
}

export function templateSpecHash(active: TemplateRow | null): string {
  return active?.spec_hash ? `${active.spec_hash.slice(0, 12)}…` : "—";
}

export function templateSampleText(
  row: TemplateRow,
  locale: Locale = "en",
): string {
  if (!row.sample_filename) {
    return locale === "ar"
      ? translate("ar", "templateNoSample")
      : "No sample";
  }
  const digest = row.sample_sha256
    ? ` · ${row.sample_sha256.slice(0, 8)}…`
    : "";
  return `${row.sample_filename}${digest}`;
}

export function templateSpecFirstLine(
  row: TemplateRow,
  locale: Locale = "en",
): string {
  const line =
    (row.spec_markdown ?? "")
      .split(/\r?\n/)
      .map((item) => item.trim())
      .find((item) => item.length > 0) ?? "";
  if (!line) {
    return locale === "ar"
      ? translate("ar", "templateNoSpec")
      : "No spec text";
  }
  return line.length > 80 ? `${line.slice(0, 79).trimEnd()}…` : line;
}

export function templateErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message.trim()) return error.message;
  return TEMPLATE_UNAVAILABLE;
}
