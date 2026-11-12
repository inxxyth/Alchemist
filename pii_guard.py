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
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import audit_log

try:  # psycopg2 is a hard runtime dependency; import failure must not break PII
    import psycopg2
except Exception:  # pragma: no cover
    psycopg2 = None

PG_CONFIG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
PG_CONNECT_TIMEOUT = 3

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


def _load_known_student_names(school_id: str) -> set[str]:
    """Best-effort school-scoped roster lookup; a DB outage means no names."""
    if psycopg2 is None:
        return set()
    try:
        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)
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


def load_known_student_names(school_id: str) -> set[str]:
    """Public, best-effort school roster name set (empty on DB failure)."""
    return _load_known_student_names(school_id)


def redact_free_text(text: str) -> tuple[str, int]:
    """Pure, side-effect-free PII scrub for trace observations.

    Unlike :func:`strip_pii_for_broadcast` this never writes an audit row and
    never queries the roster. Trace persistence calls it on every observation,
    so it must stay deterministic and fast. It removes the three hard
    identifiers (Emirates ID, e-mail, phone); callers must not put student
    names into observations in the first place.
    """
    sanitized = str(text or "")
    count = 0
    sanitized, n = _replace_counting(EMAIL_PATTERN, REDACTED_EMAIL, sanitized)
    count += n
    sanitized, n = _replace_counting(EID_PATTERN, REDACTED_EID, sanitized)
    count += n
    for pattern in PHONE_PATTERNS:
        sanitized, n = _replace_counting(pattern, REDACTED_PHONE, sanitized)
        count += n
    return sanitized, count


def _replace_counting(pattern: re.Pattern[str], repl: str, text: str) -> tuple[str, int]:
    return pattern.subn(repl, text)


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


def redact_for_model(text: str, school_id: str = "default") -> dict[str, Any]:
    """Pure redaction for a model payload: no audit row, no data retention.

    Removes e-mails, Emirates IDs, phones and every known student name in the
    school roster (with the conservative capitalised-name fallback when the
    roster is unavailable). The grader calls this before any external
    inference; ``redact_free_text`` alone only removes the hard identifiers.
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
    names = _load_known_student_names(school_id)
    if names:
        for name in sorted((name for name in names if len(name) >= 4),
                           key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)
            sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
            if n:
                count += n
    else:
        for candidate in sorted(_heuristic_full_names(sanitized, set()),
                                key=len, reverse=True):
            pattern = re.compile(rf"(?<!\w){re.escape(candidate)}(?!\w)")
            sanitized, n = _replace_counting(pattern, REDACTED_NAME, sanitized)
            if n:
                count += n
    if count:
        redacted_types.append("student_name" if names else "name_like")
    return {
        "sanitized_text": sanitized,
        "redaction_count": count,
        "redacted_types": list(dict.fromkeys(redacted_types)),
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
