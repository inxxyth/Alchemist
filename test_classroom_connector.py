"""Google Classroom read-only connector tests — hermetic, no network.

Every response comes from an injected fake transport; the token provider
returns a synthetic token.  The suite pins the read surface, pagination,
tenant stamping, typed errors, bounded retries and the no-write guarantee.
"""

from __future__ import annotations

import inspect
import json

import pytest

from connectors import (
    INTEGRATION_REGISTRY,
    REGISTRY,
    get_integration_connector_class,
    integration_dialects,
)
from connectors.classroom import connector as classroom_module
from connectors.classroom.connector import (
    ClassroomAuthError,
    ClassroomError,
    ClassroomMalformedResponseError,
    ClassroomNotFoundError,
    ClassroomRateLimitedError,
    ClassroomResult,
    ClassroomTenantError,
    GoogleClassroomConnector,
)

SCHOOL = "school-alpha"
OTHER_SCHOOL = "school-beta"
BASE = "https://classroom.test/v1"
TOKEN = "ya29.synthetic-classroom-token-never-log"
WRITE_VERBS = ("write", "create", "update", "delete", "send", "post", "patch")


# ---------------------------------------------------------------------------
# Fake transport + fixtures
# ---------------------------------------------------------------------------

class FakeTransport:
    """Scripted GET transport.  No HTTP verb parameter exists, by design."""

    def __init__(self) -> None:
        self.queues: dict[str, list[tuple[int, dict, bytes]]] = {}
        self.calls: list[dict] = []

    def script(self, path: str, *responses: tuple[int, dict, bytes]) -> None:
        self.queues[BASE + path] = list(responses)

    def __call__(self, url: str, headers: dict, timeout: float):
        self.calls.append({"url": url, "headers": dict(headers),
                           "timeout": timeout})
        path = url.split("?", 1)[0]
        queue = self.queues.get(path)
        if not queue:
            return 404, {}, b'{"error": {"code": 404}}'
        return queue.pop(0)


def _json(obj) -> bytes:
    return json.dumps(obj).encode("utf-8")


def _token() -> str:
    return TOKEN


def _make(transport: FakeTransport, *, token_provider=_token, **kwargs):
    return GoogleClassroomConnector(
        SCHOOL, token_provider, transport=transport, base_url=BASE, **kwargs)


def _course(course_id: str, **overrides) -> dict:
    row = {
        "id": course_id,
        "name": f"Synthetic course {course_id}",
        "section": f"Section {course_id}",
        "courseState": "ACTIVE",
        "ownerId": "teacher-synthetic-1",
    }
    row.update(overrides)
    return row


def _member(user_id: str, *, full_name: str = "", email: str = "",
            course_id: str = "course-1") -> dict:
    row: dict = {"courseId": course_id, "userId": user_id}
    if full_name or email:
        name = {}
        if full_name:
            given, _, family = full_name.partition(" ")
            name = {"fullName": full_name, "givenName": given,
                    "familyName": family}
        row["profile"] = {"name": name,
                          "emailAddress": email} if email else {"name": name}
    return row


def _work(work_id: str, *, course_id: str = "course-1", **overrides) -> dict:
    row = {
        "courseId": course_id,
        "id": work_id,
        "title": f"Synthetic work {work_id}",
        "state": "PUBLISHED",
        "dueDate": {"year": 2026, "month": 1, "day": 15},
        "dueTime": {"hours": 9, "minutes": 0},
        "maxPoints": 100,
        "alternateLink": f"https://classroom.test/w/{work_id}",
    }
    row.update(overrides)
    return row


def _assert_tenant(rows, school_id: str = SCHOOL) -> None:
    assert rows
    assert all(row["school_id"] == school_id for row in rows)


# ---------------------------------------------------------------------------
# Reading + pagination
# ---------------------------------------------------------------------------

def test_list_courses_parses_fields_and_paginates_two_pages() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses",
        (200, {}, _json({"courses": [_course("c1"), _course("c2")],
                         "nextPageToken": "page-2"})),
        (200, {}, _json({"courses": [_course("c3")]})),
    )
    connector = _make(transport)

    rows = connector.list_courses()

    assert isinstance(rows, ClassroomResult)
    assert [row["id"] for row in rows] == ["c1", "c2", "c3"]
    assert rows[0] == {
        "school_id": SCHOOL,
        "id": "c1",
        "name": "Synthetic course c1",
        "section": "Section c1",
        "courseState": "ACTIVE",
        "ownerId": "teacher-synthetic-1",
    }
    _assert_tenant(rows)
    assert rows.truncated is False
    assert rows.pages == 2
    assert connector.truncated is False
    assert len(transport.calls) == 2
    assert "pageToken=page-2" in transport.calls[1]["url"]
    assert all(call["headers"]["Authorization"] == f"Bearer {TOKEN}"
               for call in transport.calls)
    # The token is used per request but never retained on the instance.
    assert TOKEN not in repr(connector.__dict__)
    assert TOKEN not in repr(rows)


def test_list_students_paginates_and_tolerates_missing_profile() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses/course-1/students",
        (200, {}, _json({
            "students": [
                _member("u1", full_name="Synthetic One",
                        email="one@synthetic.example"),
            ],
            "nextPageToken": "students-2",
        })),
        (200, {}, _json({"students": [_member("u2")]})),
    )
    connector = _make(transport)

    rows = connector.list_students("course-1")

    assert [row["userId"] for row in rows] == ["u1", "u2"]
    assert rows[0]["courseId"] == "course-1"
    assert rows[0]["fullName"] == "Synthetic One"
    assert rows[0]["email"] == "one@synthetic.example"
    assert rows[1]["fullName"] == ""
    assert rows[1]["email"] == ""
    _assert_tenant(rows)
    assert rows.truncated is False
    assert "pageToken=students-2" in transport.calls[1]["url"]


def test_list_teachers_reads_the_teacher_collection() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses/course-1/teachers",
        (200, {}, _json({
            "teachers": [_member("t1", full_name="Synthetic Teacher",
                                 email="teacher@synthetic.example")],
        })),
    )
    connector = _make(transport)

    rows = connector.list_teachers("course-1")

    assert len(rows) == 1
    assert rows[0]["userId"] == "t1"
    assert rows[0]["fullName"] == "Synthetic Teacher"
    _assert_tenant(rows)
    assert transport.calls[0]["url"].startswith(
        f"{BASE}/courses/course-1/teachers")


def test_list_coursework_parses_fields_and_paginates() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses/course-1/courseWork",
        (200, {}, _json({
            "courseWork": [_work("w1")],
            "nextPageToken": "work-2",
        })),
        (200, {}, _json({
            "courseWork": [
                _work("w2", dueDate=None, dueTime=None, maxPoints=None,
                      alternateLink=None),
            ],
        })),
    )
    connector = _make(transport)

    rows = connector.list_coursework("course-1")

    assert [row["id"] for row in rows] == ["w1", "w2"]
    assert rows[0]["dueDate"] == {"year": 2026, "month": 1, "day": 15}
    assert rows[0]["dueTime"] == {"hours": 9, "minutes": 0}
    assert rows[0]["maxPoints"] == 100
    assert rows[0]["alternateLink"] == "https://classroom.test/w/w1"
    assert rows[1]["dueDate"] is None
    assert rows[1]["dueTime"] is None
    assert rows[1]["maxPoints"] is None
    _assert_tenant(rows)
    assert "pageToken=work-2" in transport.calls[1]["url"]


# ---------------------------------------------------------------------------
# Typed errors + bounded retries
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_typed_and_do_not_leak_the_token(status: int) -> None:
    transport = FakeTransport()
    transport.script(
        "/courses",
        (status, {}, _json({"error": {"message": "denied", "debug": TOKEN}})),
    )
    connector = _make(transport)

    with pytest.raises(ClassroomAuthError) as excinfo:
        connector.list_courses()

    message = str(excinfo.value)
    assert f"HTTP {status}" in message
    assert "reconnect" in message.lower()
    assert TOKEN not in message
    assert len(transport.calls) == 1  # auth is never retried


def test_429_is_retried_with_the_injected_sleeper_then_succeeds() -> None:
    transport = FakeTransport()
    delays: list[float] = []
    transport.script(
        "/courses",
        (429, {"Retry-After": "2"}, _json({"error": {"debug": TOKEN}})),
        (429, {}, _json({"error": {"debug": TOKEN}})),
        (200, {}, _json({"courses": [_course("c1")]})),
    )
    connector = _make(transport, retries=3, sleeper=delays.append)

    rows = connector.list_courses()

    assert [row["id"] for row in rows] == ["c1"]
    assert len(transport.calls) == 3
    assert delays == [2.0, 1.0]


def test_429_exhausts_a_bounded_budget_and_never_leaks_the_token() -> None:
    transport = FakeTransport()
    delays: list[float] = []
    transport.script(
        "/courses",
        *[(429, {}, _json({"error": {"debug": TOKEN}}))] * 5,
    )
    connector = _make(transport, retries=2, sleeper=delays.append)

    with pytest.raises(ClassroomRateLimitedError) as excinfo:
        connector.list_courses()

    assert len(transport.calls) == 2
    assert len(delays) == 1
    assert "429" in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)


def test_5xx_is_retried_but_4xx_is_not() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses",
        (503, {}, b"{}"),
        (200, {}, _json({"courses": [_course("c1")]})),
    )
    connector = _make(transport, retries=2, sleeper=lambda _s: None)
    assert [row["id"] for row in connector.list_courses()] == ["c1"]
    assert len(transport.calls) == 2

    failing = FakeTransport()
    failing.script("/courses", (400, {}, b'{"error": {"debug": "' + TOKEN.encode() + b'"}}'))
    with pytest.raises(ClassroomError) as excinfo:
        _make(failing, retries=3).list_courses()
    assert len(failing.calls) == 1  # no retry outside 429/5xx
    assert TOKEN not in str(excinfo.value)


def test_exhausted_5xx_raises_a_bounded_typed_error() -> None:
    transport = FakeTransport()
    transport.script("/courses", *[(500, {}, b"{}")] * 3)
    connector = _make(transport, retries=2, sleeper=lambda _s: None)

    with pytest.raises(ClassroomError) as excinfo:
        connector.list_courses()

    assert "HTTP 500" in str(excinfo.value)
    assert len(transport.calls) == 2


def test_404_is_typed_not_found() -> None:
    transport = FakeTransport()
    connector = _make(transport)

    with pytest.raises(ClassroomNotFoundError) as excinfo:
        connector.list_students("missing-course")

    assert "404" in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)


def test_token_provider_failure_is_an_auth_error_without_the_secret() -> None:
    transport = FakeTransport()

    def broken_provider() -> str:
        raise RuntimeError(f"provider exploded with {TOKEN}")

    connector = _make(transport, token_provider=broken_provider)
    with pytest.raises(ClassroomAuthError) as excinfo:
        connector.list_courses()

    assert TOKEN not in str(excinfo.value)
    assert transport.calls == []


def test_transport_exception_is_wrapped_without_leaking_headers() -> None:
    class ExplodingTransport:
        def __call__(self, url: str, headers: dict, timeout: float):
            raise RuntimeError(f"boom {headers['Authorization']}")

    connector = _make(ExplodingTransport())
    with pytest.raises(ClassroomError) as excinfo:
        connector.list_courses()

    assert TOKEN not in str(excinfo.value)


def test_token_comes_only_from_the_provider_not_the_environment(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_CLASSROOM_ACCESS_TOKEN", "env-token-must-not-win")
    monkeypatch.setenv("GOOGLE_ACCESS_TOKEN", "env-token-must-not-win")
    transport = FakeTransport()
    transport.script("/courses", (200, {}, _json({"courses": [_course("c1")]})))

    _make(transport).list_courses()

    assert transport.calls[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert "env-token" not in transport.calls[0]["headers"]["Authorization"]


def test_token_provider_may_receive_this_tenants_school_id() -> None:
    seen: list[str] = []

    def provider(school_id: str) -> str:
        seen.append(school_id)
        return TOKEN

    transport = FakeTransport()
    transport.script("/courses", (200, {}, _json({"courses": [_course("c1")]})))
    _make(transport, token_provider=provider).list_courses()

    assert seen == [SCHOOL]


def test_graph_style_four_arg_transport_is_adapted_to_get_only() -> None:
    class FourArgTransport(FakeTransport):
        def __init__(self) -> None:
            super().__init__()
            self.methods: list[str] = []

        def __call__(self, method: str, url: str, headers: dict,
                     timeout: float):
            self.methods.append(method)
            return super().__call__(url, headers, timeout)

    transport = FourArgTransport()
    transport.script("/courses", (200, {}, _json({"courses": [_course("c1")]})))

    rows = _make(transport).list_courses()

    assert [row["id"] for row in rows] == ["c1"]
    assert transport.methods == ["GET"]


# ---------------------------------------------------------------------------
# Page cap / truncation
# ---------------------------------------------------------------------------

def test_page_cap_sets_truncated_and_resets_on_the_next_read() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses",
        (200, {}, _json({"courses": [_course("c1")], "nextPageToken": "p2"})),
        (200, {}, _json({"courses": [_course("c2")], "nextPageToken": "p3"})),
        (200, {}, _json({"courses": [_course("c3")]})),
    )
    connector = _make(transport, max_pages=2)

    rows = connector.list_courses()

    assert [row["id"] for row in rows] == ["c1", "c2"]
    assert rows.truncated is True
    assert rows.pages == 2
    assert connector.truncated is True
    assert len(transport.calls) == 2

    connector.max_pages = 3
    complete = connector.list_courses()
    assert [row["id"] for row in complete] == ["c3"]
    assert complete.truncated is False
    assert connector.truncated is False


# ---------------------------------------------------------------------------
# Tenant discipline
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad_course_id", [
    "", "   ", None, "../other", "course/1", "course 1", "course?x",
    "course#1", "course%2F1", ".", "..", "x" * 257,
])
def test_empty_or_unsafe_course_ids_are_refused(bad_course_id) -> None:
    transport = FakeTransport()
    connector = _make(transport)

    for method in (connector.list_students, connector.list_teachers,
                   connector.list_coursework):
        with pytest.raises(ClassroomTenantError):
            method(bad_course_id)

    assert transport.calls == []


def test_per_call_school_id_must_match_the_constructor() -> None:
    transport = FakeTransport()
    transport.script("/courses", (200, {}, _json({"courses": [_course("c1")]})))
    connector = _make(transport)

    with pytest.raises(ClassroomTenantError):
        connector.list_courses(school_id=OTHER_SCHOOL)
    assert transport.calls == []

    rows = connector.list_courses(school_id=SCHOOL)  # matching is accepted
    assert len(rows) == 1
    _assert_tenant(rows)


def test_constructor_refuses_an_invalid_tenant_and_a_non_callable_provider() -> None:
    transport = FakeTransport()
    with pytest.raises(ClassroomTenantError):
        GoogleClassroomConnector("", _token, transport=transport, base_url=BASE)
    with pytest.raises(ClassroomTenantError):
        GoogleClassroomConnector("../tenant", _token, transport=transport,
                                 base_url=BASE)
    with pytest.raises(TypeError):
        GoogleClassroomConnector(SCHOOL, "not-a-callable", transport=transport,
                                 base_url=BASE)


# ---------------------------------------------------------------------------
# Malformed responses
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    b"not json at all",
    b"[]",
    b'{"courses": "not-a-list"}',
    b'{"courses": [42]}',
    b'{"courses": [], "nextPageToken": 5}',
])
def test_malformed_responses_are_typed_and_do_not_echo_the_body(body: bytes) -> None:
    transport = FakeTransport()
    transport.script("/courses", (200, {}, body))
    connector = _make(transport)

    with pytest.raises(ClassroomMalformedResponseError) as excinfo:
        connector.list_courses()

    assert "could not read" in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)
    assert body[:20].decode("utf-8", "ignore") not in str(excinfo.value)


def test_record_without_id_is_malformed_not_invented() -> None:
    transport = FakeTransport()
    transport.script(
        "/courses",
        (200, {}, _json({"courses": [{"name": "No id"}]})),
    )
    with pytest.raises(ClassroomMalformedResponseError):
        _make(transport).list_courses()


# ---------------------------------------------------------------------------
# No-write guarantee + registry discovery
# ---------------------------------------------------------------------------

def test_module_and_class_expose_no_write_verb_methods() -> None:
    method_names = [name for name, _ in inspect.getmembers(
        GoogleClassroomConnector, inspect.isfunction)]
    module_functions = [
        name for name, func in inspect.getmembers(
            classroom_module, inspect.isfunction)
        if func.__module__ == classroom_module.__name__
    ]

    offenders = sorted({
        name for name in method_names + module_functions
        if any(verb in name.lower() for verb in WRITE_VERBS)
    })
    assert offenders == []
    assert GoogleClassroomConnector.read_only is True
    assert GoogleClassroomConnector.mutation_capabilities == ()
    assert all("write" not in scope for scope in
               GoogleClassroomConnector.scopes)


def test_registry_exposes_the_connector_as_read_only() -> None:
    assert "google_classroom" in integration_dialects()
    entry = INTEGRATION_REGISTRY["google_classroom"]
    assert entry["read_only"] is True
    assert entry["dialect"] == "google_classroom"
    assert entry["mutation_capabilities"] == ()
    assert set(entry["capabilities"]) == {
        "courses.read", "roster.read", "coursework.read",
    }
    assert get_integration_connector_class("google_classroom") \
        is GoogleClassroomConnector
    # Not an SIS source dialect: pull()/webhook() and env credentials do not
    # apply, so /status must never construct it without a token provider.
    assert "google_classroom" not in REGISTRY
