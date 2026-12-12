import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  api,
  type MarkBookCell,
  type MarkBookCheck,
  type MarkBookConfirmRequest,
  type MarkBookConfirmResponse,
  type MarkBookConfirmRow,
  type MarkBookExportFormat,
  type MarkBookGridResponse,
  type MarkBookMapping,
  type MarkBookModerationBatch,
  type MarkBookModerationCreateResponse,
  type MarkBookModerationDetailResponse,
  type MarkBookModerationItem,
  type MarkBookModerationPublishResponse,
  type MarkBookModerationReviewRequest,
  type MarkBookModerationReviewResponse,
  type MarkBookPreviewResponse,
  type MarkBookPreviewRow,
} from "../api/client";
import { EmptyState, Loading, PageHeader } from "../components/Ui";

/**
 * My Mark Book (Teacher Sector Spec Step 2a, §5.1–5.3/§7): upload the
 * teacher's own spreadsheet once, check the detected columns, import, then
 * work the grid. Pure helpers are exported so the mapping payload, confirm
 * rows, summary wording, cell editing and check dismissal are testable
 * without a DOM (the repo's vitest setup runs in a node environment).
 */
export const GRADE_LEVEL_OPTIONS: string[] = [
  "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12",
];

export function stripBase64Prefix(value: string): string {
  return value.startsWith("data:") && value.includes(",")
    ? value.slice(value.indexOf(",") + 1)
    : value;
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunk) {
    binary += String.fromCharCode(
      ...bytes.subarray(offset, offset + chunk),
    );
  }
  return btoa(binary);
}

/** Read a spreadsheet File/Blob as the base64 the preview endpoint expects. */
export async function readFileAsBase64(file: Blob): Promise<string> {
  if (typeof FileReader !== "undefined") {
    return new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(stripBase64Prefix(String(reader.result)));
      reader.onerror = () => reject(reader.error ?? new Error("file read failed"));
      reader.readAsDataURL(file);
    });
  }
  return bytesToBase64(new Uint8Array(await file.arrayBuffer()));
}

/**
 * Column references should be indexes, but tolerate a numeric string or a
 * header name so a backend variation never silently drops the mapping.
 */
export function normalizeColumnIndex(
  value: unknown,
  headers: string[],
): number | null {
  if (typeof value === "number" && Number.isInteger(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    if (/^\d+$/.test(value.trim())) return Number(value.trim());
    const byHeader = headers.indexOf(value);
    return byHeader >= 0 ? byHeader : null;
  }
  return null;
}

export function initialMapping(
  preview: MarkBookPreviewResponse,
): MarkBookMapping {
  const suggested = preview.suggested_mapping;
  const headers = preview.headers ?? [];
  const markColumnIds = Array.isArray(suggested.mark_column_ids)
    ? suggested.mark_column_ids
    : [];
  return {
    name_column: normalizeColumnIndex(suggested.name_column, headers),
    id_column: normalizeColumnIndex(suggested.id_column, headers),
    mark_column_ids: markColumnIds
      .map((column) => normalizeColumnIndex(column, headers))
      .filter((column): column is number => column != null),
  };
}

export function toggleMarkColumn(
  columnIds: number[],
  columnId: number,
  checked: boolean,
): number[] {
  if (checked) {
    return columnIds.includes(columnId) ? columnIds : [...columnIds, columnId];
  }
  return columnIds.filter((column) => column !== columnId);
}

export function canConfirm(mapping: MarkBookMapping): boolean {
  return mapping.name_column != null;
}

function parseStudentId(
  raw: string | undefined,
): number | string | null {
  const text = raw?.trim();
  if (!text) return null;
  return /^\d+$/.test(text) ? Number(text) : text;
}

/** Name shown for a preview row under the current mapping. */
export function previewRowName(
  row: MarkBookPreviewRow,
  mapping: MarkBookMapping,
): string {
  if (mapping.name_column != null) {
    const raw = row.marks?.[String(mapping.name_column)]?.trim();
    if (raw) return raw;
  }
  return row.student_name;
}

/**
 * ID shown for a preview row. A chosen ID column present in the marks map
 * wins; otherwise the preview's resolved ID is kept (so "No ID column"
 * still sends the ID the preview already matched, when there is one).
 */
export function previewRowStudentId(
  row: MarkBookPreviewRow,
  mapping: MarkBookMapping,
): number | string | null {
  if (mapping.id_column == null) return row.student_id;
  const raw = row.marks?.[String(mapping.id_column)];
  return parseStudentId(raw) ?? row.student_id;
}

/**
 * Rows for confirm: the preview rows (without `row_index`), with name/ID
 * re-derived from the marks map only when it actually carries those columns
 * — so correcting the name/ID column works when the data is present, and
 * the previewed values are kept when it is not.
 */
export function buildConfirmRows(
  preview: MarkBookPreviewResponse,
  mapping: MarkBookMapping,
): MarkBookConfirmRow[] {
  return (preview.rows ?? []).map((row) => ({
    student_name: previewRowName(row, mapping),
    student_id: previewRowStudentId(row, mapping),
    marks: row.marks ?? {},
  }));
}

export function buildConfirmPayload(
  preview: MarkBookPreviewResponse,
  mapping: MarkBookMapping,
  saveMapping: boolean,
): MarkBookConfirmRequest {
  return {
    filename: preview.filename,
    headers: preview.headers ?? [],
    mapping: {
      name_column: mapping.name_column,
      id_column: mapping.id_column,
      mark_column_ids: [...mapping.mark_column_ids].sort((a, b) => a - b),
    },
    rows: buildConfirmRows(preview, mapping),
    save_mapping: saveMapping,
  };
}

export function unmatchedNames(
  result: MarkBookConfirmResponse | null,
): string[] {
  if (!result) return [];
  const names: string[] = [];
  for (const entry of result.unmatched ?? []) {
    if (typeof entry === "string") {
      if (entry.trim()) names.push(entry);
    } else {
      const name = entry.student_name ?? entry.name;
      if (name?.trim()) names.push(name);
    }
  }
  return names;
}

export function importSummaryText(result: MarkBookConfirmResponse): string {
  const skipped = result.skipped?.length ?? 0;
  return `Imported ${result.created_submissions} students' marks. ${skipped} skipped (reason below).`;
}

/** Matched/unmatched hint for a preview row after a confirm, else null. */
export function previewRowHint(
  row: MarkBookPreviewRow,
  mapping: MarkBookMapping,
  result: MarkBookConfirmResponse | null,
): string | null {
  if (!result) return null;
  const name = previewRowName(row, mapping);
  const skipped = (result.skipped ?? []).find(
    (entry) => entry.student_name === name,
  );
  if (skipped) return `Skipped — ${skipped.reason}`;
  if (unmatchedNames(result).includes(name)) {
    return "Not matched in the school list";
  }
  return "Matched";
}

export function isCellPublished(cell: MarkBookCell | undefined | null): boolean {
  return Boolean(cell?.status?.toLowerCase().includes("publish"));
}

export function cellEditable(cell: MarkBookCell | undefined | null): boolean {
  return Boolean(
    cell && !isCellPublished(cell)
      && cell.submission_id != null && cell.answer_id != null,
  );
}

export function cellKey(studentId: number, assessmentId: number): string {
  return `${studentId}:${assessmentId}`;
}

export function formatCellScore(
  score: MarkBookCell["score"] | undefined | null,
): string {
  if (score == null || score === "") return "";
  return String(score);
}

export function parseCellScore(raw: string): number | null {
  const text = raw.trim();
  if (!text) return null;
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

/** Grid after a saved cell edit: the matching cell carries the new score. */
export function applyCellEdit(
  grid: MarkBookGridResponse,
  submissionId: number,
  answerId: number,
  score: number,
): MarkBookGridResponse {
  return {
    ...grid,
    students: (grid.students ?? []).map((student) => ({
      ...student,
      cells: Object.fromEntries(
        Object.entries(student.cells ?? {}).map(([key, cell]) => [
          key,
          cell.submission_id === submissionId && cell.answer_id === answerId
            ? { ...cell, score }
            : cell,
        ]),
      ),
    })),
  };
}

export function checkKey(check: MarkBookCheck): string {
  return `${check.code}:${check.student_id ?? "any"}:${check.assessment_id ?? "any"}`;
}

/** Checks with this one removed (code + student + assessment must all match). */
export function removeCheck(
  checks: MarkBookCheck[],
  target: MarkBookCheck,
): MarkBookCheck[] {
  return checks.filter(
    (check) =>
      !(
        check.code === target.code
        && check.student_id === target.student_id
        && check.assessment_id === target.assessment_id
      ),
  );
}

export function gradeLevelOptions(
  grid: MarkBookGridResponse | null,
): string[] {
  const classes = grid?.classes?.map((entry) => String(entry)).filter(Boolean);
  return classes && classes.length > 0 ? classes : [...GRADE_LEVEL_OPTIONS];
}

export function gradeLevelLabel(token: string): string {
  return /^\d+$/.test(token) ? `Grade ${token}` : token;
}

export function toggleAssessmentSelection(
  assessmentIds: number[],
  assessmentId: number,
  checked: boolean,
): number[] {
  if (checked) {
    return assessmentIds.includes(assessmentId)
      ? assessmentIds
      : [...assessmentIds, assessmentId];
  }
  return assessmentIds.filter((id) => id !== assessmentId);
}

export function buildCreateBatchPayload(
  gradeLevel: string,
  assessmentIds: number[],
): { grade_level: string; assessment_ids: number[] } {
  return {
    grade_level: gradeLevel,
    assessment_ids: [...new Set(assessmentIds)].sort((a, b) => a - b),
  };
}

export function moderationReasonLabel(reason: string): string {
  switch (reason) {
    case "flagged":
      return "Flagged";
    case "random":
      return "Random check";
    case "extreme":
      return "Highest / lowest";
    default:
      return reason || "Sampled";
  }
}

export function moderationReasonClass(reason: string): string {
  return reason === "flagged" ? "badge badge-warning" : "badge badge-neutral";
}

export function moderationReviewedCount(
  detail: MarkBookModerationDetailResponse | null | undefined,
): number {
  if (!detail) return 0;
  if (typeof detail.reviewed_count === "number") return detail.reviewed_count;
  return (detail.items ?? []).filter((item) => Boolean(item.decision)).length;
}

export function moderationSampleSize(
  detail: MarkBookModerationDetailResponse | null | undefined,
): number {
  if (!detail) return 0;
  return typeof detail.sample_size === "number"
    ? detail.sample_size
    : (detail.items ?? []).length;
}

export function moderationIsComplete(
  detail: MarkBookModerationDetailResponse | null | undefined,
): boolean {
  const total = moderationSampleSize(detail);
  return total > 0 && moderationReviewedCount(detail) >= total;
}

export function moderationProgressText(reviewed: number, total: number): string {
  if (total > 0 && reviewed >= total) {
    return `Reviewed ${reviewed} of ${total} — all sampled rows are reviewed.`;
  }
  return `Reviewed ${reviewed} of ${total} — publish unlocks when all sampled rows are reviewed.`;
}

/** Name only when an API provided one (sample item, else the grid); else the id. */
export function moderationStudentLabel(
  item: MarkBookModerationItem,
  grid: MarkBookGridResponse | null,
): string {
  if (item.student_name?.trim()) return item.student_name;
  const fromGrid = (grid?.students ?? []).find(
    (student) => student.student_id === item.student_id,
  )?.name;
  return fromGrid?.trim() ? fromGrid : String(item.student_id);
}

export function moderationAssessmentLabel(
  item: MarkBookModerationItem,
  grid: MarkBookGridResponse | null,
): string {
  const title = (grid?.assessments ?? []).find(
    (assessment) => assessment.assessment_id === item.assessment_id,
  )?.title;
  return title?.trim() ? title : `Assessment ${item.assessment_id}`;
}

export function buildModerationReviewPayload(
  answerId: number,
  decision: "confirm" | "adjust",
  newScore?: number,
): MarkBookModerationReviewRequest {
  return decision === "adjust"
    ? { answer_id: answerId, decision, new_score: newScore }
    : { answer_id: answerId, decision };
}

/** Merge a review response carrying the updated item into the open batch. */
export function applyModerationReview(
  detail: MarkBookModerationDetailResponse | null,
  response: MarkBookModerationReviewResponse,
): MarkBookModerationDetailResponse | null {
  const updated = response.item;
  if (!detail || !updated) return detail;
  return {
    ...detail,
    status: response.status ?? detail.status,
    reviewed_count:
      typeof response.reviewed_count === "number"
        ? response.reviewed_count
        : detail.reviewed_count,
    sample_size:
      typeof response.sample_size === "number"
        ? response.sample_size
        : detail.sample_size,
    items: (detail.items ?? []).map((item) =>
      item.answer_id === updated.answer_id ? { ...item, ...updated } : item,
    ),
  };
}

export interface MarkBookViewProps {
  filename: string | null;
  previewing: boolean;
  previewError: string | null;
  preview: MarkBookPreviewResponse | null;
  mapping: MarkBookMapping;
  saveMapping: boolean;
  confirming: boolean;
  confirmError: string | null;
  confirmResult: MarkBookConfirmResponse | null;
  gradeLevel: string;
  gradeOptions: string[];
  grid: MarkBookGridResponse | null;
  gridLoading: boolean;
  gridError: string | null;
  editingCellKey: string | null;
  editValue: string;
  cellError: string | null;
  savingCellKey: string | null;
  checkError: string | null;
  onFileChange: (file: File | null) => void;
  onNameColumnChange: (column: number | null) => void;
  onIdColumnChange: (column: number | null) => void;
  onToggleMarkColumn: (column: number, checked: boolean) => void;
  onSaveMappingChange: (save: boolean) => void;
  onConfirm: () => void;
  onGradeLevelChange: (token: string) => void;
  onStartCellEdit: (
    studentId: number,
    assessmentId: number,
    cell: MarkBookCell,
  ) => void;
  onEditValueChange: (value: string) => void;
  onSaveCellEdit: (
    studentId: number,
    assessmentId: number,
    cell: MarkBookCell,
  ) => void;
  onCancelCellEdit: () => void;
  onDismissCheck: (check: MarkBookCheck) => void;
  // Step 2b moderation + export (all optional so the 2a screen stands alone).
  moderationAssessmentIds?: number[];
  onToggleModerationAssessment?: (assessmentId: number, checked: boolean) => void;
  onSendForModeration?: () => void;
  creatingBatch?: boolean;
  createBatchError?: string | null;
  createdBatch?: MarkBookModerationCreateResponse | null;
  moderationBatches?: MarkBookModerationBatch[];
  moderationBatchesLoading?: boolean;
  moderationBatchesError?: string | null;
  onOpenModerationBatch?: (batchId: string) => void;
  moderationDetail?: MarkBookModerationDetailResponse | null;
  moderationDetailLoading?: boolean;
  moderationDetailError?: string | null;
  adjustingAnswerId?: number | null;
  adjustValue?: string;
  onStartAdjust?: (item: MarkBookModerationItem) => void;
  onAdjustValueChange?: (value: string) => void;
  onSubmitAdjust?: (item: MarkBookModerationItem) => void;
  onCancelAdjust?: () => void;
  onConfirmReview?: (item: MarkBookModerationItem) => void;
  reviewingAnswerId?: number | null;
  reviewErrors?: Record<number, string>;
  publishingBatch?: boolean;
  publishBatchError?: string | null;
  publishResult?: MarkBookModerationPublishResponse | null;
  onPublishModerationBatch?: () => void;
  onExportMarkBook?: (format: MarkBookExportFormat) => void;
  exportingFormat?: MarkBookExportFormat | null;
  exportError?: string | null;
}

/** Presentational mark book screen; state and fetching live in `MarkBook`. */
export function MarkBookView({
  filename,
  previewing,
  previewError,
  preview,
  mapping,
  saveMapping,
  confirming,
  confirmError,
  confirmResult,
  gradeLevel,
  gradeOptions,
  grid,
  gridLoading,
  gridError,
  editingCellKey,
  editValue,
  cellError,
  savingCellKey,
  checkError,
  onFileChange,
  onNameColumnChange,
  onIdColumnChange,
  onToggleMarkColumn,
  onSaveMappingChange,
  onConfirm,
  onGradeLevelChange,
  onStartCellEdit,
  onEditValueChange,
  onSaveCellEdit,
  onCancelCellEdit,
  onDismissCheck,
  moderationAssessmentIds = [],
  onToggleModerationAssessment,
  onSendForModeration,
  creatingBatch = false,
  createBatchError = null,
  createdBatch = null,
  moderationBatches = [],
  moderationBatchesLoading = false,
  moderationBatchesError = null,
  onOpenModerationBatch,
  moderationDetail = null,
  moderationDetailLoading = false,
  moderationDetailError = null,
  adjustingAnswerId = null,
  adjustValue = "",
  onStartAdjust,
  onAdjustValueChange,
  onSubmitAdjust,
  onCancelAdjust,
  onConfirmReview,
  reviewingAnswerId = null,
  reviewErrors = {},
  publishingBatch = false,
  publishBatchError = null,
  publishResult = null,
  onPublishModerationBatch,
  onExportMarkBook,
  exportingFormat = null,
  exportError = null,
}: MarkBookViewProps) {
  const headers = preview?.headers ?? [];
  const unmatched = unmatchedNames(confirmResult);
  const assessments = grid?.assessments ?? [];

  return (
    <div className="page">
      <PageHeader
        title="My Mark Book"
        subtitle="Upload your spreadsheet once — marks are checked here before anything is published."
      />

      <section className="card" aria-label="Upload your mark book file">
        <h2>1. Upload your file</h2>
        <p className="muted">
          Your file stays yours — nothing is published from upload alone.
        </p>
        <label htmlFor="markbook-file">
          Spreadsheet (.xlsx or .csv)
          <input
            id="markbook-file"
            type="file"
            accept=".xlsx,.csv"
            onChange={(event) =>
              onFileChange(event.target.files?.[0] ?? null)
            }
          />
        </label>
        {filename ? <p>Selected file: {filename}</p> : null}
        {previewing ? <p role="status">Reading your file…</p> : null}
        {previewError ? (
          <p className="refusal" role="alert">
            {previewError}
          </p>
        ) : null}
      </section>

      {preview ? (
        <section className="card" aria-label="Check the columns">
          <h2>2. Check the columns</h2>
          {preview.mapping_applied ? (
            <p role="status">
              We remembered your layout from last time — check it still fits.
            </p>
          ) : null}
          <p className="muted">
            We matched your columns like this. Change anything that looks
            wrong, then import.
          </p>

          <div className="form-row">
            <label htmlFor="markbook-name-column">
              Name column
              <select
                id="markbook-name-column"
                value={mapping.name_column ?? ""}
                onChange={(event) =>
                  onNameColumnChange(
                    event.target.value === "" ? null : Number(event.target.value),
                  )
                }
              >
                <option value="">Choose the name column</option>
                {headers.map((header, index) => (
                  <option key={index} value={index}>
                    {header || `Column ${index + 1}`}
                  </option>
                ))}
              </select>
            </label>
            <label htmlFor="markbook-id-column">
              ID column (optional)
              <select
                id="markbook-id-column"
                value={mapping.id_column ?? ""}
                onChange={(event) =>
                  onIdColumnChange(
                    event.target.value === "" ? null : Number(event.target.value),
                  )
                }
              >
                <option value="">No ID column</option>
                {headers.map((header, index) => (
                  <option key={index} value={index}>
                    {header || `Column ${index + 1}`}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <fieldset>
            <legend>Mark columns</legend>
            {headers.map((header, index) => (
              <label
                key={index}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  gap: "0.5rem",
                }}
              >
                <input
                  type="checkbox"
                  data-testid={`markbook-mark-column-${index}`}
                  checked={mapping.mark_column_ids.includes(index)}
                  onChange={(event) =>
                    onToggleMarkColumn(index, event.target.checked)
                  }
                  style={{ minWidth: 0 }}
                />
                {header || `Column ${index + 1}`}
              </label>
            ))}
          </fieldset>

          <label
            style={{
              flexDirection: "row",
              alignItems: "center",
              gap: "0.5rem",
            }}
          >
            <input
              type="checkbox"
              data-testid="markbook-save-mapping"
              checked={saveMapping}
              onChange={(event) => onSaveMappingChange(event.target.checked)}
              style={{ minWidth: 0 }}
            />
            Remember this layout for next time
          </label>

          {preview.errors?.length ? (
            <div className="refusal" role="alert">
              <strong>Some rows need a look</strong>
              <ul>
                {preview.errors.map((entry, index) => (
                  <li key={index}>
                    Row {entry.row_index}: {entry.message}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {(preview.rows ?? []).length === 0 ? (
            <EmptyState
              title="No student rows in this file"
              detail="We could not find student rows to import. Check that the first row in your file is the column heading row, then try again."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <caption>
                  First {Math.min(15, (preview.rows ?? []).length)} rows of
                  your file
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Student</th>
                    <th scope="col">Student ID</th>
                    {mapping.mark_column_ids.map((column) => (
                      <th key={column} scope="col">
                        {headers[column] || `Column ${column + 1}`}
                      </th>
                    ))}
                    {confirmResult ? <th scope="col">Match</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {(preview.rows ?? []).slice(0, 15).map((row) => {
                    const studentId = previewRowStudentId(row, mapping);
                    const hint = previewRowHint(row, mapping, confirmResult);
                    return (
                      <tr key={row.row_index}>
                        <td>{previewRowName(row, mapping)}</td>
                        <td>{studentId == null ? "—" : String(studentId)}</td>
                        {mapping.mark_column_ids.map((column) => (
                          <td key={column}>
                            {row.marks?.[String(column)] ?? "—"}
                          </td>
                        ))}
                        {confirmResult ? <td>{hint ?? "—"}</td> : null}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div>
            <button
              type="button"
              className="btn btn-primary"
              data-testid="markbook-confirm"
              disabled={!canConfirm(mapping) || confirming}
              onClick={onConfirm}
            >
              {confirming ? "Importing…" : "Import these marks"}
            </button>{" "}
            {!canConfirm(mapping) ? (
              <span className="muted">Choose the name column to import.</span>
            ) : null}
          </div>

          {confirmError ? (
            <p className="refusal" role="alert">
              {confirmError}
            </p>
          ) : null}

          {confirmResult ? (
            <div>
              <p className="refusal" role="status">
                <strong>{importSummaryText(confirmResult)}</strong>
              </p>
              {confirmResult.mapping_saved ? (
                <p>Your layout was remembered for next time.</p>
              ) : null}
              {(confirmResult.skipped ?? []).length > 0 ? (
                <div>
                  <strong>Skipped</strong>
                  <ul>
                    {(confirmResult.skipped ?? []).map((entry, index) => (
                      <li key={index}>
                        {entry.student_name} — {entry.reason}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {unmatched.length > 0 ? (
                <div>
                  <strong>Not matched in the school list</strong>
                  <ul>
                    {unmatched.map((name) => (
                      <li key={name}>{name}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {(confirmResult.skipped ?? []).length === 0 &&
              unmatched.length === 0 ? (
                <p className="muted">All rows matched.</p>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="card" aria-label="Your mark book grid">
        <h2>3. Your marks</h2>
        <label htmlFor="markbook-grade-level">
          Grade level
          <select
            id="markbook-grade-level"
            value={gradeLevel}
            onChange={(event) => onGradeLevelChange(event.target.value)}
          >
            <option value="">Choose a grade level</option>
            {gradeOptions.map((token) => (
              <option key={token} value={token}>
                {gradeLevelLabel(token)}
              </option>
            ))}
          </select>
        </label>

        <div>
          <div className="form-row" aria-label="Export your marks">
            <button
              type="button"
              className="btn btn-ghost"
              data-testid="markbook-export-csv"
              disabled={!gradeLevel || exportingFormat != null}
              onClick={() => onExportMarkBook?.("csv")}
            >
              {exportingFormat === "csv" ? "Preparing…" : "Download CSV"}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              data-testid="markbook-export-xlsx"
              disabled={!gradeLevel || exportingFormat != null}
              onClick={() => onExportMarkBook?.("xlsx")}
            >
              {exportingFormat === "xlsx"
                ? "Preparing…"
                : "Download Excel (.xlsx)"}
            </button>
            {!gradeLevel ? (
              <span className="muted">Choose a grade level to export.</span>
            ) : null}
          </div>
          {exportError ? (
            <p className="refusal" role="alert">
              {exportError}
            </p>
          ) : null}
        </div>

        {gridLoading ? <Loading label="Loading your marks…" /> : null}
        {gridError ? (
          <p className="refusal" role="alert">
            {gridError}
          </p>
        ) : null}

        {grid && (grid.checks ?? []).length > 0 ? (
          <div>
            <h3>Please check these</h3>
            <ul>
              {(grid.checks ?? []).map((check) => (
                <li key={checkKey(check)}>
                  <span>{check.message}</span>{" "}
                  <button
                    type="button"
                    className="btn btn-ghost"
                    data-testid={`markbook-dismiss-${checkKey(check)}`}
                    onClick={() => onDismissCheck(check)}
                  >
                    Don&apos;t show this again
                  </button>
                </li>
              ))}
            </ul>
            {checkError ? (
              <p className="refusal" role="alert">
                {checkError}
              </p>
            ) : null}
          </div>
        ) : null}

        {!grid && !gridLoading && !gridError ? (
          <EmptyState
            title="No grade level chosen yet"
            detail="Choose your grade level above to see your marks. You can also import a file first — then choose the grade to check the grid."
          />
        ) : null}

        {grid && (grid.students ?? []).length === 0 ? (
          <EmptyState
            title="No marks yet for this grade level"
            detail="Import a file above, or ask the front office if your class list looks wrong. Nothing is published from here."
          />
        ) : null}

        {grid && assessments.length > 0 ? (
          <div>
            <h3>Send for moderation</h3>
            <p className="muted">
              Pick the assessments to check. A second teacher reviews a
              sample — flagged rows, a random check, and the highest and
              lowest marks — before publish unlocks.
            </p>
            <fieldset>
              <legend>Assessments for moderation</legend>
              {assessments.map((assessment) => (
                <label
                  key={assessment.assessment_id}
                  style={{
                    flexDirection: "row",
                    alignItems: "center",
                    gap: "0.5rem",
                  }}
                >
                  <input
                    type="checkbox"
                    data-testid={`markbook-moderation-assessment-${assessment.assessment_id}`}
                    checked={moderationAssessmentIds.includes(
                      assessment.assessment_id,
                    )}
                    onChange={(event) =>
                      onToggleModerationAssessment?.(
                        assessment.assessment_id,
                        event.target.checked,
                      )
                    }
                    style={{ minWidth: 0 }}
                  />
                  {assessment.title}
                </label>
              ))}
            </fieldset>
            <div>
              <button
                type="button"
                className="btn btn-primary"
                data-testid="markbook-create-batch"
                disabled={
                  !gradeLevel ||
                  moderationAssessmentIds.length === 0 ||
                  creatingBatch
                }
                onClick={() => onSendForModeration?.()}
              >
                {creatingBatch ? "Sending…" : "Send for moderation"}
              </button>{" "}
              {moderationAssessmentIds.length === 0 ? (
                <span className="muted">
                  Choose at least one assessment to send a sample for
                  moderation.
                </span>
              ) : null}
            </div>
            {createBatchError ? (
              <p className="refusal" role="alert">
                {createBatchError}
              </p>
            ) : null}
            {createdBatch ? (
              <p role="status">
                Moderation batch created — {createdBatch.sample_size} sampled
                from {createdBatch.total_submissions} submissions. Status:{" "}
                {createdBatch.status}.
              </p>
            ) : null}
          </div>
        ) : null}

        {grid && (grid.students ?? []).length > 0 ? (
          <>
            <div className="table-wrap">
              <table>
                <caption>
                  Marks for{" "}
                  {gradeLevelLabel(
                    String(grid.grade_level ?? gradeLevel ?? ""),
                  )}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Student</th>
                    {assessments.map((assessment) => (
                      <th key={assessment.assessment_id} scope="col">
                        {assessment.title}
                        {assessment.max_marks != null
                          ? ` / ${assessment.max_marks}`
                          : ""}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(grid.students ?? []).map((student) => (
                    <tr key={student.student_id}>
                      <th scope="row">{student.name}</th>
                      {assessments.map((assessment) => {
                        const cell = student.cells?.[
                          String(assessment.assessment_id)
                        ];
                        const key = cellKey(
                          student.student_id,
                          assessment.assessment_id,
                        );
                        if (!cell) {
                          return <td key={assessment.assessment_id}>—</td>;
                        }
                        if (editingCellKey === key) {
                          return (
                            <td key={assessment.assessment_id}>
                              <input
                                type="number"
                                inputMode="decimal"
                                data-testid={`markbook-cell-input-${key}`}
                                aria-label={`Mark for ${student.name} — ${assessment.title}`}
                                value={editValue}
                                disabled={savingCellKey === key}
                                onChange={(event) =>
                                  onEditValueChange(event.target.value)
                                }
                                onBlur={() =>
                                  onSaveCellEdit(
                                    student.student_id,
                                    assessment.assessment_id,
                                    cell,
                                  )
                                }
                                onKeyDown={(event) => {
                                  if (event.key === "Enter") {
                                    onSaveCellEdit(
                                      student.student_id,
                                      assessment.assessment_id,
                                      cell,
                                    );
                                  } else if (event.key === "Escape") {
                                    onCancelCellEdit();
                                  }
                                }}
                                style={{ minWidth: 0, width: "5rem" }}
                              />
                            </td>
                          );
                        }
                        if (isCellPublished(cell)) {
                          return (
                            <td key={assessment.assessment_id}>
                              <span className="muted">
                                🔒 {formatCellScore(cell.score)} · Published
                              </span>
                            </td>
                          );
                        }
                        if (cellEditable(cell)) {
                          return (
                            <td key={assessment.assessment_id}>
                              <button
                                type="button"
                                className="btn btn-ghost"
                                data-testid={`markbook-cell-${key}`}
                                onClick={() =>
                                  onStartCellEdit(
                                    student.student_id,
                                    assessment.assessment_id,
                                    cell,
                                  )
                                }
                                aria-label={`Edit mark for ${student.name}, ${assessment.title}: currently ${formatCellScore(cell.score) || "empty"}`}
                                style={{ minHeight: 44, minWidth: 44 }}
                              >
                                {formatCellScore(cell.score) || "—"}
                              </button>
                            </td>
                          );
                        }
                        return (
                          <td key={assessment.assessment_id}>
                            <span className="muted">
                              {formatCellScore(cell.score) || "—"}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {cellError ? (
              <p className="refusal" role="alert">
                {cellError}
              </p>
            ) : null}
          </>
        ) : null}
      </section>

      <section className="card" aria-label="Moderation">
        <h2>4. Moderation — a second teacher checks the sample</h2>
        {!gradeLevel ? (
          <EmptyState
            title="Choose a grade level first"
            detail="Moderation batches are listed for the grade level chosen in section 3. Pick a grade, then open a batch to review its sample."
          />
        ) : null}
        {gradeLevel && moderationBatchesLoading ? (
          <Loading label="Loading moderation batches…" />
        ) : null}
        {moderationBatchesError ? (
          <p className="refusal" role="alert">
            {moderationBatchesError}
          </p>
        ) : null}
        {gradeLevel &&
        !moderationBatchesLoading &&
        !moderationBatchesError &&
        moderationBatches.length === 0 ? (
          <p className="muted">
            No moderation batches yet for {gradeLevelLabel(gradeLevel)}. Send
            assessments for moderation above to start a sample review.
          </p>
        ) : null}

        {moderationBatches.length > 0 ? (
          <div className="table-wrap">
            <table>
              <caption>
                Moderation batches for {gradeLevelLabel(gradeLevel)}
              </caption>
              <thead>
                <tr>
                  <th scope="col">Batch</th>
                  <th scope="col">Status</th>
                  <th scope="col">Created by</th>
                  <th scope="col">Progress</th>
                  <th scope="col">Created</th>
                  <th scope="col">
                    <span className="muted">Open</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {moderationBatches.map((batch) => (
                  <tr key={batch.batch_id}>
                    <td>{batch.batch_id}</td>
                    <td>{batch.status}</td>
                    <td>{batch.created_by ?? "—"}</td>
                    <td>
                      {batch.reviewed_count} of {batch.sample_size} reviewed
                    </td>
                    <td>{batch.created_at ?? "—"}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        data-testid={`markbook-open-batch-${batch.batch_id}`}
                        onClick={() => onOpenModerationBatch?.(batch.batch_id)}
                      >
                        Open
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        {moderationDetailLoading ? (
          <Loading label="Loading the sample…" />
        ) : null}
        {moderationDetailError ? (
          <p className="refusal" role="alert">
            {moderationDetailError}
          </p>
        ) : null}

        {moderationDetail ? (
          <div>
            <h3>Batch {moderationDetail.batch_id}</h3>
            <p>
              Status: {moderationDetail.status}.{" "}
              {moderationProgressText(
                moderationReviewedCount(moderationDetail),
                moderationSampleSize(moderationDetail),
              )}
            </p>
            <div className="table-wrap">
              <table>
                <caption>Sample for batch {moderationDetail.batch_id}</caption>
                <thead>
                  <tr>
                    <th scope="col">Student</th>
                    <th scope="col">Assessment</th>
                    <th scope="col">Score</th>
                    <th scope="col">Reason</th>
                    <th scope="col">Review</th>
                  </tr>
                </thead>
                <tbody>
                  {(moderationDetail.items ?? []).map((item) => {
                    const reviewed = Boolean(item.decision);
                    const reviewError = reviewErrors[item.answer_id];
                    const isAdjusting = adjustingAnswerId === item.answer_id;
                    const isReviewing = reviewingAnswerId === item.answer_id;
                    return (
                      <tr key={item.answer_id}>
                        <td>{moderationStudentLabel(item, grid)}</td>
                        <td>{moderationAssessmentLabel(item, grid)}</td>
                        <td>{formatCellScore(item.score)}</td>
                        <td>
                          <span
                            className={moderationReasonClass(item.reason)}
                          >
                            {moderationReasonLabel(item.reason)}
                          </span>
                        </td>
                        <td>
                          {reviewed ? (
                            <span>
                              <strong>
                                {item.decision === "adjust"
                                  ? "Adjusted"
                                  : item.decision === "confirm"
                                    ? "Confirmed"
                                    : item.decision}
                              </strong>
                              {item.reviewer_id
                                ? ` by ${item.reviewer_id}`
                                : ""}
                              {item.decision === "adjust" &&
                              item.adjusted_score != null
                                ? ` · adjusted to ${formatCellScore(item.adjusted_score)}`
                                : ""}
                              {item.reviewed_at ? ` · ${item.reviewed_at}` : ""}
                              {item.review_note ? (
                                <span className="muted">
                                  {" "}
                                  {item.review_note}
                                </span>
                              ) : null}
                            </span>
                          ) : isAdjusting ? (
                            <span>
                              <input
                                type="number"
                                inputMode="decimal"
                                data-testid={`markbook-adjust-input-${item.answer_id}`}
                                aria-label={`Adjusted mark for ${moderationStudentLabel(item, grid)}`}
                                value={adjustValue}
                                disabled={isReviewing}
                                onChange={(event) =>
                                  onAdjustValueChange?.(event.target.value)
                                }
                                style={{ minWidth: 0, width: "5rem" }}
                              />{" "}
                              <button
                                type="button"
                                className="btn btn-primary"
                                data-testid={`markbook-review-adjust-${item.answer_id}`}
                                disabled={
                                  isReviewing || parseCellScore(adjustValue) == null
                                }
                                onClick={() => onSubmitAdjust?.(item)}
                              >
                                Confirm adjusted score
                              </button>{" "}
                              <button
                                type="button"
                                className="btn btn-ghost"
                                data-testid={`markbook-adjust-cancel-${item.answer_id}`}
                                disabled={isReviewing}
                                onClick={() => onCancelAdjust?.()}
                              >
                                Cancel
                              </button>
                            </span>
                          ) : (
                            <span>
                              <button
                                type="button"
                                className="btn btn-primary"
                                data-testid={`markbook-review-confirm-${item.answer_id}`}
                                disabled={isReviewing}
                                onClick={() => onConfirmReview?.(item)}
                              >
                                Confirm
                              </button>{" "}
                              <button
                                type="button"
                                className="btn btn-ghost"
                                data-testid={`markbook-review-adjust-toggle-${item.answer_id}`}
                                disabled={isReviewing}
                                onClick={() => onStartAdjust?.(item)}
                              >
                                Adjust
                              </button>
                            </span>
                          )}
                          {reviewError ? (
                            <p className="refusal" role="alert">
                              {reviewError}
                            </p>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <p role="status">
              {moderationProgressText(
                moderationReviewedCount(moderationDetail),
                moderationSampleSize(moderationDetail),
              )}
            </p>
            <div>
              <button
                type="button"
                className="btn btn-primary"
                data-testid="markbook-publish-batch"
                disabled={
                  !moderationIsComplete(moderationDetail) ||
                  publishingBatch ||
                  moderationDetail.status === "PUBLISH_REQUESTED"
                }
                onClick={() => onPublishModerationBatch?.()}
              >
                {publishingBatch ? "Requesting publish…" : "Request publish"}
              </button>{" "}
              {!moderationIsComplete(moderationDetail) ? (
                <span className="muted">
                  Waiting for the sample review to finish.
                </span>
              ) : null}
            </div>
            {publishBatchError ? (
              <p className="refusal" role="alert">
                {publishBatchError}
              </p>
            ) : null}
            {publishResult ? (
              <div>
                <p role="status">
                  Publish requested for {publishResult.count} marks — a
                  checker still has to approve and execute it.
                </p>
                <p>
                  Approve the batch in{" "}
                  <Link className="btn btn-ghost" to="/approvals">
                    Approvals
                  </Link>
                  .
                </p>
              </div>
            ) : null}
          </div>
        ) : null}
      </section>
    </div>
  );
}

function errorText(caught: unknown, fallback: string): string {
  return caught instanceof Error && caught.message ? caught.message : fallback;
}

export function MarkBook() {
  const [filename, setFilename] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [preview, setPreview] = useState<MarkBookPreviewResponse | null>(null);
  const [mapping, setMapping] = useState<MarkBookMapping>({
    name_column: null,
    id_column: null,
    mark_column_ids: [],
  });
  const [saveMapping, setSaveMapping] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [confirmResult, setConfirmResult] =
    useState<MarkBookConfirmResponse | null>(null);
  const [gradeLevel, setGradeLevel] = useState("");
  const [grid, setGrid] = useState<MarkBookGridResponse | null>(null);
  const [gridLoading, setGridLoading] = useState(false);
  const [gridError, setGridError] = useState<string | null>(null);
  const [editingCellKey, setEditingCellKey] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const [cellError, setCellError] = useState<string | null>(null);
  const [savingCellKey, setSavingCellKey] = useState<string | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [moderationAssessmentIds, setModerationAssessmentIds] = useState<
    number[]
  >([]);
  const [creatingBatch, setCreatingBatch] = useState(false);
  const [createBatchError, setCreateBatchError] = useState<string | null>(null);
  const [createdBatch, setCreatedBatch] =
    useState<MarkBookModerationCreateResponse | null>(null);
  const [moderationBatches, setModerationBatches] = useState<
    MarkBookModerationBatch[]
  >([]);
  const [moderationBatchesLoading, setModerationBatchesLoading] =
    useState(false);
  const [moderationBatchesError, setModerationBatchesError] = useState<
    string | null
  >(null);
  const [openModerationBatchId, setOpenModerationBatchId] = useState<
    string | null
  >(null);
  const [moderationDetail, setModerationDetail] =
    useState<MarkBookModerationDetailResponse | null>(null);
  const [moderationDetailLoading, setModerationDetailLoading] = useState(false);
  const [moderationDetailError, setModerationDetailError] = useState<
    string | null
  >(null);
  const [adjustingAnswerId, setAdjustingAnswerId] = useState<number | null>(null);
  const [adjustValue, setAdjustValue] = useState("");
  const [reviewingAnswerId, setReviewingAnswerId] = useState<number | null>(null);
  const [reviewErrors, setReviewErrors] = useState<Record<number, string>>({});
  const [publishingBatch, setPublishingBatch] = useState(false);
  const [publishBatchError, setPublishBatchError] = useState<string | null>(null);
  const [publishResult, setPublishResult] =
    useState<MarkBookModerationPublishResponse | null>(null);
  const [exportingFormat, setExportingFormat] =
    useState<MarkBookExportFormat | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const editInFlight = useRef<string | null>(null);

  async function loadGrid(token?: string, reportError = true) {
    setGridLoading(true);
    setGridError(null);
    try {
      const response = await api.getMarkBookGrid(token || undefined);
      setGrid(response);
      if (response.grade_level != null && response.grade_level !== "") {
        setGradeLevel(String(response.grade_level));
      }
      setEditingCellKey(null);
      setCellError(null);
    } catch (caught) {
      // The token-less discovery load is quiet: a backend that requires
      // grade_level just leaves the choose-a-grade empty state up, and
      // choosing a grade surfaces any real error then.
      if (reportError) {
        setGridError(
          `We couldn't load your marks grid. ${errorText(caught, "Choose your grade level and try again.")} If it keeps failing, ask the front office.`,
        );
      }
    } finally {
      setGridLoading(false);
    }
  }

  useEffect(() => {
    void loadGrid(undefined, false);
    // Mount-only: ask for the teacher's assigned grade, then let the
    // grade-level select drive later loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function loadModerationBatches(token?: string) {
    const grade = token ?? gradeLevel;
    if (!grade) {
      setModerationBatches([]);
      return;
    }
    setModerationBatchesLoading(true);
    setModerationBatchesError(null);
    try {
      const response = await api.listMarkBookModerationBatches(grade);
      setModerationBatches(response.batches ?? []);
    } catch (caught) {
      setModerationBatchesError(
        `We couldn't load moderation batches. ${errorText(caught, "Choose your grade level and try again.")} If it keeps failing, ask the front office.`,
      );
    } finally {
      setModerationBatchesLoading(false);
    }
  }

  // Batches belong to the chosen grade: reset the open batch and reload.
  useEffect(() => {
    setOpenModerationBatchId(null);
    setModerationDetail(null);
    setModerationDetailError(null);
    setPublishResult(null);
    setPublishBatchError(null);
    setCreatedBatch(null);
    setCreateBatchError(null);
    setReviewErrors({});
    setAdjustingAnswerId(null);
    setAdjustValue("");
    if (!gradeLevel) {
      setModerationBatches([]);
      return;
    }
    void loadModerationBatches(gradeLevel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gradeLevel]);

  async function handleOpenModerationBatch(batchId: string) {
    setOpenModerationBatchId(batchId);
    setModerationDetail(null);
    setModerationDetailError(null);
    setPublishResult(null);
    setPublishBatchError(null);
    setReviewErrors({});
    setAdjustingAnswerId(null);
    setAdjustValue("");
    setModerationDetailLoading(true);
    try {
      const detail = await api.getMarkBookModerationBatch(batchId);
      setModerationDetail(detail);
    } catch (caught) {
      setModerationDetailError(
        `We couldn't open that moderation batch. ${errorText(caught, "Try opening it again.")}`,
      );
    } finally {
      setModerationDetailLoading(false);
    }
  }

  async function handleSendForModeration() {
    if (!gradeLevel || moderationAssessmentIds.length === 0 || creatingBatch) {
      return;
    }
    setCreatingBatch(true);
    setCreateBatchError(null);
    setCreatedBatch(null);
    try {
      const result = await api.createMarkBookModerationBatch(
        buildCreateBatchPayload(gradeLevel, moderationAssessmentIds),
      );
      setCreatedBatch(result);
      await loadModerationBatches(gradeLevel);
      if (result.batch_id) {
        await handleOpenModerationBatch(String(result.batch_id));
      }
    } catch (caught) {
      setCreateBatchError(
        `That sample was not sent for moderation. ${errorText(caught, "Try again.")} Nothing was published.`,
      );
    } finally {
      setCreatingBatch(false);
    }
  }

  function clearReviewError(answerId: number) {
    setReviewErrors((previous) => {
      if (!(answerId in previous)) return previous;
      const next = { ...previous };
      delete next[answerId];
      return next;
    });
  }

  async function submitModerationReview(
    item: MarkBookModerationItem,
    payload: MarkBookModerationReviewRequest,
  ) {
    if (!openModerationBatchId || reviewingAnswerId != null) return;
    setReviewingAnswerId(item.answer_id);
    clearReviewError(item.answer_id);
    try {
      const result = await api.reviewMarkBookModerationItem(
        openModerationBatchId,
        payload,
      );
      setAdjustingAnswerId(null);
      setAdjustValue("");
      try {
        const fresh = await api.getMarkBookModerationBatch(openModerationBatchId);
        setModerationDetail(fresh);
      } catch (caught) {
        if (result.item) {
          setModerationDetail((previous) => applyModerationReview(previous, result));
        } else {
          setModerationDetailError(
            `Your review was saved, but we couldn't refresh the sample. ${errorText(caught, "Reopen the batch to see the updated progress.")}`,
          );
        }
      }
      await loadModerationBatches(gradeLevel);
    } catch (caught) {
      // Maker-refusal and other typed errors arrive as plain English from
      // the server; show them on the row so the reviewer sees what to do.
      setReviewErrors((previous) => ({
        ...previous,
        [item.answer_id]: errorText(caught, "That review was not saved. Try again."),
      }));
    } finally {
      setReviewingAnswerId(null);
    }
  }

  function handleStartAdjust(item: MarkBookModerationItem) {
    setAdjustingAnswerId(item.answer_id);
    setAdjustValue(formatCellScore(item.score));
    clearReviewError(item.answer_id);
  }

  function handleSubmitAdjust(item: MarkBookModerationItem) {
    const score = parseCellScore(adjustValue);
    if (score == null) return;
    void submitModerationReview(
      item,
      buildModerationReviewPayload(item.answer_id, "adjust", score),
    );
  }

  async function handlePublishModerationBatch() {
    if (
      !openModerationBatchId ||
      publishingBatch ||
      !moderationDetail ||
      !moderationIsComplete(moderationDetail)
    ) {
      return;
    }
    setPublishingBatch(true);
    setPublishBatchError(null);
    try {
      const result = await api.requestMarkBookModerationPublish(
        openModerationBatchId,
      );
      setPublishResult(result);
      setModerationDetail((previous) =>
        previous
          ? { ...previous, status: result.status ?? "PUBLISH_REQUESTED" }
          : previous,
      );
      await loadModerationBatches(gradeLevel);
    } catch (caught) {
      setPublishBatchError(
        `Publish was not requested. ${errorText(caught, "Try again once every sampled row is reviewed.")}`,
      );
    } finally {
      setPublishingBatch(false);
    }
  }

  async function handleExportMarkBook(format: MarkBookExportFormat) {
    if (!gradeLevel || exportingFormat != null) return;
    setExportingFormat(format);
    setExportError(null);
    try {
      await api.downloadMarkBookExport(gradeLevel, format);
    } catch (caught) {
      setExportError(
        `That export didn't download. ${errorText(caught, "Choose your grade level and try again.")}`,
      );
    } finally {
      setExportingFormat(null);
    }
  }

  async function handleFile(file: File | null) {
    if (!file) return;
    setFilename(file.name);
    setPreviewError(null);
    setPreview(null);
    setConfirmResult(null);
    setConfirmError(null);
    if (!/\.(xlsx|csv)$/i.test(file.name)) {
      setPreviewError(
        "Choose an Excel (.xlsx) or CSV file — that file type can't be read here.",
      );
      return;
    }
    setPreviewing(true);
    try {
      const fileBase64 = await readFileAsBase64(file);
      const response = await api.previewMarkBook({
        filename: file.name,
        file_base64: fileBase64,
      });
      setPreview(response);
      setMapping(initialMapping(response));
      setSaveMapping(true);
    } catch (caught) {
      setPreviewError(
        `We couldn't read "${file.name}". ${errorText(caught, "The file could not be read.")} Try a single-sheet .xlsx with values only, or a CSV file.`,
      );
    } finally {
      setPreviewing(false);
    }
  }

  async function handleConfirm() {
    if (!preview || !canConfirm(mapping) || confirming) return;
    setConfirming(true);
    setConfirmError(null);
    setConfirmResult(null);
    try {
      const result = await api.confirmMarkBook(
        buildConfirmPayload(preview, mapping, saveMapping),
      );
      setConfirmResult(result);
      await loadGrid(gradeLevel || undefined, Boolean(gradeLevel));
    } catch (caught) {
      setConfirmError(
        `These marks were not imported. ${errorText(caught, "Try again.")} Nothing was published.`,
      );
    } finally {
      setConfirming(false);
    }
  }

  function handleGradeLevelChange(token: string) {
    setGradeLevel(token);
    setEditingCellKey(null);
    setCellError(null);
    setCheckError(null);
    setModerationAssessmentIds([]);
    setExportError(null);
    if (!token) {
      setGrid(null);
      setGridError(null);
      return;
    }
    void loadGrid(token);
  }

  function handleStartCellEdit(
    studentId: number,
    assessmentId: number,
    cell: MarkBookCell,
  ) {
    if (!cellEditable(cell)) return;
    setEditingCellKey(cellKey(studentId, assessmentId));
    setEditValue(formatCellScore(cell.score));
    setCellError(null);
  }

  async function handleSaveCellEdit(
    studentId: number,
    assessmentId: number,
    cell: MarkBookCell,
  ) {
    const key = cellKey(studentId, assessmentId);
    if (editInFlight.current === key) return;
    editInFlight.current = key;
    setEditingCellKey(null);
    try {
      if (editValue.trim() === "") return;
      const score = parseCellScore(editValue);
      if (score == null) {
        setCellError("Enter a number for that mark, or tap the cell again to leave it as it is.");
        return;
      }
      if (cell.submission_id == null || cell.answer_id == null) return;
      if (formatCellScore(cell.score) === String(score)) return;
      setSavingCellKey(key);
      setCellError(null);
      await api.editMarkBookCell({
        submission_id: cell.submission_id,
        answer_id: cell.answer_id,
        score,
      });
      setGrid((previous) =>
        previous
          ? applyCellEdit(previous, cell.submission_id as number, cell.answer_id as number, score)
          : previous,
      );
    } catch (caught) {
      setCellError(
        `That mark was not saved. ${errorText(caught, "Try again.")} Published marks cannot be changed here.`,
      );
    } finally {
      editInFlight.current = null;
      setSavingCellKey(null);
    }
  }

  async function handleDismissCheck(check: MarkBookCheck) {
    setCheckError(null);
    try {
      await api.dismissMarkBookCheck({
        code: check.code,
        student_id: check.student_id,
        assessment_id: check.assessment_id,
      });
      setGrid((previous) =>
        previous
          ? { ...previous, checks: removeCheck(previous.checks ?? [], check) }
          : previous,
      );
    } catch (caught) {
      setCheckError(
        `That check is still showing. ${errorText(caught, "Try again.")}`,
      );
    }
  }

  return (
    <MarkBookView
      filename={filename}
      previewing={previewing}
      previewError={previewError}
      preview={preview}
      mapping={mapping}
      saveMapping={saveMapping}
      confirming={confirming}
      confirmError={confirmError}
      confirmResult={confirmResult}
      gradeLevel={gradeLevel}
      gradeOptions={gradeLevelOptions(grid)}
      grid={grid}
      gridLoading={gridLoading}
      gridError={gridError}
      editingCellKey={editingCellKey}
      editValue={editValue}
      cellError={cellError}
      savingCellKey={savingCellKey}
      checkError={checkError}
      onFileChange={(file) => void handleFile(file)}
      onNameColumnChange={(column) =>
        setMapping((previous) => ({ ...previous, name_column: column }))
      }
      onIdColumnChange={(column) =>
        setMapping((previous) => ({ ...previous, id_column: column }))
      }
      onToggleMarkColumn={(column, checked) =>
        setMapping((previous) => ({
          ...previous,
          mark_column_ids: toggleMarkColumn(
            previous.mark_column_ids,
            column,
            checked,
          ),
        }))
      }
      onSaveMappingChange={setSaveMapping}
      onConfirm={() => void handleConfirm()}
      onGradeLevelChange={handleGradeLevelChange}
      onStartCellEdit={handleStartCellEdit}
      onEditValueChange={setEditValue}
      onSaveCellEdit={(studentId, assessmentId, cell) =>
        void handleSaveCellEdit(studentId, assessmentId, cell)
      }
      onCancelCellEdit={() => {
        setEditingCellKey(null);
        setCellError(null);
      }}
      onDismissCheck={(check) => void handleDismissCheck(check)}
      moderationAssessmentIds={moderationAssessmentIds}
      onToggleModerationAssessment={(assessmentId, checked) =>
        setModerationAssessmentIds((previous) =>
          toggleAssessmentSelection(previous, assessmentId, checked),
        )
      }
      onSendForModeration={() => void handleSendForModeration()}
      creatingBatch={creatingBatch}
      createBatchError={createBatchError}
      createdBatch={createdBatch}
      moderationBatches={moderationBatches}
      moderationBatchesLoading={moderationBatchesLoading}
      moderationBatchesError={moderationBatchesError}
      onOpenModerationBatch={(batchId) => void handleOpenModerationBatch(batchId)}
      moderationDetail={moderationDetail}
      moderationDetailLoading={moderationDetailLoading}
      moderationDetailError={moderationDetailError}
      adjustingAnswerId={adjustingAnswerId}
      adjustValue={adjustValue}
      onStartAdjust={handleStartAdjust}
      onAdjustValueChange={setAdjustValue}
      onSubmitAdjust={handleSubmitAdjust}
      onCancelAdjust={() => {
        setAdjustingAnswerId(null);
        setAdjustValue("");
      }}
      onConfirmReview={(item) =>
        void submitModerationReview(
          item,
          buildModerationReviewPayload(item.answer_id, "confirm"),
        )
      }
      reviewingAnswerId={reviewingAnswerId}
      reviewErrors={reviewErrors}
      publishingBatch={publishingBatch}
      publishBatchError={publishBatchError}
      publishResult={publishResult}
      onPublishModerationBatch={() => void handlePublishModerationBatch()}
      onExportMarkBook={(format) => void handleExportMarkBook(format)}
      exportingFormat={exportingFormat}
      exportError={exportError}
    />
  );
}
