"""Proactive school scans and the end-of-day wrap (Alan Brain v2.1 Phase 5).

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

Every payload here is a **read**: attendance cases, clinic patterns, the
grading backlog and the day's workspace activity. No approval is staged, no
outreach is sent and no school record is written. The payload names the table
it counted and carries an evidence row; an unreadable source is reported as
unavailable, never as a zero.

The worker in :mod:`alan.proactive_worker` schedules these scans and persists
one assistant message per workflow and school-day. Task proposals are strings
with a reason; a human decides whether to act.

The payload contract is the same for every workflow::

    workflow, label, school_id, as_of, local_date, status, lines, tasks,
    summary, detail, answer, blocks, evidence, unavailable, total

``answer`` is the deterministic sentence the transcript stores.  ``blocks``
are the typed tables the UI already renders.  Every number in ``answer`` also
appears in ``evidence`` so the trace verifier can check it; a refused source
produces a typed refusal pill and no invented count.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

import psycopg2
import psycopg2.extras

import attendance_comms
import clinic_service

from db_config import pg_connect
from tenant_context import school_scoped

from . import evidence as evidence_contract

GST = ZoneInfo("Asia/Dubai")
PG_CONNECT_TIMEOUT = 5
STATEMENT_TIMEOUT_MS = 5000
WINDOW_DAYS = 7

#: workflow -> label, GST hour/minute, cron and the builder below.
WORKFLOWS: dict[str, dict[str, Any]] = {
    "attendance_scan": {
        "label": "Attendance scan",
        "hour": 7,
        "minute": 30,
        "cron": "30 7 * * *",
        "window_days": WINDOW_DAYS,
    },
    "clinic_scan": {
        "label": "Clinic scan",
        "hour": 10,
        "minute": 0,
        "cron": "0 10 * * *",
        "window_days": WINDOW_DAYS,
    },
    "grading_scan": {
        "label": "Grading backlog",
        "hour": 15,
        "minute": 0,
        "cron": "0 15 * * *",
        "window_days": 0,
    },
    "end_of_day": {
        "label": "End-of-day wrap",
        "hour": 17,
        "minute": 0,
        "cron": "0 17 * * *",
        "window_days": 0,
    },
}


def _connect():
    # Query connection (Phase C2): runtime role + tenant GUC from
    # tenant_context (set by @school_scoped on the scan entry points).
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout = %s",
                        (STATEMENT_TIMEOUT_MS,))
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _one(sql: str, params: tuple[Any, ...]) -> dict[str, Any]:
    rows = _rows(sql, params)
    return rows[0] if rows else {}


def _count(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def gst_now() -> datetime:
    return datetime.now(GST)


def _base(workflow: str, school_id: str) -> dict[str, Any]:
    spec = WORKFLOWS[workflow]
    now = gst_now()
    return {
        "workflow": workflow,
        "label": str(spec["label"]),
        "school_id": school_id,
        "as_of": now.isoformat(),
        "local_date": now.date().isoformat(),
        "status": "OK",
        "lines": [],
        "tasks": [],
        "summary": "",
        "detail": "",
        "answer": "",
        "blocks": [],
        "evidence": [],
        "unavailable": [],
        "total": 0,
        "window_days": int(spec.get("window_days") or 0),
    }


def _line(payload: dict[str, Any], key: str, label: str, count: int,
          unit: str, source: str) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "count": count,
        "unit": unit,
        "source": source,
        "as_of": payload["as_of"],
        "query_hash": evidence_contract.query_hash(
            f"proactive.{payload['workflow']}.line",
            {"key": key, "source": source, "local_date": payload["local_date"]},
        ),
    }


def _task(proposal: str, reason: str,
          priority: str = "normal") -> dict[str, str]:
    return {"proposal": proposal, "reason": reason, "priority": priority}


def _refuse(payload: dict[str, Any], source: str, exc: Exception
            ) -> dict[str, Any]:
    """Name the source that failed; never report it as a zero."""
    payload["status"] = "REFUSED"
    payload["detail"] = f"{source} unavailable: {type(exc).__name__}"
    payload["summary"] = payload["detail"]
    payload["answer"] = payload["detail"]
    payload["blocks"] = []
    payload["unavailable"] = [source]
    payload["evidence"] = [evidence_contract.refusal_pill(
        evidence_contract.NO_EVIDENCE, payload["detail"],
        payload.get("school_id"), payload["as_of"])]
    return payload


def _blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    if payload["lines"]:
        blocks.append({
            "kind": "table",
            "title": f"{payload['label']} · {payload['local_date']}",
            "columns": ["Signal", "Count", "Source"],
            "rows": [[line["label"], line["count"], line["source"]]
                     for line in payload["lines"]],
            "row_count": len(payload["lines"]),
            "source": ", ".join(sorted({line["source"]
                                        for line in payload["lines"]})),
            "as_of": payload["as_of"],
        })
    if payload["tasks"]:
        blocks.append({
            "kind": "table",
            "title": f"Proposed tasks · {payload['label']}",
            "columns": ["Proposed task", "Why", "Priority"],
            "rows": [[task["proposal"], task["reason"], task["priority"]]
                     for task in payload["tasks"]],
            "row_count": len(payload["tasks"]),
            "source": "alan.proactive",
            "as_of": payload["as_of"],
        })
    return blocks


def _detail(payload: dict[str, Any]) -> str:
    parts = [f"{len(payload['lines'])} counted line(s) for "
             f"{payload['local_date']}."]
    if payload["tasks"]:
        parts.append(f"{len(payload['tasks'])} proposed task(s).")
    if payload["unavailable"]:
        parts.append("Source not readable: "
                     + ", ".join(payload["unavailable"]) + ".")
    return " ".join(parts)


def _answer(payload: dict[str, Any]) -> str:
    """The deterministic sentence.  It adds no number the evidence lacks."""
    return " ".join(part for part in (payload["summary"],
                                      payload["detail"]) if part)


def _finish(payload: dict[str, Any]) -> dict[str, Any]:
    """Attach the renderable message and the evidence a verifier can check."""
    if payload["status"] == "REFUSED":
        return payload
    counts = {str(line["key"]): _count(line["count"])
              for line in payload["lines"]}
    counts["total"] = _count(payload["total"])
    counts["line_count"] = len(payload["lines"])
    counts["task_count"] = len(payload["tasks"])
    if payload.get("window_days"):
        counts["window_days"] = _count(payload["window_days"])
    if payload["evidence"]:
        row = payload["evidence"][0]
        row["counts"] = counts
        row["local_date"] = payload["local_date"]
        row["line_count"] = len(payload["lines"])
        row["task_count"] = len(payload["tasks"])
        if payload.get("window_days"):
            row["window_days"] = _count(payload["window_days"])
        if payload["unavailable"]:
            row["unavailable"] = list(payload["unavailable"])
    payload["detail"] = _detail(payload)
    payload["blocks"] = _blocks(payload)
    payload["answer"] = _answer(payload)
    return payload


@school_scoped
def attendance_scan(school_id: str) -> dict[str, Any]:
    payload = _base("attendance_scan", school_id)
    today = gst_now().date()
    try:
        scan = attendance_comms.scan_attendance_issues(
            school_id, since=today - timedelta(days=WINDOW_DAYS - 1),
            until=today, include_lateness=True)
    except Exception as exc:  # noqa: BLE001 - a source failure is named
        return _refuse(payload, "attendance_logs", exc)
    counts = scan.get("counts_by_stage") or {}
    total = _count(scan.get("count"))
    payload["total"] = total
    for stage, count in sorted(counts.items()):
        payload["lines"].append(_line(
            payload, f"stage:{stage}", str(stage).replace("_", " ").title(),
            _count(count), "cases", "attendance_logs"))
    if total:
        payload["summary"] = (
            f"{total} attendance case(s) in the last {WINDOW_DAYS} days; "
            f"{len(counts)} escalation stage(s) represented.")
        payload["tasks"].append(_task(
            f"Review {total} attendance case(s) and stage the approved outreach.",
            "The scanner found unexcused absence or lateness patterns.",
            "high" if total >= 5 else "normal"))
        sen = _count(counts.get("STAGE_SEN_SUPPORT_REVIEW"))
        if sen:
            payload["tasks"].append(_task(
                f"Route {sen} SEN support review(s) to the inclusion lead.",
                "SEN attendance exemptions are a support path, not punishment."))
    else:
        payload["summary"] = (
            f"No attendance cases in the last {WINDOW_DAYS} days.")
    payload["evidence"] = [{
        "kind": "proactive_attendance",
        "id": f"proactive:attendance:{payload['local_date']}",
        "source": "attendance_logs",
        "as_of": payload["as_of"],
        "row_count": total,
        "by_stage": {str(k): _count(v) for k, v in counts.items()},
    }]
    return _finish(payload)


@school_scoped
def clinic_scan(school_id: str) -> dict[str, Any]:
    payload = _base("clinic_scan", school_id)
    try:
        scan = clinic_service.scan_patterns(
            school_id, days=WINDOW_DAYS, limit=100)
    except Exception as exc:  # noqa: BLE001
        return _refuse(payload, "clinic_episodes", exc)
    counts = scan.get("counts") or {}
    total = sum(_count(value) for value in counts.values())
    payload["total"] = total
    for kind, count in sorted(counts.items()):
        payload["lines"].append(_line(
            payload, f"pattern:{kind}", str(kind).replace("_", " ").title(),
            _count(count), "patterns", "clinic_episodes"))
    if total:
        payload["summary"] = (
            f"{total} clinic pattern(s) in the last {WINDOW_DAYS} days across "
            f"{len(counts)} kind(s).")
        payload["tasks"].append(_task(
            f"Review {total} clinic pattern(s) and confirm ownership.",
            "Repeat visits, incomplete episodes or safeguarding patterns "
            "need a named owner.",
            "high" if any(key in counts for key in
                          ("safeguarding_review", "possible_outbreak"))
            else "normal"))
    else:
        payload["summary"] = (
            f"No clinic patterns in the last {WINDOW_DAYS} days.")
    payload["evidence"] = [{
        "kind": "proactive_clinic",
        "id": f"proactive:clinic:{payload['local_date']}",
        "source": "clinic_episodes",
        "as_of": payload["as_of"],
        "row_count": total,
        "by_kind": {str(k): _count(v) for k, v in counts.items()},
    }]
    return _finish(payload)


@school_scoped
def _grading_snapshot(school_id: str) -> dict[str, Any]:
    """One read of the grading backlog, shared by the scan and the wrap."""
    try:
        rows = _rows(
            """
            SELECT status, COUNT(*) AS count
            FROM grading_submissions
            WHERE school_id = %s
            GROUP BY status ORDER BY status
            """,
            (school_id,))
    except Exception as exc:  # noqa: BLE001
        return {"status": "REFUSED", "reason": type(exc).__name__,
                "by_status": {}, "awaiting": 0}
    by_status = {str(row["status"]): _count(row["count"]) for row in rows}
    awaiting = sum(
        count for status, count in by_status.items()
        if status in {"NEEDS_REVIEW", "READY", "PENDING_APPROVAL"})
    return {"status": "OK", "by_status": by_status, "awaiting": awaiting}


@school_scoped
def grading_scan(school_id: str) -> dict[str, Any]:
    payload = _base("grading_scan", school_id)
    snapshot = _grading_snapshot(school_id)
    if snapshot["status"] != "OK":
        return _refuse(
            payload, "grading_submissions",
            RuntimeError(str(snapshot.get("reason") or "unreadable")))
    by_status = snapshot["by_status"]
    awaiting = _count(snapshot["awaiting"])
    payload["total"] = awaiting
    for status, count in sorted(by_status.items()):
        payload["lines"].append(_line(
            payload, f"status:{status}", status.replace("_", " ").title(),
            count, "submissions", "grading_submissions"))
    if awaiting:
        payload["summary"] = (
            f"{awaiting} grading submission(s) await moderation or publish.")
        payload["tasks"].append(_task(
            f"Clear {awaiting} moderation submission(s) before publish.",
            "A grade is published only after teacher moderation and a "
            "PUBLISH_GRADING_RESULT approval.",
            "high"))
    else:
        payload["summary"] = "No grading submissions await moderation."
    payload["evidence"] = [{
        "kind": "proactive_grading",
        "id": f"proactive:grading:{payload['local_date']}",
        "source": "grading_submissions",
        "as_of": payload["as_of"],
        "row_count": awaiting,
        "by_status": by_status,
        "awaiting": awaiting,
    }]
    return _finish(payload)


@school_scoped
def end_of_day(school_id: str) -> dict[str, Any]:
    payload = _base("end_of_day", school_id)
    day = payload["local_date"]
    try:
        run_rows = _rows(
            """
            SELECT status, COUNT(*) AS count
            FROM agent_runs
            WHERE school_id = %s AND parent_run_id IS NULL
              AND (ended_at AT TIME ZONE 'Asia/Dubai')::date = %s
            GROUP BY status ORDER BY status
            """,
            (school_id, day))
        staged = _count(_one(
            "SELECT COUNT(*) AS count FROM approval_actions "
            "WHERE school_id = %s "
            "AND (created_at AT TIME ZONE 'Asia/Dubai')::date = %s",
            (school_id, day)).get("count"))
        resolved = _count(_one(
            "SELECT COUNT(*) AS count FROM approval_actions "
            "WHERE school_id = %s "
            "AND (resolved_at AT TIME ZONE 'Asia/Dubai')::date = %s",
            (school_id, day)).get("count"))
        pending = _count(_one(
            "SELECT COUNT(*) AS count FROM approval_actions "
            "WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'",
            (school_id,)).get("count"))
        artifacts = _count(_one(
            "SELECT COUNT(*) AS count FROM chat_artifacts "
            "WHERE school_id = %s "
            "AND (created_at AT TIME ZONE 'Asia/Dubai')::date = %s",
            (school_id, day)).get("count"))
        outreach = _count(_one(
            "SELECT COUNT(*) AS count FROM attendance_outreach "
            "WHERE school_id = %s "
            "AND (sent_at AT TIME ZONE 'Asia/Dubai')::date = %s",
            (school_id, day)).get("count"))
        clinic = _count(_one(
            "SELECT COUNT(*) AS count FROM clinic_episodes "
            "WHERE school_id = %s "
            "AND (opened_at AT TIME ZONE 'Asia/Dubai')::date = %s",
            (school_id, day)).get("count"))
    except Exception as exc:  # noqa: BLE001
        return _refuse(payload, "day ledger", exc)

    grading = _grading_snapshot(school_id)
    by_status = {str(row["status"]): _count(row["count"]) for row in run_rows}
    recorded = sum(by_status.values())
    failed = by_status.get("FAILED", 0) + by_status.get("BUDGET_EXCEEDED", 0)
    payload["total"] = recorded
    payload["lines"] = [
        _line(payload, "runs", "Alan runs recorded", recorded, "runs",
              "agent_runs"),
        _line(payload, "approvals_staged", "Approvals staged", staged,
              "approvals", "approval_actions"),
        _line(payload, "approvals_resolved", "Approvals decided", resolved,
              "approvals", "approval_actions"),
        _line(payload, "approvals_pending", "Approvals still pending", pending,
              "approvals", "approval_actions"),
        _line(payload, "artifacts", "Files rendered", artifacts, "files",
              "chat_artifacts"),
        _line(payload, "outreach", "Attendance messages sent", outreach,
              "messages", "attendance_outreach"),
        _line(payload, "clinic", "Clinic episodes opened", clinic,
              "episodes", "clinic_episodes"),
    ]
    if grading["status"] == "OK":
        payload["lines"].append(_line(
            payload, "grading_awaiting", "Grading awaiting moderation",
            _count(grading["awaiting"]), "submissions", "grading_submissions"))
    else:
        payload["unavailable"].append("grading_submissions")

    payload["summary"] = (
        f"End-of-day wrap for {day}: {recorded} run(s), {resolved} approval "
        f"decision(s), {pending} pending approval(s), {artifacts} file(s), "
        f"{outreach} attendance message(s) and {clinic} clinic episode(s).")
    if pending:
        payload["tasks"].append(_task(
            f"Review {pending} pending approval(s) before close.",
            "A pending action is work a named human still owns.", "high"))
    if failed:
        payload["tasks"].append(_task(
            f"Inspect {failed} failed run(s) and retry or close them.",
            "A silent failure is not a completed task.", "high"))
    if outreach:
        payload["tasks"].append(_task(
            f"Confirm {outreach} attendance message receipt(s).",
            "Provider acceptance is not delivery; the ledger holds the receipt."))
    awaiting = _count(grading.get("awaiting"))
    if awaiting:
        payload["tasks"].append(_task(
            f"Plan {awaiting} grading moderation item(s) for tomorrow.",
            "The publish path needs teacher moderation before approval."))
    payload["evidence"] = [{
        "kind": "proactive_wrap",
        "id": f"proactive:end_of_day:{day}",
        "source": "agent_runs+approval_actions+chat_artifacts",
        "as_of": payload["as_of"],
        "row_count": recorded + staged + resolved + artifacts + outreach,
        "runs_by_status": by_status,
        "pending_approvals": pending,
        "staged": staged,
        "resolved": resolved,
        "artifacts": artifacts,
        "outreach": outreach,
        "clinic_episodes": clinic,
        "grading_awaiting": awaiting if grading["status"] == "OK" else None,
        "grading_available": grading["status"] == "OK",
    }]
    return _finish(payload)


def not_yet(school_id: str, workflow: str) -> dict[str, Any]:
    """The honest empty state: a real sentence, no fabricated count."""
    payload = _base(workflow, school_id)
    payload["status"] = "NOT_YET"
    payload["summary"] = f"No {payload['label'].lower()} has run yet."
    payload["detail"] = payload["summary"]
    payload["answer"] = payload["summary"]
    return payload


BUILDERS: dict[str, Callable[[str], dict[str, Any]]] = {
    "attendance_scan": attendance_scan,
    "clinic_scan": clinic_scan,
    "grading_scan": grading_scan,
    "end_of_day": end_of_day,
}


@school_scoped
def build(school_id: str, workflow: str) -> dict[str, Any]:
    builder = BUILDERS.get(str(workflow))
    if builder is None:
        raise ValueError(f"unknown proactive workflow {workflow!r}")
    return builder(school_id)


__all__ = [
    "BUILDERS",
    "GST",
    "STATEMENT_TIMEOUT_MS",
    "WINDOW_DAYS",
    "WORKFLOWS",
    "attendance_scan",
    "build",
    "clinic_scan",
    "end_of_day",
    "grading_scan",
    "gst_now",
    "not_yet",
]
