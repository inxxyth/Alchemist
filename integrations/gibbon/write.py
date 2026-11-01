"""Gibbon write-back adapter (Phase G4).

Writes are deliberately narrow: staff absence + dates, staff coverage +
dates, and messenger drafts.  Reads use the existing read-only connector
account; writes use a dedicated account granted only SELECT/INSERT/UPDATE on
the seven target tables (see ``scripts/gibbon/writeback-grants.sql``).

Every operation accepts an optional ``conn`` so tests can run inside a
transaction and roll back.  When the adapter opens the connection itself it
owns the transaction: commit on success, rollback on error, always close.
"""

from __future__ import annotations

import os
import secrets
import smtplib
from contextlib import contextmanager
from datetime import date
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any, Iterator, Optional

import pymysql

READ_MYSQL = {
    "host": os.environ.get("GIBBON_MYSQL_HOST", "127.0.0.1"),
    "port": int(os.environ.get("GIBBON_MYSQL_PORT", "3306")),
    "user": os.environ.get("GIBBON_MYSQL_USER", "gibbon"),
    "password": os.environ.get("GIBBON_MYSQL_PASSWORD", "msoe_gibbon_2026"),
    "database": os.environ.get("GIBBON_MYSQL_DB", "gibbon"),
    "charset": "utf8mb4",
    "connect_timeout": 8,
}

WRITE_MYSQL = {
    **READ_MYSQL,
    "user": os.environ.get("GIBBON_WRITE_MYSQL_USER", "msoe_write"),
    "password": os.environ.get("GIBBON_WRITE_MYSQL_PASSWORD", "msoe_gibbon_write_2026"),
}

SMTP_HOST = os.environ.get("MSOE_SMTP_HOST", "mailhog")
SMTP_PORT = int(os.environ.get("MSOE_SMTP_PORT", "1025"))
SMTP_FROM = os.environ.get("MSOE_SMTP_FROM", "alchemist@msoe.localhost")
MAILHOG_API = os.environ.get("MSOE_MAILHOG_API", "http://mailhog:8025")

ABSENCE_STATUSES = ("Pending Approval", "Approved")
COVERAGE_STATUSES = ("Requested", "Accepted")


class WritebackError(RuntimeError):
    """A source-side write could not be completed."""


def _open(settings: dict[str, Any]):
    return pymysql.connect(**settings, cursorclass=pymysql.cursors.DictCursor)


def _read():
    return _open(READ_MYSQL)


def _write():
    return _open(WRITE_MYSQL)


@contextmanager
def _write_transaction(conn: Any | None) -> Iterator[Any]:
    if conn is not None:
        yield conn
        return
    owned = _write()
    try:
        yield owned
        owned.commit()
    except Exception:
        owned.rollback()
        raise
    finally:
        owned.close()


def _marker(idempotency_key: Optional[str]) -> str:
    if not idempotency_key:
        return ""
    safe = "".join(c for c in str(idempotency_key) if c.isalnum() or c in "-_.")[:80]
    return f"[msoe:{safe}]"


def _person_id(payload: dict[str, Any], *names: str) -> int:
    for name in names:
        value = payload.get(name)
        if value not in (None, ""):
            try:
                return int(str(value))
            except ValueError as exc:
                raise WritebackError(f"{name} must be a Gibbon person id") from exc
    raise WritebackError(f"missing required field: {names[0]}")


def _iso_date(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError) as exc:
        raise WritebackError(f"invalid leave_date: {value!r}") from exc


def _school_year(read_conn: Any) -> int:
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT gibbonSchoolYearID FROM gibbonSchoolYear "
            "WHERE status='Current' ORDER BY sequenceNumber DESC LIMIT 1"
        )
        row = cur.fetchone()
        if row:
            return int(row["gibbonSchoolYearID"])
        cur.execute(
            "SELECT gibbonSchoolYearID FROM gibbonSchoolYear "
            "ORDER BY sequenceNumber DESC LIMIT 1"
        )
        row = cur.fetchone()
    if not row:
        raise WritebackError("Gibbon has no school year configured")
    return int(row["gibbonSchoolYearID"])


def _absence_type(read_conn: Any, name: Optional[str]) -> int:
    wanted = (name or "Personal Leave").strip() or "Personal Leave"
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT gibbonStaffAbsenceTypeID FROM gibbonStaffAbsenceType "
            "WHERE name=%s LIMIT 1",
            (wanted,),
        )
        row = cur.fetchone()
        if row:
            return int(row["gibbonStaffAbsenceTypeID"])
        cur.execute(
            "SELECT gibbonStaffAbsenceTypeID FROM gibbonStaffAbsenceType "
            "ORDER BY gibbonStaffAbsenceTypeID LIMIT 1"
        )
        row = cur.fetchone()
    if not row:
        raise WritebackError("Gibbon has no staff absence types configured")
    return int(row["gibbonStaffAbsenceTypeID"])


def _system_person(read_conn: Any) -> int:
    configured = os.environ.get("MSOE_GIBBON_SYSTEM_PERSON_ID")
    if configured:
        return int(configured)
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT gibbonPersonID FROM gibbonPerson "
            "WHERE status='Full' ORDER BY gibbonPersonID LIMIT 1"
        )
        row = cur.fetchone()
    if not row:
        raise WritebackError("Gibbon has no active person to use as creator")
    return int(row["gibbonPersonID"])


def _existing(conn: Any, table: str, id_col: str, marker_col: str,
              marker: str, person_col: str, person_id: int) -> Optional[dict[str, Any]]:
    if not marker:
        return None
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT * FROM {table} WHERE {person_col}=%s AND {marker_col} LIKE %s "
            f"ORDER BY {id_col} DESC LIMIT 1",
            (person_id, f"%{marker}%"),
        )
        return cur.fetchone()


def create_leave_request(payload: dict[str, Any], *,
                         conn: Any | None = None,
                         idempotency_key: Optional[str] = None) -> dict[str, Any]:
    """Insert a Gibbon staff absence plus its dated row."""
    person_id = _person_id(payload, "person_id", "staff_person_id")
    leave_date = _iso_date(payload.get("leave_date"))
    status = str(payload.get("status") or "Approved")
    if status not in ABSENCE_STATUSES:
        raise WritebackError(f"invalid absence status: {status}")
    marker = _marker(idempotency_key)
    reason = str(payload.get("reason") or "Staff leave")[:60]
    comment = f"{marker} {reason}".strip()

    read_conn = _read()
    try:
        school_year = _school_year(read_conn)
        type_id = _absence_type(read_conn, payload.get("absence_type"))
        creator = int(payload.get("creator_person_id") or _system_person(read_conn))
        approver = int(payload.get("approver_person_id") or creator)
    finally:
        read_conn.close()

    with _write_transaction(conn) as write_conn:
        existing = _existing(write_conn, "gibbonStaffAbsence",
                             "gibbonStaffAbsenceID", "comment", marker,
                             "gibbonPersonID", person_id)
        if existing:
            with write_conn.cursor() as cur:
                cur.execute(
                    "SELECT gibbonStaffAbsenceDateID FROM gibbonStaffAbsenceDate "
                    "WHERE gibbonStaffAbsenceID=%s ORDER BY gibbonStaffAbsenceDateID",
                    (existing["gibbonStaffAbsenceID"],),
                )
                date_ids = [int(r["gibbonStaffAbsenceDateID"]) for r in cur.fetchall()]
            return {
                "table": "gibbonStaffAbsence",
                "absence_id": int(existing["gibbonStaffAbsenceID"]),
                "absence_date_ids": date_ids,
                "person_id": person_id,
                "leave_date": leave_date,
                "status": existing["status"],
                "idempotent": True,
            }

        with write_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO gibbonStaffAbsence "
                "(gibbonStaffAbsenceTypeID, gibbonSchoolYearID, gibbonPersonID, "
                " reason, comment, status, coverageRequired, "
                " gibbonPersonIDApproval, timestampApproval, gibbonPersonIDCreator) "
                "VALUES (%s, %s, %s, %s, %s, %s, 'Y', %s, NOW(), %s)",
                (type_id, school_year, person_id, reason, comment, status,
                 approver, creator),
            )
            absence_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO gibbonStaffAbsenceDate "
                "(gibbonStaffAbsenceID, `date`, allDay, value) "
                "VALUES (%s, %s, 'Y', 1.00)",
                (absence_id, leave_date),
            )
            date_id = int(cur.lastrowid)
        return {
            "table": "gibbonStaffAbsence",
            "absence_id": absence_id,
            "absence_date_ids": [date_id],
            "person_id": person_id,
            "leave_date": leave_date,
            "status": status,
            "idempotent": False,
        }


def assign_substitute(payload: dict[str, Any], *,
                      conn: Any | None = None,
                      idempotency_key: Optional[str] = None) -> dict[str, Any]:
    """Insert Gibbon staff coverage plus its dated row."""
    person_id = _person_id(payload, "person_id", "staff_person_id")
    substitute_id = _person_id(payload, "substitute_person_id", "substitute_id")
    leave_date = _iso_date(payload.get("leave_date"))
    status = str(payload.get("status") or "Requested")
    if status not in COVERAGE_STATUSES:
        raise WritebackError(f"invalid coverage status: {status}")
    marker = _marker(idempotency_key)
    subject = str(payload.get("subject_needed") or "Cover")[:255]
    notes = f"{marker} {subject}".strip()

    read_conn = _read()
    try:
        school_year = _school_year(read_conn)
        absence_id = payload.get("absence_id")
        absence_date_id = payload.get("absence_date_id")
        if absence_id in (None, "") or absence_date_id in (None, ""):
            with read_conn.cursor() as cur:
                cur.execute(
                    "SELECT a.gibbonStaffAbsenceID, d.gibbonStaffAbsenceDateID "
                    "FROM gibbonStaffAbsence a "
                    "JOIN gibbonStaffAbsenceDate d "
                    "  ON d.gibbonStaffAbsenceID=a.gibbonStaffAbsenceID "
                    "WHERE a.gibbonPersonID=%s AND d.`date`=%s "
                    "ORDER BY a.gibbonStaffAbsenceID DESC LIMIT 1",
                    (person_id, leave_date),
                )
                linked = cur.fetchone()
            if linked:
                absence_id = absence_id or linked["gibbonStaffAbsenceID"]
                absence_date_id = absence_date_id or linked["gibbonStaffAbsenceDateID"]
        status_actor = int(payload.get("approver_person_id") or substitute_id)
    finally:
        read_conn.close()

    with _write_transaction(conn) as write_conn:
        existing = _existing(write_conn, "gibbonStaffCoverage",
                             "gibbonStaffCoverageID", "notesCoverage", marker,
                             "gibbonPersonID", person_id)
        if existing:
            with write_conn.cursor() as cur:
                cur.execute(
                    "SELECT gibbonStaffCoverageDateID FROM gibbonStaffCoverageDate "
                    "WHERE gibbonStaffCoverageID=%s ORDER BY gibbonStaffCoverageDateID",
                    (existing["gibbonStaffCoverageID"],),
                )
                date_ids = [int(r["gibbonStaffCoverageDateID"]) for r in cur.fetchall()]
            return {
                "table": "gibbonStaffCoverage",
                "coverage_id": int(existing["gibbonStaffCoverageID"]),
                "coverage_date_ids": date_ids,
                "person_id": person_id,
                "substitute_person_id": substitute_id,
                "leave_date": leave_date,
                "status": existing["status"],
                "request_type": existing["requestType"],
                "idempotent": True,
            }

        with write_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO gibbonStaffCoverage "
                "(gibbonStaffAbsenceID, gibbonSchoolYearID, gibbonPersonID, status, "
                " requestType, substituteTypes, gibbonPersonIDStatus, "
                " gibbonPersonIDCoverage, notesCoverage) "
                "VALUES (%s, %s, %s, %s, 'Assigned', %s, %s, %s, %s)",
                (absence_id, school_year, person_id, status, subject,
                 status_actor, substitute_id, notes),
            )
            coverage_id = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO gibbonStaffCoverageDate "
                "(gibbonStaffCoverageID, gibbonStaffAbsenceDateID, `date`, allDay, "
                " value, gibbonPersonIDUnavailable, reason) "
                "VALUES (%s, %s, %s, 'Y', 1.00, %s, %s)",
                (coverage_id, absence_date_id, leave_date, person_id, subject),
            )
            coverage_date_id = int(cur.lastrowid)
        return {
            "table": "gibbonStaffCoverage",
            "coverage_id": coverage_id,
            "coverage_date_ids": [coverage_date_id],
            "person_id": person_id,
            "substitute_person_id": substitute_id,
            "leave_date": leave_date,
            "status": status,
            "request_type": "Assigned",
            "idempotent": False,
        }


def _recipients(read_conn: Any, payload: dict[str, Any]) -> list[dict[str, Any]]:
    explicit = payload.get("recipient_person_ids") or []
    if explicit:
        ids = [int(v) for v in explicit]
        with read_conn.cursor() as cur:
            cur.execute(
                "SELECT gibbonPersonID, email FROM gibbonPerson "
                f"WHERE gibbonPersonID IN ({','.join(['%s'] * len(ids))})",
                tuple(ids),
            )
            return list(cur.fetchall())

    raw = payload.get("to") or ""
    if isinstance(raw, (list, tuple)):
        emails = [str(e).strip() for e in raw if str(e).strip()]
    else:
        emails = [e.strip() for e in str(raw).replace(";", ",").split(",") if e.strip()]
    if not emails:
        raise WritebackError("messenger draft has no resolvable recipient email")
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT gibbonPersonID, email FROM gibbonPerson "
            f"WHERE email IN ({','.join(['%s'] * len(emails))})",
            tuple(emails),
        )
        found = list(cur.fetchall())
    if found:
        return found

    # Demo bridge rows may carry a placeholder parent email.  Fall back to the
    # student's Gibbon family adults, preferring the address we were given.
    student = payload.get("student_person_id") or payload.get("person_id")
    if student not in (None, "") and str(student).strip().isdigit():
        with read_conn.cursor() as cur:
            cur.execute(
                "SELECT p.gibbonPersonID, p.email, fa.contactPriority "
                "FROM gibbonFamilyChild fc "
                "JOIN gibbonFamilyAdult fa ON fa.gibbonFamilyID=fc.gibbonFamilyID "
                "JOIN gibbonPerson p ON p.gibbonPersonID=fa.gibbonPersonID "
                "WHERE fc.gibbonPersonID=%s AND p.email IS NOT NULL "
                "ORDER BY fa.contactPriority, p.gibbonPersonID",
                (int(str(student).strip()),),
            )
            family = list(cur.fetchall())
        if family:
            preferred = [r for r in family if r["email"] in emails]
            return preferred[:1] or family[:1]

    raise WritebackError(
        "no Gibbon person matches recipient email(s): " + ", ".join(emails)
    )


def _is_parent(read_conn: Any, person_id: int) -> bool:
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM gibbonFamilyAdult WHERE gibbonPersonID=%s LIMIT 1",
            (person_id,),
        )
        return cur.fetchone() is not None


def _check(code: str, ok: bool, detail: str, source: str) -> dict[str, Any]:
    return {
        "code": code,
        "ok": bool(ok),
        "severity": "blocker",
        "detail": detail,
        "source": source,
    }


def _person_exists(read_conn: Any, person_id: int) -> bool:
    with read_conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM gibbonPerson WHERE gibbonPersonID=%s",
            (person_id,),
        )
        return cur.fetchone() is not None


def preflight_write(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Read-only checks that mirror the write path's hard requirements.

    This is what keeps the approval inbox from offering a write that is
    already known to fail (for example a demo-only student with no Gibbon
    person and a placeholder parent address).  It never inserts a person and
    never sends a message.
    """
    checks: list[dict[str, Any]] = []
    context: dict[str, Any] = {}
    read_conn = _read()
    try:
        if action == "SEND_PARENT_NOTIFICATION":
            body = str(payload.get("body") or "")
            checks.append(_check(
                "MESSAGE_BODY", bool(body.strip()),
                "Message body is present." if body.strip() else "Message body is empty.",
                "payload.body",
            ))
            to_value = payload.get("to")
            if not to_value and not payload.get("recipient_person_ids"):
                checks.append(_check(
                    "RECIPIENT_PRESENT", False,
                    "No recipient email or recipient_person_ids supplied.",
                    "payload.to",
                ))
            else:
                try:
                    recipients = _recipients(read_conn, payload)
                    emails = sorted(
                        str(row.get("email")) for row in recipients if row.get("email")
                    )
                    context["recipient"] = {
                        "person_ids": [int(row["gibbonPersonID"]) for row in recipients],
                        "emails": emails,
                        "source": (
                            "recipient_person_ids" if payload.get("recipient_person_ids")
                            else "email" if emails else "family"
                        ),
                    }
                    checks.append(_check(
                        "RECIPIENT_RESOLVED", bool(recipients),
                        (f"Resolved {len(recipients)} host recipient(s): "
                         f"{', '.join(emails) or 'no email address'}.")
                        if recipients else "No host recipient resolved.",
                        "gibbonPerson/gibbonFamilyAdult",
                    ))
                except (WritebackError, ValueError) as exc:
                    checks.append(_check(
                        "RECIPIENT_NOT_IN_HOST", False, str(exc),
                        "gibbonPerson/gibbonFamilyAdult",
                    ))
                    context.setdefault("recipient", {
                        "emails": ([to_value] if isinstance(to_value, str) else list(to_value or [])),
                        "student_person_id": payload.get("student_person_id"),
                        "source": "unresolved",
                    })
        elif action == "CREATE_LEAVE_REQUEST":
            try:
                person_id = _person_id(payload, "person_id", "staff_person_id")
                exists = _person_exists(read_conn, person_id)
                checks.append(_check(
                    "PERSON_PRESENT", exists,
                    f"Staff person {person_id} is present in the host."
                    if exists
                    else f"Staff person {person_id} does not exist in the host.",
                    "gibbonPerson",
                ))
            except (WritebackError, ValueError) as exc:
                checks.append(_check("PERSON_PRESENT", False, str(exc), "payload"))
            try:
                _iso_date(payload.get("leave_date"))
                checks.append(_check(
                    "LEAVE_DATE", True,
                    f"Leave date {payload.get('leave_date')} is valid.", "payload.leave_date",
                ))
            except (WritebackError, ValueError) as exc:
                checks.append(_check("LEAVE_DATE", False, str(exc), "payload.leave_date"))
        elif action == "ASSIGN_SUBSTITUTE":
            try:
                person_id = _person_id(payload, "person_id", "staff_person_id")
                substitute_id = _person_id(
                    payload, "substitute_person_id", "substitute_id"
                )
                checks.append(_check(
                    "PEOPLE_DISTINCT", person_id != substitute_id,
                    ("Teacher and substitute are different host people."
                     if person_id != substitute_id
                     else "Teacher and substitute resolve to the same host person."),
                    "payload",
                ))
                for label, pid in (("teacher", person_id), ("substitute", substitute_id)):
                    exists = _person_exists(read_conn, pid)
                    checks.append(_check(
                        f"{label.upper()}_PERSON_PRESENT", exists,
                        f"{label.title()} person {pid} "
                        f"{'is present' if exists else 'does not exist'} in the host.",
                        "gibbonPerson",
                    ))
                context["people"] = {"teacher": person_id, "substitute": substitute_id}
            except (WritebackError, ValueError) as exc:
                checks.append(_check("PERSON_PRESENT", False, str(exc), "payload"))
            try:
                _iso_date(payload.get("leave_date"))
                checks.append(_check(
                    "LEAVE_DATE", True,
                    f"Coverage date {payload.get('leave_date')} is valid.",
                    "payload.leave_date",
                ))
            except (WritebackError, ValueError) as exc:
                checks.append(_check("LEAVE_DATE", False, str(exc), "payload.leave_date"))
        else:
            checks.append({
                "code": "NO_PREFLIGHT",
                "ok": True,
                "severity": "warning",
                "detail": f"No specific preflight rule for {action}; target exists.",
                "source": "preflight_write",
            })
    finally:
        read_conn.close()
    return {"checks": checks, "context": context}


def create_messenger_draft(payload: dict[str, Any], *,
                           conn: Any | None = None,
                           idempotency_key: Optional[str] = None) -> dict[str, Any]:
    """Insert a Gibbon messenger draft; never sends it from the SIS."""
    subject = str(payload.get("subject") or "MSOE notification")[:60]
    body = str(payload.get("body") or "")
    if not body.strip():
        raise WritebackError("messenger draft has an empty body")
    marker = _marker(idempotency_key)
    report = f"{marker} Draft created by Alchemist; not sent.".strip()

    read_conn = _read()
    try:
        recipients = _recipients(read_conn, payload)
        sender = int(payload.get("sender_person_id") or _system_person(read_conn))
        recipient_ids = [int(r["gibbonPersonID"]) for r in recipients]
        recipient_emails = [str(r["email"]) for r in recipients]
        parent_flags = {pid: _is_parent(read_conn, pid) for pid in recipient_ids}
    finally:
        read_conn.close()

    with _write_transaction(conn) as write_conn:
        if marker:
            with write_conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM gibbonMessenger WHERE emailReport LIKE %s "
                    "ORDER BY gibbonMessengerID DESC LIMIT 1",
                    (f"%{marker}%",),
                )
                existing = cur.fetchone()
            if existing:
                return {
                    "table": "gibbonMessenger",
                    "messenger_id": int(existing["gibbonMessengerID"]),
                    "recipient_person_ids": recipient_ids,
                    "recipient_emails": recipient_emails,
                    "status": existing["status"],
                    "idempotent": True,
                }

        with write_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO gibbonMessenger "
                "(status, email, messageWall, sms, subject, body, gibbonPersonID, "
                " emailReport, emailReceipt, individualNaming, includeSignature, "
                " smsReport, confidential, enableSharingLink) "
                "VALUES ('Draft', 'Y', 'N', 'N', %s, %s, %s, %s, 'N', 'N', 'N', "
                " '', 'N', 'N')",
                (subject, body, sender, report),
            )
            messenger_id = int(cur.lastrowid)
            for recipient in recipients:
                pid = int(recipient["gibbonPersonID"])
                is_parent = parent_flags[pid]
                cur.execute(
                    "INSERT INTO gibbonMessengerTarget "
                    "(gibbonMessengerID, type, id, parents, students, staff) "
                    "VALUES (%s, 'Individuals', %s, %s, 'N', %s)",
                    (messenger_id, str(pid), "Y" if is_parent else "N",
                     "N" if is_parent else "Y"),
                )
                cur.execute(
                    "INSERT INTO gibbonMessengerReceipt "
                    "(gibbonMessengerID, gibbonPersonID, sent, targetType, targetID, "
                    " contactType, contactDetail, `key`, confirmed, unsubscribeKey) "
                    "VALUES (%s, %s, 'N', 'Individuals', %s, 'Email', %s, %s, 'N', %s)",
                    (messenger_id, pid, str(pid), recipient.get("email"),
                     secrets.token_hex(12), secrets.token_hex(16)),
                )
        return {
            "table": "gibbonMessenger",
            "messenger_id": messenger_id,
            "recipient_person_ids": recipient_ids,
            "recipient_emails": recipient_emails,
            "status": "Draft",
            "idempotent": False,
        }


def send_notification(payload: dict[str, Any]) -> dict[str, Any]:
    """Deliver an approved notification to the demo MailHog SMTP sink."""
    to = payload.get("to")
    if isinstance(to, (list, tuple)):
        recipients = [str(v) for v in to]
    else:
        recipients = [v.strip() for v in str(to or "").replace(";", ",").split(",")
                      if v.strip()]
    if not recipients:
        raise WritebackError("notification has no recipient")
    subject = str(payload.get("subject") or "MSOE notification")
    body = str(payload.get("body") or "")
    message = EmailMessage()
    message["From"] = str(payload.get("from") or SMTP_FROM)
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="msoe.localhost")
    message.set_content(body)

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as smtp:
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise WritebackError(f"MailHog delivery failed: {exc}") from exc

    return {
        "table": "mailhog",
        "channel": "email",
        "to": recipients,
        "subject": subject,
        "message_id": message["Message-ID"],
        "mailhog_api": MAILHOG_API,
        "idempotent": False,
    }
