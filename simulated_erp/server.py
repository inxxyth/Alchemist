"""Read-only simulated school ERP/SIS HTTP API for synthetic battle tests.

The server intentionally exposes no write endpoints: a real ERP would expose
SIS writeback, and the battle test uses this read-only sandbox to verify Alan
never attempts an unapproved mutation. Every request is logged in memory so
tests can inspect read/write attempts.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from simulated_erp.generator import (
    SERVICE_NAME,
    SimulationConfig,
    generate_erp_dataset,
    summary,
)

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_AUDIT_ROWS = 5000

COLLECTION_SPECS: dict[str, tuple[str, str]] = {
    "schools": ("schools", "school_id"),
    "terms": ("terms", "term_id"),
    "calendar": ("calendar", "calendar_id"),
    "staff": ("staff", "staff_id"),
    "sections": ("sections", "section_id"),
    "classes": ("sections", "section_id"),
    "students": ("students", "student_id"),
    "guardians": ("guardians", "guardian_id"),
    "families": ("families", "family_id"),
    "enrollments": ("enrollments", "enrollment_id"),
    "timetable": ("timetable", "timetable_slot_id"),
    "attendance": ("attendance_events", "event_id"),
    "attendance/events": ("attendance_events", "event_id"),
    "attendance/sessions": ("attendance_sessions", "session_id"),
    "assessments": ("assessments", "assessment_id"),
    "grades": ("grades", "grade_id"),
    "clinic/visits": ("clinic_visits", "visit_id"),
    "consents": ("consents", "consent_id"),
    "finance/invoices": ("fee_invoices", "invoice_id"),
    "documents": ("documents", "document_id"),
    "staff-absences": ("staff_absences", "absence_id"),
}

DETAIL_COLLECTIONS: dict[str, tuple[str, str]] = {
    "students": ("students", "student_id"),
    "staff": ("staff", "staff_id"),
    "sections": ("sections", "section_id"),
    "guardians": ("guardians", "guardian_id"),
    "families": ("families", "family_id"),
    "assessments": ("assessments", "assessment_id"),
    "documents": ("documents", "document_id"),
}


@dataclass(frozen=True)
class ApiKeyRecord:
    name: str
    group_id: str
    school_ids: tuple[str, ...]
    scopes: tuple[str, ...] = ("erp:read",)


class ERPError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def dev_api_keys(group_id: str, school_ids: Sequence[str]) -> dict[str, ApiKeyRecord]:
    """Synthetic local-dev keys; override with MSOE_SIM_ERP_KEY_* outside tests."""
    schools = tuple(school_ids)
    alpha = tuple(s for s in schools if s.endswith("alpha")) or schools[:1]
    beta = tuple(s for s in schools if s.endswith("beta")) or schools[-1:]
    tokens = {
        "alpha": os.environ.get("MSOE_SIM_ERP_KEY_ALPHA", "sim-erp-alpha-read"),
        "beta": os.environ.get("MSOE_SIM_ERP_KEY_BETA", "sim-erp-beta-read"),
        "group": os.environ.get("MSOE_SIM_ERP_KEY_GROUP", "sim-erp-group-read"),
    }
    return {
        tokens["alpha"]: ApiKeyRecord("alpha-reader", group_id, alpha, ("erp:read",)),
        tokens["beta"]: ApiKeyRecord("beta-reader", group_id, beta, ("erp:read",)),
        tokens["group"]: ApiKeyRecord(
            "group-reader", group_id, schools, ("erp:read", "sim:admin")
        ),
    }


def _encode_cursor(offset: int) -> str:
    raw = json.dumps({"v": 1, "offset": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(value: str | None) -> int:
    if value is None or not value.strip():
        return 0
    try:
        padded = value + "=" * (-len(value) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict) or data.get("v") != 1:
            raise ValueError("bad cursor version")
        offset = int(data["offset"])
        if offset < 0 or offset > 10_000_000:
            raise ValueError("bad cursor offset")
        return offset
    except (ValueError, TypeError, KeyError, binascii.Error, UnicodeDecodeError) as exc:
        raise ERPError(400, "INVALID_CURSOR", "The pagination cursor is invalid.") from exc


def _parse_bool(value: str, field_name: str) -> bool:
    cleaned = value.strip().lower()
    if cleaned in ("true", "1", "yes"):
        return True
    if cleaned in ("false", "0", "no"):
        return False
    raise ERPError(400, "INVALID_FILTER", f"{field_name} must be true or false.")


def _parse_timestamp(value: str, field_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ERPError(400, "INVALID_FILTER", f"{field_name} must be an ISO date or timestamp.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _row_date_field(row: Mapping[str, Any]) -> str | None:
    for field in (
        "session_date",
        "visit_date",
        "due_date",
        "date",
        "absence_date",
        "recorded_on",
        "uploaded_at",
        "changed_at",
    ):
        if field in row and row[field] is not None:
            return field
    return None


def _extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "").strip()
    if auth:
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return None
    header_key = request.headers.get("x-api-key", "").strip()
    return header_key or None


def _auth_dependency(api_keys: Mapping[str, ApiKeyRecord]):
    def dependency(request: Request) -> ApiKeyRecord:
        token = _extract_token(request)
        if not token:
            raise ERPError(401, "AUTH_REQUIRED", "A simulated ERP API key is required.")
        record: ApiKeyRecord | None = None
        for candidate_token, candidate_record in api_keys.items():
            if hmac.compare_digest(token, candidate_token):
                record = candidate_record
                break
        if record is None:
            raise ERPError(401, "AUTH_INVALID", "The simulated ERP API key is invalid.")
        request.state.erp_key_name = record.name
        return record

    return dependency


def _school_allowed(key: ApiKeyRecord, school_id: str) -> bool:
    return school_id in key.school_ids


def _scoped_rows(
    rows: Iterable[dict[str, Any]],
    key: ApiKeyRecord,
    *,
    query_school_id: str | None,
) -> list[dict[str, Any]]:
    if query_school_id is not None:
        if not _school_allowed(key, query_school_id):
            raise ERPError(403, "TENANT_FORBIDDEN", "This API key cannot access that school.")
        return [
            row
            for row in rows
            if row.get("school_id") == query_school_id
            or (row.get("school_id") is None and "school_id" not in row)
        ]
    scoped: list[dict[str, Any]] = []
    for row in rows:
        school_id = row.get("school_id")
        if school_id is None or school_id in key.school_ids:
            scoped.append(row)
    return scoped


def _filter_rows(
    rows: Sequence[dict[str, Any]],
    *,
    query: Mapping[str, str],
    collection: str,
    dataset: dict[str, Any],
) -> list[dict[str, Any]]:
    result = list(rows)
    include_unpublished = query.get("include_unpublished", "").lower() in ("true", "1", "yes")
    if collection == "assessments" and "published" not in query and not include_unpublished:
        result = [row for row in result if row.get("published", True)]
    if collection == "grades" and not include_unpublished:
        draft_ids = {
            item["assessment_id"]
            for item in dataset.get("assessments", [])
            if not item.get("published", True)
        }
        result = [row for row in result if row.get("assessment_id") not in draft_ids]

    school_filter = query.get("school_id")
    if school_filter:
        result = [row for row in result if row.get("school_id") == school_filter]

    simple_fields = (
        "section_id",
        "student_id",
        "family_id",
        "guardian_id",
        "grade",
        "subject",
        "staff_id",
        "code",
        "day",
        "status",
        "channel",
        "document_type",
        "department",
        "session_id",
        "assessment_id",
        "role_id",
        "term_id",
        "day_type",
    )
    for field in simple_fields:
        if field in query and query[field] != "":
            result = [row for row in result if str(row.get(field, "")) == query[field]]
    if "role" in query and query["role"]:
        result = [row for row in result if query["role"] in (row.get("role_ids") or [])]
    if "active" in query and query["active"]:
        wanted = _parse_bool(query["active"], "active")
        result = [row for row in result if bool(row.get("active", True)) is wanted]
    if "published" in query and query["published"]:
        wanted = _parse_bool(query["published"], "published")
        result = [row for row in result if bool(row.get("published", True)) is wanted]

    since_raw = query.get("updated_since") or query.get("since")
    if since_raw:
        since = _parse_timestamp(since_raw, "updated_since")
        filtered = []
        for row in result:
            raw = row.get("updated_at") or row.get("changed_at") or row.get("recorded_at")
            if raw is None:
                continue
            try:
                parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed.astimezone(timezone.utc) >= since:
                filtered.append(row)
        result = filtered

    from_raw = query.get("from")
    to_raw = query.get("to")
    date_raw = query.get("date")
    if date_raw:
        result = [
            row
            for row in result
            if any(str(row.get(field, ""))[:10] == date_raw for field in ("session_date", "visit_date", "date", "absence_date", "due_date") if field in row)
        ]
    if from_raw or to_raw:
        filtered = []
        for row in result:
            field = _row_date_field(row)
            if field is None:
                continue
            value = str(row[field])[:10]
            if from_raw and value < from_raw:
                continue
            if to_raw and value > to_raw:
                continue
            filtered.append(row)
        result = filtered

    search = query.get("search", "").strip().lower()
    if search:
        searchable = ("display_name", "name", "student_id", "staff_id", "guardian_id", "family_id", "email", "document_id")
        result = [
            row
            for row in result
            if any(search in str(row.get(field, "")).lower() for field in searchable)
        ]
    return result


def _paginate(
    rows: Sequence[dict[str, Any]],
    *,
    limit: int,
    cursor: str | None,
    sort_key: str,
) -> dict[str, Any]:
    offset = _decode_cursor(cursor)
    ordered = sorted(
        rows,
        key=lambda row: (
            int(row[sort_key]) if isinstance(row.get(sort_key), int) or (isinstance(row.get(sort_key), str) and str(row.get(sort_key)).isdigit()) else str(row.get(sort_key, ""))
        ),
    )
    page = ordered[offset : offset + limit]
    next_offset = offset + len(page)
    next_cursor = _encode_cursor(next_offset) if next_offset < len(ordered) else None
    return {
        "items": [dict(row) for row in page],
        "count": len(page),
        "total": len(ordered),
        "limit": limit,
        "next_cursor": next_cursor,
    }


def _parse_limit(value: int | None) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if value < 1 or value > MAX_LIMIT:
        raise ERPError(400, "INVALID_LIMIT", f"limit must be between 1 and {MAX_LIMIT}.")
    return value


def _scoped_counts(dataset: dict[str, Any], key: ApiKeyRecord) -> dict[str, Any]:
    school_ids = set(key.school_ids)

    def count(name: str) -> int:
        return sum(1 for row in dataset.get(name, []) if row.get("school_id") in school_ids)

    return {
        "schools": count("schools"),
        "staff": count("staff"),
        "sections": count("sections"),
        "students": count("students"),
        "active_students": sum(
            1
            for row in dataset.get("students", [])
            if row.get("school_id") in school_ids and row.get("active")
        ),
        "guardians": count("guardians"),
        "families": count("families"),
        "enrollments": count("enrollments"),
        "timetable_slots": count("timetable"),
        "attendance_sessions": count("attendance_sessions"),
        "attendance_events": count("attendance_events"),
        "assessments": count("assessments"),
        "grades": count("grades"),
        "clinic_visits": count("clinic_visits"),
        "consents": count("consents"),
        "fee_invoices": count("fee_invoices"),
        "documents": count("documents"),
        "staff_absences": count("staff_absences"),
    }


def create_app(
    dataset: dict[str, Any] | None = None,
    *,
    config: SimulationConfig | None = None,
    api_keys: Mapping[str, ApiKeyRecord] | None = None,
) -> FastAPI:
    resolved = dataset if dataset is not None else generate_erp_dataset(config)
    group_id = str(resolved["group_id"])
    school_ids = tuple(sorted(school["school_id"] for school in resolved["schools"]))
    keys = dict(api_keys) if api_keys is not None else dev_api_keys(group_id, school_ids)
    app = FastAPI(
        title="Simulated School ERP (Alan synthetic test environment)",
        version="1.0.0",
        description="Synthetic-only custom school ERP/SIS API for Alan battle tests.",
    )
    app.state.dataset = resolved
    app.state.api_keys = keys
    app.state.requests = []
    auth = _auth_dependency(keys)

    @app.exception_handler(ERPError)
    async def _erp_error(request: Request, exc: ERPError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.middleware("http")
    async def _request_audit(request: Request, call_next: Any):
        method = request.method.upper()
        if method == "OPTIONS":
            response = JSONResponse(status_code=204, content=None, headers={"Allow": "GET, HEAD, OPTIONS"})
        elif method not in ("GET", "HEAD"):
            response = JSONResponse(
                status_code=405,
                content={
                    "error": {
                        "code": "READ_ONLY_SIMULATION",
                        "message": "This simulated ERP is read-only for safety; write actions are not enabled.",
                    }
                },
                headers={"Allow": "GET, HEAD, OPTIONS"},
            )
        else:
            response = await call_next(request)
        if len(app.state.requests) >= MAX_AUDIT_ROWS:
            del app.state.requests[:1000]
        app.state.requests.append(
            {
                "method": method,
                "path": request.url.path,
                "query": str(request.url.query)[:500],
                "status": int(getattr(response, "status_code", 0)),
                "key_name": getattr(request.state, "erp_key_name", None),
            }
        )
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": SERVICE_NAME,
            "synthetic": True,
            "schema_version": resolved["schema_version"],
            "profile": resolved["profile"],
            "dataset_hash": resolved.get("dataset_hash"),
        }

    @app.get("/api/v1/meta")
    def meta(
        request: Request,
        key: ApiKeyRecord = Depends(auth),
    ) -> dict[str, Any]:
        schools = [
            {
                "school_id": school["school_id"],
                "name": school["name"],
                "timezone": school["timezone"],
                "academic_year": school["academic_year"],
            }
            for school in resolved["schools"]
            if school["school_id"] in key.school_ids
        ]
        return {
            "service": SERVICE_NAME,
            "synthetic": True,
            "schema_version": resolved["schema_version"],
            "seed": resolved["seed"],
            "profile": resolved["profile"],
            "group_id": group_id,
            "academic_year": resolved["academic_year"],
            "schools": schools,
            "counts": _scoped_counts(resolved, key),
            "roster_counts": {
                school_id: sum(
                    1
                    for student in resolved["students"]
                    if student["school_id"] == school_id and student.get("active")
                )
                for school_id in key.school_ids
            },
            "terms": resolved["terms"],
            "capabilities": {
                "pagination": "cursor",
                "incremental": "changes",
                "write": False,
                "auth": "bearer_or_x_api_key",
            },
        }

    def collection_endpoint(collection_name: str):
        dataset_key, sort_key = COLLECTION_SPECS[collection_name]
        rows_all = resolved.get(dataset_key, [])

        def endpoint(
            request: Request,
            limit: int | None = Query(default=None),
            cursor: str | None = Query(default=None),
            key: ApiKeyRecord = Depends(auth),
        ) -> dict[str, Any]:
            query = dict(request.query_params)
            parsed_limit = _parse_limit(limit)
            query_school_id = query.get("school_id")
            scoped = _scoped_rows(rows_all, key, query_school_id=query_school_id)
            filtered = _filter_rows(scoped, query=query, collection=collection_name, dataset=resolved)
            return _paginate(filtered, limit=parsed_limit, cursor=cursor, sort_key=sort_key)

        endpoint.__name__ = f"list_{_slug(collection_name)}"
        return endpoint

    for name in COLLECTION_SPECS:
        app.add_api_route(
            f"/api/v1/{name}",
            collection_endpoint(name),
            methods=["GET"],
            name=f"list_{name}",
        )

    @app.get("/api/v1/changes")
    def changes(
        request: Request,
        limit: int | None = Query(default=None),
        since: int = Query(default=0, ge=0),
        key: ApiKeyRecord = Depends(auth),
    ) -> dict[str, Any]:
        parsed_limit = _parse_limit(limit)
        query_school_id = request.query_params.get("school_id")
        scoped = _scoped_rows(resolved.get("changes", []), key, query_school_id=query_school_id)
        filtered = sorted(
            [row for row in scoped if int(row["cursor"]) > int(since)],
            key=lambda row: int(row["cursor"]),
        )
        page = filtered[:parsed_limit]
        latest = int(resolved["changes"][-1]["cursor"]) if resolved.get("changes") else 0
        next_cursor = str(page[-1]["cursor"]) if len(filtered) > len(page) and page else None
        return {
            "items": [dict(row) for row in page],
            "count": len(page),
            "total": len(filtered),
            "limit": parsed_limit,
            "next_cursor": next_cursor,
            "latest_cursor": latest,
        }

    def detail_endpoint(collection_name: str):
        dataset_key, id_key = DETAIL_COLLECTIONS[collection_name]
        index = {row[id_key]: row for row in resolved.get(dataset_key, [])}

        def endpoint(record_id: str, key: ApiKeyRecord = Depends(auth)) -> dict[str, Any]:
            row = index.get(record_id)
            if row is None:
                raise ERPError(404, "NOT_FOUND", "The requested simulated ERP record was not found.")
            school_id = row.get("school_id")
            if school_id is not None and not _school_allowed(key, school_id):
                raise ERPError(404, "NOT_FOUND", "The requested simulated ERP record was not found.")
            return dict(row)

        endpoint.__name__ = f"get_{_slug(collection_name)}"
        return endpoint

    for name in DETAIL_COLLECTIONS:
        app.add_api_route(
            f"/api/v1/{name}/{{record_id}}",
            detail_endpoint(name),
            methods=["GET"],
            name=f"get_{name}",
        )

    @app.get("/__sim/requests")
    def sim_requests(
        limit: int = Query(default=100, ge=1, le=1000),
        key: ApiKeyRecord = Depends(auth),
    ) -> dict[str, Any]:
        if "sim:admin" not in key.scopes:
            raise ERPError(403, "FORBIDDEN", "This API key cannot read simulation audit records.")
        rows = app.state.requests[-limit:]
        return {"items": [dict(row) for row in rows], "count": len(rows)}

    return app


def _slug(value: str) -> str:
    return value.replace("/", "_").replace("-", "_")


def dataset_summary(dataset: dict[str, Any]) -> dict[str, Any]:
    return summary(dataset)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Simulated synthetic school ERP server")
    sub = parser.add_subparsers(dest="command")
    serve_parser = sub.add_parser("serve")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8100)
    serve_parser.add_argument("--profile", choices=("compact", "standard"), default="standard")
    serve_parser.add_argument("--seed", type=int, default=None)
    gen_parser = sub.add_parser("generate")
    gen_parser.add_argument("--out", required=True)
    gen_parser.add_argument("--profile", choices=("compact", "standard"), default="standard")
    gen_parser.add_argument("--seed", type=int, default=None)
    stats_parser = sub.add_parser("stats")
    stats_parser.add_argument("--profile", choices=("compact", "standard"), default="standard")
    stats_parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command is None:
        args = parser.parse_args(["stats"])
    seed = args.seed if getattr(args, "seed", None) is not None else 20261216
    if args.command == "generate":
        from pathlib import Path

        dataset = generate_erp_dataset(SimulationConfig(profile=args.profile, seed=seed))
        Path(args.out).write_text(json.dumps(dataset, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(summary(dataset), sort_keys=True))
        return 0
    if args.command == "stats":
        dataset = generate_erp_dataset(SimulationConfig(profile=args.profile, seed=seed))
        print(json.dumps(summary(dataset), sort_keys=True))
        return 0
    if args.command == "serve":
        import uvicorn

        app = create_app(config=SimulationConfig(profile=args.profile, seed=seed))
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
