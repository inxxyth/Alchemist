"""Read-only artifact preview and versioned text edits.

The registry keeps the original file immutable. The viewer may inspect the
file's real text blocks and, for DOCX/PPTX/XLSX, create a new file with a small
set of exact text replacements. The new file is registered as a separate
artifact with the same run, citations and as-of metadata, so an edit never
mutates the evidence-bound original.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any, Sequence

from . import artifact_service

MAX_BLOCKS = 120
MAX_BLOCK_CHARS = 4000
MAX_EDITS = 10
MAX_FIND = 200
MAX_REPLACE = 500


class ArtifactEditError(ValueError):
    """The preview or edit request is outside the artifact contract."""


def _clean(value: Any, limit: int = MAX_BLOCK_CHARS) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def _kind(value: str | None, path: Path) -> str:
    return str(value or path.suffix.lstrip(".")).upper()


def _docx_blocks(path: Path) -> list[dict[str, str]]:
    from docx import Document

    document = Document(str(path))
    blocks: list[dict[str, str]] = []
    for paragraph in document.paragraphs:
        text = _clean(paragraph.text)
        if not text:
            continue
        heading = paragraph.style.name.startswith("Heading")
        blocks.append({
            "type": "heading" if heading else "paragraph",
            "label": paragraph.style.name if heading else "Paragraph",
            "text": text,
        })
        if len(blocks) >= MAX_BLOCKS:
            return blocks
    for table_index, table in enumerate(document.tables, start=1):
        rows = []
        for row in table.rows[:12]:
            rows.append(" | ".join(_clean(cell.text, 200) for cell in row.cells))
        text = "\n".join(row for row in rows if row.strip())
        if text:
            blocks.append({
                "type": "table",
                "label": f"Table {table_index}",
                "text": text[:MAX_BLOCK_CHARS],
            })
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def _pptx_blocks(path: Path) -> list[dict[str, str]]:
    from pptx import Presentation

    presentation = Presentation(str(path))
    blocks: list[dict[str, str]] = []
    for index, slide in enumerate(presentation.slides, start=1):
        lines = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                text = _clean(shape.text_frame.text)
                if text:
                    lines.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    lines.append(" | ".join(
                        _clean(cell.text, 200) for cell in row.cells))
        text = "\n".join(lines)
        if text:
            blocks.append({
                "type": "slide",
                "label": f"Slide {index}",
                "text": text[:MAX_BLOCK_CHARS],
            })
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def _xlsx_blocks(path: Path) -> list[dict[str, str]]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), read_only=True, data_only=True)
    blocks: list[dict[str, str]] = []
    try:
        for worksheet in workbook.worksheets:
            lines = []
            for row in worksheet.iter_rows(min_row=1, max_row=50,
                                           max_col=12, values_only=True):
                line = " | ".join("" if value is None else str(value)
                                  for value in row)
                if line.strip(" |"):
                    lines.append(line[:500])
            blocks.append({
                "type": "sheet",
                "label": worksheet.title,
                "text": "\n".join(lines)[:MAX_BLOCK_CHARS] or "(empty sheet)",
            })
            if len(blocks) >= MAX_BLOCKS:
                break
    finally:
        workbook.close()
    return blocks


def _pdf_blocks(path: Path) -> list[dict[str, str]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    blocks: list[dict[str, str]] = []
    for index, page in enumerate(reader.pages[:20], start=1):
        blocks.append({
            "type": "page",
            "label": f"Page {index}",
            "text": _clean(page.extract_text() or "(no extractable text)"),
        })
        if len(blocks) >= MAX_BLOCKS:
            break
    return blocks


def preview(path: str | Path, kind: str | None = None) -> dict[str, Any]:
    """Return bounded, human-readable blocks from an existing artifact."""
    target = Path(path)
    if not target.is_file():
        raise ArtifactEditError("artifact file is missing")
    resolved = _kind(kind, target)
    if resolved == "DOCX":
        blocks = _docx_blocks(target)
    elif resolved == "PPTX":
        blocks = _pptx_blocks(target)
    elif resolved == "XLSX":
        blocks = _xlsx_blocks(target)
    elif resolved == "PDF":
        blocks = _pdf_blocks(target)
    else:
        raise ArtifactEditError(f"preview is not supported for {resolved}")
    return {
        "kind": resolved,
        "filename": target.name,
        "editable": resolved in {"DOCX", "PPTX", "XLSX"},
        "note": (
            "Editing creates a new copy. The original and its evidence stay "
            "unchanged."
            if resolved in {"DOCX", "PPTX", "XLSX"} else
            "This PDF is ready to review and download. Its evidence and "
            "approval status are fixed for this run."
        ),
        "blocks": blocks,
    }


def _normalise_edits(edits: Sequence[Any]) -> list[tuple[str, str]]:
    if not isinstance(edits, Sequence) or isinstance(edits, (str, bytes)):
        raise ArtifactEditError("edits must be a list")
    clean: list[tuple[str, str]] = []
    for item in list(edits)[:MAX_EDITS]:
        if not isinstance(item, dict):
            raise ArtifactEditError("each edit must be an object")
        find = str(item.get("find") or "")
        replace = str(item.get("replace") or "")
        if not find:
            raise ArtifactEditError("each edit needs a find value")
        if len(find) > MAX_FIND or len(replace) > MAX_REPLACE:
            raise ArtifactEditError("find or replace text is too long")
        clean.append((find, replace))
    if not clean:
        raise ArtifactEditError("at least one edit is required")
    return clean


def _replace_paragraph(paragraph: Any, find: str, replace: str) -> int:
    changed = 0
    for run in paragraph.runs:
        if find in run.text:
            run.text = run.text.replace(find, replace)
            changed += 1
    if changed:
        return changed
    # A match that spans runs loses the run boundaries. The paragraph style
    # and the first run's formatting are preserved; the original file stays
    # untouched because this writes a new copy.
    full = paragraph.text
    if find in full and paragraph.runs:
        paragraph.runs[0].text = full.replace(find, replace)
        for run in paragraph.runs[1:]:
            run.text = ""
        return 1
    return 0


def _docx_edit(path: Path, target: Path,
               edits: list[tuple[str, str]]) -> int:
    from docx import Document

    document = Document(str(path))
    changed = 0
    for paragraph in document.paragraphs:
        for find, replace in edits:
            changed += _replace_paragraph(paragraph, find, replace)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    for find, replace in edits:
                        changed += _replace_paragraph(paragraph, find, replace)
    if changed:
        document.save(str(target))
    return changed


def _pptx_edit(path: Path, target: Path,
               edits: list[tuple[str, str]]) -> int:
    from pptx import Presentation

    presentation = Presentation(str(path))
    changed = 0
    for slide in presentation.slides:
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                for paragraph in shape.text_frame.paragraphs:
                    for find, replace in edits:
                        changed += _replace_paragraph(paragraph, find, replace)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    for cell in row.cells:
                        for paragraph in cell.text_frame.paragraphs:
                            for find, replace in edits:
                                changed += _replace_paragraph(
                                    paragraph, find, replace)
    if changed:
        presentation.save(str(target))
    return changed


def _xlsx_edit(path: Path, target: Path,
               edits: list[tuple[str, str]]) -> int:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path))
    changed = 0
    for worksheet in workbook.worksheets:
        for row in worksheet.iter_rows():
            for cell in row:
                if not isinstance(cell.value, str):
                    continue
                value = cell.value
                for find, replace in edits:
                    if find in value:
                        value = value.replace(find, replace)
                        changed += 1
                if value != cell.value:
                    cell.value = value
    if changed:
        workbook.save(str(target))
    workbook.close()
    return changed


def edit_artifact(path: str | Path, kind: str | None,
                  edits: Sequence[Any]) -> dict[str, Any]:
    """Create a new artifact copy with exact text replacements.

    Returns the new path, filename, byte count, sha256 and reopen report. The
    caller registers it as a separate artifact row. The original is never
    modified.
    """
    source = Path(path)
    if not source.is_file():
        raise ArtifactEditError("artifact file is missing")
    resolved = _kind(kind, source)
    if resolved == "PDF":
        raise ArtifactEditError(
            "PDF text editing is not supported; download and edit it in a PDF tool")
    clean = _normalise_edits(edits)
    token = uuid.uuid4().hex[:6]
    target = source.with_name(f"{source.stem}-edited-{token}{source.suffix}")

    if resolved == "DOCX":
        changed = _docx_edit(source, target, clean)
    elif resolved == "PPTX":
        changed = _pptx_edit(source, target, clean)
    elif resolved == "XLSX":
        changed = _xlsx_edit(source, target, clean)
    else:
        raise ArtifactEditError(f"editing is not supported for {resolved}")

    if not changed:
        raise ArtifactEditError("the find text was not found in this file")
    report = artifact_service.validate(target, resolved)
    return {
        "path": target,
        "filename": target.name,
        "kind": resolved,
        "bytes": target.stat().st_size,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "pages": int(report.get("pages") or 0),
        "slides": int(report.get("slides") or 0),
        "sheets": int(report.get("sheet_count") or 0),
        "footer": str(report.get("footer") or ""),
        "has_macros": bool(report.get("has_macros")),
        "has_external_links": bool(report.get("has_external_links")),
        "replacements": changed,
    }


__all__ = ["ArtifactEditError", "edit_artifact", "preview"]
