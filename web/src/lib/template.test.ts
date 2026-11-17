import { describe, expect, it } from "vitest";
import {
  TEMPLATE_EMPTY,
  TEMPLATE_UNAVAILABLE,
  templateActive,
  templateErrorMessage,
  templateKindLabel,
  templateRows,
  templateSampleText,
  templateSourceText,
  templateSpecFirstLine,
  templateSpecHash,
  templateVersions,
  type TemplateListResponse,
  type TemplateRow,
} from "./template";

function row(partial: Partial<TemplateRow> = {}): TemplateRow {
  return {
    template_id: 1,
    kind: "DOCX",
    name: "Synthetic contract",
    version: 1,
    is_active: false,
    spec_hash: "a".repeat(64),
    spec_markdown: "# Synthetic contract\n\n- One idea per section.",
    sample_filename: null,
    sample_sha256: null,
    sample_stored: false,
    created_by: "tester",
    created_at: "2026-11-17T12:00:00+00:00",
    ...partial,
  };
}

function response(templates: unknown[]): TemplateListResponse {
  return {
    status: "OK",
    school_id: "default",
    count: templates.length,
    templates: templates as TemplateRow[],
  };
}

describe("templateRows", () => {
  it("keeps a well-formed version", () => {
    const rows = templateRows(response([row()]));
    expect(rows).toHaveLength(1);
    expect(rows[0].kind).toBe("DOCX");
    expect(rows[0].version).toBe(1);
  });

  it("returns an empty list for an empty response", () => {
    expect(templateRows(response([]))).toEqual([]);
    expect(templateRows(null)).toEqual([]);
  });

  it("drops malformed rows instead of guessing a version", () => {
    const rows = templateRows(
      response([
        row(),
        row({ template_id: Number.NaN }),
        row({ version: 0 }),
        row({ kind: "" }),
        row({ name: "" }),
        row({ spec_hash: "short" }),
        { not: "a template" },
      ]),
    );
    expect(rows).toHaveLength(1);
    expect(rows[0].template_id).toBe(1);
  });
});

describe("template version helpers", () => {
  it("sorts versions newest first and filters by kind", () => {
    const rows = [
      row({ template_id: 1, version: 1 }),
      row({ template_id: 2, version: 2 }),
      row({ template_id: 3, kind: "XLSX", version: 9 }),
    ];
    expect(templateVersions(rows, "DOCX").map((item) => item.version)).toEqual([
      2, 1,
    ]);
    expect(templateVersions(rows, "XLSX").map((item) => item.version)).toEqual([
      9,
    ]);
  });

  it("finds the active row for the selected kind", () => {
    const rows = [
      row({ template_id: 1, version: 1 }),
      row({ template_id: 2, version: 2, is_active: true }),
      row({ template_id: 3, kind: "XLSX", version: 3, is_active: true }),
    ];
    expect(templateActive(rows, "DOCX")?.version).toBe(2);
    expect(templateActive(rows, "PDF")).toBeNull();
  });

  it("labels the source and shortens the spec hash", () => {
    expect(templateSourceText(null)).toBe("Shipped template");
    expect(templateSourceText(row({ version: 4, is_active: true }))).toBe(
      "School template v4",
    );
    expect(templateSpecHash(row())).toBe("aaaaaaaaaaaa…");
    expect(templateSpecHash(null)).toBe("—");
  });

  it("renders the sample and the first spec line", () => {
    expect(templateSampleText(row())).toBe("No sample");
    expect(
      templateSampleText(
        row({
          sample_filename: "sample.docx",
          sample_sha256: "b".repeat(64),
        }),
      ),
    ).toBe("sample.docx · bbbbbbbb…");
    expect(templateSpecFirstLine(row())).toBe("# Synthetic contract");
    expect(templateSpecFirstLine(row({ spec_markdown: "" }))).toBe(
      "No spec text",
    );
  });

  it("labels the four kinds and keeps the empty sentence", () => {
    expect(templateKindLabel("DOCX")).toBe("DOCX document");
    expect(templateKindLabel("PPTX")).toBe("PPTX deck");
    expect(templateKindLabel("PDF")).toBe("PDF");
    expect(TEMPLATE_EMPTY).toContain("No school template yet");
  });

  it("surfaces the API refusal by name", () => {
    expect(
      templateErrorMessage(new Error("hostile.xlsm is a macro-enabled format")),
    ).toContain("hostile.xlsm");
    expect(templateErrorMessage(null)).toBe(TEMPLATE_UNAVAILABLE);
  });
});
