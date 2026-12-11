"""Google Classroom read-only API tests — hermetic, no network, no DB writes.

Fake token provider + fake transport go through the connector's injection
seams (``alan.classroom_api._token_provider_factory`` / ``_transport``).
Sessions come from ``rbac_test_support.session_headers`` (principal /
front_office both hold ``roster:read``).
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest
from fastapi.testclient import TestClient

import audit_log
import main
from alan import classroom_api
from rbac_test_support import session_headers

SCHOOL = "classroom-school-a"
OTHER_SCHOOL = "classroom-school-b"
TOKEN_A = "ya29.synthetic-classroom-token-a"
TOKEN_B = "ya29.synthetic-classroom-token-b"
BASE_PREFIX = "/api/v1/plugin/connectors/classroom"


def _json(obj) -> bytes:
    return json.dumps(obj).encode("utf-8")


class FakeTransport:
    """Scripted GET transport; tenant-aware via the bearer token it receives.

    ``course-1`` belongs to ``SCHOOL``: any other tenant's token gets a 404,
    exactly as Google would answer for a course the token cannot see.
    """

    def __init__(self) -> None:
        self.queues: dict[str, list[tuple[int, dict, bytes]]] = {}
        self.calls: list[dict] = []
        self.token_school = {TOKEN_A: SCHOOL, TOKEN_B: OTHER_SCHOOL}
        self.course_owner = {"course-1": SCHOOL}

    def script(self, path: str, *responses: tuple[int, dict, bytes]) -> None:
        self.queues[path] = list(responses)

    def __call__(self, url: str, headers: dict, timeout: float):
        self.calls.append({"url": url, "headers": dict(headers),
                           "timeout": timeout})
        rel = url.split("/v1/", 1)[1].split("?", 1)[0]
        parts = rel.split("/")
        auth = str(headers.get("Authorization") or "")
        token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        if len(parts) >= 2 and parts[0] == "courses":
            owner = self.course_owner.get(parts[1])
            if owner and self.token_school.get(token) != owner:
                return 404, {}, b'{"error": {"code": 404}}'
        queue = self.queues.get(rel)
        if not queue:
            return 404, {}, b'{"error": {"code": 404}}'
        return queue.pop(0)


class Env:
    def __init__(self, monkeypatch) -> None:
        self.monkeypatch = monkeypatch
        self.audit: list[dict] = []
        self.provider_seen: list[str] = []
        self.transport = FakeTransport()

    def install(self, tokens: dict[str, str] | None = None,
                transport: FakeTransport | None = None) -> None:
        tokens = {SCHOOL: TOKEN_A, OTHER_SCHOOL: TOKEN_B} if tokens is None else tokens
        seen = self.provider_seen

        def factory(school_id: str, person_id: str = ""):
            token = tokens.get(school_id)

            def provider(requested_school_id: str) -> str:
                seen.append(requested_school_id)
                if not token:
                    raise RuntimeError("no classroom token for this school")
                return token

            return provider

        self.monkeypatch.setattr(classroom_api, "_token_provider_factory", factory)
        self.monkeypatch.setattr(
            classroom_api, "_transport", transport or self.transport)


@pytest.fixture()
def env(monkeypatch):
    e = Env(monkeypatch)

    def fake_record(event_type, action=None, outcome=None, actor=None,
                    school_id=None, detail=None, **kw):
        e.audit.append({
            "event_type": event_type, "action": action, "outcome": outcome,
            "actor": actor, "school_id": school_id, "detail": detail or {},
        })
        return True

    monkeypatch.setattr(audit_log, "record", fake_record)
    # Hermetic: the signed session role is authoritative in these tests.
    monkeypatch.setattr(main, "_load_role_assignment", lambda *a, **k: None)
    return e


def _client() -> TestClient:
    return TestClient(main.app)


def _course(course_id: str) -> dict:
    return {"id": course_id, "name": f"Synthetic {course_id}",
            "section": "A", "courseState": "ACTIVE", "ownerId": "teacher-1"}


def _member(user_id: str, full_name: str = "Synthetic Student") -> dict:
    given, _, family = full_name.partition(" ")
    return {"courseId": "course-1", "userId": user_id,
            "profile": {"name": {"fullName": full_name, "givenName": given,
                                 "familyName": family},
                        "emailAddress": f"{user_id}@synthetic.example"}}


def test_courses_happy_path_surfaces_pagination_and_tenant(env) -> None:
    env.install()
    env.transport.script(
        "courses",
        (200, {}, _json({"courses": [_course("course-1"), _course("course-2")],
                         "nextPageToken": "page-2"})),
        (200, {}, _json({"courses": [_course("course-3")]})),
    )
    headers = session_headers("principal", SCHOOL, person_id="principal-1")

    resp = _client().get(f"{BASE_PREFIX}/courses", headers=headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "OK"
    assert body["school_id"] == SCHOOL
    assert body["connector"] == "google_classroom"
    assert [row["id"] for row in body["items"]] == [
        "course-1", "course-2", "course-3"]
    assert all(row["school_id"] == SCHOOL for row in body["items"])
    assert body["count"] == 3
    assert body["truncated"] is False
    assert body["pages"] == 2
    assert TOKEN_A not in resp.text
    assert env.provider_seen == [SCHOOL, SCHOOL]  # one token ask per page


def test_students_teachers_coursework_happy_paths_front_office(env) -> None:
    env.install()
    env.transport.script(
        "courses/course-1/students",
        (200, {}, _json({"students": [_member("u1"), _member("u2", "Synthetic Two")]})))
    env.transport.script(
        "courses/course-1/teachers",
        (200, {}, _json({"teachers": [_member("t1", "Synthetic Teacher")]})))
    env.transport.script(
        "courses/course-1/courseWork",
        (200, {}, _json({"courseWork": [{
            "courseId": "course-1", "id": "w1", "title": "Synthetic work",
            "state": "PUBLISHED", "dueDate": {"year": 2026, "month": 1, "day": 15},
            "dueTime": None, "maxPoints": 100,
            "alternateLink": "https://classroom.test/w/w1"}]})))
    headers = session_headers("front_office", SCHOOL, person_id="office-1")
    client = _client()

    students = client.get(f"{BASE_PREFIX}/courses/course-1/students",
                          headers=headers)
    teachers = client.get(f"{BASE_PREFIX}/courses/course-1/teachers",
                          headers=headers)
    coursework = client.get(f"{BASE_PREFIX}/courses/course-1/coursework",
                            headers=headers)

    for resp in (students, teachers, coursework):
        assert resp.status_code == 200, resp.text
        assert resp.json()["school_id"] == SCHOOL
        assert all(r["school_id"] == SCHOOL for r in resp.json()["items"])
    assert [r["userId"] for r in students.json()["items"]] == ["u1", "u2"]
    assert [r["userId"] for r in teachers.json()["items"]] == ["t1"]
    assert coursework.json()["items"][0]["title"] == "Synthetic work"
    assert coursework.json()["items"][0]["courseId"] == "course-1"


def test_other_tenant_course_is_refused_and_audited(env) -> None:
    env.install()
    headers = session_headers("principal", OTHER_SCHOOL, person_id="principal-2")

    resp = _client().get(f"{BASE_PREFIX}/courses/course-1/students",
                         headers=headers)

    assert resp.status_code == 404, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "CLASSROOM_NOT_FOUND"
    assert "404" in detail["message"]
    assert "course-1" not in resp.text or "items" not in resp.text
    assert any(
        row["action"] == f"GET {BASE_PREFIX}/courses/{{course_id}}/students"
        and row["outcome"] == "refused"
        and row["school_id"] == OTHER_SCHOOL
        for row in env.audit), env.audit


def test_missing_connection_is_typed_refusal_not_500(env) -> None:
    env.install(tokens={})  # provider has no token for any school
    headers = session_headers("principal", SCHOOL, person_id="principal-1")

    resp = _client().get(f"{BASE_PREFIX}/courses", headers=headers)

    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "CLASSROOM_NOT_CONNECTED"
    assert "Classroom is not connected for this school" in detail["message"]
    assert detail["try_next"]
    assert env.transport.calls == []  # no upstream read was attempted
    assert any(row["outcome"] == "refused"
               and row["detail"].get("code") == "CLASSROOM_NOT_CONNECTED"
               for row in env.audit), env.audit


def test_default_seam_fails_closed_without_any_injection(env) -> None:
    # No install(): the production default provider must refuse, not 500.
    env.monkeypatch.setattr(classroom_api, "_token_provider_factory", None)
    env.monkeypatch.setattr(classroom_api, "_transport", None)
    headers = session_headers("principal", SCHOOL, person_id="principal-1")

    resp = _client().get(f"{BASE_PREFIX}/courses", headers=headers)

    assert resp.status_code == 503, resp.text
    assert "Classroom is not connected for this school" in resp.json()["detail"]["message"]


def test_service_key_is_denied_by_the_route_gate(env) -> None:
    env.install()
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "classroom-service-key"}
    try:
        resp = _client().get(f"{BASE_PREFIX}/courses",
                             headers={"X-API-Key": "classroom-service-key"})
    finally:
        main.API_KEYS = previous

    assert resp.status_code == 403, resp.text
    assert env.transport.calls == []


def test_no_write_verbs_are_exposed(env) -> None:
    env.install()
    headers = session_headers("principal", SCHOOL, person_id="principal-1")
    client = _client()

    for method in ("post", "put", "patch", "delete"):
        resp = client.request(method.upper(), f"{BASE_PREFIX}/courses",
                              headers=headers, json={})
        assert resp.status_code == 405, (method, resp.text)

    def _walk(routes):
        for route in routes:
            yield route
            sub = getattr(route, "original_router", None)
            if sub is not None:
                yield from _walk(sub.routes)
            elif getattr(route, "routes", None):
                yield from _walk(route.routes)

    classroom_routes = [
        route for route in _walk(main.app.routes)
        if str(getattr(route, "path", "")).startswith(BASE_PREFIX)
    ]
    assert classroom_routes
    for route in classroom_routes:
        assert set(route.methods or set()) <= {"GET", "HEAD", "OPTIONS"}, route
