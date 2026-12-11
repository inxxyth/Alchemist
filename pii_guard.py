"""PDPL PII guard for WhatsApp broadcasts and shadow-group archives.

The school's official parent channel is often a WhatsApp group. That group is
also a personal-data hazard: parent phone numbers, Emirates IDs, e-mail
addresses and other families' children leak whenever a teacher forwards a
message. This module is the deterministic scrubber used before any text leaves
Alchemist, plus a parser that turns an exported WhatsApp ``.txt`` chat into
phone-masked audit records.

Design constraints
------------------
* Zero network. Pure regex + a best-effort, school-scoped name lookup.
* No secret values are logged. The audit row stores counts and type names only.
* Redaction is conservative: if a known student name is present and is not in
  ``allowed_student_names``, it is replaced with ``[REDACTED_STUDENT_NAME]``.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import audit_log
import db_config

try:  # psycopg2 is a hard runtime dependency; import failure must not break PII
    import psycopg2
except Exception:  # pragma: no cover
    psycopg2 = None

from db_config import pg_connect
from tenant_context import school_scoped, tenant_scope

PG_CONNECT_TIMEOUT = 3

#: Original ``db_config.pg_connect`` binding, for the patch-aware resolver
#: in :func:`school_is_sandbox` (tests may patch either name).
_ORIGINAL_PG_CONNECT = pg_connect

PHONE_PATTERNS = (
    re.compile(r"(?<!\d)(?:\+|00)?971[\s\-]?\d(?:[\s\-]?\d){7,9}(?!\d)"),
    re.compile(r"(?<!\d)05[024568][\s\-]?\d(?:[\s\-]?\d){6}(?!\d)"),
)
EID_PATTERN = re.compile(r"(?<!\d)784[\s\-]?\d{4}[\s\-]?\d{7}[\s\-]?\d(?!\d)")
EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)

REDACTED_PHONE = "[REDACTED_PHONE]"
REDACTED_EID = "[REDACTED_EID]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"
REDACTED_NAME = "[REDACTED_STUDENT_NAME]"


@school_scoped
def _load_known_student_names(school_id: str) -> set[str]:
    """Best-effort school-scoped roster lookup; a DB outage means no names.

    Phase C2: the roster read runs on the runtime connection with the
    tenant GUC stamped from ``school_id`` (decorator above), so strict RLS
    returns only that school's names — a denied/empty lookup degrades to
    the heuristic name fallback in the callers, never to another roster.
    """
    if psycopg2 is None:
        return set()
    try:
        conn = pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT first_name, last_name FROM students WHERE school_id=%s",
                    (str(school_id)[:64],),
                )
                names = {
                    f"{str(first or '').strip()} {str(last or '').strip()}".strip()
                    for first, last in cur.fetchall()
                }
                return {name for name in names if len(name) >= 4}
        finally:
            conn.close()
    except Exception:
        return set()


# Conservative fallback when no roster is available (DB outage / new school).
# Only multi-word Capitalised sequences are considered; common school phrases
# are excluded so a broadcast is not mangled beyond recognition.
_NAMEISH_RE = re.compile(r"\b[A-Z][a-z]{1,}(?:\s+(?:[A-Z][a-z]{1,}|Al|Bin|Bint)){1,2}\b")
_NON_NAME_TOKENS = frozenset({
    "school", "grade", "parent", "guardian", "teacher", "principal", "vice",
    "head", "student", "class", "ministry", "authority", "emirates", "united",
    "arab", "dubai", "sharjah", "ajman", "abu", "dhabi", "abu", "ain", "dear",
    "best", "regards", "thank", "you", "please", "kind", "not", "urgent",
    "important", "notice", "invoice", "payment", "attendance", "absence",
    "medical", "report", "term", "fee", "fees", "bus", "transport", "pick",
    "drop", "office", "admin", "reception", "campus", "good", "morning",
    "afternoon", "evening", "class", "section", "academic", "year",
})


def _heuristic_full_names(text: str, allowed: set[str]) -> list[str]:
    found: list[str] = []
    for match in _NAMEISH_RE.finditer(text):
        candidate = match.group(0)
        if candidate.strip().lower() in allowed:
            continue
        tokens = candidate.split()
        if tokens[0].lower() in _NON_NAME_TOKENS:
            continue
        if tokens[-1].lower() in _NON_NAME_TOKENS:
            continue
        found.append(candidate)
    return found


@school_scoped
def load_known_student_names(school_id: str) -> set[str]:
    """Public, best-effort school roster name set (empty on DB failure)."""
    return _load_known_student_names(school_id)


# ---------------------------------------------------------------------------
# Sandbox tenant lookup (schools.sandbox) — gates external LLM egress
# ---------------------------------------------------------------------------

_SANDBOX_TTL_S = 30.0
_SCHOOL_SANDBOX_CACHE: dict[str, tuple[float, bool]] = {}


def _sandbox_clock() -> float:
    """Monotonic clock for the sandbox cache (injectable in tests)."""
    return time.monotonic()


def _resolve_pg_connect():
    """The ``pg_connect`` to use now: a ``pii_guard.pg_connect`` patch wins,
    otherwise ``db_config.pg_connect`` is read live (its own patch wins)."""
    alias = globals().get("pg_connect")
    if alias is not None and alias is not _ORIGINAL_PG_CONNECT:
        return alias
    return db_config.pg_connect


def clear_sandbox_cache() -> None:
    """Drop every cached sandbox lookup (tests / toggle rollovers)."""
    _SCHOOL_SANDBOX_CACHE.clear()


def school_is_sandbox(school_id: str | None) -> bool:
    """True only when the tenant registry marks this school as sandbox.

    Tenant-scoped ``SELECT sandbox FROM schools`` (``schools`` is
    RLS-covered, so the read runs inside :func:`tenant_scope` and the
    connection is stamped with that tenant).  Successful reads — including
    a missing row — are cached for 30s per school.  Fail-safe by design:
    a missing/empty school, a missing table or any DB error reads as
    ``False`` (and is not cached, so a healed DB is seen immediately);
    this helper never raises into a request path.
    """
    sid = str(school_id or "").strip()[:64]
    if not sid:
        return False
    now = _sandbox_clock()
    cached = _SCHOOL_SANDBOX_CACHE.get(sid)
    if cached is not None and now - cached[0] < _SANDBOX_TTL_S:
        return cached[1]
    try:
        with tenant_scope(sid):
            conn = _resolve_pg_connect()(connect_timeout=PG_CONNECT_TIMEOUT)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT sandbox FROM schools WHERE school_id=%s",
                        (sid,),
                    )
                    row = cur.fetchone()
            finally:
                conn.close()
    except Exception:
        return False
    value = bool(row and row[0])
    _SCHOOL_SANDBOX_CACHE[sid] = (now, value)
    return value


def _redact_hard_ids(text: str) -> tuple[str, list[str], int]:
    """Replace e-mail, Emirates ID and phone matches; return types and count.

    One implementation for every caller (traces, outbound staging and the LLM
    egress choke) so the patterns and their order cannot drift apart.
    """
    sanitized = str(text or "")
    redacted_types: list[str] = []
    count = 0
    sanitized, n = _replace_counting(EMAIL_PATTERN, REDACTED_EMAIL, sanitized)
    if n:
        count += n
        redacted_types.append("email")
    sanitized, n = _replace_counting(EID_PATTERN, REDACTED_EID, sanitized)
    if n:
        count += n
        redacted_types.append("emirates_id")
    for pattern in PHONE_PATTERNS:
        sanitized, n = _replace_counting(pattern, REDACTED_PHONE, sanitized)
        if n:
            count += n
            redacted_types.append("phone")
    return sanitized, redacted_types, count


def redact_free_text(text: str) -> tuple[str, int]:
    """Pure, side-effect-free PII scrub for trace observations.

    Unlike :func:`strip_pii_for_broadcast` this never writes an audit row and
    never queries the roster. Trace persistence calls it on every observation,
    so it must stay deterministic and fast. It removes the three hard
    identifiers (Emirates ID, e-mail, phone); callers must not put student
    names into observations in the first place.
    """
    sanitized, _types, count = _redact_hard_ids(text)
    return sanitized, count


def _replace_counting(pattern: re.Pattern[str], repl: str, text: str) -> tuple[str, int]:
    return pattern.subn(repl, text)


@school_scoped
def strip_pii_for_broadcast(text: str, *,
                            allowed_student_names: Optional[set[str]] = None,
                            school_id: str = "default",
                            actor: str = "system",
                            known_student_names: Optional[set[str]] = None) -> dict[str, Any]:
    """Redact phones, Emirates IDs, e-mails and third-party student names.

    Returns ``{"sanitized_text", "redaction_count", "redacted_types"}`` and writes
    one ``EVENT_SIDE_EFFECT`` audit row when anything was redacted.
    """
    original = str(text or "")
    sanitized = original
    redacted_types: list[str] = []
    count = 0

    sanitized, n = _replace_counting(EMAIL_PATTERN, REDACTED_EMAIL, sanitized)
    if n:
        count += n
        redacted_types.append("email")

    sanitized, n = _replace_counting(EID_PATTERN, REDACTED_EID, sanitized)
    if n:
        count += n
        redacted_types.append("emirates_id")

    for pattern in PHONE_PATTERNS:
        sanitized, n = _replace_counting(pattern, REDACTED_PHONE, sanitized)
        if n:
            count += n
            redacted_types.append("phone")

    names = known_student_names if known_student_names is not None \
        else _load_known_student_names(school_id)
    allowed = {str(name).strip().lower() for name in (allowed_student_names or set())}
    redacted_names: list[str] = []
    for name in sorted((name for name in names if len(name) >= 4), key=len, reverse=True):
        if name.strip().lower() in allowed:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
        sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
        if n:
            count += n
            redacted_names.append(name)
    if names:
        pass
    else:
        # No roster was available: fall back to conservative Capitalised-name
        # matching so an unknown third-party child is not leaked by a DB outage.
        for candidate in sorted(_heuristic_full_names(sanitized, allowed),
                                key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(candidate)}(?!\w)")
            sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
            if n:
                count += n
                redacted_names.append(candidate)
    if redacted_names:
        redacted_types.append("student_name")

    # Stable de-duplication of type names while preserving detection order.
    redacted_types = list(dict.fromkeys(redacted_types))
    result = {
        "sanitized_text": sanitized,
        "redaction_count": count,
        "redacted_types": redacted_types,
        "school_id": str(school_id)[:64],
    }
    if count:
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            "pii_guard_redaction",
            "redacted",
            actor=actor,
            school_id=school_id,
            detail={
                "redaction_count": count,
                "redacted_types": redacted_types,
                "student_names_redacted": len(redacted_names),
            },
        )
    return result


@school_scoped
def redact_for_model(text: str, school_id: str = "default",
                     known_student_names: Optional[set[str]] = None
                     ) -> dict[str, Any]:
    """Pure redaction for a model payload: no audit row, no data retention.

    Removes e-mails, Emirates IDs, phones and every known student name in the
    school roster (with the conservative capitalised-name fallback when the
    roster is unavailable). The grader calls this before any external
    inference; ``redact_free_text`` alone only removes the hard identifiers.

    ``known_student_names`` lets a caller that already loaded the school roster
    reuse it for several fields of one payload instead of querying per field.
    ``None`` loads the roster; an empty set means "no roster available" and
    uses the conservative fallback, exactly like a failed lookup.
    """
    sanitized, redacted_types, count = _redact_hard_ids(text)
    names = (known_student_names if known_student_names is not None
             else _load_known_student_names(school_id))
    name_redacted = False
    if names:
        for name in sorted((name for name in names if len(name) >= 4),
                           key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
            sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
            if n:
                count += n
                name_redacted = True
    else:
        for candidate in sorted(_heuristic_full_names(sanitized, set()),
                                key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(candidate)}(?!\w)")
            sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
            if n:
                count += n
                name_redacted = True
    if name_redacted:
        redacted_types.append("student_name" if names else "name_like")
    return {
        "sanitized_text": sanitized,
        "redaction_count": count,
        "redacted_types": list(dict.fromkeys(redacted_types)),
    }


def scrub_for_model_egress(text: str, school_id: Optional[str] = None,
                           known_student_names: Optional[set[str]] = None
                           ) -> dict[str, Any]:
    """Pure, idempotent scrub for a payload about to leave the process.

    This is the shared implementation behind the LLM egress choke. When a
    school context is supplied the school-scoped roster is used (a known
    student name is redacted, not only the hard identifiers); with no school
    context only e-mail, Emirates ID and phone are removed, because there is
    no tenant-safe roster to match against.

    It is idempotent by construction: every replacement is a bracketed
    placeholder that does not match an e-mail, Emirates ID, phone or
    capitalised-name pattern, so a payload already scrubbed by
    :func:`redact_for_model` (grading) is unchanged on a second pass.

    No audit row is written: the caller logs a count and category only.
    """
    if school_id:
        payload = redact_for_model(
            text, str(school_id)[:64], known_student_names=known_student_names)
        return {
            **payload,
            "school_scoped": True,
        }
    sanitized, redacted_types, count = _redact_hard_ids(text)
    return {
        "sanitized_text": sanitized,
        "redaction_count": count,
        "redacted_types": redacted_types,
        "school_scoped": False,
    }


# ---------------------------------------------------------------------------
# WhatsApp .txt group export archive
# ---------------------------------------------------------------------------

# Common Android/iOS export headers, e.g.
#   [01/09/25, 08:15:32] Ahmed: Good morning
#   01/09/2025, 08:15 - Ahmed: Good morning
#   [2025-09-01, 08:15:32] Ahmed: Good morning
_EXPORT_HEADER_RE = re.compile(
    r"^\[?(?P<date>\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}|\d{4}-\d{2}-\d{2})"
    r",?\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:\s?[APap][Mm])?)\]?"
    r"\s*(?:-\s*)?(?P<sender>[^:]{1,120}):\s?(?P<body>.*)$"
)
_SYSTEM_LINE_RE = re.compile(
    r"messages and calls are end-to-end encrypted|created group|added you|"
    r"changed the subject|changed this group's icon|left$",
    re.IGNORECASE,
)


def _parse_export_timestamp(raw_date: str, raw_time: str) -> str:
    text = f"{raw_date.strip()} {raw_time.strip()}".upper()
    formats = (
        "%d/%m/%y %H:%M:%S", "%d/%m/%y %H:%M",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%d.%m.%y %H:%M:%S", "%d.%m.%Y %H:%M",
        "%d/%m/%y %I:%M:%S %p", "%d/%m/%Y %I:%M:%S %p",
        "%d/%m/%y %I:%M %p", "%d/%m/%Y %I:%M %p",
    )
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt)
            # WhatsApp exports carry local UAE wall-clock time. Stamp GST.
            return parsed.replace(tzinfo=timezone(timedelta(hours=4))).isoformat()
        except ValueError:
            continue
    return ""


def _sender_hash(school_id: str, sender: str) -> str:
    raw = f"{school_id}:{sender.strip()}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()


def parse_whatsapp_group_export(export_text: str,
                                school_id: str = "default") -> list[dict[str, Any]]:
    """Parse a WhatsApp ``.txt`` export into phone-masked archive records.

    The sender identity is replaced by a stable per-school hash; message bodies
    pass through :func:`strip_pii_for_broadcast`. System/encryption notices are
    skipped rather than archived.
    """
    records: list[dict[str, Any]] = []
    current: Optional[dict[str, Any]] = None

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        body = "\n".join(current.pop("_lines")).strip()
        if body and not _SYSTEM_LINE_RE.search(body):
            cleaned = strip_pii_for_broadcast(
                body, school_id=school_id, actor="whatsapp_group_archive"
            )
            current["sanitized_text"] = cleaned["sanitized_text"]
            current["redaction_count"] = cleaned["redaction_count"]
            current["redacted_types"] = cleaned["redacted_types"]
            records.append(current)
        current = None

    for line in str(export_text or "").splitlines():
        clean_line = line.strip().lstrip("\u200e\u200f\ufeff")
        match = _EXPORT_HEADER_RE.match(clean_line)
        if match:
            flush()
            timestamp = _parse_export_timestamp(match.group("date"), match.group("time"))
            current = {
                "school_id": str(school_id)[:64],
                "sender_hash": _sender_hash(school_id, match.group("sender")),
                "timestamp_iso": timestamp,
                "_lines": [match.group("body")],
            }
        elif current is not None:
            current["_lines"].append(line)
    flush()
    return records
