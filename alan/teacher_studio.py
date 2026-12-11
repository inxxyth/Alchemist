"""Teacher Studio v1 — lesson deck, rubric and worksheet (Day 10).

The studio turns a *structured* lesson plan into four files:

* a 16:9 PPTX lesson deck that follows ``templates/artifacts/PPT-TEMPLATE.md``
  (Title → Objectives → … → Policy / curriculum citations → Closing);
* a rubric DOCX and a rubric XLSX built from
  :func:`rubric_engine.normalize_mark_scheme`;
* a printable worksheet DOCX with the supplied assessment questions and a
  blank answer column.

The service is deterministic and read-only.  It does not query the roster, call
a model, invent a standard, a date or a count, or create an approval/outbox
row.  Every bullet on a content slide is checked against the template contract
(maximum five bullets, maximum twelve words per bullet); an over-long line is
refused by name instead of being silently truncated.  A missing rubric is
``RUBRIC_REQUIRED``; a declared total that disagrees with the criteria sum is
``RUBRIC_MARKS_MISMATCH`` — the same codes and the same rule the grading engine
uses.

Every rendered file is reopened with :func:`artifact_service.validate`,
registered in ``chat_artifacts`` under the caller's school and run id, and its
footer carries the render audit id.  Nothing is sent, approved or submitted.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import audit_log
import rubric_engine

from db_config import pg_connect
from tenant_context import school_scoped

from . import artifact_service, constants
from .artifact_service import NO_EVIDENCE
from .templates import TemplateStore

#: The four files one render produces, in the order the response lists them.
STUDIO_KINDS: tuple[str, ...] = ("PPTX", "DOCX", "XLSX", "DOCX")

#: The deck contract from ``PPT-TEMPLATE.md``.
MAX_BULLETS = 5
MAX_BULLET_WORDS = 12
DECK_MIN_SLIDES = 12
DECK_MAX_SLIDES = 14

#: The closing slide is a guardrail, not a claim: keep it short enough for the
#: same content-slide rule.
CLOSING_LINE = "Alan renders and proposes. A named human approves every action."

RUBRIC_REQUIRED = "RUBRIC_REQUIRED"
RUBRIC_MARKS_MISMATCH = "RUBRIC_MARKS_MISMATCH"
INVALID_REQUEST = "TEACHER_STUDIO_INVALID"
CONTENT_LIMIT = "TEACHER_STUDIO_CONTENT_LIMIT"


class TeacherStudioError(ValueError):
    """The plan cannot be rendered without inventing or truncating content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _number_text(value: float) -> str:
    return f"{float(value):g}"


def _text_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, (list, tuple)):
        raise TeacherStudioError(
            INVALID_REQUEST, f"{field} must be a list of strings.")
    items: list[str] = []
    for item in value:
        if isinstance(item, dict):
            raise TeacherStudioError(
                INVALID_REQUEST, f"{field} must contain strings, not objects.")
        text = str(item or "").strip()
        if text:
            items.append(text)
    return items


def _check_bullets(field: str, values: Iterable[str], *,
                   limit: int = MAX_BULLETS) -> tuple[str, ...]:
    """Enforce the deck contract instead of rewriting the teacher's words."""
    items = [str(item).strip() for item in values if str(item).strip()]
    if len(items) > limit:
        raise TeacherStudioError(
            CONTENT_LIMIT,
            f"{field} has {len(items)} bullets, over the {limit}-bullet cap.")
    for item in items:
        words = len(item.split())
        if words > MAX_BULLET_WORDS:
            raise TeacherStudioError(
                CONTENT_LIMIT,
                f"{field} bullet has {words} words, over the "
                f"{MAX_BULLET_WORDS}-word cap: {item[:80]!r}.")
    return tuple(items)


def _question(item: Any, number: int) -> dict[str, Any]:
    """One supplied assessment question.  A question is never generated."""
    marks: Optional[float] = None
    if isinstance(item, dict):
        prompt = str(
            item.get("prompt") or item.get("question") or item.get("text")
            or item.get("label") or "").strip()
        for key in ("max_marks", "marks", "points", "score"):
            marks = _num(item.get(key))
            if marks is not None:
                break
    else:
        prompt = str(item or "").strip()
    if not prompt:
        raise TeacherStudioError(
            INVALID_REQUEST,
            f"assessment question {number} is empty; a question is never invented.")
    return {"number": number, "prompt": prompt, "max_marks": marks}


def _questions(body: dict[str, Any]) -> list[dict[str, Any]]:
    raw = body.get("worksheet_questions")
    # An API model supplies an empty list for an omitted optional field; that
    # must fall back to the assessment questions, never blank the worksheet.
    if raw is None or (isinstance(raw, (list, tuple)) and len(raw) == 0):
        raw = body.get("assessment")
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise TeacherStudioError(
            INVALID_REQUEST, "assessment must be a list of questions.")
    return [_question(item, index) for index, item in enumerate(raw, start=1)]


def _assessment_slide(questions: list[dict[str, Any]]) -> tuple[str, ...]:
    """A short assessment slide; the worksheet carries the full questions."""
    if not questions:
        return (NO_EVIDENCE,)
    if len(questions) <= MAX_BULLETS:
        bullets = tuple(question["prompt"] for question in questions)
        return _check_bullets("assessment", bullets)
    total = [question["max_marks"] for question in questions]
    bullets = [f"{len(questions)} questions in the worksheet"]
    if all(marks is not None for marks in total):
        bullets.append(
            f"{_number_text(sum(total))} marks in total")
    bullets.append("See the worksheet for the full set.")
    return _check_bullets("assessment", bullets)


def _rubric(body: dict[str, Any], track: str) -> dict[str, Any]:
    """Normalize the supplied rubric exactly as the grading engine does."""
    raw = body.get("rubric")
    if raw is None:
        raw = body.get("mark_scheme")
    if raw is None or (isinstance(raw, dict) and not raw) or (
            isinstance(raw, (list, tuple)) and len(raw) == 0):
        raise TeacherStudioError(
            RUBRIC_REQUIRED,
            "A lesson plan needs a rubric or mark scheme to render.")
    if isinstance(raw, (list, tuple)):
        raw = {"criteria": list(raw)}
    if not isinstance(raw, dict):
        raise TeacherStudioError(
            INVALID_REQUEST, "rubric must be an object or a list of criteria.")

    normalized = rubric_engine.normalize_mark_scheme(raw, track)
    declared = _num(raw.get("max_marks"))
    if declared is None:
        declared = _num(body.get("max_marks"))
    if declared is None:
        declared = _num(body.get("total_marks"))
    if declared is not None:
        total = float(normalized.get("max_marks") or 0.0)
        if abs(declared - total) > 0.01:
            raise TeacherStudioError(
                RUBRIC_MARKS_MISMATCH,
                (f"Rubric criteria sum to {total:g} but max_marks is "
                 f"{declared:g}; declare the same total."))
    return normalized


def _criteria_rows(normalized: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for criterion in normalized.get("criteria") or []:
        keywords = ", ".join(
            str(item) for item in (criterion.get("keywords") or []))
        rows.append((
            str(criterion.get("title") or NO_EVIDENCE),
            _number_text(float(criterion.get("max_marks") or 0.0)),
            str(criterion.get("cognitive_dimension") or NO_EVIDENCE),
            keywords or NO_EVIDENCE,
        ))
    total = float(normalized.get("max_marks") or 0.0)
    rows.append(("TOTAL", _number_text(total), "", ""))
    return tuple(rows)


def _evidence_hash(dataset: dict[str, Any]) -> str:
    canonical = {
        "title": dataset["title"],
        "subject": dataset["subject"],
        "grade": dataset["grade"],
        "curriculum_track": dataset["curriculum_track"],
        "owner": dataset["owner"],
        "sections": dataset["sections"],
        "criteria": [
            (criterion.get("criterion_id"), criterion.get("title"),
             criterion.get("max_marks"), criterion.get("keywords"))
            for criterion in dataset["rubric"].get("criteria") or []
        ],
        "questions": [
            (question["prompt"], question["max_marks"])
            for question in dataset["questions"]
        ],
        "citations": dataset["citations"],
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@school_scoped
def _latest_audit_id(school_id: str, run_id: str) -> Optional[int]:
    # Query connection (Phase C3): runtime role + tenant GUC from @school_scoped.
    conn = pg_connect(connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM audit_log WHERE school_id=%s "
                "AND event_type=%s AND action='teacher_studio.render' "
                "AND detail->>'run_id'=%s ORDER BY id DESC LIMIT 1",
                (school_id, constants.EVENT_ARTIFACT, run_id),
            )
            row = cur.fetchone()
            return int(row[0]) if row else None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------

def build_dataset(school_id: str = "default",
                  body: Optional[dict[str, Any]] = None,
                  *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Validate and normalize the supplied plan; never invent a field."""
    sid = str(school_id or "default")[:64]
    if not isinstance(body, dict):
        raise TeacherStudioError(
            INVALID_REQUEST, "the lesson plan must be a JSON object.")
    title = str(body.get("title") or "").strip()
    if not title:
        raise TeacherStudioError(INVALID_REQUEST, "title is required.")

    subject = str(body.get("subject") or "").strip() or NO_EVIDENCE
    grade = str(body.get("grade") or "").strip() or NO_EVIDENCE
    owner = str(body.get("owner") or body.get("teacher") or "").strip() or NO_EVIDENCE
    track = rubric_engine.canonical_track(
        str(body.get("curriculum_track") or "British"))
    as_of = str(body.get("as_of") or "").strip() or (
        now or datetime.now(timezone.utc)).isoformat()

    sections = {
        "objectives": _check_bullets(
            "objectives", _text_list(body.get("objectives"), "objectives")),
        "prior_knowledge": _check_bullets(
            "prior_knowledge",
            _text_list(body.get("prior_knowledge"), "prior_knowledge")),
        "concept": _check_bullets(
            "concept", _text_list(body.get("concept"), "concept")),
        "example": _check_bullets(
            "example", _text_list(body.get("example"), "example")),
        "guided_practice": _check_bullets(
            "guided_practice",
            _text_list(body.get("guided_practice"), "guided_practice")),
        "independent_practice": _check_bullets(
            "independent_practice",
            _text_list(body.get("independent_practice"), "independent_practice")),
        "differentiation": _check_bullets(
            "differentiation",
            _text_list(body.get("differentiation"), "differentiation")),
        "homework": _check_bullets(
            "homework", _text_list(body.get("homework"), "homework")),
    }
    questions = _questions(body)
    sections["assessment"] = _assessment_slide(questions)
    citations = _check_bullets(
        "citations", _text_list(body.get("citations"), "citations"))
    rubric = _rubric(body, track)

    dataset = {
        "school_id": sid,
        "as_of": as_of,
        "title": title,
        "subject": subject,
        "grade": grade,
        "owner": owner,
        "curriculum_track": track,
        "sections": sections,
        "questions": questions,
        "citations": citations or (NO_EVIDENCE,),
        "rubric": rubric,
        "criteria_count": len(rubric.get("criteria") or []),
        "rubric_total": float(rubric.get("max_marks") or 0.0),
    }
    dataset["evidence_hash"] = _evidence_hash(dataset)
    return dataset


def _deck_slides(dataset: dict[str, Any]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The PPT-TEMPLATE.md order, with the supplied lines verbatim."""
    title_bullets = _check_bullets("title", (
        f"School: {dataset['school_id']}",
        f"{dataset['grade']} · {dataset['subject']}",
        f"Teacher: {dataset['owner']}",
        f"As of {dataset['as_of']}",
    ))
    sections = dataset["sections"]
    slides: list[tuple[str, tuple[str, ...]]] = [
        (dataset["title"], title_bullets),
        ("Objectives", sections["objectives"]),
        ("Prior knowledge", sections["prior_knowledge"]),
        ("Concept", sections["concept"]),
        ("Worked example", sections["example"]),
        ("Guided practice", sections["guided_practice"]),
        ("Independent practice", sections["independent_practice"]),
        ("Differentiation", sections["differentiation"]),
        ("Assessment", sections["assessment"]),
        ("Homework", sections["homework"]),
        ("Policy / curriculum citations", dataset["citations"]),
        ("Closing", _check_bullets("closing", (CLOSING_LINE,))),
    ]
    if not DECK_MIN_SLIDES <= len(slides) <= DECK_MAX_SLIDES:
        raise TeacherStudioError(
            CONTENT_LIMIT,
            f"deck has {len(slides)} slides, outside the "
            f"{DECK_MIN_SLIDES}–{DECK_MAX_SLIDES} lesson-deck contract.")
    return tuple(slides)


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------

def _base(dataset: dict[str, Any], kind: str, *, title: str, run_id: str,
          audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    return artifact_service.ArtifactRequest(
        kind=kind,
        title=title,
        school_id=dataset["school_id"],
        run_id=run_id,
        as_of=dataset["as_of"],
        subject=dataset["subject"],
        grade=dataset["grade"],
        owner=dataset["owner"],
        citations=tuple(dataset["citations"]),
        evidence_hash=dataset["evidence_hash"],
        audit_ids=audit_ids,
    )


def _deck_request(dataset: dict[str, Any], *, run_id: str,
                  audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    base = _base(dataset, "PPTX", title=dataset["title"], run_id=run_id,
                 audit_ids=audit_ids)
    return artifact_service.ArtifactRequest(
        **{**base.__dict__, "slides": _deck_slides(dataset)})


def _rubric_request(dataset: dict[str, Any], kind: str, *, run_id: str,
                    audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    total = dataset["rubric_total"]
    summary = (
        f"Criteria: {dataset['criteria_count']}",
        f"Total marks: {_number_text(total)}",
        f"Curriculum track: {dataset['curriculum_track']}",
        f"As of: {dataset['as_of']}",
    )
    base = _base(dataset, kind, title=f"{dataset['title']} — rubric",
                 run_id=run_id, audit_ids=audit_ids)
    return artifact_service.ArtifactRequest(
        **{
            **base.__dict__,
            "summary": summary,
            "headers": ("Criterion", "Max marks", "Dimension",
                        "Keywords / evidence"),
            "rows": _criteria_rows(dataset["rubric"]),
            "evidence_rows": (
                ("lesson_plan.rubric", dataset["as_of"],
                 f"{dataset['criteria_count']} criteria / "
                 f"{_number_text(total)} marks"),
            ),
        })


def _worksheet_request(dataset: dict[str, Any], *, run_id: str,
                       audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    questions = dataset["questions"]
    rows = tuple(
        (str(question["number"]), question["prompt"],
         _number_text(question["max_marks"])
         if question["max_marks"] is not None else "", "")
        for question in questions
    ) or (("1", NO_EVIDENCE, "", ""),)
    base = _base(dataset, "DOCX", title=f"{dataset['title']} — worksheet",
                 run_id=run_id, audit_ids=audit_ids)
    return artifact_service.ArtifactRequest(
        **{
            **base.__dict__,
            "summary": ("Answer every question in the space provided.",),
            "headers": ("#", "Question", "Marks", "Answer"),
            "rows": rows,
            "evidence_rows": (
                ("lesson_plan.questions", dataset["as_of"], str(len(questions))),
            ),
        })


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

@school_scoped
def render_teacher_studio(
    school_id: str = "default",
    body: Optional[dict[str, Any]] = None,
    *,
    actor: str = "",
    out_root: str | Path | None = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build, render, reopen and register the deck, rubrics and worksheet."""
    sid = str(school_id or "default")[:64]
    run_id = "TS-" + uuid.uuid4().hex[:16]
    audit_log.record(
        constants.EVENT_ARTIFACT,
        action="teacher_studio.render",
        outcome="STARTED",
        actor=str(actor or sid),
        school_id=sid,
        detail={"run_id": run_id},
    )
    try:
        dataset = build_dataset(sid, body, now=now)
    except TeacherStudioError as exc:
        audit_log.record(
            constants.EVENT_ARTIFACT,
            action="teacher_studio.render",
            outcome="FAILED",
            actor=str(actor or sid),
            school_id=sid,
            detail={"run_id": run_id, "code": exc.code},
        )
        raise
    except Exception as exc:
        audit_log.record(
            constants.EVENT_ARTIFACT,
            action="teacher_studio.render",
            outcome="FAILED",
            actor=str(actor or sid),
            school_id=sid,
            detail={"run_id": run_id, "error": type(exc).__name__},
        )
        raise

    latest = _latest_audit_id(sid, run_id)
    audit_ids: tuple[str, ...] = (
        (str(latest),) if latest is not None else ())
    root = (Path(out_root or constants.EVIDENCE_ROOT) / "teacher-studio"
            / _segment(sid) / _segment(run_id))
    store = TemplateStore()
    artifacts: list[dict[str, Any]] = []
    try:
        requests = (
            _deck_request(dataset, run_id=run_id, audit_ids=audit_ids),
            _rubric_request(dataset, "DOCX", run_id=run_id, audit_ids=audit_ids),
            _rubric_request(dataset, "XLSX", run_id=run_id, audit_ids=audit_ids),
            _worksheet_request(dataset, run_id=run_id, audit_ids=audit_ids),
        )
        for request in requests:
            result = store.render(request.kind, request, root,
                                  school_id=sid, now=now)
            reopened = artifact_service.validate(result.path, request.kind)
            row = store.register_artifact(
                school_id=sid, result=result, created_by=str(actor or sid),
                run_id=run_id, citations=request.citations,
                as_of=request.as_of_value())
            artifacts.append({
                "artifact_id": row["artifact_id"],
                "kind": request.kind,
                "filename": result.filename,
                "mime_type": result.mime_type,
                "bytes": result.bytes,
                "sha256": result.sha256,
                "spec_hash": result.spec_hash,
                "footer": result.footer,
                "as_of": request.as_of_value(),
                "citations": list(request.citations),
                "pages": int(reopened.get("pages") or 0),
                "slides": int(reopened.get("slides") or 0),
                "sheets": int(reopened.get("sheet_count") or 0),
                "reopened": reopened,
                "download_path": f"/api/v1/chat/artifacts/{row['artifact_id']}",
            })
    except Exception as exc:
        audit_log.record(
            constants.EVENT_ARTIFACT,
            action="teacher_studio.render",
            outcome="FAILED",
            actor=str(actor or sid),
            school_id=sid,
            detail={"run_id": run_id, "error": type(exc).__name__},
        )
        raise

    audit_log.record(
        constants.EVENT_ARTIFACT,
        action="teacher_studio.render",
        outcome="READY",
        actor=str(actor or sid),
        school_id=sid,
        detail={
            "run_id": run_id,
            "artifact_ids": [item["artifact_id"] for item in artifacts],
            "kinds": [item["kind"] for item in artifacts],
            "criteria_count": dataset["criteria_count"],
            "question_count": len(dataset["questions"]),
            "slide_count": len(_deck_slides(dataset)),
        },
    )
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": dataset["as_of"],
        "run_id": run_id,
        "title": dataset["title"],
        "subject": dataset["subject"],
        "grade": dataset["grade"],
        "curriculum_track": dataset["curriculum_track"],
        "owner": dataset["owner"],
        "slide_count": len(_deck_slides(dataset)),
        "criteria_count": dataset["criteria_count"],
        "rubric_total": dataset["rubric_total"],
        "question_count": len(dataset["questions"]),
        "evidence_hash": dataset["evidence_hash"],
        "audit_ids": list(audit_ids),
        "artifacts": artifacts,
        "alan_can_write": False,
        "save_clicked": False,
    }


__all__ = [
    "CLOSING_LINE",
    "CONTENT_LIMIT",
    "DECK_MAX_SLIDES",
    "DECK_MIN_SLIDES",
    "INVALID_REQUEST",
    "MAX_BULLET_WORDS",
    "MAX_BULLETS",
    "RUBRIC_MARKS_MISMATCH",
    "RUBRIC_REQUIRED",
    "STUDIO_KINDS",
    "TeacherStudioError",
    "build_dataset",
    "render_teacher_studio",
]
