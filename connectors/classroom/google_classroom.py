"""Read-only Google Classroom sync with untrusted-content and PII guards.

Reuses the certified Google Workspace credential env names.  Writes are never
available: the adapter inherits the Gate-only ConnectorAdapter contract.
Announcements and coursework are marked untrusted; prompt/log views quarantine
instruction-like content and redact helper names/emails before exposure.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, Mapping, Optional

from alan_platform.pii import scrub_text
from connectors.certified.providers import PROVIDER_PROFILES, ConnectorConfigError
from connectors.sdk.adapter import ConnectorAdapter, ConnectorError
from connectors.sdk.http_client import (
    BearerAuth,
    HttpClientError,
    SdkHttpClient,
    Transport,
    UrllibTransport,
)
from connectors.sdk.manifest import ConnectorManifest
from domain_engines.memory.service import scan_for_injection

_PROFILE = PROVIDER_PROFILES["google_workspace"]
BASE_URL_ENV = _PROFILE.base_url_env
TOKEN_ENV = _PROFILE.token_env
DEFAULT_BASE_URL = "https://classroom.googleapis.com"
_COURSE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_READ_ENTITIES = (
    "courses",
    "teachers",
    "students",
    "roster",
    "coursework",
    "announcements",
)
_ENTITY_PATHS = {
    "teachers": "teachers",
    "students": "students",
    "coursework": "courseWork",
    "announcements": "announcements",
}
_ENTITY_KEYS = {
    "courses": "courses",
    "teachers": "teachers",
    "students": "students",
    "coursework": "courseWork",
    "announcements": "announcements",
}


class ClassroomSyncError(ConnectorError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _utc_iso(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        return value
    return ""


def _normalize_course(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "name": str(raw.get("name") or ""),
        "state": str(raw.get("courseState") or raw.get("state") or ""),
        "owner_id": str(raw.get("ownerId") or ""),
        "alternate_link": str(raw.get("alternateLink") or ""),
        "updated_at": _utc_iso(raw.get("updateTime") or raw.get("creationTime")),
    }


def _normalize_person(raw: Mapping[str, Any], *, course_id: str, role: str) -> dict[str, Any]:
    profile = raw.get("profile") if isinstance(raw.get("profile"), Mapping) else {}
    name = profile.get("name") if isinstance(profile.get("name"), Mapping) else {}
    user_id = str(raw.get("userId") or profile.get("id") or "")
    full_name = str(name.get("fullName") or "")
    return {
        "id": user_id or f"{course_id}:{role}",
        "course_id": str(raw.get("courseId") or course_id),
        "user_id": user_id,
        "role": role,
        "full_name": full_name,
        "given_name": str(name.get("givenName") or ""),
        "family_name": str(name.get("familyName") or ""),
        "email": str(profile.get("emailAddress") or ""),
        "updated_at": "",
    }


def _scan_findings(*texts: str) -> tuple[str, ...]:
    findings: list[str] = []
    for text in texts:
        for finding in scan_for_injection(text or ""):
            if finding not in findings:
                findings.append(finding)
    return tuple(findings)


def _normalize_content(
    raw: Mapping[str, Any], *, course_id: str, kind: str
) -> dict[str, Any]:
    if kind == "coursework":
        title = str(raw.get("title") or "")
        body = str(raw.get("description") or "")
        row: dict[str, Any] = {
            "id": str(raw.get("id") or ""),
            "course_id": str(raw.get("courseId") or course_id),
            "title": title,
            "description": body,
            "state": str(raw.get("state") or ""),
            "work_type": str(raw.get("workType") or ""),
            "max_points": raw.get("maxPoints"),
            "alternate_link": str(raw.get("alternateLink") or ""),
            "created_at": _utc_iso(raw.get("creationTime")),
            "updated_at": _utc_iso(raw.get("updateTime")),
        }
    else:
        title = ""
        body = str(raw.get("text") or "")
        row = {
            "id": str(raw.get("id") or ""),
            "course_id": str(raw.get("courseId") or course_id),
            "text": body,
            "state": str(raw.get("state") or ""),
            "alternate_link": str(raw.get("alternateLink") or ""),
            "created_at": _utc_iso(raw.get("creationTime")),
            "updated_at": _utc_iso(raw.get("updateTime")),
        }
    row["untrusted"] = True
    row["injection_findings"] = _scan_findings(title, body)
    return row


class GoogleClassroomAdapter(ConnectorAdapter):
    """Read-only Classroom course/roster/coursework/announcement reader."""

    def __init__(
        self,
        *,
        env: Mapping[str, str],
        transport: Optional[Transport] = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff_base: float = 0.2,
        sleep: Callable[[float], None] = None,  # type: ignore[assignment]
    ) -> None:
        import time as _time

        self.manifest = ConnectorManifest(
            connector_id="google_classroom",
            version="1.0.0",
            owner="Alan connectors",
            tier=1,
            auth_methods=("oauth2",),
            scopes=(
                "classroom.courses.readonly",
                "classroom.rosters.readonly",
                "classroom.announcements.readonly",
                "classroom.profile.emails",
            ),
            data_classes=("D1", "D2", "D3"),
            field_pii_map={
                "user_id": "D3",
                "full_name": "D3",
                "given_name": "D3",
                "family_name": "D3",
                "email": "D3",
                "course_id": "D1",
            },
            read_entities=_READ_ENTITIES,
            write_actions=(),
            webhook_support=False,
            rate_limits={"requests_per_minute": 60},
            pagination=True,
            backfill=False,
            test_sandbox=True,
            health_checks=("courses.list",),
            known_limitations=("read-only Google Classroom sync; topics need extra scope",),
            certification_status="sandbox-contract",
        )
        self._env = dict(env)
        self._transport = transport if transport is not None else UrllibTransport()
        self._timeout = float(timeout)
        self._max_retries = int(max_retries)
        self._backoff_base = float(backoff_base)
        self._sleep = sleep if sleep is not None else _time.sleep
        if self._timeout <= 0 or self._max_retries < 0 or self._backoff_base < 0:
            raise ConnectorConfigError(
                "timeout and retry settings are invalid", code="CONFIG_ERROR"
            )

    def __repr__(self) -> str:
        return "GoogleClassroomAdapter(connector_id='google_classroom')"

    def _base_url(self) -> str:
        raw = str(self._env.get(BASE_URL_ENV, "")).strip() or DEFAULT_BASE_URL
        if not raw.startswith("https://") and not raw.startswith("http://127.0.0.1"):
            raise ConnectorConfigError(
                "Google Classroom base URL must use https.", code="CONNECTOR_CONFIG_INVALID"
            )
        return raw.rstrip("/")

    def _token(self) -> str:
        token = str(self._env.get(TOKEN_ENV, "")).strip()
        if not token:
            raise ConnectorConfigError(
                f"Google Classroom credentials are not configured ({TOKEN_ENV}).",
                code="CONNECTOR_AUTH_NOT_CONFIGURED",
            )
        return token

    def _client(self) -> SdkHttpClient:
        return SdkHttpClient(
            transport=self._transport,
            base_url=self._base_url(),
            auth=BearerAuth(token=self._token()),
            timeout=self._timeout,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            sleep=self._sleep,
            default_headers={"user-agent": "alan-connector/1.0"},
        )

    def health(self) -> Mapping[str, Any]:
        try:
            client = self._client()
            client.request_json(
                "GET", "/v1/courses", params={"courseStates": "ACTIVE", "pageSize": 1}
            )
        except ConnectorConfigError as exc:
            return {
                "status": "not-configured",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": exc.code,
            }
        except (HttpClientError, ClassroomSyncError) as exc:
            return {
                "status": "unhealthy",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": getattr(exc, "code", "CONNECTOR_ERROR"),
            }
        except Exception as exc:  # health never raises or prints secrets
            return {
                "status": "unhealthy",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": type(exc).__name__,
            }
        return {
            "status": "healthy",
            "connector_id": self.manifest.connector_id,
            "tier": 1,
        }

    @staticmethod
    def _require_course_id(course_id: Optional[str]) -> str:
        cleaned = str(course_id or "").strip()
        if not cleaned:
            raise ClassroomSyncError(
                "A course_id is required for this Google Classroom entity.",
                code="COURSE_ID_REQUIRED",
            )
        if not _COURSE_ID_RE.match(cleaned):
            raise ClassroomSyncError(
                "The Google Classroom course reference is malformed.",
                code="COURSE_ID_INVALID",
            )
        return cleaned

    def _list(
        self, path: str, *, items_key: str, params: Mapping[str, Any], limit: int
    ) -> tuple[Mapping[str, Any], ...]:
        client = self._client()
        try:
            raw_rows = client.paginate(
                path,
                items_key=items_key,
                next_key="nextPageToken",
                cursor_param="pageToken",
                allow_missing_items=True,
                params=params,
                max_items=max(1, int(limit)),
            )
        except HttpClientError as exc:
            if exc.status in (403, 404):
                raise ClassroomSyncError(
                    "Google Classroom denied access to that course or resource.",
                    code="COURSE_ACCESS_DENIED",
                ) from exc
            raise ConnectorError(
                f"Google Classroom read failed ({exc.code})."
            ) from exc
        return tuple(dict(row) for row in raw_rows if isinstance(row, Mapping))[: max(0, int(limit))]

    def _read_course_list(self, limit: int) -> tuple[Mapping[str, Any], ...]:
        raw = self._list(
            "/v1/courses",
            items_key="courses",
            params={"courseStates": "ACTIVE", "pageSize": max(1, min(int(limit), 100))},
            limit=limit,
        )
        return tuple(_normalize_course(row) for row in raw)

    def _read_course_resource(
        self, entity: str, course_id: str, limit: int
    ) -> tuple[Mapping[str, Any], ...]:
        resource = _ENTITY_PATHS[entity]
        raw = self._list(
            f"/v1/courses/{course_id}/{resource}",
            items_key=_ENTITY_KEYS[entity],
            params={"pageSize": max(1, min(int(limit), 100))},
            limit=limit,
        )
        if entity in ("teachers", "students"):
            role = "teacher" if entity == "teachers" else "student"
            return tuple(
                _normalize_person(row, course_id=course_id, role=role) for row in raw
            )
        kind = "coursework" if entity == "coursework" else "announcement"
        return tuple(
            _normalize_content(row, course_id=course_id, kind=kind) for row in raw
        )

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
        course_id: Optional[str] = None,
    ) -> tuple[Mapping[str, Any], ...]:
        if entity not in _READ_ENTITIES:
            raise ConnectorError(f"entity {entity!r} is not declared by {self.manifest.connector_id}")
        bounded = max(0, int(limit))
        if entity == "courses":
            rows = self._read_course_list(bounded)
            if since:
                rows = tuple(row for row in rows if str(row.get("updated_at", "")) >= str(since))
            return rows[:bounded]
        cid = self._require_course_id(course_id)
        if entity == "roster":
            teachers = self._read_course_resource("teachers", cid, bounded)
            students = self._read_course_resource("students", cid, bounded)
            return (teachers + students)[:bounded]
        return self._read_course_resource(entity, cid, bounded)

    def read_course(self, course_id: str, *, limit: int = 100) -> dict[str, Any]:
        cid = self._require_course_id(course_id)
        client = self._client()
        try:
            raw_course = client.request_json("GET", f"/v1/courses/{cid}")
        except HttpClientError as exc:
            if exc.status in (403, 404):
                raise ClassroomSyncError(
                    "Google Classroom denied access to that course or resource.",
                    code="COURSE_ACCESS_DENIED",
                ) from exc
            raise ConnectorError(
                f"Google Classroom read failed ({exc.code})."
            ) from exc
        if not isinstance(raw_course, Mapping):
            raise ConnectorError("Google Classroom returned an invalid course payload.")
        course = _normalize_course(raw_course)
        teachers = self._read_course_resource("teachers", cid, limit)
        students = self._read_course_resource("students", cid, limit)
        coursework = self._read_course_resource("coursework", cid, limit)
        announcements = self._read_course_resource("announcements", cid, limit)
        quarantined = tuple(
            row["id"]
            for row in (*coursework, *announcements)
            if row.get("injection_findings")
        )
        return {
            "course": course,
            "teachers": teachers,
            "students": students,
            "coursework": coursework,
            "announcements": announcements,
            "untrusted_content": True,
            "read_only": True,
            "quarantined_ids": quarantined,
        }

    @staticmethod
    def _scrub(text: str, extra_terms: tuple[str, ...]) -> str:
        return scrub_text(text or "", extra_terms=extra_terms).text

    def prompt_context(self, sync: Mapping[str, Any]) -> dict[str, Any]:
        """Return a PII-scrubbed, injection-quarantined view safe for prompts/logs."""
        teachers = tuple(sync.get("teachers") or ())
        students = tuple(sync.get("students") or ())
        terms: list[str] = []
        for person in (*teachers, *students):
            for key in ("full_name", "given_name", "family_name", "email"):
                value = str(person.get(key) or "").strip()
                if value:
                    terms.append(value)
        extra = tuple(dict.fromkeys(terms))
        course = sync.get("course") if isinstance(sync.get("course"), Mapping) else {}

        def content_view(item: Mapping[str, Any], *, kind: str) -> dict[str, Any]:
            findings = tuple(item.get("injection_findings") or ())
            title = str(item.get("title") or "")
            body = str(item.get("description") or item.get("text") or "")
            title_findings = _scan_findings(title)
            body_findings = _scan_findings(body)
            if findings or title_findings or body_findings:
                safe_title = "" if title_findings else self._scrub(title, extra)
                return {
                    "id": str(item.get("id") or ""),
                    "kind": kind,
                    "status": "quarantined_injection",
                    "executable": False,
                    "title": safe_title,
                    "text": "",
                    "findings": list(findings or title_findings or body_findings),
                }
            return {
                "id": str(item.get("id") or ""),
                "kind": kind,
                "status": "untrusted_data",
                "executable": False,
                "title": self._scrub(title, extra),
                "text": self._scrub(body, extra),
            }

        return {
            "untrusted_content": True,
            "read_only": True,
            "course": {
                "id": str(course.get("id") or ""),
                "name": self._scrub(str(course.get("name") or ""), extra),
                "state": str(course.get("state") or ""),
            },
            "counts": {
                "teachers": len(teachers),
                "students": len(students),
                "coursework": len(tuple(sync.get("coursework") or ())),
                "announcements": len(tuple(sync.get("announcements") or ())),
            },
            "roster_refs": [
                {"ref": f"teacher_{idx + 1}", "role": "teacher"}
                for idx in range(len(teachers))
            ]
            + [
                {"ref": f"student_{idx + 1}", "role": "student"}
                for idx in range(len(students))
            ],
            "coursework": [
                content_view(item, kind="coursework")
                for item in tuple(sync.get("coursework") or ())
            ],
            "announcements": [
                content_view(item, kind="announcement")
                for item in tuple(sync.get("announcements") or ())
            ],
        }


def build_google_classroom_adapter(
    *,
    env: Mapping[str, str],
    transport: Optional[Transport] = None,
    timeout: float = 10.0,
    max_retries: int = 3,
    backoff_base: float = 0.2,
    sleep: Optional[Callable[[float], None]] = None,
) -> GoogleClassroomAdapter:
    return GoogleClassroomAdapter(
        env=env,
        transport=transport,
        timeout=timeout,
        max_retries=max_retries,
        backoff_base=backoff_base,
        sleep=sleep,
    )
