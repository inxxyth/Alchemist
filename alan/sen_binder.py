"""M4 — SEN binder and inspection evidence pack (Day 9).

The binder is a deterministic pack over the school's existing SEN rows:

* ``sis_adapter.get_sen_compliance_gaps`` supplies every profile and the three
  regulator-visible exception classes (IEP overdue, intervention gap, PASS
  unsynced);
* every number in the summary is the length of a list built from those rows, or
  a count over them;
* the DOCX, XLSX and PDF are rendered by :mod:`alan.artifact_service` and
  reopened with :func:`artifact_service.validate` before the result is returned;
* each file is registered in ``chat_artifacts`` under a school-scoped artifact
  id, and the footer carries the audit ids for the render plus the source sync
  events.  No file, approval or outbox row is created without the registry row.

No policy clause is invented: the pack states the loaded ``policy_pack_version``
and leaves the clause citations to the inclusion report.  No model is called.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import psycopg2
import psycopg2.extras

import audit_log
import sis_adapter

from db_config import pg_connect
from tenant_context import school_scoped

from . import artifact_service, constants, evidence
from .templates import TemplateStore

PG_CONNECT_TIMEOUT = 5
BINDER_KINDS: tuple[str, ...] = ("DOCX", "XLSX", "PDF")
MAX_PROFILES = 500
NO_EVIDENCE_CODE = "SEN_BINDER_NO_EVIDENCE"
TOO_LARGE_CODE = "SEN_BINDER_TOO_LARGE"

_SOURCE_ACTIONS = ("inclusion.profile.upsert", "inclusion.intervention.record")


class SenBinderError(ValueError):
    """The pack cannot be built without losing or inventing a row."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _scalar(sql: str, params: tuple[Any, ...] = ()) -> Any:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


@school_scoped
def _latest_audit_id(school_id: str, run_id: str) -> Optional[int]:
    value = _scalar(
        "SELECT id FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='sen.binder.render' "
        "AND detail->>'run_id'=%s ORDER BY id DESC LIMIT 1",
        (school_id, constants.EVENT_ARTIFACT, run_id),
    )
    return int(value) if value is not None else None


@school_scoped
def _source_audit_ids(school_id: str,
                      student_ids: Iterable[int]) -> tuple[str, ...]:
    ids = sorted({int(item) for item in student_ids})
    if not ids:
        return ()
    rows = _rows(
        "SELECT id FROM audit_log WHERE school_id=%s AND event_type='sync_run' "
        "AND action = ANY(%s) AND detail->>'student_id' = ANY(%s) "
        "ORDER BY id DESC LIMIT 3",
        (school_id, list(_SOURCE_ACTIONS), [str(item) for item in ids]),
    )
    return tuple(str(row["id"]) for row in rows)


def _evidence_hash(profiles: list[dict[str, Any]],
                   gaps: list[dict[str, Any]]) -> str:
    canonical = {
        "profiles": [
            (row.get("sen_id"), row.get("student_id"), row.get("tier"),
             row.get("iep_review_date"), row.get("pass_sync_status"))
            for row in profiles
        ],
        "gaps": [
            (row.get("sen_id"), row.get("student_id"), row.get("risk_type"))
            for row in gaps
        ],
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def build_dataset(
    school_id: str = "default",
    *,
    grade_level: Optional[int] = None,
    student_id: Optional[int] = None,
    reference_date: Optional[date] = None,
) -> dict[str, Any]:
    """Every profile and gap in scope, with the rows behind each count."""
    sid = str(school_id or "default")[:64]
    if grade_level is not None and not 1 <= int(grade_level) <= 12:
        raise SenBinderError("INVALID_GRADE", "grade_level must be 1–12")
    as_of = datetime.now(timezone.utc).isoformat()
    report = sis_adapter.get_sen_compliance_gaps(sid, reference_date)
    profiles = list(report.get("profiles") or [])
    gaps = list(report.get("gaps") or [])
    if grade_level is not None:
        grade = int(grade_level)
        profiles = [row for row in profiles
                    if int(row.get("grade_level") or 0) == grade]
        gaps = [row for row in gaps
                if int(row.get("grade_level") or 0) == grade]
    if student_id is not None:
        target = int(student_id)
        profiles = [row for row in profiles
                    if int(row.get("student_id") or 0) == target]
        gaps = [row for row in gaps
                if int(row.get("student_id") or 0) == target]
    if len(profiles) > MAX_PROFILES:
        raise SenBinderError(
            TOO_LARGE_CODE,
            (f"{len(profiles)} profiles is over the {MAX_PROFILES}-profile "
             "binder cap; narrow the grade or student scope."),
        )

    counts = Counter(str(gap["risk_type"]) for gap in gaps)
    scope = {
        "grade_level": int(grade_level) if grade_level is not None else None,
        "student_id": int(student_id) if student_id is not None else None,
    }
    if not profiles:
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "as_of": as_of,
            "reference_date": report.get("reference_date"),
            "scope": scope,
            "profile_count": 0,
            "gap_count": 0,
            "counts": {},
            "profiles": [],
            "gaps": [],
            "message": "No SEN profile matches this scope.",
            "alan_can_write": False,
        }

    summary = [
        f"{len(profiles)} SEN profile(s) in scope"
        + (f" for Grade {grade_level}" if grade_level is not None else "")
        + (f" for student {student_id}" if student_id is not None else "")
        + ".",
        f"{len(gaps)} regulator-visible gap(s).",
    ]
    for code in sorted(counts):
        summary.append(f"{code}: {counts[code]}")
    version = evidence.pack_version(sid)
    if version:
        summary.append(f"Policy pack {version[:19]}…")

    profile_rows = [
        (
            "PROFILE",
            str(row.get("source_student_id") or row.get("student_id") or ""),
            f"Grade {row.get('grade_level')}",
            row.get("sen_category"),
            f"Tier {row.get('tier')}",
            row.get("iep_review_date"),
            f"{float(row.get('individual_assistant_hours') or 0):g}h · "
            f"PASS {row.get('pass_sync_status')}",
            f"sen_profiles:{row.get('sen_id')}",
        )
        for row in profiles
    ]
    gap_rows = [
        (
            "GAP",
            str(row.get("source_student_id") or row.get("student_id") or ""),
            f"Grade {row.get('grade_level')}",
            row.get("risk_type"),
            "",
            "",
            json.dumps(row.get("detail") or {}, sort_keys=True),
            f"sen_profiles:{row.get('sen_id')}",
        )
        for row in gaps
    ]
    evidence_rows = [
        (
            f"sen_profiles.sen_id={row.get('sen_id')}",
            str(row.get("iep_review_date") or ""),
            f"student {row.get('source_student_id') or row.get('student_id')} "
            f"tier {row.get('tier')}",
        )
        for row in profiles
    ]
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": as_of,
        "reference_date": report.get("reference_date"),
        "scope": scope,
        "profile_count": len(profiles),
        "gap_count": len(gaps),
        "counts": dict(sorted(counts.items())),
        "profiles": profiles,
        "gaps": gaps,
        "summary": summary,
        "profile_rows": profile_rows,
        "gap_rows": gap_rows,
        "evidence_rows": evidence_rows,
        "evidence_hash": _evidence_hash(profiles, gaps),
        "policy_pack_version": version,
        "source": {
            "table": "sen_profiles",
            "profile_rows": len(profiles),
            "gap_rows": len(gaps),
            "gap_counts": dict(sorted(counts.items())),
            "sen_ids": [int(row["sen_id"]) for row in profiles],
        },
        "alan_can_write": False,
    }


def _request(dataset: dict[str, Any], kind: str, *, run_id: str,
             actor: str, audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    grade = (f"Grade {dataset['scope']['grade_level']}"
             if dataset["scope"]["grade_level"] is not None else "All grades")
    title = f"SEN binder — {grade}"
    rows = tuple(dataset["profile_rows"]) + tuple(dataset["gap_rows"])
    headers = ("Record", "Student ref", "Grade", "Category / risk", "Tier",
               "IEP review", "Detail", "Source row")
    return artifact_service.ArtifactRequest(
        kind=kind,
        title=title,
        school_id=dataset["school_id"],
        run_id=run_id,
        as_of=dataset["as_of"],
        subject="SEN / inclusion",
        grade=grade,
        owner=actor,
        summary=tuple(dataset["summary"]),
        headers=headers,
        rows=rows,
        evidence_rows=tuple(dataset["evidence_rows"]),
        citations=(),
        evidence_hash=dataset["evidence_hash"],
        audit_ids=audit_ids,
    )


@school_scoped
def render_binder(
    school_id: str = "default",
    *,
    grade_level: Optional[int] = None,
    student_id: Optional[int] = None,
    reference_date: Optional[date] = None,
    actor: str = "",
    out_root: str | Path | None = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build, render, reopen and register the DOCX/XLSX/PDF pack."""
    dataset = build_dataset(
        school_id, grade_level=grade_level, student_id=student_id,
        reference_date=reference_date,
    )
    if dataset["status"] != "OK":
        return dataset

    sid = dataset["school_id"]
    as_of = dataset["as_of"]
    run_id = "SEN-" + uuid.uuid4().hex[:16]
    scope = dataset["scope"]
    audit_log.record(
        constants.EVENT_ARTIFACT,
        action="sen.binder.render",
        outcome="STARTED",
        actor=str(actor or sid),
        school_id=sid,
        detail={
            "run_id": run_id,
            "profile_count": dataset["profile_count"],
            "gap_count": dataset["gap_count"],
            "scope": scope,
        },
    )
    latest = _latest_audit_id(sid, run_id)
    source_ids = _source_audit_ids(
        sid, (row["student_id"] for row in dataset["profiles"]))
    audit_ids = tuple(filter(None, [
        str(latest) if latest is not None else "",
        *source_ids,
    ]))

    root = Path(out_root or constants.EVIDENCE_ROOT) / "binder" / _segment(sid) / _segment(run_id)
    store = TemplateStore()
    artifacts: list[dict[str, Any]] = []
    try:
        for kind in BINDER_KINDS:
            request = _request(dataset, kind, run_id=run_id, actor=actor,
                               audit_ids=audit_ids)
            result = store.render(kind, request, root, school_id=sid, now=now)
            reopened = artifact_service.validate(result.path, kind)
            row = store.register_artifact(
                school_id=sid, result=result, created_by=str(actor or sid),
                run_id=run_id)
            artifacts.append({
                "artifact_id": row["artifact_id"],
                "kind": kind,
                "filename": result.filename,
                "mime_type": result.mime_type,
                "bytes": result.bytes,
                "sha256": result.sha256,
                "spec_hash": result.spec_hash,
                "footer": result.footer,
                "reopened": reopened,
                "download_path": f"/api/v1/chat/artifacts/{row['artifact_id']}",
            })
    except Exception as exc:
        audit_log.record(
            constants.EVENT_ARTIFACT,
            action="sen.binder.render",
            outcome="FAILED",
            actor=str(actor or sid),
            school_id=sid,
            detail={"run_id": run_id, "error": type(exc).__name__},
        )
        raise

    audit_log.record(
        constants.EVENT_ARTIFACT,
        action="sen.binder.render",
        outcome="READY",
        actor=str(actor or sid),
        school_id=sid,
        detail={
            "run_id": run_id,
            "artifact_ids": [item["artifact_id"] for item in artifacts],
            "profile_count": dataset["profile_count"],
            "gap_count": dataset["gap_count"],
            "audit_ids": list(audit_ids),
            "scope": scope,
        },
    )
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": as_of,
        "run_id": run_id,
        "scope": scope,
        "profile_count": dataset["profile_count"],
        "gap_count": dataset["gap_count"],
        "counts": dataset["counts"],
        "evidence_hash": dataset["evidence_hash"],
        "audit_ids": list(audit_ids),
        "artifacts": artifacts,
        "policy_pack_version": dataset.get("policy_pack_version"),
        "alan_can_write": False,
    }


@school_scoped
def get_artifact(school_id: str, artifact_id: str) -> Optional[dict[str, Any]]:
    """One registered artifact, scoped to the caller's school."""
    rows = _rows(
        "SELECT artifact_id, school_id, run_id, kind, filename, mime_type, "
        "bytes, sha256, status, created_by, created_at FROM chat_artifacts "
        "WHERE school_id=%s AND artifact_id=%s",
        (str(school_id or "default")[:64], str(artifact_id or "")[:24]),
    )
    return rows[0] if rows else None


def artifact_path(row: dict[str, Any],
                  out_root: str | Path | None = None) -> Path:
    """The stored path for a registered binder artifact.

    The filename is taken from the database row, never from a request; the
    final component is checked to be a basename so a malformed row cannot
    escape the binder directory.
    """
    filename = str(row.get("filename") or "")
    if not filename or Path(filename).name != filename:
        raise SenBinderError("INVALID_ARTIFACT", "artifact filename is not a basename")
    base = (Path(out_root or constants.EVIDENCE_ROOT) / "binder"
            / _segment(row.get("school_id")) / _segment(row.get("run_id")))
    path = base / filename
    if not path.is_file():
        raise SenBinderError("ARTIFACT_MISSING", "artifact file is missing")
    return path


__all__ = [
    "BINDER_KINDS",
    "MAX_PROFILES",
    "NO_EVIDENCE_CODE",
    "SenBinderError",
    "TOO_LARGE_CODE",
    "artifact_path",
    "build_dataset",
    "get_artifact",
    "render_binder",
]
