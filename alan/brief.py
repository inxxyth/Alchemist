"""Morning brief v1 (Day 4, PLAN §5.4) — counted facts, never prose.

A brief is a list of counted facts.  Every line is one ``SELECT COUNT(*)``
against a table the school already owns, and every line carries the table it
came from, the instant the count was taken and a short query digest.  The
sentence at the top is a *rendering* of those facts; it is never the source.

The rules this module enforces:

* a line exists only when the query actually returned rows — an empty source is
  omitted, never rendered as an invented zero;
* a source that is missing or unreadable is **named** in ``unavailable`` and is
  never reported as zero;
* every count in the payload is a row count from one query, and the exact
  number is also recorded in ``sources`` (including the zeros) so a reader can
  audit what ran;
* no model is called: the deterministic template *is* the product, so
  ``MSOE_LLM_EXTERNAL=off`` cannot change the output;
* nothing is written here.  This module reads six tables and returns a dict;
  persistence and scheduling live in :mod:`alan.worker`.

PII: a brief names counts, sources and domains.  It never names a student,
guardian, contact, grade or clinic detail, and no SQL here selects one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Optional

import psycopg2
import psycopg2.extras

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence

WORKFLOW = "morning_brief"
CRON = "30 6 * * *"
TIMEZONE = "Asia/Dubai"
LABEL = "Morning brief"
PG_CONNECT_TIMEOUT = 5
#: A slow query must not wedge the worker: the database enforces the budget.
STATEMENT_TIMEOUT_MS = 5000

DUBAI_TODAY_SQL = "(NOW() AT TIME ZONE 'Asia/Dubai')::date"


@dataclass(frozen=True)
class Source:
    """One table, one count, one label the UI can render."""

    key: str
    label: str
    unit: str
    domain: str
    table: str
    sql: str


#: The v1 brief.  Each entry is a real table in ``schema.sql``; a table that is
#: not present is reported as missing by name, never as a zero count.
SOURCES: tuple[Source, ...] = (
    Source(
        key="risk_sen_iep_overdue",
        label="SEN IEP reviews overdue",
        unit="reviews",
        domain="SEN",
        table="sen_profiles",
        sql=(
            "SELECT COUNT(*) AS count FROM sen_profiles "
            "WHERE school_id = %s AND iep_review_date < " + DUBAI_TODAY_SQL
        ),
    ),
    Source(
        key="risk_sen_pass_unsynced",
        label="SEN PASS records pending sync",
        unit="records",
        domain="Compliance",
        table="sen_profiles",
        sql=(
            "SELECT COUNT(*) AS count FROM sen_profiles "
            "WHERE school_id = %s AND pass_sync_status = 'PENDING_PASS_SYNC'"
        ),
    ),
    Source(
        key="approvals_pending",
        label="Actions waiting for a human approval",
        unit="approvals",
        domain="Approvals",
        table="approval_actions",
        sql=(
            "SELECT COUNT(*) AS count FROM approval_actions "
            "WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'"
        ),
    ),
    Source(
        key="clinic_followups_overdue",
        label="Clinic follow-ups overdue",
        unit="follow-ups",
        domain="Clinic",
        table="clinic_episodes",
        sql=(
            "SELECT COUNT(*) AS count FROM clinic_episodes "
            "WHERE school_id = %s AND follow_up_due IS NOT NULL "
            "AND follow_up_due < " + DUBAI_TODAY_SQL
        ),
    ),
    Source(
        key="grading_awaiting_moderation",
        label="Grading submissions awaiting moderation",
        unit="submissions",
        domain="Grading",
        table="grading_submissions",
        sql=(
            "SELECT COUNT(*) AS count FROM grading_submissions "
            "WHERE school_id = %s "
            "AND status IN ('NEEDS_REVIEW','READY','PENDING_APPROVAL')"
        ),
    ),
    Source(
        key="attendance_escalations_staged",
        label="Attendance escalations awaiting approval",
        unit="escalations",
        domain="Attendance",
        table="attendance_outreach",
        sql=(
            "SELECT COUNT(*) AS count FROM attendance_outreach "
            "WHERE school_id = %s AND status = 'STAGED'"
        ),
    ),
    Source(
        key="family_items_undelivered",
        label="Family items not yet delivered",
        unit="items",
        domain="Families",
        table="family_notifications",
        sql=(
            "SELECT COUNT(*) AS count FROM family_notifications "
            "WHERE school_id = %s AND dispatched = FALSE"
        ),
    ),
)


def _connect():
    return pg_connect()


def dubai_date() -> date:
    """The school-day the brief belongs to, from the database clock."""
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {DUBAI_TODAY_SQL} AS d")
            row = cur.fetchone()
        conn.rollback()
        return row[0] if row else datetime.now(timezone.utc).date()
    finally:
        conn.close()


def _table_present(cur, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s) AS reg", (f"public.{table}",))
    row = cur.fetchone()
    return bool(row and row.get("reg"))


def _snapshot(school_id: str) -> list[dict[str, Any]]:
    """Run every source count once.

    One connection and one read-only transaction, so every count shares the
    same snapshot.  A savepoint per source keeps one broken query from
    aborting the rest: the failure is named, the brief keeps going.
    """
    rows: list[dict[str, Any]] = []
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout = %s",
                        (STATEMENT_TIMEOUT_MS,))
            for source in SOURCES:
                if not _table_present(cur, source.table):
                    rows.append({"source": source, "status": "MISSING",
                                 "count": None, "reason": "table not initialised"})
                    continue
                cur.execute("SAVEPOINT brief_source")
                try:
                    cur.execute(source.sql, (school_id,))
                    row = cur.fetchone() or {}
                    count = int(row.get("count") or 0)
                    cur.execute("RELEASE SAVEPOINT brief_source")
                    rows.append({"source": source, "status": "OK",
                                 "count": count, "reason": None})
                except Exception as exc:  # a broken source is named, not hidden
                    cur.execute("ROLLBACK TO SAVEPOINT brief_source")
                    rows.append({"source": source, "status": "ERROR",
                                 "count": None, "reason": type(exc).__name__})
        conn.rollback()
    finally:
        conn.close()
    return rows


def _detail(status: str, lines: list[dict[str, Any]],
            unavailable: list[dict[str, Any]], brief_date: str) -> str:
    if status == "REFUSED":
        named = ", ".join(item["source"] for item in unavailable)
        return f"No source could be read for this brief: {named}."
    if not lines:
        return (f"Every source returned zero rows for {brief_date}; "
                "nothing needs you today.")
    count = len(lines)
    return (f"{count} counted line{'s' if count != 1 else ''} "
            f"from {brief_date}.")


def _answer(brief_date: str, lines: list[dict[str, Any]],
            unavailable: list[dict[str, Any]]) -> str:
    """The deterministic sentence.  It adds no fact the lines do not carry.

    Digits only: the trace verifier rejects a spelled-out number that no
    evidence row supports, and a brief must never depend on luck.
    """
    parts = [f"Morning brief for {brief_date}."]
    if lines:
        parts.append(" ".join(
            f"{line['label']}: {line['count']} {line['unit']}."
            for line in lines
        ))
    else:
        parts.append("No source has a row for this brief; nothing needs you today.")
    if unavailable:
        parts.append("Source not readable: "
                     + ", ".join(item["source"] for item in unavailable) + ".")
    return " ".join(parts)


@school_scoped
def collect(school_id: str,
            brief_date: Optional[date] = None) -> dict[str, Any]:
    """Build the brief payload for one school.  Pure read; safe to call twice."""
    generated_at = datetime.now(timezone.utc).isoformat()
    day = brief_date or dubai_date()
    day_iso = day.isoformat()
    version = evidence.pack_version(school_id)

    snapshot = _snapshot(school_id)
    lines: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    unavailable: list[dict[str, Any]] = []
    evidence_pills: list[dict[str, Any]] = []

    for item in snapshot:
        source: Source = item["source"]
        status = str(item["status"])
        qhash = evidence.query_hash(
            "brief.count",
            {"key": source.key, "source": source.table, "brief_date": day_iso},
        )
        if status == "OK":
            count = int(item["count"] or 0)
            sources.append({
                "key": source.key,
                "source": source.table,
                "domain": source.domain,
                "status": "OK",
                "row_count": count,
                "query_hash": qhash,
            })
            # Every successful count is citable, including a real zero: the
            # evidence says the query ran and what it returned.  ``id`` is the
            # citable key the trace verifier requires (agent.policy
            # EVIDENCE_ID_KEYS); ``line`` is the human label the UI reads.
            evidence_pills.append({
                "kind": "brief_count",
                "id": source.key,
                "line": source.key,
                "source": source.table,
                "domain": source.domain,
                "as_of": generated_at,
                "query_hash": qhash,
                "row_count": count,
                **({"policy_pack_version": version} if version else {}),
            })
            if count > 0:
                lines.append({
                    "key": source.key,
                    "label": source.label,
                    "count": count,
                    "unit": source.unit,
                    "domain": source.domain,
                    "source": source.table,
                    "as_of": generated_at,
                    "query_hash": qhash,
                })
        else:
            reason = item.get("reason") or "unreadable"
            sources.append({
                "key": source.key,
                "source": source.table,
                "domain": source.domain,
                "status": status,
                "row_count": None,
                "reason": reason,
                "query_hash": qhash,
            })
            unavailable.append({
                "key": source.key,
                "source": source.table,
                "reason": reason,
            })

    if not lines and unavailable:
        status_value = "REFUSED"
    else:
        status_value = "OK"

    blocks: list[dict[str, Any]] = []
    if lines:
        block: dict[str, Any] = {
            "kind": "table",
            "title": f"{LABEL} · {day_iso}",
            "columns": ["Line", "Count", "Source"],
            "rows": [[line["label"], line["count"], line["source"]]
                     for line in lines],
            "row_count": len(lines),
            "source": ", ".join(sorted({line["source"] for line in lines})),
            "as_of": generated_at,
        }
        if version:
            block["policy_pack_version"] = version
        blocks.append(block)

    payload: dict[str, Any] = {
        "status": status_value,
        "workflow": WORKFLOW,
        "school_id": school_id,
        "brief_date": day_iso,
        "as_of": generated_at,
        "generated_at": generated_at,
        "timezone": TIMEZONE,
        "cron": CRON,
        "lines": lines,
        "sources": sources,
        "unavailable": unavailable,
        "blocks": blocks,
        "evidence": evidence_pills,
        "policy_pack_version": version,
        "answer": _answer(day_iso, lines, unavailable),
    }
    payload["detail"] = _detail(status_value, lines, unavailable, day_iso)
    if status_value == "REFUSED":
        payload["refusal_reason"] = payload["detail"]
    return payload


def not_yet(school_id: str,
            version: Optional[str] = None) -> dict[str, Any]:
    """The honest empty state: a real sentence, no fabricated number."""
    return {
        "status": "NOT_YET",
        "workflow": WORKFLOW,
        "school_id": school_id,
        "brief_date": None,
        "as_of": None,
        "generated_at": None,
        "timezone": TIMEZONE,
        "cron": CRON,
        "lines": [],
        "sources": [],
        "unavailable": [],
        "blocks": [],
        "evidence": [],
        "policy_pack_version": version if version is not None
        else evidence.pack_version(school_id),
        "answer": None,
        "detail": "No brief yet. It runs at 06:30 GST and appears here.",
    }


__all__ = [
    "CRON",
    "LABEL",
    "SOURCES",
    "Source",
    "TIMEZONE",
    "WORKFLOW",
    "collect",
    "dubai_date",
    "not_yet",
]
