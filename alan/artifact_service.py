"""Alan artifact service — DOCX, XLSX, PPTX, PDF from structured data.

Day 1 scope: four deterministic renderers plus a reopen validator, driven by
the persistent template specs in ``templates/artifacts/``.  The service never
queries the database, never calls a model and never sends a file anywhere: the
caller supplies the whole payload, and the caller is expected to supply
evidence rows that already exist.

Design rules carried from PLAN.md §6:

- render from structured data, not free-form HTML;
- every file carries a footer with school, run id, as-of and confidentiality;
- the template spec is hashed into ``spec_hash`` so a file records *which*
  contract was in force at render time.  The Day 1 renderers are fixed-layout
  and do not parse the markdown; the loader that reads the spec arrives with the
  full artifact service on Day 3;
- validation is a reopen, never a trust-me flag;
- caps: 25 MB, 60 pages, 40 slides.

The renderers refuse an unknown kind, a missing template spec or a payload that
exceeds a cap.  They do not invent content: an empty request renders an explicit
``NO_EVIDENCE`` line rather than a plausible paragraph.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import constants

NO_EVIDENCE = "NO_EVIDENCE"
CONFIDENTIALITY = "Confidential — school-owned"
APPROVAL_LINE = (
    "Approval status: Alan reads, explains, renders and proposes. "
    "Nothing in this file was sent, submitted or approved."
)

# The deck order is normative in PPT-TEMPLATE.md; the renderer uses it when a
# request does not supply explicit slides.
DECK_ORDER: tuple[str, ...] = (
    "Title",
    "Objectives",
    "Prior knowledge",
    "Concept",
    "Worked example",
    "Guided practice",
    "Independent practice",
    "Differentiation",
    "Assessment",
    "Homework",
    "Policy / curriculum citations",
    "Closing",
)
# The lesson-deck contract is 14 slides (PPT-TEMPLATE.md); the global artifact
# ceiling stays 40 for non-lesson decks such as evidence packs.
DECK_MAX_SLIDES = 14


@dataclass(frozen=True)
class ArtifactRequest:
    """Everything a renderer needs.  No database handle, no model, no secrets."""

    kind: str
    title: str
    school_id: str = "default"
    run_id: str = "alan-spike"
    as_of: str = ""
    subject: str = "Synthetic subject"
    grade: str = "Grade 9"
    owner: str = "Synthetic teacher"
    summary: tuple[str, ...] = ()
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    evidence_rows: tuple[tuple[str, str, str], ...] = ()
    citations: tuple[str, ...] = ()
    slides: tuple[tuple[str, tuple[str, ...]], ...] = ()
    evidence_hash: str = ""
    audit_ids: tuple[str, ...] = ()

    def as_of_value(self) -> str:
        if self.as_of:
            return self.as_of
        return datetime.now(timezone.utc).date().isoformat()


@dataclass(frozen=True)
class ArtifactResult:
    kind: str
    filename: str
    path: str
    mime_type: str
    bytes: int
    sha256: str
    spec_hash: str
    pages: int
    slides: int
    sheets: int
    has_macros: bool
    has_external_links: bool
    footer: str
    template_id: int | None = None
    template_version: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "filename": self.filename,
            "path": self.path,
            "mime_type": self.mime_type,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "spec_hash": self.spec_hash,
            "pages": self.pages,
            "slides": self.slides,
            "sheets": self.sheets,
            "has_macros": self.has_macros,
            "has_external_links": self.has_external_links,
            "footer": self.footer,
            "template_id": self.template_id,
            "template_version": self.template_version,
        }


class ArtifactError(ValueError):
    """The request cannot be rendered without inventing or losing evidence."""


# ---------------------------------------------------------------------------
# Template specs
# ---------------------------------------------------------------------------


def template_spec(kind: str) -> tuple[str, str]:
    """Return ``(spec_text, spec_sha256)`` for a format.

    A missing spec is a hard error: an artifact without its contract must not
    be produced, because nobody can then say what the file was supposed to be.
    """
    if not isinstance(kind, str):
        raise ArtifactError(f"artifact kind must be a string, got {type(kind).__name__}")
    kind = kind.upper()
    name = constants.TEMPLATE_FILES.get(kind)
    if not name:
        raise ArtifactError(f"unknown artifact kind: {kind!r}")
    path = Path(constants.TEMPLATE_DIR) / name
    if not path.is_file():
        raise ArtifactError(f"template spec missing for {kind}: {path}")
    text = path.read_text(encoding="utf-8")
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TemplateSource:
    """The contract a render actually used.

    ``template_id`` and ``template_version`` are ``None`` when the shipped
    ``templates/artifacts/*.md`` supplied the spec; a school-owned row fills
    them in so the artifact can name the exact version in force.
    """

    spec_text: str
    spec_hash: str
    template_id: int | None = None
    template_version: int | None = None

    @property
    def is_school_template(self) -> bool:
        return self.template_id is not None


def template_source(kind: str,
                    template: "TemplateSource | None" = None) -> TemplateSource:
    """The template for a render: the caller's, else the shipped file."""
    if template is not None:
        if not isinstance(template, TemplateSource):
            raise ArtifactError("template must be a TemplateSource")
        if not template.spec_hash:
            raise ArtifactError("template is missing its spec_hash")
        return template
    spec_text, digest = template_spec(kind)
    return TemplateSource(spec_text=spec_text, spec_hash=digest)


def _slug(text: str, limit: int = 40) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (cleaned or "artifact")[:limit].strip("-") or "artifact"


def _filename(request: ArtifactRequest, now: datetime, kind: str) -> str:
    """Build a human filename from the document title.

    The run directory already isolates the file, so the filename does not need
    a timestamp or a run hash. A person should see "grade-9-attendance-
    leadership-brief.docx", not a machine receipt. ``kind`` stays the literal
    extension because it is the renderer's contract; the title is slugged and
    cannot inject a path segment.
    """
    del now  # kept in the signature for renderer compatibility
    ext = kind.lower()
    return f"{_slug(request.title, 80)}.{ext}"


def _school_label(request: ArtifactRequest) -> str:
    value = str(request.school_id or "").strip()
    return "School workspace" if value in {"", "default"} else value


def _doc_meta(request: ArtifactRequest) -> str:
    return f"Prepared by Alan · as of {request.as_of_value()}"


def _footer(request: ArtifactRequest) -> str:
    # The run id and audit ids live in the registry; a reader's footer carries
    # provenance a person can understand, not a machine receipt.
    parts = [
        "Generated by Alan",
        f"as of {request.as_of_value()}",
        _school_label(request),
        CONFIDENTIALITY,
    ]
    return " · ".join(parts)


_EVIDENCE_LABELS = {
    "roster": "Roster",
    "attendance": "Attendance",
    "clinic": "Clinic",
    "clinic visits": "Clinic visits",
    "grading": "Grading",
    "grading queue": "Grading queue",
    "grading analysis": "Grading analytics",
    "grading analytics": "Grading analytics",
    "grading_analysis": "Grading analytics",
    "grading_analytics": "Grading analytics",
    "sen": "SEN",
    "policy": "Policy",
    "timetable": "Timetable",
    "staff": "Staff",
    "approvals": "Approvals",
    "school query": "School query",
    "school": "School",
    "overview": "Morning brief",
    "proactive": "Proactive scan",
    "artifact": "Artifact",
}


def _evidence_label(source: Any) -> str:
    token = str(source or "").split(":", 1)[0]
    token = re.sub(r"[_-]+", " ", token).strip().lower()
    if token in _EVIDENCE_LABELS:
        return _EVIDENCE_LABELS[token]
    return token[:40].title() or "Evidence"


_STATUS_WORDS = {
    "NEEDS_REVIEW": "needs review",
    "DAY_3_FIRST_WARNING": "Day 3 first warning",
    "DAY_6_SECOND_WARNING": "Day 6 second warning",
    "DAY_10_THIRD_WARNING": "Day 10 third warning",
    "DAY_15_ESCALATION": "Day 15 escalation",
}


def _reader_text(value: Any) -> str:
    """Plain language for a document page, not a tool payload.

    The registry keeps the exact status tokens; a principal reading a brief
    should see "5 submissions in needs review", not ``NEEDS_REVIEW``.
    """
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    text = text.replace("(s)", "s")
    for token, human in _STATUS_WORDS.items():
        text = text.replace(token, human)
    # An internal student id does not belong on a leadership page.
    text = re.sub(r"\s*\(student \d+\)", "", text)
    text = text.replace(
        "visited the clinic the requested window",
        "visited the clinic in the requested window",
    )
    return text


def _summary_lines(request: ArtifactRequest) -> list[str]:
    lines: list[str] = []
    for line in request.summary:
        text = _reader_text(line)
        if text and text not in lines:
            lines.append(text)
    return lines or [NO_EVIDENCE]


def _evidence_rows(request: ArtifactRequest) -> list[tuple[str, str, str]]:
    """Human-readable evidence rows, without duplicate machine receipts.

    The raw ids remain in the registry citations and the footer; the document
    table is for a reader. Empty rows and the old "No summary text returned"
    placeholder are omitted instead of printed as evidence.
    """
    rows: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for source, as_of, value in request.evidence_rows:
        label = _evidence_label(source)
        text = _reader_text(value)
        if not text or text.upper() == NO_EVIDENCE:
            continue
        if text.lower().startswith("no summary text returned"):
            continue
        date = " ".join(str(as_of or "").split())
        if re.match(r"^\d{4}-\d{2}-\d{2}", date):
            date = date[:10]
        elif date.lower() in {"", "not recorded", "none", "unknown"}:
            date = "—"
        key = (label, text)
        if key in seen:
            continue
        seen.add(key)
        rows.append((label, date, text))
    return rows or [
        (NO_EVIDENCE, request.as_of_value(), NO_EVIDENCE)
    ]


def package_flags(path: Path) -> tuple[bool, bool]:
    """Detect macros and external relationships in an OOXML package.

    Public because the template loader validates an uploaded sample with the
    same rule the renderer applies to its own output.
    """
    has_macros = False
    has_external_links = False
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.lower().endswith("vbaproject.bin"):
                has_macros = True
            if name.lower().endswith(".rels"):
                body = archive.read(name).decode("utf-8", "ignore")
                if 'TargetMode="External"' in body:
                    has_external_links = True
    return has_macros, has_external_links


def _result(
    path: Path,
    request: ArtifactRequest,
    template: TemplateSource,
    kind: str,
    *,
    pages: int = 0,
    slides: int = 0,
    sheets: int = 0,
) -> ArtifactResult:
    size = path.stat().st_size

    def over_cap(reason: str) -> "ArtifactError":
        # Do not leave an over-cap file behind: this is our own just-rendered
        # temporary artifact, never school data.
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return ArtifactError(f"{path.name}: {reason}")

    if size > constants.ARTIFACT_MAX_BYTES:
        raise over_cap(
            f"{size} bytes is over the {constants.ARTIFACT_MAX_BYTES} byte cap"
        )
    if pages > constants.ARTIFACT_MAX_PAGES:
        raise over_cap(f"{pages} pages is over the {constants.ARTIFACT_MAX_PAGES} page cap")
    if slides > constants.ARTIFACT_MAX_SLIDES:
        raise over_cap(f"{slides} slides is over the {constants.ARTIFACT_MAX_SLIDES} slide cap")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.suffix.lower() == ".pdf":
        has_macros, has_external_links = False, b"/URI" in path.read_bytes()
    else:
        has_macros, has_external_links = package_flags(path)
    return ArtifactResult(
        kind=kind,
        filename=path.name,
        path=str(path),
        mime_type=constants.ARTIFACT_MIME[kind],
        bytes=size,
        sha256=digest,
        spec_hash=template.spec_hash,
        template_id=template.template_id,
        template_version=template.template_version,
        pages=pages,
        slides=slides,
        sheets=sheets,
        has_macros=has_macros,
        has_external_links=has_external_links,
        footer=_footer(request),
    )


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------


def render_docx(request: ArtifactRequest, out_dir: str | Path,
                now: datetime | None = None,
                template: TemplateSource | None = None) -> ArtifactResult:
    from docx import Document
    from docx.shared import Cm, Pt

    resolved = template_source("DOCX", template)
    now = now or datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / _filename(request, now, "DOCX")

    document = Document()
    for section in document.sections:
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)
        section.left_margin = Cm(2)
        section.right_margin = Cm(2)

    document.add_heading(request.title, level=1)
    meta = document.add_paragraph()
    meta.add_run(_doc_meta(request)).font.size = Pt(9)

    document.add_heading("Summary", level=2)
    for line in _summary_lines(request):
        document.add_paragraph(line, style="List Bullet")

    document.add_heading("Evidence", level=2)
    table = document.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    for cell, header in zip(table.rows[0].cells, ("Source", "As of", "Value")):
        cell.text = header
    for source, as_of, value in _evidence_rows(request):
        row = table.add_row().cells
        row[0].text = str(source)
        row[1].text = str(as_of)
        row[2].text = str(value)

    if request.headers and request.rows:
        document.add_heading("Details", level=2)
        detail = document.add_table(rows=1, cols=len(request.headers))
        detail.style = "Table Grid"
        for cell, header in zip(detail.rows[0].cells, request.headers):
            cell.text = str(header)
        for values in request.rows:
            cells = detail.add_row().cells
            for cell, value in zip(cells, values):
                cell.text = str(value)

    document.add_heading("Citations", level=2)
    if request.citations:
        for citation in request.citations:
            document.add_paragraph(citation, style="List Bullet")
    else:
        document.add_paragraph(NO_EVIDENCE)

    document.add_paragraph(APPROVAL_LINE)
    footer = document.sections[0].footer
    footer.paragraphs[0].text = _footer(request)

    document.save(path)
    return _result(path, request, resolved, "DOCX")


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


def render_xlsx(request: ArtifactRequest, out_dir: str | Path,
                now: datetime | None = None,
                template: TemplateSource | None = None) -> ArtifactResult:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    resolved = template_source("XLSX", template)
    now = now or datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / _filename(request, now, "XLSX")

    headers = list(request.headers) or ["Key", "Value", "Source"]
    rows = [list(map(str, row)) for row in request.rows]

    workbook = Workbook()
    data = workbook.active
    data.title = "Data"
    data.append(headers)
    header_fill = PatternFill("solid", fgColor="5E7A68")
    for index in range(1, len(headers) + 1):
        cell = data.cell(row=1, column=index)
        cell.font = Font(bold=True, color="F7F4EE")
        cell.fill = header_fill
        data.column_dimensions[get_column_letter(index)].width = (
            max(12, len(str(headers[index - 1])) + 8)
        )
    for row in rows:
        data.append(row)
    data.freeze_panes = "A2"

    evidence = workbook.create_sheet("Evidence")
    evidence.append(["Field", "Value"])
    for field_name, value in (
        ("School", _school_label(request)),
        ("Generated by", "Alan (Alchemist)"),
        ("Run id", request.run_id),
        ("As-of", request.as_of_value()),
        ("Rows", len(rows)),
        ("Evidence hash", request.evidence_hash or NO_EVIDENCE),
        ("Audit ids", ",".join(str(item) for item in request.audit_ids[:6])
         or NO_EVIDENCE),
        ("Template", "XLSX-TEMPLATE.md@"
                     f"{resolved.spec_hash[:12]}"
                     + (f" v{resolved.template_version}"
                        if resolved.template_version else "")),
        ("Confidentiality", CONFIDENTIALITY),
        ("Approval", "Nothing sent or approved by Alan"),
        ("Footer", _footer(request)),
    ):
        evidence.append([field_name, str(value)])
    evidence.column_dimensions["A"].width = 20
    evidence.column_dimensions["B"].width = 60

    workbook.save(path)
    return _result(path, request, resolved, "XLSX", sheets=len(workbook.sheetnames))


# ---------------------------------------------------------------------------
# PPTX
# ---------------------------------------------------------------------------


def _deck_slides(request: ArtifactRequest) -> list[tuple[str, tuple[str, ...]]]:
    if request.slides:
        if len(request.slides) > DECK_MAX_SLIDES:
            raise ArtifactError(
                f"deck has {len(request.slides)} slides, over the "
                f"{DECK_MAX_SLIDES} slide cap"
            )
        return list(request.slides)
    bullets: tuple[str, ...] = tuple(_summary_lines(request))
    deck: list[tuple[str, tuple[str, ...]]] = []
    for heading in DECK_ORDER:
        if heading == "Title":
            deck.append((request.title, (_doc_meta(request),)))
        elif heading == "Policy / curriculum citations":
            citations = request.citations or (NO_EVIDENCE,)
            deck.append((heading, tuple(citations[:5])))
        elif heading == "Closing":
            deck.append((heading, (APPROVAL_LINE,)))
        else:
            deck.append((heading, bullets[:5]))
    return deck


def render_pptx(request: ArtifactRequest, out_dir: str | Path,
                now: datetime | None = None,
                template: TemplateSource | None = None) -> ArtifactResult:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Inches, Pt

    resolved = template_source("PPTX", template)
    now = now or datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / _filename(request, now, "PPTX")

    deck = _deck_slides(request)
    if len(deck) > constants.ARTIFACT_MAX_SLIDES:
        raise ArtifactError(
            f"deck has {len(deck)} slides, over the "
            f"{constants.ARTIFACT_MAX_SLIDES} slide ceiling"
        )

    presentation = Presentation()
    # 16:9 exactly, per the template contract.
    presentation.slide_width = Emu(12192000)
    presentation.slide_height = Emu(6858000)
    blank = presentation.slide_layouts[6]
    ink = RGBColor(0x1E, 0x24, 0x20)

    for position, (heading, lines) in enumerate(deck, start=1):
        slide = presentation.slides.add_slide(blank)
        title_box = slide.shapes.add_textbox(Inches(0.7), Inches(0.6),
                                             Inches(11.9), Inches(1.2))
        title_frame = title_box.text_frame
        title_frame.text = heading
        title_frame.paragraphs[0].font.size = Pt(30)
        title_frame.paragraphs[0].font.color.rgb = ink

        body_box = slide.shapes.add_textbox(Inches(0.7), Inches(2.0),
                                           Inches(11.9), Inches(4.0))
        body_frame = body_box.text_frame
        body_frame.word_wrap = True
        for index, line in enumerate(lines[:5]):
            paragraph = body_frame.paragraphs[0] if index == 0 else body_frame.add_paragraph()
            paragraph.text = line
            paragraph.font.size = Pt(18)
            paragraph.font.color.rgb = ink

        footer_box = slide.shapes.add_textbox(Inches(0.7), Inches(6.9),
                                              Inches(11.9), Inches(0.4))
        footer_paragraph = footer_box.text_frame.paragraphs[0]
        footer_paragraph.text = f"{_footer(request)} · {position}/{len(deck)}"
        footer_paragraph.font.size = Pt(9)
        footer_paragraph.font.color.rgb = ink

    presentation.save(path)
    return _result(path, request, resolved, "PPTX", slides=len(deck))


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _nice_date(value: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%d %b %Y")
    except ValueError:
        return value


def _human_citation(value: Any) -> str:
    text = str(value or "").strip()
    if not text or re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return ""
    if text.startswith("grading_queue:"):
        # One queue line is useful to a reader; five submission ids are not.
        return "Grading queue: submissions need review"
    if text.startswith(("grading_analytics:", "grading-analytics:")):
        return f"Grading analytics, assessment {text.rsplit(':', 1)[-1]}"
    if text.startswith("clinic-visits:"):
        parts = text.split(":")
        if len(parts) >= 3:
            return (f"Clinic visits, {_nice_date(parts[1])} to "
                    f"{_nice_date(parts[2])}")
        return "Clinic visits"
    if text.startswith("attendance:"):
        return f"Attendance, Grade {text.rsplit(':', 1)[-1]}"
    if text.startswith("roster:"):
        return f"Roster, Grade {text.rsplit(':', 1)[-1]}"
    if text.startswith("policy") or ".md:" in text:
        return f"Policy clause {text.rsplit(':', 1)[-1]}"
    return text.replace("_", " ").replace(":", " ")


def render_pdf(request: ArtifactRequest, out_dir: str | Path,
               now: datetime | None = None,
               template: TemplateSource | None = None) -> ArtifactResult:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas as pdf_canvas

    resolved = template_source("PDF", template)
    now = now or datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / _filename(request, now, "PDF")

    width, height = A4
    margin = 56.0
    content_width = width - (2 * margin)
    footer = _footer(request)
    pdf = pdf_canvas.Canvas(str(path), pagesize=A4)
    state = {"pages": 0}

    def wrap(text: Any, size: float = 10,
             font: str = "Helvetica", indent: float = 0,
             width: float | None = None) -> list[str]:
        words = str(text or "").split()
        if not words:
            return [""]
        lines: list[str] = []
        current = ""
        limit = (content_width if width is None else width) - indent
        for word in words:
            candidate = f"{current} {word}".strip()
            if not current or stringWidth(candidate, font, size) <= limit:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    def new_page() -> float:
        state["pages"] += 1
        if state["pages"] > 1:
            pdf.showPage()
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(margin, height - margin, request.title[:120])
        pdf.setFont("Helvetica", 9)
        pdf.drawString(margin, height - margin - 15, _doc_meta(request))
        pdf.setStrokeColorRGB(0.78, 0.72, 0.58)
        pdf.line(margin, height - margin - 22, width - margin,
                 height - margin - 22)
        pdf.setFont("Helvetica", 7.5)
        pdf.drawString(margin, 28, footer[:180])
        return height - margin - 42

    def ensure_space(y: float, needed: float) -> float:
        if y - needed < 55:
            return new_page()
        return y

    def section(title: str) -> None:
        # A section needs its own air: the summary bullets should not touch
        # the next heading.
        state["y"] = ensure_space(state["y"], 42)
        state["y"] -= 14
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(margin, state["y"], title)
        state["y"] -= 16

    def paragraph(text: Any, size: float = 10, leading: float = 14,
                  bullet: bool = False) -> None:
        first = True
        for line in wrap(text, size, indent=12 if bullet else 0):
            state["y"] = ensure_space(state["y"], leading)
            pdf.setFont("Helvetica", size)
            if bullet and first:
                pdf.drawString(margin, state["y"], "•")
            pdf.drawString(margin + (12 if bullet else 0), state["y"], line)
            state["y"] -= leading
            first = False

    state["y"] = new_page()

    section("Summary")
    for line in _summary_lines(request):
        paragraph(line, bullet=True)

    evidence = _evidence_rows(request)
    section("Evidence")
    columns = (110.0, 82.0, content_width - 192.0)
    header = ("Source", "As of", "Finding")
    pdf.setFont("Helvetica-Bold", 8)
    for index, label in enumerate(header):
        x = margin + sum(columns[:index])
        pdf.drawString(x, state["y"], label)
    state["y"] -= 5
    pdf.setStrokeColorRGB(0.7, 0.7, 0.7)
    pdf.line(margin, state["y"], width - margin, state["y"])
    state["y"] -= 12
    for source, as_of, value in evidence:
        # A table cell wraps inside its own column. Wrapping to the page width
        # here is what pushed the finding text off the right edge.
        cells = [
            wrap(source, 8, width=columns[0] - 6),
            wrap(as_of, 8, width=columns[1] - 6),
            wrap(value, 8, width=columns[2] - 6),
        ]
        row_height = max(len(cell) for cell in cells) * 10 + 6
        state["y"] = ensure_space(state["y"], row_height)
        for index, cell in enumerate(cells):
            x = margin + sum(columns[:index])
            pdf.setFont("Helvetica", 8)
            for line_index, line in enumerate(cell):
                pdf.drawString(x, state["y"] - (line_index * 10), line)
        state["y"] -= row_height

    section("Citations")
    citations: list[str] = []
    for item in request.citations or ():
        human = _human_citation(item)
        if human and human not in citations:
            citations.append(human)
    citations = citations[:8]
    if citations:
        for citation in citations:
            paragraph(citation, size=9, leading=12)
    else:
        paragraph(NO_EVIDENCE, size=9, leading=12)

    state["y"] = ensure_space(state["y"], 28)
    pdf.setFont("Helvetica-Oblique", 8.5)
    for line in wrap(APPROVAL_LINE, 8.5, font="Helvetica-Oblique"):
        state["y"] = ensure_space(state["y"], 12)
        pdf.drawString(margin, state["y"], line)
        state["y"] -= 12

    pdf.save()
    pages = state["pages"]
    return _result(path, request, resolved, "PDF", pages=pages)


RENDERERS = {
    "DOCX": render_docx,
    "XLSX": render_xlsx,
    "PPTX": render_pptx,
    "PDF": render_pdf,
}


def render(kind: str, request: ArtifactRequest, out_dir: str | Path,
           now: datetime | None = None,
           template: TemplateSource | None = None) -> ArtifactResult:
    if not isinstance(kind, str):
        raise ArtifactError(f"artifact kind must be a string, got {type(kind).__name__}")
    renderer = RENDERERS.get(kind.upper())
    if not renderer:
        raise ArtifactError(f"unknown artifact kind: {kind!r}")
    if request.kind.upper() != kind.upper():
        raise ArtifactError("request.kind does not match the requested renderer")
    return renderer(request, out_dir, now, template=template)


# ---------------------------------------------------------------------------
# Validation (reopen, never trust)
# ---------------------------------------------------------------------------


def validate(path: str | Path, kind: str | None = None) -> dict[str, Any]:
    """Reopen a rendered artifact and report what the library actually sees."""
    target = Path(path)
    if not target.is_file():
        raise ArtifactError(f"artifact not found: {target}")
    resolved_kind = (kind or target.suffix.lstrip(".")).upper()
    report: dict[str, Any] = {"path": str(target), "kind": resolved_kind}

    if resolved_kind == "DOCX":
        from docx import Document

        document = Document(str(target))
        footer_text = " ".join(
            paragraph.text for section in document.sections
            for paragraph in section.footer.paragraphs
        ).strip()
        headings = [
            paragraph.text for paragraph in document.paragraphs
            if paragraph.style.name.startswith("Heading")
        ]
        report.update(
            headings=headings,
            tables=len(document.tables),
            paragraphs=len(document.paragraphs),
            footer=footer_text,
        )
    elif resolved_kind == "XLSX":
        from openpyxl import load_workbook

        workbook = load_workbook(str(target), read_only=True)
        sheets = list(workbook.sheetnames)
        data = workbook["Data"] if "Data" in sheets else workbook[sheets[0]]
        rows = list(data.iter_rows(values_only=True))
        report.update(
            sheets=sheets,
            sheet_count=len(sheets),
            header_row=list(rows[0]) if rows else [],
            data_rows=max(0, len(rows) - 1),
        )
        if "Evidence" in sheets:
            for evidence_row in workbook["Evidence"].iter_rows(values_only=True):
                if evidence_row and str(evidence_row[0]) == "Footer":
                    report["footer"] = str(evidence_row[1] or "")
                    break
        workbook.close()
    elif resolved_kind == "PPTX":
        from pptx import Presentation

        presentation = Presentation(str(target))
        footer = ""
        for slide in presentation.slides:
            for shape in slide.shapes:
                if not getattr(shape, "has_text_frame", False):
                    continue
                text = shape.text_frame.text.strip()
                if text.startswith("Generated by Alan"):
                    footer = text
                    break
            if footer:
                break
        report.update(
            slides=len(presentation.slides),
            width_emu=presentation.slide_width,
            height_emu=presentation.slide_height,
            footer=footer,
        )
    elif resolved_kind == "PDF":
        from pypdf import PdfReader

        reader = PdfReader(str(target))
        text = (reader.pages[-1].extract_text() or "") if len(reader.pages) else ""
        footer = next(
            (line for line in text.splitlines()
             if "Generated by Alan" in line),
            "",
        )
        report.update(pages=len(reader.pages), last_page_text=text,
                      footer=footer)
    else:
        raise ArtifactError(f"unknown artifact kind: {resolved_kind!r}")

    if resolved_kind == "PDF":
        raw = target.read_bytes()
        report["has_macros"] = False
        report["has_external_links"] = b"/URI" in raw
        report["has_javascript"] = b"/JavaScript" in raw
    else:
        has_macros, has_external_links = package_flags(target)
        report["has_macros"] = has_macros
        report["has_external_links"] = has_external_links
    report["bytes"] = target.stat().st_size
    report["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()

    # A validated file must also respect the caps; reopening is not enough.
    if report["bytes"] > constants.ARTIFACT_MAX_BYTES:
        raise ArtifactError(f"{target.name} is over the byte cap")
    if report.get("pages", 0) > constants.ARTIFACT_MAX_PAGES:
        raise ArtifactError(f"{target.name} is over the page cap")
    if report.get("slides", 0) > constants.ARTIFACT_MAX_SLIDES:
        raise ArtifactError(f"{target.name} is over the slide cap")
    return report


# ---------------------------------------------------------------------------
# Spike
# ---------------------------------------------------------------------------

# Synthetic, non-PII content.  No student, parent or staff member is named.
SPIKE_REQUESTS: tuple[ArtifactRequest, ...] = (
    ArtifactRequest(
        kind="DOCX",
        title="Synthetic inspection brief",
        summary=(
            "This document is a synthetic artifact spike; it contains no school records.",
            "Every number below maps to the evidence table.",
        ),
        evidence_rows=(
            ("synthetic_roster", "2026-11-13", "28"),
            ("synthetic_calendar", "2026-11-13", "5"),
        ),
        citations=("Synthetic clause S-1 · graph path Student→RiskFlag→Standard→Policy",),
        run_id="spike-docx",
    ),
    ArtifactRequest(
        kind="XLSX",
        title="Synthetic Grade 9 index",
        headers=("Key", "Value", "Source"),
        rows=(
            ("Section", "9B", "synthetic_roster"),
            ("Students", "28", "synthetic_roster"),
            ("Artifacts", "4", "synthetic_artifact_registry"),
        ),
        run_id="spike-xlsx",
    ),
    ArtifactRequest(
        kind="PPTX",
        title="Synthetic forces lesson",
        summary=("Forces change motion.", "Balanced forces keep motion constant."),
        citations=("Synthetic curriculum standard S-9.3",),
        run_id="spike-pptx",
    ),
    ArtifactRequest(
        kind="PDF",
        title="Synthetic compliance summary",
        summary=("Synthetic artifact spike for the Day 1 gate.",),
        evidence_rows=(("synthetic_policy_pack", "2026-11-13", "12"),),
        citations=("Synthetic clause S-2",),
        run_id="spike-pdf",
    ),
)


def spike(out_dir: str | Path, now: datetime | None = None) -> dict[str, Any]:
    """Render all four formats, reopen each, and return the evidence record."""
    results = []
    for request in SPIKE_REQUESTS:
        rendered = render(request.kind, request, out_dir, now)
        reopened = validate(rendered.path, request.kind)
        results.append(
            {
                **rendered.as_dict(),
                "reopened": reopened,
                "template_spec_sha256": rendered.spec_hash,
            }
        )
    return {
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "artifacts": results,
        "all_reopened": all(
            item["reopened"]["bytes"] == item["bytes"] for item in results
        ),
        "no_macros": all(not item["has_macros"] for item in results),
        "no_external_links": all(not item["has_external_links"] for item in results),
    }


__all__ = [
    "APPROVAL_LINE",
    "ArtifactError",
    "ArtifactRequest",
    "ArtifactResult",
    "DECK_ORDER",
    "NO_EVIDENCE",
    "RENDERERS",
    "SPIKE_REQUESTS",
    "package_flags",
    "render",
    "render_docx",
    "render_pdf",
    "render_pptx",
    "render_xlsx",
    "spike",
    "template_spec",
    "validate",
]
