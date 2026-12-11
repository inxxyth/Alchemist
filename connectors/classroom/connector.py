"""Google Classroom read-only connector (PROD-READINESS-PLAN §2, Phase I1).

A school's Classroom data is read **per tenant**: the caller injects a
``token_provider`` callable that returns one school's access token.  This
module never reads a token from the environment, never logs it, never caches
it and never persists it — the provider owns the credential lifecycle.

Read surface (all GET, all paginated, all stamped with ``school_id``)::

    list_courses()               -> id, name, section, courseState, ownerId
    list_students(course_id)     -> courseId, userId, profile name/email
    list_teachers(course_id)     -> courseId, userId, profile name/email
    list_coursework(course_id)   -> courseId, id, title, state, dueDate,
                                    dueTime, maxPoints, alternateLink

There is **no write path**: the primary transport has no HTTP verb argument,
and the optional Graph-style transport only ever receives ``"GET"``.  A
later wave may wire these reads to routes; nothing here stages, sends,
approves or writes school data.

Scopes (read-only, no ``Classroom.*`` write scope is requested):
    ``classroom.courses.readonly``
    ``classroom.rosters.readonly``
    ``classroom.coursework.students.readonly``

OAuth authorisation, token storage (``token_ref`` only) and route wiring are
deliberately out of scope here.
"""

from __future__ import annotations

import inspect
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterable, Optional

#: Google Classroom API root.  Every request this module makes is a GET.
CLASSROOM_BASE = "https://classroom.googleapis.com/v1"

#: Read-only scopes only.  No ``classroom.coursework.students`` write scope.
CLASSROOM_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.rosters.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.students.readonly",
)

DEFAULT_PAGE_SIZE = 100     # Google's maximum for these collections
DEFAULT_MAX_PAGES = 20      # hard cap: a broken nextPageToken cannot spin
DEFAULT_RETRIES = 3         # total attempts, not retries-after-first
DEFAULT_TIMEOUT_S = 15.0
MAX_RETRY_DELAY_S = 5.0

#: Primary transport: ``(url, headers, timeout)`` and performs a GET.  There
#: is no verb parameter — the connector cannot issue a write even by mistake.
#: A Graph-connector-style 4-arg transport ``(method, url, headers, timeout)``
#: is also accepted for one shared fake-transport implementation; the connector
#: only ever passes ``"GET"``.
Transport = Callable[..., tuple[int, dict[str, str], bytes]]
TokenProvider = Callable[..., str]

_SCHOOL_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_COURSE_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,255}\Z")


# ---------------------------------------------------------------------------
# Errors — typed, plain English, never carrying the token or a response body
# ---------------------------------------------------------------------------

class ClassroomError(RuntimeError):
    """A Google Classroom read could not be completed."""


class ClassroomAuthError(ClassroomError):
    """The tenant's access token is missing, rejected or not authorised."""


class ClassroomNotFoundError(ClassroomError):
    """The course (or collection) does not exist for this tenant."""


class ClassroomRateLimitedError(ClassroomError):
    """HTTP 429 survived the bounded retry budget."""


class ClassroomMalformedResponseError(ClassroomError):
    """The response envelope or a record broke the documented contract."""


class ClassroomTenantError(ClassroomError):
    """An empty/unsafe course id or a cross-tenant caller was refused."""


def _urllib_get(url: str, headers: dict[str, str],
                timeout: float) -> tuple[int, dict[str, str], bytes]:
    """Default GET-only transport (stdlib; no new dependency)."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return (exc.code, dict(exc.headers.items()) if exc.headers else {},
                exc.read() or b"")


def _accepts_positional(func: Callable[..., Any], count: int) -> bool:
    """True when ``func`` can be called with ``count`` positional arguments."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    capacity = sum(
        1 for param in signature.parameters.values()
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    return capacity >= count


def _required_positional(func: Callable[..., Any]) -> int:
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return 0
    return sum(
        1 for param in signature.parameters.values()
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD)
        and param.default is inspect.Parameter.empty
    )


class ClassroomResult(list):
    """A read result that also reports whether the page cap cut it short.

    It behaves exactly like a list of record dicts; ``truncated`` is the
    explicit signal a caller needs before treating the result as complete.
    """

    def __init__(self, rows: Iterable[dict[str, Any]] = (),
                 *, truncated: bool = False, pages: int = 0) -> None:
        super().__init__(rows)
        self.truncated = bool(truncated)
        self.pages = int(pages)


# ---------------------------------------------------------------------------
# Connector
# ---------------------------------------------------------------------------

class GoogleClassroomConnector:
    """Read-only Google Classroom client for one school (tenant).

    Parameters
    ----------
    school_id:
        The tenant this connector belongs to.  Stamped onto every returned
        record and checked against any per-call ``school_id`` argument.
    token_provider:
        Injected callable returning this school's OAuth access token.  Called
        per request; the result is never stored on the instance.  It may be
        zero-arg or accept this connector's ``school_id``.
    transport:
        Injectable transport for tests.  Primary signature
        ``(url, headers, timeout) -> (status, headers, body)`` (GET only); a
        4-arg Graph-style ``(method, url, headers, timeout)`` callable is also
        accepted, and only ever receives ``"GET"``.
    base_url:
        API root (override only for a fake transport in tests).
    timeout / max_pages / retries / page_size / sleeper:
        Bounded operational knobs.  ``sleeper`` is injected so tests never
        actually sleep.
    """

    dialect = "google_classroom"
    read_only = True
    capabilities: tuple[str, ...] = (
        "courses.read", "roster.read", "coursework.read",
    )
    mutation_capabilities: tuple[str, ...] = ()
    scopes: tuple[str, ...] = CLASSROOM_SCOPES

    def __init__(self, school_id: str, token_provider: TokenProvider,
                 transport: Optional[Transport] = None,
                 base_url: str = CLASSROOM_BASE, *,
                 timeout: float = DEFAULT_TIMEOUT_S,
                 max_pages: int = DEFAULT_MAX_PAGES,
                 retries: int = DEFAULT_RETRIES,
                 page_size: int = DEFAULT_PAGE_SIZE,
                 sleeper: Optional[Callable[[float], None]] = None) -> None:
        tenant = str(school_id or "").strip()
        if not _SCHOOL_ID_RE.match(tenant):
            raise ClassroomTenantError(
                "school_id must be 1..64 chars of A-Z, a-z, 0-9, '.', '_' or "
                "'-' (starting with a letter or digit); refusing to build a "
                "Classroom connector without a valid tenant."
            )
        if not callable(token_provider):
            raise TypeError(
                "token_provider must be a callable returning this school's "
                "access token (never a token value)"
            )
        base = str(base_url or CLASSROOM_BASE).rstrip("/")
        if not base.startswith(("https://", "http://")):
            raise ValueError("base_url must be an http(s) URL")

        self.school_id = tenant
        self._token_provider = token_provider
        self.transport: Transport = transport or _urllib_get
        self.base_url = base
        self._transport_takes_method = _accepts_positional(self.transport, 4)
        self._provider_takes_school = _required_positional(self._token_provider) >= 1
        self.timeout = max(0.1, float(timeout))
        self.max_pages = max(1, int(max_pages))
        self.retries = max(1, int(retries))
        self.page_size = max(1, min(int(page_size), DEFAULT_PAGE_SIZE))
        self._sleeper: Callable[[float], None] = sleeper or time.sleep

        #: True when the most recent read stopped at ``max_pages`` with a
        #: ``nextPageToken`` still pending.  Each result also carries its own.
        self.truncated: bool = False

    # -- auth ---------------------------------------------------------------

    def _access_token(self) -> str:
        """Ask the injected provider for this tenant's token (never cached)."""
        try:
            if self._provider_takes_school:
                token = self._token_provider(self.school_id)
            else:
                token = self._token_provider()
        except Exception:
            # The provider's exception may embed the token; do not chain it
            # and never echo its text.
            raise ClassroomAuthError(
                "Google Classroom has no usable access token for this school. "
                "Reconnect the school's Google Workspace account, then retry; "
                "no records were read."
            ) from None
        if not isinstance(token, str) or not token.strip():
            raise ClassroomAuthError(
                "Google Classroom has no usable access token for this school. "
                "Reconnect the school's Google Workspace account, then retry; "
                "no records were read."
            )
        return token.strip()

    # -- tenant discipline --------------------------------------------------

    def _tenant(self, school_id: Optional[str]) -> str:
        """Reject any per-call tenant that differs from the constructor's."""
        if school_id is None:
            return self.school_id
        if str(school_id) != self.school_id:
            raise ClassroomTenantError(
                "refusing a cross-tenant Google Classroom read: the supplied "
                "school_id does not match this connector's tenant; no records "
                "were read."
            )
        return self.school_id

    @staticmethod
    def _clean_course_id(course_id: Any) -> str:
        """Opaque course ids only: empty, path-like or control input refused."""
        text = str(course_id or "").strip()
        if not _COURSE_ID_RE.match(text):
            raise ClassroomTenantError(
                "course_id must be a non-empty Google Classroom course id for "
                "this school; refusing an empty or unsafe value."
            )
        return text

    # -- HTTP ---------------------------------------------------------------

    def _backoff(self, attempt: int, headers: Optional[dict[str, str]]) -> float:
        retry_after: Optional[str] = None
        for key, value in (headers or {}).items():
            if str(key).lower() == "retry-after":
                retry_after = str(value)
                break
        try:
            delay = float(retry_after) if retry_after is not None else None
        except (TypeError, ValueError):
            delay = None
        if delay is None:
            delay = 0.5 * (2 ** attempt)
        return max(0.0, min(delay, MAX_RETRY_DELAY_S))

    def _request(self, url: str, token: str) -> tuple[int, dict[str, str], bytes]:
        if not url.startswith(self.base_url + "/"):
            raise ClassroomError(
                "refusing a Google Classroom URL outside this connector's API "
                "root; no request was made."
            )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        try:
            if self._transport_takes_method:
                return self.transport("GET", url, headers, self.timeout)
            return self.transport(url, headers, self.timeout)
        except Exception:
            # Transport exceptions can carry request headers; never chain.
            raise ClassroomError(
                "Google Classroom could not be reached for this school. Check "
                "network access, then retry; no records were read."
            ) from None

    def _get_json(self, path: str,
                  params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """One bounded, retried GET returning a JSON object."""
        token = self._access_token()
        url = f"{self.base_url}/{path.lstrip('/')}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        last_status = 0
        for attempt in range(self.retries):
            status, headers, body = self._request(url, token)
            last_status = int(status)

            if last_status in (401, 403):
                raise ClassroomAuthError(
                    f"Google Classroom refused this school's access "
                    f"(HTTP {last_status}). Reconnect the school's Google "
                    f"Workspace account, then retry; no records were read."
                )
            if last_status == 404:
                raise ClassroomNotFoundError(
                    "Google Classroom has no course or record with that id "
                    "(HTTP 404). Check the course id for this school; no "
                    "records were read."
                )
            if last_status == 429:
                if attempt + 1 >= self.retries:
                    raise ClassroomRateLimitedError(
                        f"Google Classroom is rate-limiting this school "
                        f"(HTTP 429) after {self.retries} attempt(s). Wait a "
                        f"few minutes, then retry; no records were read."
                    )
                self._sleeper(self._backoff(attempt, headers))
                continue
            if 500 <= last_status < 600:
                if attempt + 1 >= self.retries:
                    raise ClassroomError(
                        f"Google Classroom is temporarily unavailable "
                        f"(HTTP {last_status}) after {self.retries} "
                        f"attempt(s). Retry shortly; no records were read."
                    )
                self._sleeper(self._backoff(attempt, headers))
                continue
            if last_status >= 400:
                raise ClassroomError(
                    f"Google Classroom rejected the read (HTTP {last_status}). "
                    f"Check the read scope for this school; no records were read."
                )
            return self._decode(body)

        # Unreachable: the loop either returns or raises on its last attempt.
        raise ClassroomError(
            f"Google Classroom did not answer (HTTP {last_status}); no records "
            f"were read."
        )

    @staticmethod
    def _decode(body: bytes) -> dict[str, Any]:
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise ClassroomMalformedResponseError(
                "Google Classroom returned a response this connector could not "
                "read (the body is not valid JSON). No records were returned."
            ) from None
        if not isinstance(payload, dict):
            raise ClassroomMalformedResponseError(
                "Google Classroom returned a response this connector could not "
                "read (the envelope is not an object). No records were returned."
            )
        return payload

    # -- pagination ---------------------------------------------------------

    def _paginate(self, path: str, collection_key: str,
                  mapper: Callable[[dict[str, Any]], dict[str, Any]],
                  params: Optional[dict[str, Any]] = None) -> ClassroomResult:
        """Follow ``nextPageToken`` up to ``max_pages``; flag truncation."""
        self.truncated = False
        rows: list[dict[str, Any]] = []
        token: Optional[str] = None
        pages = 0

        while True:
            if pages >= self.max_pages:
                self.truncated = token is not None
                break
            query: dict[str, Any] = dict(params or {})
            query["pageSize"] = self.page_size
            if token:
                query["pageToken"] = token

            payload = self._get_json(path, query)
            pages += 1
            chunk = payload.get(collection_key)
            if not isinstance(chunk, list):
                raise ClassroomMalformedResponseError(
                    f"Google Classroom returned a response this connector could "
                    f"not read (the '{collection_key}' collection is not a "
                    f"list). No records were returned."
                )
            for item in chunk:
                if not isinstance(item, dict):
                    raise ClassroomMalformedResponseError(
                        f"Google Classroom returned a response this connector "
                        f"could not read (a '{collection_key}' entry is not an "
                        f"object). No records were returned."
                    )
                rows.append(mapper(item))

            next_token = payload.get("nextPageToken")
            if next_token in (None, ""):
                token = None
                break
            if not isinstance(next_token, str):
                raise ClassroomMalformedResponseError(
                    "Google Classroom returned a response this connector could "
                    "not read (nextPageToken is not text). No records were "
                    "returned."
                )
            token = next_token

        return ClassroomResult(rows, truncated=self.truncated, pages=pages)

    # -- record mapping -----------------------------------------------------

    def _map_course(self, raw: dict[str, Any]) -> dict[str, Any]:
        course_id = str(raw.get("id") or "").strip()
        if not course_id:
            raise ClassroomMalformedResponseError(
                "Google Classroom returned a course without an id. No records "
                "were returned."
            )
        return {
            "school_id": self.school_id,
            "id": course_id,
            "name": str(raw.get("name") or ""),
            "section": str(raw.get("section") or ""),
            "courseState": str(raw.get("courseState") or ""),
            "ownerId": str(raw.get("ownerId") or ""),
        }

    def _map_member(self, raw: dict[str, Any],
                    course_id: str) -> dict[str, Any]:
        user_id = str(raw.get("userId") or "").strip()
        if not user_id:
            raise ClassroomMalformedResponseError(
                "Google Classroom returned a roster member without a userId. "
                "No records were returned."
            )
        profile = raw.get("profile")
        profile = profile if isinstance(profile, dict) else {}
        name = profile.get("name")
        name = name if isinstance(name, dict) else {}
        return {
            "school_id": self.school_id,
            "courseId": str(raw.get("courseId") or course_id),
            "userId": user_id,
            "fullName": str(name.get("fullName") or ""),
            "givenName": str(name.get("givenName") or ""),
            "familyName": str(name.get("familyName") or ""),
            "email": str(profile.get("emailAddress") or ""),
        }

    def _map_coursework(self, raw: dict[str, Any],
                        course_id: str) -> dict[str, Any]:
        work_id = str(raw.get("id") or "").strip()
        if not work_id:
            raise ClassroomMalformedResponseError(
                "Google Classroom returned a coursework item without an id. "
                "No records were returned."
            )
        due_date = raw.get("dueDate")
        due_time = raw.get("dueTime")
        max_points = raw.get("maxPoints")
        return {
            "school_id": self.school_id,
            "courseId": str(raw.get("courseId") or course_id),
            "id": work_id,
            "title": str(raw.get("title") or ""),
            "state": str(raw.get("state") or ""),
            "dueDate": due_date if isinstance(due_date, dict) else None,
            "dueTime": due_time if isinstance(due_time, dict) else None,
            "maxPoints": max_points
            if isinstance(max_points, (int, float)) else None,
            "alternateLink": str(raw.get("alternateLink") or ""),
        }

    # -- public read methods (GET only) -------------------------------------

    def list_courses(self, *, school_id: Optional[str] = None) -> ClassroomResult:
        """Courses visible to this tenant's token, across all pages."""
        self._tenant(school_id)
        return self._paginate("courses", "courses", self._map_course)

    def list_students(self, course_id: str, *,
                      school_id: Optional[str] = None) -> ClassroomResult:
        """Students enrolled in one course, across all pages."""
        self._tenant(school_id)
        clean = self._clean_course_id(course_id)
        path = f"courses/{urllib.parse.quote(clean, safe='')}/students"
        return self._paginate(
            path, "students", lambda raw: self._map_member(raw, clean))

    def list_teachers(self, course_id: str, *,
                      school_id: Optional[str] = None) -> ClassroomResult:
        """Teachers of one course (same shape as students), all pages."""
        self._tenant(school_id)
        clean = self._clean_course_id(course_id)
        path = f"courses/{urllib.parse.quote(clean, safe='')}/teachers"
        return self._paginate(
            path, "teachers", lambda raw: self._map_member(raw, clean))

    def list_coursework(self, course_id: str, *,
                        school_id: Optional[str] = None) -> ClassroomResult:
        """Coursework metadata for one course, across all pages.

        Submissions are intentionally absent: this connector never reads
        student work and never writes grades.
        """
        self._tenant(school_id)
        clean = self._clean_course_id(course_id)
        path = f"courses/{urllib.parse.quote(clean, safe='')}/courseWork"
        return self._paginate(
            path, "courseWork", lambda raw: self._map_coursework(raw, clean))


__all__ = [
    "CLASSROOM_BASE",
    "CLASSROOM_SCOPES",
    "ClassroomAuthError",
    "ClassroomError",
    "ClassroomMalformedResponseError",
    "ClassroomNotFoundError",
    "ClassroomRateLimitedError",
    "ClassroomResult",
    "ClassroomTenantError",
    "GoogleClassroomConnector",
    "TokenProvider",
    "Transport",
]
