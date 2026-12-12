import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  api,
  markBookExportFilename,
  type MarkBookConfirmResponse,
  type MarkBookGridResponse,
  type MarkBookMapping,
  type MarkBookModerationBatch,
  type MarkBookModerationDetailResponse,
  type MarkBookModerationItem,
  type MarkBookPreviewResponse,
} from "../api/client";
import {
  applyCellEdit,
  applyModerationReview,
  buildConfirmPayload,
  buildConfirmRows,
  buildCreateBatchPayload,
  buildModerationReviewPayload,
  gradeLevelLabel,
  gradeLevelOptions,
  importSummaryText,
  initialMapping,
  MarkBookView,
  moderationIsComplete,
  moderationProgressText,
  moderationReasonLabel,
  moderationStudentLabel,
  parseCellScore,
  readFileAsBase64,
  removeCheck,
  stripBase64Prefix,
  toggleAssessmentSelection,
  toggleMarkColumn,
  type MarkBookViewProps,
} from "./MarkBook";

// The repo vitest environment is node (no DOM library), so the screen is
// rendered with react-dom/server and the file/mapping/cell transitions are
// asserted through the same pure helpers and mocked fetch the component uses.
function previewData(
  overrides: Partial<MarkBookPreviewResponse> = {},
): MarkBookPreviewResponse {
  return {
    status: "OK",
    filename: "marks.csv",
    headers: ["Student", "ID", "Maths", "English"],
    suggested_mapping: {
      name_column: 0,
      id_column: 1,
      mark_column_ids: [2, 3],
    },
    mapping_applied: false,
    rows: [
      {
        row_index: 0,
        student_name: "Maya Haddad",
        student_id: 11,
        marks: { "2": "90", "3": "85" },
      },
      {
        row_index: 1,
        student_name: "Omar Rizk",
        student_id: 12,
        marks: { "2": "70", "3": "" },
      },
      {
        row_index: 2,
        student_name: "Lina Karim",
        student_id: null,
        marks: { "2": "88", "3": "91" },
      },
    ],
    errors: [],
    ...overrides,
  };
}

function gridData(
  overrides: Partial<MarkBookGridResponse> = {},
): MarkBookGridResponse {
  return {
    status: "OK",
    grade_level: 3,
    assessments: [
      { assessment_id: 10, title: "Maths", max_marks: 100 },
      { assessment_id: 11, title: "English", max_marks: 50 },
    ],
    students: [
      {
        student_id: 11,
        name: "Maya Haddad",
        cells: {
          "10": {
            score: 90,
            status: "graded",
            submission_id: 101,
            answer_id: 1001,
          },
          "11": {
            score: 85,
            status: "published",
            submission_id: 102,
            answer_id: 1002,
          },
        },
      },
      {
        student_id: 12,
        name: "Omar Rizk",
        cells: {
          "10": {
            score: 70,
            status: null,
            submission_id: 103,
            answer_id: 1003,
          },
        },
      },
    ],
    checks: [
      {
        code: "missing_mark",
        message: "Omar Rizk — English column is empty",
        student_id: 12,
        assessment_id: 11,
      },
      {
        code: "outlier",
        message: "Maya Haddad — 112 in a 0–100 column",
        student_id: 11,
        assessment_id: 10,
      },
    ],
    ...overrides,
  };
}

const EMPTY_MAPPING: MarkBookMapping = {
  name_column: null,
  id_column: null,
  mark_column_ids: [],
};

function renderView(props: Partial<MarkBookViewProps> = {}): string {
  const preview = props.preview ?? null;
  return renderToStaticMarkup(
    <MemoryRouter>
      <MarkBookView
      filename={null}
      previewing={false}
      previewError={null}
      preview={preview}
      mapping={
        props.mapping ?? (preview ? initialMapping(preview) : EMPTY_MAPPING)
      }
      saveMapping={true}
      confirming={false}
      confirmError={null}
      confirmResult={null}
      gradeLevel=""
      gradeOptions={gradeLevelOptions(props.grid ?? null)}
      grid={null}
      gridLoading={false}
      gridError={null}
      editingCellKey={null}
      editValue=""
      cellError={null}
      savingCellKey={null}
      checkError={null}
      onFileChange={() => undefined}
      onNameColumnChange={() => undefined}
      onIdColumnChange={() => undefined}
      onToggleMarkColumn={() => undefined}
      onSaveMappingChange={() => undefined}
      onConfirm={() => undefined}
      onGradeLevelChange={() => undefined}
      onStartCellEdit={() => undefined}
      onEditValueChange={() => undefined}
      onSaveCellEdit={() => undefined}
      onCancelCellEdit={() => undefined}
      onDismissCheck={() => undefined}
      {...props}
      />
    </MemoryRouter>,
  );
}

function moderationItems(): MarkBookModerationItem[] {
  return [
    {
      submission_id: 101,
      answer_id: 1001,
      student_id: 11,
      assessment_id: 10,
      score: 90,
      reason: "flagged",
    },
    {
      submission_id: 103,
      answer_id: 1003,
      student_id: 12,
      assessment_id: 11,
      score: 70,
      reason: "random",
    },
    {
      submission_id: 104,
      answer_id: 1004,
      student_id: 999,
      assessment_id: 11,
      score: 50,
      reason: "extreme",
    },
  ];
}

function moderationBatchData(
  overrides: Partial<MarkBookModerationBatch> = {},
): MarkBookModerationBatch {
  return {
    batch_id: "mod_1",
    status: "COLLECTING",
    grade_level: "3",
    created_by: "teacher-1",
    total_submissions: 20,
    sample_size: 5,
    reviewed_count: 2,
    created_at: "2026-12-12T09:00:00Z",
    ...overrides,
  };
}

function moderationDetailData(
  overrides: Partial<MarkBookModerationDetailResponse> = {},
): MarkBookModerationDetailResponse {
  return {
    ...moderationBatchData(),
    sample_size: 3,
    reviewed_count: 0,
    items: moderationItems(),
    ...overrides,
  };
}

function aroundTestId(html: string, testId: string, length = 260): string {
  const index = html.indexOf(`data-testid="${testId}"`);
  return index < 0 ? "" : html.slice(index, index + length);
}

describe("file to base64 preview call", () => {
  it("reads a file as base64 and strips any data-URL prefix", async () => {
    expect(stripBase64Prefix("data:text/csv;base64,aGVsbG8=")).toBe("aGVsbG8=");
    expect(stripBase64Prefix("aGVsbG8=")).toBe("aGVsbG8=");
    await expect(readFileAsBase64(new Blob(["hello"]))).resolves.toBe(
      "aGVsbG8=",
    );
  });

  it("previewMarkBook posts {filename, file_base64} to the preview endpoint", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify(previewData()),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.previewMarkBook({
      filename: "marks.csv",
      file_base64: "aGVsbG8=",
    });
    expect(response.filename).toBe("marks.csv");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/import/preview");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      filename: "marks.csv",
      file_base64: "aGVsbG8=",
    });
  });
});

describe("column mapping from suggested_mapping", () => {
  it("renders name/ID selects and mark checkboxes from the suggestion", () => {
    const html = renderView({ preview: previewData() });
    expect(html).toContain("Name column");
    expect(html).toContain("ID column (optional)");
    expect(html).toContain("Choose the name column");
    expect(html).toContain("No ID column");
    expect(html).toContain("Mark columns");
    expect(html).toContain('data-testid="markbook-mark-column-2"');
    expect(html).toContain('data-testid="markbook-mark-column-3"');
    expect(html).toContain("Maya Haddad");
    expect(html).toContain("First 3 rows of your file");
    expect(html).toContain("Import these marks");
  });

  it("shows the remembered-layout notice when the mapping was applied", () => {
    const html = renderView({
      preview: previewData({ mapping_applied: true }),
    });
    expect(html).toContain(
      "We remembered your layout from last time — check it still fits.",
    );
  });

  it("keeps import disabled until a name column is chosen", () => {
    const html = renderView({
      preview: previewData(),
      mapping: { name_column: null, id_column: 1, mark_column_ids: [2] },
    });
    expect(html).toContain("Choose the name column to import.");
    expect(html).toContain('data-testid="markbook-confirm"');
    expect(html).toContain("disabled");
  });

  it("toggles mark columns without duplicating them", () => {
    expect(toggleMarkColumn([2], 3, true)).toEqual([2, 3]);
    expect(toggleMarkColumn([2, 3], 3, true)).toEqual([2, 3]);
    expect(toggleMarkColumn([2, 3], 3, false)).toEqual([2]);
  });
});

describe("confirm payload", () => {
  it("builds the payload with the chosen mapping, headers and preview rows", () => {
    const payload = buildConfirmPayload(
      previewData(),
      { name_column: 0, id_column: null, mark_column_ids: [3, 2] },
      false,
    );
    expect(payload.filename).toBe("marks.csv");
    expect(payload.headers).toEqual(["Student", "ID", "Maths", "English"]);
    expect(payload.mapping).toEqual({
      name_column: 0,
      id_column: null,
      mark_column_ids: [2, 3],
    });
    expect(payload.save_mapping).toBe(false);
    expect(payload.rows).toEqual([
      { student_name: "Maya Haddad", student_id: 11, marks: { "2": "90", "3": "85" } },
      { student_name: "Omar Rizk", student_id: 12, marks: { "2": "70", "3": "" } },
      { student_name: "Lina Karim", student_id: null, marks: { "2": "88", "3": "91" } },
    ]);
  });

  it("re-derives name/ID from the marks map when those columns are present", () => {
    const preview = previewData({
      rows: [
        {
          row_index: 0,
          student_name: "Wrong Name",
          student_id: 999,
          marks: { "0": "Maya Haddad", "1": "11", "2": "90" },
        },
      ],
    });
    const rows = buildConfirmRows(preview, {
      name_column: 0,
      id_column: 1,
      mark_column_ids: [2],
    });
    expect(rows[0].student_name).toBe("Maya Haddad");
    expect(rows[0].student_id).toBe(11);
  });

  it("confirmMarkBook posts the payload to the confirm endpoint", async () => {
    const payload = buildConfirmPayload(
      previewData(),
      { name_column: 0, id_column: 1, mark_column_ids: [2, 3] },
      true,
    );
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          status: "OK",
          created_submissions: 2,
          created_answers: 4,
          skipped: [],
          unmatched: [],
          mapping_saved: true,
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.confirmMarkBook(payload);
    expect(response.created_submissions).toBe(2);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/import/confirm");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual(payload);
  });

  it("summarises the import result in plain English", () => {
    const result: MarkBookConfirmResponse = {
      status: "OK",
      created_submissions: 2,
      created_answers: 4,
      skipped: [{ student_name: "Omar Rizk", reason: "not_matched" }],
      unmatched: ["Lina Karim"],
      mapping_saved: true,
    };
    expect(importSummaryText(result)).toBe(
      "Imported 2 students' marks. 1 skipped (reason below).",
    );
    const html = renderView({ preview: previewData(), confirmResult: result });
    expect(html).toContain(
      "Imported 2 students&#x27; marks. 1 skipped (reason below).",
    );
    expect(html).toContain("Omar Rizk — not_matched");
    expect(html).toContain("Lina Karim");
    expect(html).toContain("Your layout was remembered for next time.");
    expect(html).toContain("Skipped — not_matched");
    expect(html).toContain("Not matched in the school list");
  });
});

describe("grid, checks and cell editing", () => {
  it("renders students × assessments with editable and published cells", () => {
    const html = renderView({ grid: gridData(), gradeLevel: "3" });
    expect(html).toContain("Marks for Grade 3");
    expect(html).toContain("Maths / 100");
    expect(html).toContain("Maya Haddad");
    expect(html).toContain('data-testid="markbook-cell-11:10"');
    expect(html).toContain("Published");
    expect(html).toContain("Omar Rizk");
  });

  it("renders checks with a dismiss button each", () => {
    const html = renderView({ grid: gridData() });
    expect(html).toContain("Omar Rizk — English column is empty");
    expect(html).toContain("Maya Haddad — 112 in a 0–100 column");
    expect(html).toContain("Don&#x27;t show this again");
    expect(html).toContain(
      'data-testid="markbook-dismiss-missing_mark:12:11"',
    );
  });

  it("dismissMarkBookCheck posts code/student/assessment and removeCheck drops it locally", async () => {
    const check = gridData().checks[0];
    expect(removeCheck(gridData().checks, check)).toEqual([gridData().checks[1]]);
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ status: "OK" }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    await api.dismissMarkBookCheck({
      code: check.code,
      student_id: check.student_id,
      assessment_id: check.assessment_id,
    });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/checks/dismiss");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      code: "missing_mark",
      student_id: 12,
      assessment_id: 11,
    });
  });

  it("shows a number input for the cell being edited", () => {
    const html = renderView({
      grid: gridData(),
      editingCellKey: "11:10",
      editValue: "95",
    });
    expect(html).toContain('data-testid="markbook-cell-input-11:10"');
    expect(html).toContain('value="95"');
  });

  it("editMarkBookCell PUTs a numeric score and applyCellEdit updates the grid", async () => {
    expect(parseCellScore("95")).toBe(95);
    expect(parseCellScore(" 12.5 ")).toBe(12.5);
    expect(parseCellScore("abc")).toBeNull();
    expect(parseCellScore("")).toBeNull();

    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ status: "OK" }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    await api.editMarkBookCell({
      submission_id: 101,
      answer_id: 1001,
      score: 95,
    });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/cell");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(String(init.body))).toEqual({
      submission_id: 101,
      answer_id: 1001,
      score: 95,
    });

    const grid = gridData();
    const updated = applyCellEdit(grid, 101, 1001, 95);
    expect(updated.students[0].cells["10"].score).toBe(95);
    expect(updated.students[0].cells["11"].score).toBe(85);
    expect(grid.students[0].cells["10"].score).toBe(90);
  });

  it("getMarkBookGrid asks for the chosen grade level", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () => JSON.stringify(gridData()),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.getMarkBookGrid("3");
    expect(response.grade_level).toBe(3);
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/api/v1/grading/markbook/grid?grade_level=3");
  });

  it("grade options prefer grid classes, else Grade 1–12", () => {
    expect(gradeLevelOptions(null)).toHaveLength(12);
    expect(gradeLevelLabel("3")).toBe("Grade 3");
    expect(
      gradeLevelOptions(gridData({ classes: ["3A", "3B"] })),
    ).toEqual(["3A", "3B"]);
  });
});

describe("empty and error states", () => {
  it("shows the upload note and the no-grade-yet grid state", () => {
    const html = renderView();
    expect(html).toContain(
      "Your file stays yours — nothing is published from upload alone.",
    );
    expect(html).toContain("No grade level chosen yet");
    expect(html).toContain("Choose your grade level above to see your marks.");
  });

  it("shows the preview error inline", () => {
    const html = renderView({
      filename: "marks.pdf",
      previewError:
        "Choose an Excel (.xlsx) or CSV file — that file type can't be read here.",
    });
    expect(html).toContain("Selected file: marks.pdf");
    expect(html).toContain("that file type can&#x27;t be read here");
  });

  it("shows row errors and the empty-preview message from a preview", () => {
    const withErrors = renderView({
      preview: previewData({
        rows: [],
        errors: [{ row_index: 4, message: "No student name in this row" }],
      }),
    });
    expect(withErrors).toContain("Some rows need a look");
    expect(withErrors).toContain("Row 4: No student name in this row");
    expect(withErrors).toContain("No student rows in this file");
  });

  it("shows the empty-grid and grid-error messages in plain English", () => {
    const empty = renderView({
      grid: gridData({ students: [], checks: [] }),
      gradeLevel: "3",
    });
    expect(empty).toContain("No marks yet for this grade level");
    const failed = renderView({
      gridError: "We couldn't load your marks grid. Choose your grade level and try again.",
    });
    expect(failed).toContain("load your marks grid");
  });
});

describe("moderation batch creation (Step 2b)", () => {
  it("builds the create payload with sorted, de-duplicated assessment ids", () => {
    expect(buildCreateBatchPayload("3", [11, 10, 11])).toEqual({
      grade_level: "3",
      assessment_ids: [10, 11],
    });
    expect(toggleAssessmentSelection([10], 11, true)).toEqual([10, 11]);
    expect(toggleAssessmentSelection([10, 11], 10, true)).toEqual([10, 11]);
    expect(toggleAssessmentSelection([10, 11], 10, false)).toEqual([11]);
  });

  it("createMarkBookModerationBatch posts {grade_level, assessment_ids[]}", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 201,
      text: async () =>
        JSON.stringify({
          batch_id: "mod_1",
          status: "COLLECTING",
          seed: 42,
          total_submissions: 20,
          sample_size: 5,
          reviewed_count: 0,
          sample: moderationItems().slice(0, 1),
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const payload = buildCreateBatchPayload("3", [11, 10]);
    const response = await api.createMarkBookModerationBatch(payload);
    expect(response.batch_id).toBe("mod_1");
    expect(response.sample_size).toBe(5);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/moderation/batches");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      grade_level: "3",
      assessment_ids: [10, 11],
    });
  });

  it("shows assessment checkboxes and keeps Send disabled until one is picked", () => {
    const none = renderView({ grid: gridData(), gradeLevel: "3" });
    expect(none).toContain('data-testid="markbook-moderation-assessment-10"');
    expect(none).toContain('data-testid="markbook-moderation-assessment-11"');
    expect(none).toContain("Send for moderation");
    expect(none).toContain("Choose at least one assessment");
    expect(aroundTestId(none, "markbook-create-batch")).toContain("disabled");

    const picked = renderView({
      grid: gridData(),
      gradeLevel: "3",
      moderationAssessmentIds: [10],
    });
    expect(aroundTestId(picked, "markbook-create-batch")).not.toContain(
      "disabled",
    );
  });

  it("shows the created batch panel with status and sample size", () => {
    const html = renderView({
      grid: gridData(),
      gradeLevel: "3",
      moderationAssessmentIds: [10],
      createdBatch: {
        batch_id: "mod_1",
        status: "COLLECTING",
        seed: 42,
        total_submissions: 20,
        sample_size: 5,
        reviewed_count: 0,
        sample: moderationItems(),
      },
    });
    expect(html).toContain("Moderation batch created");
    expect(html).toContain("5 sampled");
    expect(html).toContain("20 submissions");
    expect(html).toContain("COLLECTING");
  });

  it("shows a create-batch error inline", () => {
    const html = renderView({
      grid: gridData(),
      gradeLevel: "3",
      moderationAssessmentIds: [10],
      createBatchError: "That sample was not sent for moderation. Try again.",
    });
    expect(html).toContain("was not sent for moderation");
  });
});

describe("moderation batch list", () => {
  it("listMarkBookModerationBatches asks for the grade level", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({ batches: [moderationBatchData()] }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.listMarkBookModerationBatches("3");
    expect(response.batches).toHaveLength(1);
    expect(response.batches[0].batch_id).toBe("mod_1");
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain(
      "/api/v1/grading/markbook/moderation/batches?grade_level=3",
    );
  });

  it("renders batch progress, creator and status from the list", () => {
    const html = renderView({
      gradeLevel: "3",
      moderationBatches: [moderationBatchData()],
    });
    expect(html).toContain("mod_1");
    expect(html).toContain("COLLECTING");
    expect(html).toContain("teacher-1");
    expect(html).toContain("2 of 5 reviewed");
    expect(html).toContain('data-testid="markbook-open-batch-mod_1"');
  });

  it("shows the empty-batches note and a list error in plain English", () => {
    const empty = renderView({ gradeLevel: "3", moderationBatches: [] });
    expect(empty).toContain("No moderation batches yet for Grade 3.");
    const failed = renderView({
      gradeLevel: "3",
      moderationBatchesError:
        "We couldn't load moderation batches. Choose your grade level and try again.",
    });
    expect(failed).toContain("load moderation batches");
  });
});

describe("moderation sample review", () => {
  it("renders reason chips, grid lookups and an id fallback for students", () => {
    expect(moderationReasonLabel("flagged")).toBe("Flagged");
    expect(moderationReasonLabel("random")).toBe("Random check");
    expect(moderationReasonLabel("extreme")).toBe("Highest / lowest");
    const items = moderationItems();
    expect(moderationStudentLabel(items[0], gridData())).toBe("Maya Haddad");
    expect(moderationStudentLabel(items[2], gridData())).toBe("999");
    expect(
      moderationStudentLabel(
        { ...items[2], student_name: "Named Pupil" },
        gridData(),
      ),
    ).toBe("Named Pupil");

    const html = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
    });
    expect(html).toContain("Maya Haddad");
    expect(html).toContain("Omar Rizk");
    expect(html).toContain(">999<");
    expect(html).toContain("Maths");
    expect(html).toContain("English");
    expect(html).toContain("Flagged");
    expect(html).toContain("Random check");
    expect(html).toContain("Highest / lowest");
    expect(html).toContain(
      "Reviewed 0 of 3 — publish unlocks when all sampled rows are reviewed.",
    );
    expect(html).toContain('data-testid="markbook-review-confirm-1001"');
    expect(html).toContain('data-testid="markbook-review-adjust-toggle-1001"');
  });

  it("reviewMarkBookModerationItem posts a confirm decision", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          status: "OK",
          item: { ...moderationItems()[0], decision: "confirm" },
          reviewed_count: 1,
          sample_size: 3,
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const payload = buildModerationReviewPayload(1001, "confirm");
    expect(payload).toEqual({ answer_id: 1001, decision: "confirm" });
    const response = await api.reviewMarkBookModerationItem("mod_1", payload);
    expect(response.reviewed_count).toBe(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/api/v1/grading/markbook/moderation/batches/mod_1/reviews");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      answer_id: 1001,
      decision: "confirm",
    });
  });

  it("reviewing with adjust posts new_score", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          status: "OK",
          item: {
            ...moderationItems()[0],
            decision: "adjust",
            adjusted_score: 95,
          },
          reviewed_count: 1,
          sample_size: 3,
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const payload = buildModerationReviewPayload(1001, "adjust", 95);
    expect(payload).toEqual({
      answer_id: 1001,
      decision: "adjust",
      new_score: 95,
    });
    await api.reviewMarkBookModerationItem("mod_1", payload);
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      answer_id: 1001,
      decision: "adjust",
      new_score: 95,
    });
  });

  it("applyModerationReview merges the updated item and counts", () => {
    const detail = moderationDetailData();
    const merged = applyModerationReview(detail, {
      status: "COLLECTING",
      reviewed_count: 1,
      sample_size: 3,
      item: {
        ...moderationItems()[0],
        decision: "confirm",
        reviewer_id: "teacher-2",
        reviewed_at: "2026-12-12T10:00:00Z",
      },
    });
    expect(merged?.reviewed_count).toBe(1);
    expect(merged?.items[0].decision).toBe("confirm");
    expect(merged?.items[1].decision).toBeUndefined();
    expect(detail.items[0].decision).toBeUndefined();
  });

  it("shows reviewed reviewer, decision and time with controls replaced", () => {
    const items = moderationItems();
    const html = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData({
        reviewed_count: 2,
        items: [
          {
            ...items[0],
            decision: "confirm",
            reviewer_id: "teacher-2",
            reviewed_at: "2026-12-12T10:00:00Z",
          },
          {
            ...items[1],
            decision: "adjust",
            adjusted_score: 95,
            reviewer_id: "teacher-2",
            reviewed_at: "2026-12-12T10:05:00Z",
          },
          items[2],
        ],
      }),
    });
    expect(html).toContain("Confirmed");
    expect(html).toContain("by teacher-2");
    expect(html).toContain("2026-12-12T10:00:00Z");
    expect(html).toContain("Adjusted");
    expect(html).toContain("adjusted to 95");
    expect(html).not.toContain('data-testid="markbook-review-confirm-1001"');
    expect(html).not.toContain('data-testid="markbook-review-confirm-1003"');
    expect(html).toContain('data-testid="markbook-review-confirm-1004"');
  });

  it("shows the adjust input and disables confirming an invalid score", () => {
    const valid = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
      adjustingAnswerId: 1001,
      adjustValue: "95",
    });
    expect(valid).toContain('data-testid="markbook-adjust-input-1001"');
    expect(valid).toContain('value="95"');
    expect(aroundTestId(valid, "markbook-review-adjust-1001")).not.toContain(
      "disabled",
    );

    const invalid = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
      adjustingAnswerId: 1001,
      adjustValue: "abc",
    });
    expect(aroundTestId(invalid, "markbook-review-adjust-1001")).toContain(
      "disabled",
    );
  });

  it("surfaces the maker-refusal error inline on the row", async () => {
    const refusal =
      "You cannot review marks you sent for moderation — ask another teacher to check this sample.";
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 403,
      text: async () => JSON.stringify({ detail: { message: refusal } }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(
      api.reviewMarkBookModerationItem(
        "mod_1",
        buildModerationReviewPayload(1001, "confirm"),
      ),
    ).rejects.toThrow("cannot review marks you sent for moderation");

    const html = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
      reviewErrors: { 1001: refusal },
    });
    expect(html).toContain("cannot review marks you sent for moderation");
    expect(html).toContain("ask another teacher to check this sample");
  });
});

describe("moderation publish request", () => {
  it("progress is complete only when every sampled row is reviewed", () => {
    expect(moderationProgressText(1, 3)).toBe(
      "Reviewed 1 of 3 — publish unlocks when all sampled rows are reviewed.",
    );
    expect(moderationIsComplete(moderationDetailData())).toBe(false);
    expect(
      moderationIsComplete(
        moderationDetailData({ reviewed_count: 3, sample_size: 3 }),
      ),
    ).toBe(true);
    expect(moderationIsComplete(null)).toBe(false);
  });

  it("publish stays disabled until complete, then posts the request", async () => {
    const incomplete = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
    });
    expect(aroundTestId(incomplete, "markbook-publish-batch")).toContain(
      "disabled",
    );

    const complete = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData({
        reviewed_count: 3,
        sample_size: 3,
      }),
    });
    expect(aroundTestId(complete, "markbook-publish-batch")).not.toContain(
      "disabled",
    );

    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      text: async () =>
        JSON.stringify({
          status: "PUBLISH_REQUESTED",
          approval_ids: ["act_1", "act_2"],
          count: 2,
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    const response = await api.requestMarkBookModerationPublish("mod_1");
    expect(response.status).toBe("PUBLISH_REQUESTED");
    expect(response.count).toBe(2);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain(
      "/api/v1/grading/markbook/moderation/batches/mod_1/publish-request",
    );
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
  });

  it("shows the publish success hint linking to Approvals", () => {
    const html = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData({
        reviewed_count: 3,
        sample_size: 3,
      }),
      publishResult: {
        status: "PUBLISH_REQUESTED",
        approval_ids: ["act_1", "act_2"],
        count: 2,
      },
    });
    expect(html).toContain("Publish requested for 2 marks");
    expect(html).toContain("Approve the batch in");
    expect(html).toContain('href="/approvals"');
  });

  it("surfaces a typed publish refusal (409) in plain English", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 409,
      text: async () =>
        JSON.stringify({
          detail: { message: "Sample incomplete — 1 of 3 rows reviewed." },
        }),
    }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(api.requestMarkBookModerationPublish("mod_1")).rejects.toThrow(
      "Sample incomplete",
    );

    const html = renderView({
      gradeLevel: "3",
      grid: gridData(),
      moderationDetail: moderationDetailData(),
      publishBatchError:
        "Publish was not requested. Sample incomplete — 1 of 3 rows reviewed.",
    });
    expect(html).toContain("Publish was not requested");
    expect(html).toContain("Sample incomplete");
  });
});

describe("mark book export download", () => {
  it("names the file from Content-Disposition, else from grade and format", () => {
    expect(markBookExportFilename("3", "csv", null)).toBe(
      "markbook-grade-3.csv",
    );
    expect(markBookExportFilename("", "xlsx", null)).toBe(
      "markbook-export.xlsx",
    );
    expect(
      markBookExportFilename(
        "3",
        "xlsx",
        'attachment; filename="grade-3-marks.xlsx"',
      ),
    ).toBe("grade-3-marks.xlsx");
  });

  function stubDownloadEnvironment(
    fetchMock: ReturnType<typeof vi.fn>,
  ): {
    anchor: { href: string; download: string; click: ReturnType<typeof vi.fn>; remove: ReturnType<typeof vi.fn> };
    appendChild: ReturnType<typeof vi.fn>;
    createObjectURL: ReturnType<typeof vi.fn>;
    revokeObjectURL: ReturnType<typeof vi.fn>;
  } {
    const createObjectURL = vi.fn(() => "blob:mock-url");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { createObjectURL, revokeObjectURL });
    const anchor = {
      href: "",
      download: "",
      click: vi.fn(),
      remove: vi.fn(),
    };
    const appendChild = vi.fn();
    vi.stubGlobal("document", {
      createElement: vi.fn(() => anchor),
      body: { appendChild },
    });
    vi.stubGlobal("fetch", fetchMock);
    return { anchor, appendChild, createObjectURL, revokeObjectURL };
  }

  it("downloadMarkBookExport fetches a blob and triggers the anchor download", async () => {
    const blob = new Blob(["Student,Maths\nMaya,90"], { type: "text/csv" });
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => blob,
      headers: {
        get: (name: string) =>
          name.toLowerCase() === "content-disposition"
            ? 'attachment; filename="grade-3-marks.csv"'
            : null,
      },
      text: async () => "",
    }));
    const env = stubDownloadEnvironment(fetchMock);

    const filename = await api.downloadMarkBookExport("3", "csv");
    expect(filename).toBe("grade-3-marks.csv");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain(
      "/api/v1/grading/markbook/export?grade_level=3&format=csv",
    );
    expect(init.credentials).toBe("same-origin");
    expect(env.createObjectURL).toHaveBeenCalledWith(blob);
    expect(env.anchor.href).toBe("blob:mock-url");
    expect(env.anchor.download).toBe("grade-3-marks.csv");
    expect(env.appendChild).toHaveBeenCalledWith(env.anchor);
    expect(env.anchor.click).toHaveBeenCalledTimes(1);
    expect(env.revokeObjectURL).toHaveBeenCalledWith("blob:mock-url");
  });

  it("falls back to the grade-and-format filename without a header", async () => {
    const blob = new Blob(["xlsx-bytes"]);
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      blob: async () => blob,
      headers: { get: () => null },
      text: async () => "",
    }));
    const env = stubDownloadEnvironment(fetchMock);

    const filename = await api.downloadMarkBookExport("3", "xlsx");
    expect(filename).toBe("markbook-grade-3.xlsx");
    expect(env.anchor.download).toBe("markbook-grade-3.xlsx");
    expect(env.revokeObjectURL).toHaveBeenCalledWith("blob:mock-url");
  });

  it("surfaces an export error as a typed plain-English failure", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: false,
      status: 404,
      text: async () =>
        JSON.stringify({ detail: "No marks for that grade level yet." }),
    }));
    const env = stubDownloadEnvironment(fetchMock);
    await expect(api.downloadMarkBookExport("3", "csv")).rejects.toThrow(
      "No marks for that grade level yet.",
    );
    expect(env.createObjectURL).not.toHaveBeenCalled();

    const html = renderView({
      gradeLevel: "3",
      exportError:
        "That export didn't download. No marks for that grade level yet.",
    });
    expect(html).toContain("export didn");
    expect(html).toContain('data-testid="markbook-export-csv"');
    expect(html).toContain('data-testid="markbook-export-xlsx"');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});
