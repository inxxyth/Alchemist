"""Tenant-scoped reads over the ``chat_artifacts`` registry (Day 10).

The registry stores metadata, not a filesystem path.  The directory is derived
from the immutable ``run_id`` that is already in the row, so the download path
stays a function of stored data and no new path column is needed:

* ``SEN-*`` — the Day 9 SEN binder pack, under ``evidence/alan/binder/...``;
* ``TS-*``  — the Day 10 Teacher Studio pack, under
  ``evidence/alan/teacher-studio/...``;
* anything else — the legacy ``binder`` root, which is where the only existing
  registrations live.

The filename always comes from the database row and is checked to be a
basename; a malformed row cannot escape its tenant/run directory.  The list
and detail responses are built by reopening the file with
:func:`alan.artifact_service.validate`, so the viewer shows what the library
actually sees (page/slide/sheet counts, headings, footer, macro and external
link flags), never a trust-me value.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import psycopg2
import psycopg2.extras

from db_config import pg_connect
from tenant_context import school_scoped

from . import artifact_service, constants

PG_CONNECT_TIMEOUT = 5

#: Run-id prefix -> evidence subdirectory.  The prefix is part of the immutable
#: run id, so the mapping cannot drift between the render and the download.
_SUBDIR_BY_PREFIX: tuple[tuple[str, str], ...] = (
    ("TS-", "teacher-studio"),
    ("SEN-", "binder"),
    ("CAMP-", "campaigns"),
)
_DEFAULT_SUBDIR = "binder"


class ArtifactRegistryError(ValueError):
    """A registry row cannot be resolved to a safe file path."""


def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


def subdir_for(row: dict[str, Any]) -> str:
    """The evidence subdirectory for a registered row, from its run id."""
    run_id = str(row.get("run_id") or "")
    for prefix, subdir in _SUBDIR_BY_PREFIX:
        if run_id.startswith(prefix):
            return subdir
    return _DEFAULT_SUBDIR


def _artifact_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    citations = out.get("citations")
    if not isinstance(citations, list):
        citations = []
    out["citations"] = [str(item) for item in citations if str(item).strip()]
    for key in ("created_at", "expires_at"):
        value = out.get(key)
        if hasattr(value, "isoformat"):
            out[key] = value.isoformat()
    out["bytes"] = int(out.get("bytes") or 0)
    out["status"] = str(out.get("status") or "READY")
    return out


@school_scoped
def get_artifact(school_id: str, artifact_id: str) -> Optional[dict[str, Any]]:
    """One registered artifact, scoped to the caller's school."""
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT artifact_id, school_id, thread_id, run_id, kind, "
                "filename, mime_type, bytes, sha256, template_id, "
                "template_version, spec_hash, citations, as_of, status, "
                "created_by, created_at FROM chat_artifacts "
                "WHERE school_id=%s AND artifact_id=%s",
                (str(school_id or "default")[:64], str(artifact_id or "")[:24]),
            )
            row = cur.fetchone()
            return _artifact_row(dict(row)) if row else None
    finally:
        conn.close()


@school_scoped
def list_artifacts(school_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """The caller's artifacts, newest first."""
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT artifact_id, school_id, thread_id, run_id, kind, "
                "filename, mime_type, bytes, sha256, template_id, "
                "template_version, spec_hash, citations, as_of, status, "
                "created_by, created_at FROM chat_artifacts "
                "WHERE school_id=%s "
                "ORDER BY created_at DESC, artifact_id DESC LIMIT %s",
                (str(school_id or "default")[:64], max(1, min(int(limit), 200))),
            )
            return [_artifact_row(dict(row)) for row in cur.fetchall()]
    finally:
        conn.close()


def artifact_path(row: dict[str, Any],
                  out_root: str | Path | None = None) -> Path:
    """The stored path for a registered artifact.

    The filename is taken from the database row, never from a request; the
    final component is checked to be a basename and the resolved path is
    checked to stay inside the tenant/run directory.
    """
    filename = str(row.get("filename") or "")
    if not filename or Path(filename).name != filename:
        raise ArtifactRegistryError("artifact filename is not a basename")
    base = (Path(out_root or constants.EVIDENCE_ROOT)
            / subdir_for(row)
            / _segment(row.get("school_id"))
            / _segment(row.get("run_id")))
    path = (base / filename).resolve()
    if base.resolve() not in path.parents:
        raise ArtifactRegistryError("artifact path escapes its run directory")
    if not path.is_file():
        raise ArtifactRegistryError("artifact file is missing")
    return path


def describe(row: dict[str, Any],
             out_root: str | Path | None = None) -> dict[str, Any]:
    """A row plus the counts and flags a viewer can show.

    A missing or unreadable file is reported as ``available: false`` rather
    than raised: one stale registry row must not take down the whole list.
    """
    detail = dict(row)
    detail["download_path"] = f"/api/v1/chat/artifacts/{row.get('artifact_id')}"
    detail.update(
        pages=0,
        slides=0,
        sheets=0,
        headings=[],
        sheet_names=[],
        footer="",
        has_macros=False,
        has_external_links=False,
        available=False,
    )
    try:
        path = artifact_path(row, out_root)
        report = artifact_service.validate(path, str(row.get("kind") or ""))
    except (ArtifactRegistryError, artifact_service.ArtifactError, OSError,
            ValueError):
        return detail

    sheet_names = report.get("sheets")
    if not isinstance(sheet_names, list):
        sheet_names = []
    detail.update(
        pages=int(report.get("pages") or 0),
        slides=int(report.get("slides") or 0),
        sheets=int(report.get("sheet_count") or len(sheet_names)),
        headings=list(report.get("headings") or []),
        sheet_names=[str(name) for name in sheet_names],
        footer=str(report.get("footer") or ""),
        has_macros=bool(report.get("has_macros")),
        has_external_links=bool(report.get("has_external_links")),
        available=True,
    )
    return detail


__all__ = [
    "ArtifactRegistryError",
    "artifact_path",
    "describe",
    "get_artifact",
    "list_artifacts",
    "subdir_for",
]
