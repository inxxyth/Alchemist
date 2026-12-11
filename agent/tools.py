"""Tool catalogue for the AgentRun loop (M3).

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

Every handler is a **read** or a **propose**. No handler mutates school data,
calls ``action_outbox.start``, or writes the filesystem evidence store. The
two propose tools only insert a ``PENDING_HUMAN_APPROVAL`` row through the
existing approval store; execution remains the human approval path.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Callable, Literal, Optional

import attendance_comms
import attendance_policy
import clinic_service
import curfew_guard
import grading_engine
import graph_fallback
import pii_guard
import policy_pack
import roi_model
import rubric_engine
import substitute_ranking
from integrations.dom_sinker.mapper import (
    PORTAL_SELECTOR_MAPS,
    PORTAL_TARGETS,
    default_portal_html,
    resolve_form_fields,
)
from llm_client import DeterministicLLM

from . import policy, school_query
from .schema import AgentServices

_LOG = logging.getLogger(__name__)

Effect = Literal["read", "propose", "write"]

RISK_TYPES = (
    "VACCINATION_EXPIRED",
    "CHRONIC_ATTENDANCE",
    "FEE_OVERDUE",
    "SEN_IEP_OVERDUE",
    "SEN_INTERVENTION_GAP",
    "SEN_PASS_UNSYNCED",
    "ATTENDANCE_STAGE_ESCALATION",
)
POLICY_RISK_TYPES = RISK_TYPES + clinic_service.CLINIC_RISK_TYPES
PORTAL_ACTIONS = {
    "adek_esis": "UPDATE_ATTENDANCE_EXCUSED",
    "adek_pass": "SYNC_SEN_TO_ESIS_PASS",
    "moe_spea_portal": "SYNC_VERIFIED_GRADES",
    "phoenix_rise": "UPDATE_ATTENDANCE_EXCUSED",
}
PORTAL_LABELS = {
    "adek_esis": "ADEK eSIS",
    "adek_pass": "ADEK PASS",
    "moe_spea_portal": "MoE SPEA Portal",
    "phoenix_rise": "Phoenix Rise",
}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    summary: str
    params: dict[str, Any]
    permission: str
    effect: Effect
    idempotent: bool
    handler: Callable[["ToolContext", dict[str, Any]], "ToolResult"]
    redact_args: tuple[str, ...] = ()


@dataclass
class ToolContext:
    school_id: str
    actor: str
    role: str
    permissions: frozenset[str]
    run_id: str
    deadline_at: float
    services: AgentServices
    intent: str = ""


@dataclass
class ToolResult:
    ok: bool
    observation: dict[str, Any]
    evidence: list[dict[str, Any]] = field(default_factory=list)
    refusal_code: Optional[str] = None
    refusal_reason: str = ""
    approval_id: Optional[str] = None
    outbox_id: Optional[int] = None
    llm_calls: int = 0


# ---------------------------------------------------------------------------
# Read-only helpers
# ---------------------------------------------------------------------------

def _pg_rows(ctx: ToolContext, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    with ctx.services.pg_cursor() as (cur, _conn):
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _pg_one(ctx: ToolContext, sql: str, params: tuple[Any, ...]) -> Optional[dict[str, Any]]:
    rows = _pg_rows(ctx, sql, params)
    return rows[0] if rows else None


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def policy_clause(school_id: str, risk_type: str) -> Optional[dict[str, Any]]:
    """Resolve one risk type to its governing clause from the policy pack.

    Same resolution as the graph linker: ``RISK_POLICY_MAP`` picks the
    document and a heading keyword, never a silent first-clause fallback.
    """
    return policy_pack.clause_for_risk(school_id, risk_type)


def _risk_rows(ctx: ToolContext, grade_level: Optional[int],
               limit: int) -> list[dict[str, Any]]:
    grade_clause = "AND s.grade_level = %s" if grade_level is not None else ""
    params: list[Any] = [ctx.school_id, ctx.school_id, ctx.school_id]
    if grade_level is not None:
        params.append(int(grade_level))
    params.append(int(limit))
    sql = f"""
        WITH att AS (
            SELECT student_id,
                   COUNT(*) AS attendance_records,
                   ROUND(100.0 * SUM(CASE WHEN status IN ('present','late')
                                          THEN 1 ELSE 0 END) / COUNT(*), 2) AS attendance_rate
            FROM attendance_logs
            WHERE school_id = %s
            GROUP BY student_id
        ),
        fee AS (
            SELECT student_id, MAX(days_overdue) AS max_days_overdue
            FROM fee_ledgers
            WHERE status = 'overdue' AND school_id = %s
            GROUP BY student_id
        )
        SELECT s.student_id, s.grade_level, s.vaccination_status,
               att.attendance_rate,
               COALESCE(att.attendance_records, 0) AS attendance_records,
               COALESCE(fee.max_days_overdue, 0) AS max_days_overdue,
               (s.vaccination_status IN ('expired','missing')) AS flag_vax,
               (COALESCE(att.attendance_rate, 100.0) < 85) AS flag_att,
               (COALESCE(fee.max_days_overdue, 0) > 60) AS flag_fee,
               (att.student_id IS NULL) AS flag_data_gap
        FROM students s
        LEFT JOIN att ON att.student_id = s.student_id
        LEFT JOIN fee ON fee.student_id = s.student_id
        WHERE s.school_id = %s
          AND s.is_active = TRUE
          {grade_clause}
          AND (s.vaccination_status IN ('expired','missing')
           OR COALESCE(att.attendance_rate, 100.0) < 85
           OR COALESCE(fee.max_days_overdue, 0) > 60
           OR att.student_id IS NULL)
        ORDER BY (att.student_id IS NULL), s.grade_level, s.student_id
        LIMIT %s
    """
    return _pg_rows(ctx, sql, tuple(params))


def _student_ref(value: Any) -> Any:
    """Keep a numeric student id numeric; keep a SIS-native id as its string.

    Neo4j may store either.  Coercing a synthetic id such as ``SEED-0048`` to
    ``int`` raised ValueError and turned a valid evidence path into a refusal.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _graph_rows(ctx: ToolContext, grades: list[int], risk_type: str,
                limit: int) -> list[dict[str, Any]]:
    graph = getattr(ctx.services, "graph", None)
    if graph is not None:
        return graph.query_paths_for_exec(
            grades, risk_type, ctx.school_id, limit)
    if graph_fallback.configured_backend() != "python":
        try:
            return _neo4j_graph_rows(ctx, grades, risk_type, limit)
        except Exception:
            pass
    return graph_fallback.query_paths_for_exec(
        _risk_rows(ctx, None, 500), grades, risk_type, ctx.school_id, limit)


def _neo4j_graph_rows(ctx: ToolContext, grades: list[int], risk_type: str,
                      limit: int) -> list[dict[str, Any]]:
    if grades:
        grade_filter = "WHERE s.grade_level IN $grades AND s.school_id = $school_id"
    else:
        grade_filter = "WHERE s.school_id = $school_id"
    cypher = f"""
        MATCH path = (s:Student)-[:HAS_RISK]->(rf:RiskFlag {{type: $risk}})
                      -[:ADDRESSED_BY]->(std:Standard)-[:PART_OF]->(p:Policy)
        {grade_filter}
          AND coalesce(p.status, 'active') = 'active'
        RETURN s.student_id AS student_id,
               s.grade_level AS grade_level,
               rf.type AS risk_type,
               std.clause_number AS clause_number,
               std.heading AS clause_heading,
               p.title AS policy_title,
               p.source_file AS source_file,
               p.reference AS policy_reference,
               elementId(std) AS standard_node_id,
               elementId(p) AS policy_node_id
        ORDER BY s.grade_level, s.student_id
        LIMIT $limit
    """
    params: dict[str, Any] = {
        "risk": risk_type, "limit": int(limit), "school_id": ctx.school_id,
    }
    if grades:
        params["grades"] = grades
    with ctx.services.neo4j_session() as session:
        return [dict(r) for r in session.run(cypher, **params)]


def _pii_classes(payload: dict[str, Any]) -> list[str]:
    """Which PII classes the staged payload carried (names only, never values)."""
    text = json.dumps(payload, default=str)
    kinds: list[str] = []
    if pii_guard.EID_PATTERN.search(text):
        kinds.append("EID")
    if any(pattern.search(text) for pattern in pii_guard.PHONE_PATTERNS):
        kinds.append("Phone")
    if pii_guard.EMAIL_PATTERN.search(text):
        kinds.append("Email")
    return kinds


def _guardrails(target: str, payload: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Real gate facts for the trace/UI: target, curfew and PII classes."""
    curfew = curfew_guard.evaluate_curfew_window()
    release = str(curfew.get("release_at_gst") or "")
    return {
        "target": target,
        "curfew": {
            "active": bool(curfew.get("curfew_active")),
            "allowed_now": bool(curfew.get("allowed_now")),
            "held_until": release[11:16] or None,
            "window": "20:00-07:00 GST",
            "reason": curfew.get("reason"),
        },
        "pii_scrubbed": _pii_classes(payload),
        **extra,
    }


def _stage(ctx: ToolContext, action: str, reason: str,
           payload: dict[str, Any]) -> str:
    payload = {**payload, "school_id": ctx.school_id}
    return ctx.services.approval_store.stage(
        action, "WRITE", reason, payload, created_by=ctx.actor)


def _fail(code: str, reason: str) -> ToolResult:
    return ToolResult(ok=False, observation={}, refusal_code=code,
                      refusal_reason=reason)


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

def roster_query(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    grades = [int(g) for g in (args.get("grades") or []) if 1 <= int(g) <= 12]
    grade_clause = "AND grade_level = ANY(%s)" if grades else ""
    params: list[Any] = [ctx.school_id]
    if grades:
        params.append(grades)
    rows = _pg_rows(
        ctx,
        f"""
        SELECT grade_level, COUNT(*) AS student_count
        FROM students
        WHERE school_id = %s AND is_active = TRUE {grade_clause}
        GROUP BY grade_level
        ORDER BY grade_level
        """,
        tuple(params),
    )
    if not rows:
        return _fail("NO_EVIDENCE", "No active students matched the roster query")
    evidence = [
        {
            "kind": "roster_count",
            "id": f"roster:{int(r['grade_level'])}",
            "grade_level": int(r["grade_level"]),
            "student_count": int(r["student_count"]),
            "source": "postgres.students",
        }
        for r in rows
    ]
    total = sum(int(r["student_count"]) for r in rows)
    if len(rows) == 1:
        summary = (f"Grade {rows[0]['grade_level']} has "
                   f"{rows[0]['student_count']} active student(s).")
    else:
        detail = "; ".join(
            f"Grade {r['grade_level']}: {r['student_count']}" for r in rows
        )
        summary = (f"The active roster has {total} student(s) in Grades "
                   f"{rows[0]['grade_level']}–{rows[-1]['grade_level']} "
                   f"({detail}).")
    return ToolResult(
        ok=True,
        observation={
            "grades": [int(r["grade_level"]) for r in rows],
            "total": total,
            "rows": evidence,
            "summary": summary,
        },
        evidence=evidence,
    )


def risk_scan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    grade = args.get("grade_level")
    wanted_risk = args.get("risk_type")
    limit = max(1, min(int(args.get("limit") or 100), 500))
    rows = _risk_rows(ctx, int(grade) if grade is not None else None, limit)
    if not rows:
        return _fail("NO_EVIDENCE", "Risk scan returned no flagged students")

    clauses: dict[str, dict[str, Any]] = {}
    evidence: list[dict[str, Any]] = []
    risk_counts: dict[str, int] = {}
    by_grade: dict[int, int] = {}
    for r in rows:
        risks: list[str] = []
        if r["flag_vax"]:
            risks.append("VACCINATION_EXPIRED")
        if r["flag_att"]:
            risks.append("CHRONIC_ATTENDANCE")
        if r["flag_fee"]:
            risks.append("FEE_OVERDUE")
        if wanted_risk:
            risks = [risk for risk in risks if risk == wanted_risk]
        for risk in risks:
            risk_counts[risk] = risk_counts.get(risk, 0) + 1
            by_grade[int(r["grade_level"])] = by_grade.get(int(r["grade_level"]), 0) + 1
            evidence.append({
                "kind": "student_risk",
                "id": f"student:{r['student_id']}:{risk}",
                "student_id": int(r["student_id"]),
                "grade_level": int(r["grade_level"]),
                "risk_type": risk,
                "source": "postgres.risk_scan",
            })
            if risk not in clauses:
                clause = policy_clause(ctx.school_id, risk)
                if clause:
                    clauses[risk] = clause
                    evidence.append({
                        "kind": "policy_clause",
                        "clause_id": clause["clause_id"],
                        "clause_number": clause["clause_number"],
                        "policy_title": clause["policy_title"],
                        "source_file": clause["source_file"],
                    })
    top = rows[0]
    top_student_id = (int(evidence[0]["student_id"]) if evidence
                      else int(top["student_id"]))
    if not evidence:
        return _fail(
            "NO_EVIDENCE",
            f"No students matched risk type '{wanted_risk}'" if wanted_risk
            else "Risk scan returned no citable risk evidence",
        )
    summary = (
        f"Risk scan examined {len(rows)} flagged student(s); "
        f"{risk_counts.get('CHRONIC_ATTENDANCE', 0)} chronic attendance, "
        f"{risk_counts.get('FEE_OVERDUE', 0)} fee overdue, "
        f"{risk_counts.get('VACCINATION_EXPIRED', 0)} vaccination expired."
    )
    return ToolResult(
        ok=True,
        observation={
            "scanned": len(rows),
            "risk_counts": risk_counts,
            "by_grade": {str(k): v for k, v in sorted(by_grade.items())},
            "clauses": [
                {k: c[k] for k in ("risk_type", "clause_number", "heading",
                                   "policy_title", "source_file")}
                for c in clauses.values()
            ],
            "top_student_id": top_student_id,
            "summary": summary,
        },
        evidence=evidence,
    )


def policy_lookup(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    risk_type = str(args["risk_type"])
    clause = policy_clause(ctx.school_id, risk_type)
    if clause is None:
        return _fail(
            "NO_EVIDENCE",
            f"No governing clause resolved for risk type '{risk_type}'",
        )
    evidence = [{
        "kind": "policy_clause",
        "clause_id": clause["clause_id"],
        "clause_number": clause["clause_number"],
        "policy_title": clause["policy_title"],
        "policy_reference": clause.get("policy_reference"),
        "standard_code": clause.get("standard_code"),
        "source_file": clause["source_file"],
        "heading": clause.get("heading"),
        "risk_type": risk_type,
        # The clause text is the citable fact. Without it a grounded finding
        # that quotes the policy (or names the domain the clause governs) looks
        # unsupported even though the model saw the text in the observation.
        "text_content": clause.get("text_content"),
    }]
    for key in ("title_ar", "heading_ar"):
        if clause.get(key):
            evidence[0][key] = clause[key]
    summary = (
        f"{clause['policy_title']} clause {clause['clause_number']} "
        f"({clause['heading']}) governs {risk_type}."
    )
    return ToolResult(
        ok=True,
        observation={
            "risk_type": risk_type,
            "clause": clause,
            "summary": summary,
        },
        evidence=evidence,
    )


def graph_evidence_path(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    risk_type = str(args["risk_type"])
    grades = [int(g) for g in (args.get("grades") or []) if 1 <= int(g) <= 12]
    limit = max(1, min(int(args.get("limit") or 25), 100))
    try:
        rows = _graph_rows(ctx, grades, risk_type, limit)
    except Exception as exc:
        return _fail("NO_EVIDENCE", f"Graph unavailable: {type(exc).__name__}")
    if not rows:
        # A graph query that resolved nothing is a real zero, not an
        # invented path. Report the shape and the source.
        as_of = datetime.now(timezone.utc).isoformat()
        return ToolResult(ok=True, observation={
            "risk_type": risk_type,
            "grades": grades,
            "path_count": 0,
            "clauses": [],
            "path_template": "Student → RiskFlag → Standard → Policy",
            "as_of": as_of,
            "summary": (f"No Student → RiskFlag → Standard → Policy path "
                        f"exists for {risk_type} in this tenant; 0 path(s)."),
        }, evidence=[{
            "kind": "graph",
            "id": f"graph:{risk_type}:none",
            "source": "neo4j_or_fallback",
            "as_of": as_of,
            "risk_type": risk_type,
            "path_count": 0,
            "row_count": 0,
        }])

    evidence: list[dict[str, Any]] = []
    clauses: dict[str, dict[str, Any]] = {}
    for r in rows:
        # Neo4j stores the SIS-native student id, which may be a string
        # ("SEED-0048") on a synthetic roster.  The path must show that id,
        # not crash or invent a numeric one.
        raw_student_id = r["student_id"]
        try:
            student_id: Any = int(raw_student_id)
        except (TypeError, ValueError):
            student_id = str(raw_student_id)
        clause_number = str(r["clause_number"])
        path = [
            f"Student:{student_id}",
            f"RiskFlag:{r['risk_type']}",
            f"Standard:{clause_number} {r.get('clause_heading') or ''}".strip(),
            f"Policy:{r.get('policy_title') or ''}".strip(),
        ]
        evidence.append({
            "kind": "student_risk",
            "id": f"path:{student_id}:{r['risk_type']}:{clause_number}",
            "student_id": student_id,
            "grade_level": int(r["grade_level"]),
            "risk_type": r["risk_type"],
            "clause_number": clause_number,
            "policy_title": r.get("policy_title"),
            "source_file": r.get("source_file"),
            "heading": r.get("clause_heading"),
            "standard_node_id": r.get("standard_node_id"),
            "policy_node_id": r.get("policy_node_id"),
            "path": path,
            "verified_path": " -> ".join(path),
        })
        for key in ("title_ar", "heading_ar"):
            if r.get(key):
                evidence[-1][key] = r[key]
        key = f"{r.get('source_file')}:{clause_number}"
        if key not in clauses:
            clauses[key] = {
                "kind": "policy_clause",
                "clause_id": key,
                "clause_number": clause_number,
                "policy_title": r.get("policy_title"),
                "source_file": r.get("source_file"),
                "heading": r.get("clause_heading"),
            }
            for extra in ("title_ar", "heading_ar"):
                if r.get(extra):
                    clauses[key][extra] = r[extra]
            evidence.append(clauses[key])
    # Do not spell the hop count as a number word ("four-hop"): the narrator's
    # number validator correctly refuses a number it cannot trace to evidence.
    summary = (
        f"Verified {len(rows)} evidence path(s) for {risk_type}: "
        "Student → RiskFlag → Standard → Policy."
    )
    return ToolResult(
        ok=True,
        observation={
            "risk_type": risk_type,
            "grades": sorted({int(r["grade_level"]) for r in rows}),
            "path_count": len(rows),
            "clauses": [c["clause_id"] for c in clauses.values()],
            "top_student_id": _student_ref(rows[0]["student_id"]),
            "path_template": "Student → RiskFlag → Standard → Policy",
            "summary": summary,
        },
        evidence=evidence,
    )


def attendance_classify(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    grade = args.get("grade_level")
    since = _parse_date(args.get("since"))
    until = _parse_date(args.get("until"))
    if args.get("since") and since is None:
        return _fail("ARGS_INVALID", "since must be an ISO date")
    if args.get("until") and until is None:
        return _fail("ARGS_INVALID", "until must be an ISO date")
    grade_clause = "AND s.grade_level = %s" if grade is not None else ""
    params: list[Any] = [ctx.school_id]
    if grade is not None:
        params.append(int(grade))
    students = _pg_rows(
        ctx,
        f"""
        SELECT s.student_id, s.grade_level,
               COALESCE(sp.attendance_exempt, FALSE) AS sen_exempt
        FROM students s
        LEFT JOIN sen_profiles sp
               ON sp.student_id = s.student_id AND sp.school_id = s.school_id
        WHERE s.school_id = %s AND s.is_active = TRUE {grade_clause}
        ORDER BY s.grade_level, s.student_id
        LIMIT 500
        """,
        tuple(params),
    )
    if not students:
        return _fail("NO_EVIDENCE", "No active students matched the attendance query")

    ids = [int(s["student_id"]) for s in students]
    date_clause = ""
    att_params: list[Any] = [ctx.school_id, ids]
    if since is not None:
        date_clause += " AND attendance_date >= %s"
        att_params.append(since)
    if until is not None:
        date_clause += " AND attendance_date <= %s"
        att_params.append(until)
    absences = _pg_rows(
        ctx,
        f"""
        SELECT student_id, attendance_date
        FROM attendance_logs
        WHERE school_id = %s AND student_id = ANY(%s)
          AND status = 'absent' {date_clause}
        ORDER BY student_id, attendance_date
        """,
        tuple(att_params),
    )
    by_student: dict[int, list[date]] = {}
    for row in absences:
        by_student.setdefault(int(row["student_id"]), []).append(
            row["attendance_date"]
        )
    if not by_student:
        window = ""
        if since is not None or until is not None:
            window = (
                " in "
                + (since.isoformat() if since is not None else "the earliest record")
                + ".."
                + (until.isoformat() if until is not None else "today")
            )
        return _fail(
            "NO_EVIDENCE",
            "No unexcused absences in the requested cohort"
            f"{window}. Omit since/until to scan all recorded attendance, or "
            "widen the window; do not repeat the same arguments.",
        )

    sen = {int(s["student_id"]): bool(s["sen_exempt"]) for s in students}
    grade_by_id = {int(s["student_id"]): int(s["grade_level"]) for s in students}
    holidays = attendance_comms.load_public_holidays(school_id=ctx.school_id)
    results: list[dict[str, Any]] = []
    for student_id, dates in by_student.items():
        effective = attendance_policy.compute_effective_absence_days(
            dates, public_holidays=holidays)
        stage = attendance_policy.resolve_escalation_stage(
            effective["effective_days"], is_sen_exempt=sen.get(student_id, False)
        )
        # The portal plan (M7.0) stages the latest real absence, so expose
        # it here — never a hardcoded demo date.
        parsed = [d for d in (_parse_date(v) for v in dates) if d is not None]
        results.append({
            "student_id": student_id,
            "grade_level": grade_by_id[student_id],
            "effective_days": effective["effective_days"],
            "raw_days": effective["raw_days"],
            "double_counted_dates": effective["double_counted_dates"],
            "stage": stage["stage"],
            "sen_exempt": sen.get(student_id, False),
            "last_absence_date": max(parsed).isoformat() if parsed else None,
        })
    results.sort(key=lambda r: (-r["effective_days"], r["student_id"]))
    top = results[0]
    evidence = [
        {
            "kind": "attendance_stage",
            "id": f"attendance:{r['student_id']}",
            "student_id": r["student_id"],
            "grade_level": r["grade_level"],
            "effective_days": r["effective_days"],
            "raw_days": r["raw_days"],
            "double_counted_dates": list(r["double_counted_dates"]),
            "stage": r["stage"],
            "last_absence_date": r["last_absence_date"],
        }
        for r in results[:50]
    ]
    scope = f"Grade {grade}" if grade is not None else "All grades"
    summary = (
        f"{scope}: {len(students)} student(s) examined; "
        f"{len(results)} had unexcused absences. Highest case (student "
        f"{top['student_id']}) has {top['effective_days']:.1f} effective "
        f"absence day(s) with {len(top['double_counted_dates'])} Friday/"
        "holiday double-counted date(s), stage "
        f"{top['stage']}."
    )
    return ToolResult(
        ok=True,
        observation={
            "grade_level": int(grade) if grade is not None else None,
            "students_examined": len(students),
            "students_with_absences": len(results),
            "top_student_id": top["student_id"],
            "top_effective_days": top["effective_days"],
            "top_double_counted": top["double_counted_dates"],
            "top_double_counted_count": len(top["double_counted_dates"]),
            "top_stage": top["stage"],
            "top_absence_date": top["last_absence_date"],
            "by_stage": {
                stage: sum(1 for r in results if r["stage"] == stage)
                for stage in sorted({r["stage"] for r in results})
            },
            "summary": summary,
        },
        evidence=evidence,
    )


def rubric_evaluate(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    rubric_code = str(args["rubric_code"])
    student_response = str(args["student_response"])
    language = str(args.get("language") or "en")
    stored = rubric_engine.load_rubric(ctx.school_id, rubric_code)
    if stored is None:
        return _fail("NO_EVIDENCE", f"Rubric '{rubric_code}' not found")
    evaluation = rubric_engine.evaluate_against_rubric(
        student_response, stored["normalized_rubric"], language=language
    )
    llm_calls = 1 if getattr(ctx.services.llm, "has_api_key", False) else 0
    evidence = [{
        "kind": "rubric_evaluation",
        "id": f"rubric:{rubric_code}",
        "submission_id": rubric_code,
        "total_score": evaluation.get("total_score"),
        "max_score": evaluation.get("max_score"),
        "percentage": evaluation.get("percentage"),
        "requires_human_review": True,
    }]
    criteria = evaluation.get("criteria_results") or []
    summary = (
        f"Rubric {rubric_code} evaluated: {evaluation.get('total_score')}/"
        f"{evaluation.get('max_score')} "
        f"({evaluation.get('percentage')}%), {len(criteria)} criterion(s); "
        "human coordinator review required."
    )
    return ToolResult(
        ok=True,
        observation={
            "rubric_code": rubric_code,
            "total_score": evaluation.get("total_score"),
            "max_score": evaluation.get("max_score"),
            "percentage": evaluation.get("percentage"),
            "criteria_count": len(criteria),
            "engine": evaluation.get("engine"),
            "requires_human_review": True,
            "summary": summary,
        },
        evidence=evidence,
        llm_calls=llm_calls,
    )


def substitute_rank(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    subject = str(args.get("subject_needed") or "").strip()
    periods = int(args.get("periods") or 1)
    exclude = args.get("exclude_staff_id")
    limit = max(1, min(int(args.get("limit") or 25), 100))
    params: list[Any] = [ctx.school_id, periods]
    exclude_clause = ""
    if exclude is not None:
        exclude_clause = "AND staff_id <> %s"
        params.append(int(exclude))
    rows = _pg_rows(
        ctx,
        f"""
        SELECT staff_id, source_staff_id, full_name, email, subjects, assigned,
               max_periods, is_agency, day_rate
        FROM staff
        WHERE is_available = TRUE AND school_id = %s
          AND (assigned + %s) <= max_periods {exclude_clause}
        ORDER BY staff_id
        LIMIT 100
        """,
        tuple(params),
    )
    ranked = substitute_ranking.rank_candidates(
        rows, subject, require_subject=bool(subject)
    )
    if not ranked:
        return _fail("NO_EVIDENCE", "No available substitute matched the request")
    candidates = ranked[:limit]
    top = candidates[0]
    evidence = [
        {
            "kind": "substitute_candidate",
            "id": f"staff:{c['staff_id']}",
            "staff_id": c["staff_id"],
            "cover_class": c["cover_class"],
            "capacity_remaining": c["capacity_remaining"],
        }
        for c in candidates
    ]
    scope = subject or "any subject"
    summary = (
        f"{len(candidates)} candidate(s) for {scope}; top staff "
        f"{top['staff_id']} is {top['cover_class']} cover with capacity "
        f"{top['capacity_remaining']}."
    )
    return ToolResult(
        ok=True,
        observation={
            "subject_needed": subject or None,
            "periods": periods,
            "candidate_count": len(candidates),
            "top_staff_id": top["staff_id"],
            "top_cover_class": top["cover_class"],
            "candidates": [
                {k: c[k] for k in ("staff_id", "cover_class",
                                   "capacity_remaining", "day_rate",
                                   "subject_match_rule")}
                for c in candidates
            ],
            "summary": summary,
        },
        evidence=evidence,
    )


def roi_estimate(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    unit = str(args["unit"])
    quantity = float(args["quantity"])
    spec = roi_model.TASK_UNITS.get(unit)
    if spec is None:
        return _fail("ARGS_INVALID", f"Unknown ROI unit '{unit}'")
    if quantity <= 0:
        return _fail("ARGS_INVALID", "quantity must be positive")
    minutes = float(spec["minutes"]) * quantity
    hours = minutes / 60.0
    evidence = [{
        "kind": "roi_estimate",
        "id": f"roi:{unit}",
        "unit": unit,
        "quantity": quantity,
        "minutes": round(minutes, 2),
        "hours": round(hours, 2),
    }]
    summary = (
        f"{quantity:g} × {unit} removes an estimated {minutes:.1f} minutes "
        f"({hours:.2f} hours) of manual work."
    )
    return ToolResult(
        ok=True,
        observation={
            "unit": unit,
            "quantity": quantity,
            "minutes": round(minutes, 2),
            "hours": round(hours, 2),
            "basis": spec.get("basis"),
            "summary": summary,
        },
        evidence=evidence,
    )


# ---------------------------------------------------------------------------
# Propose tools — staging only, never execution
# ---------------------------------------------------------------------------

def notification_draft(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    student_id = int(args["student_id"])
    risk_type = str(args["risk_type"])
    channel = str(args.get("channel") or "email")
    student = _pg_one(
        ctx,
        """
        SELECT student_id, source_student_id, first_name, last_name, grade_level,
               school_name, parent_full_name, parent_email
        FROM students
        WHERE school_id = %s AND student_id = %s
        """,
        (ctx.school_id, student_id),
    )
    if student is None:
        return _fail("NO_EVIDENCE", f"Student {student_id} not found in tenant")
    if not student.get("parent_email"):
        return _fail("NO_EVIDENCE", f"Student {student_id} has no parent email")
    clause = policy_clause(ctx.school_id, risk_type)
    if clause is None:
        return _fail(
            "NO_EVIDENCE",
            f"No governing clause resolved for risk type '{risk_type}'",
        )
    det = DeterministicLLM()
    body = det.draft_parent_notification(
        {**student, "first_name": student["first_name"],
         "last_name": student["last_name"]},
        risk_type,
        {"policy_title": clause["policy_title"],
         "clause_number": clause["clause_number"],
         "heading": clause["heading"]},
    )
    llm_calls = 0
    if getattr(ctx.services.llm, "has_api_key", False):
        try:
            body = ctx.services.llm.draft_parent_notification(
                {**student}, risk_type,
                {"policy_title": clause["policy_title"],
                 "clause_number": clause["clause_number"],
                 "heading": clause["heading"]},
            )
            llm_calls = 1
        except Exception:
            body = det.draft_parent_notification(
                {**student}, risk_type,
                {"policy_title": clause["policy_title"],
                 "clause_number": clause["clause_number"],
                 "heading": clause["heading"]},
            )
    if not body:
        body = det.draft_parent_notification(
            {**student}, risk_type,
            {"policy_title": clause["policy_title"],
             "clause_number": clause["clause_number"],
             "heading": clause["heading"]},
        )
    payload = {
        "channel": channel,
        "priority": "ROUTINE",
        "to": student["parent_email"],
        "student_id": int(student["student_id"]),
        "student_person_id": student.get("source_student_id"),
        "student_name": f"{student['first_name']} {student['last_name']}",
        "grade_level": int(student["grade_level"]),
        "parent_full_name": student["parent_full_name"],
        "risk_type": risk_type,
        "subject": (f"[MSOE Compliance] Action required for "
                    f"{student['first_name']} {student['last_name']}"),
        "body": body,
        "basis": {
            "source": "AgentRun — grounded compliance proposal",
            "risk_type": risk_type,
            "policy_title": clause["policy_title"],
            "clause_number": clause["clause_number"],
            "heading": clause["heading"],
            "source_file": clause["source_file"],
        },
    }
    approval_id = _stage(
        ctx,
        "SEND_PARENT_NOTIFICATION",
        (f"{risk_type} detected for student {student_id} "
         f"(Grade {student['grade_level']}); notification drafted from "
         f"{clause['policy_title']} clause {clause['clause_number']}. "
         "Awaiting human approval."),
        payload,
    )
    evidence = [{
        "kind": "notification_draft",
        "id": f"approval:{approval_id}",
        "approval_id": approval_id,
        "student_id": student_id,
        "risk_type": risk_type,
    }]
    summary = (
        f"Parent notification staged as {approval_id} for student {student_id} "
        f"({risk_type}); nothing sent, outbox untouched."
    )
    return ToolResult(
        ok=True,
        observation={
            "approval_id": approval_id,
            "student_id": student_id,
            "risk_type": risk_type,
            "channel": channel,
            "clause_number": clause["clause_number"],
            "guardrails": _guardrails(
                f"Parent ({channel})", payload,
                dom_readback=None, save_clicked=None),
            "summary": summary,
        },
        evidence=evidence,
        approval_id=approval_id,
        outbox_id=None,
        llm_calls=llm_calls,
    )


def portal_sink(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    target = str(args["portal_target"])
    if target not in PORTAL_TARGETS:
        return _fail("ARGS_INVALID",
                     f"Unknown portal_target '{target}' (known: {list(PORTAL_TARGETS)})")
    student_id = int(args["student_id"])
    student = _pg_one(
        ctx,
        """
        SELECT student_id, source_student_id, grade_level
        FROM students
        WHERE school_id = %s AND student_id = %s
        """,
        (ctx.school_id, student_id),
    )
    if student is None:
        return _fail("NO_EVIDENCE", f"Student {student_id} not found in tenant")

    allowed_keys = set(PORTAL_SELECTOR_MAPS[target])
    supplied = args.get("fields") or {}
    if not isinstance(supplied, dict):
        return _fail("ARGS_INVALID", "fields must be a JSON object")
    if not supplied:
        return _fail("ARGS_INVALID",
                     "fields must include at least one portal value")
    unknown = sorted(str(k) for k in supplied if k not in allowed_keys)
    if unknown:
        return _fail(
            "ARGS_INVALID",
            f"Unknown canonical field(s) for {target}: {', '.join(unknown)}",
        )
    payload: dict[str, Any] = {
        "student_id": str(student["source_student_id"] or student["student_id"]),
        "source_student_id": str(student["source_student_id"] or student["student_id"]),
        "grade_level": int(student["grade_level"]),
    }
    payload.update({k: v for k, v in supplied.items() if k in allowed_keys})
    payload = {k: v for k, v in payload.items() if k in allowed_keys}
    if not payload:
        return _fail("ARGS_INVALID", "No canonical portal fields supplied")
    # Tenant context for the egress choke and the sinker. This is a control
    # key (_CONTROL_PAYLOAD_KEYS), never a portal form field.
    payload["school_id"] = str(ctx.school_id or "")[:64]

    html = default_portal_html(target)
    if not html.strip():
        return _fail("NO_EVIDENCE", f"No reviewed HTML snapshot for '{target}'")
    try:
        resolved = resolve_form_fields(html, target, payload)
    except Exception as exc:
        return _fail("NO_EVIDENCE", f"Portal resolution failed: {type(exc).__name__}")
    if resolved.get("unresolved"):
        return _fail(
            "NO_EVIDENCE",
            "Portal fields could not be resolved: "
            + ", ".join(resolved["unresolved"]),
        )
    field_count = len(resolved.get("fields") or {})
    action = PORTAL_ACTIONS.get(target, "SYNC_ATTENDANCE")
    approval_id = _stage(
        ctx,
        action,
        (f"Portal staging for {target} and student {student_id}: "
         f"{field_count}/{field_count} canonical fields resolved from the "
         "reviewed HTML snapshot. Save remains disabled pending approval."),
        {
            **payload,
            "portal_target": target,
            "_dom_readback": f"{field_count}/{field_count} fields",
            "_save_clicked": False,
        },
    )
    evidence = [{
        "kind": "portal_staging",
        "id": f"approval:{approval_id}",
        "approval_id": approval_id,
        "portal_target": target,
        "student_id": student_id,
    }]
    return ToolResult(
        ok=True,
        observation={
            "portal_target": target,
            "approval_id": approval_id,
            "fields_resolved": field_count,
            "fields_total": field_count,
            "dom_readback": f"{field_count}/{field_count} fields",
            "save_clicked": False,
            "guardrails": _guardrails(
                PORTAL_LABELS.get(target, target), payload,
                dom_readback=f"{field_count}/{field_count} fields",
                save_clicked=False),
            "summary": (
                f"Portal {target} staged as {approval_id}; "
                f"{field_count}/{field_count} fields read back; save_clicked false."
            ),
        },
        evidence=evidence,
        approval_id=approval_id,
        outbox_id=None,
    )


# ---------------------------------------------------------------------------
# Clinic tools — read-only safety/pattern checks + one propose tool
# ---------------------------------------------------------------------------

def _clinic_clause(risk_type: str, school_id: str) -> dict[str, Any]:
    clause = policy_pack.clause_for_risk(school_id, risk_type)
    return {
        "risk_type": risk_type,
        "policy_title": (clause or {}).get("policy_title"),
        "clause_number": (clause or {}).get("clause_number"),
        "heading": (clause or {}).get("heading"),
        "source_file": (clause or {}).get("source_file"),
    } if clause else {}


def _gst_zone() -> ZoneInfo:
    return ZoneInfo("Asia/Dubai")


def _window_bounds(args: dict[str, Any]) -> tuple[date, date, str]:
    """Resolve a school-week window in Asia/Dubai.

    ``start`` is inclusive, ``end`` is exclusive. A 7-day Sunday-Saturday
    calendar week is used for operational counts, so a Saturday clinic visit
    is still "this week". Only dates are resolved here; every count still
    comes from rows.
    """
    explicit_since = _parse_date(args.get("since"))
    explicit_until = _parse_date(args.get("until"))
    if explicit_since or explicit_until:
        start = explicit_since or (explicit_until - timedelta(days=6))
        end = (explicit_until + timedelta(days=1)) if explicit_until else (start + timedelta(days=7))
        return start, end, "the requested window"

    window = str(args.get("window") or "this_week").strip().lower()
    today = datetime.now(_gst_zone()).date()
    # Monday=0 ... Sunday=6; days since Sunday.
    since_sunday = (today.weekday() + 1) % 7
    start = today - timedelta(days=since_sunday)
    label = "this week"
    if window in {"last_week", "previous_week"}:
        start -= timedelta(days=7)
        label = "last week"
    elif window in {"next_week", "coming_week"}:
        start += timedelta(days=7)
        label = "next week"
    return start, start + timedelta(days=7), label


def clinic_visits_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Distinct students and visits in a school-week window, from real rows."""
    start, end, label = _window_bounds(args)
    grade = args.get("grade_level")
    grade_clause = "AND s.grade_level = %s" if grade is not None else ""
    params: list[Any] = [
        ctx.school_id,
        datetime.combine(start, time.min, tzinfo=_gst_zone()),
        datetime.combine(end, time.min, tzinfo=_gst_zone()),
    ]
    if grade is not None:
        params.append(int(grade))
    rows = _pg_rows(
        ctx,
        f"""
        SELECT e.episode_id, e.student_id, e.opened_at, s.grade_level
        FROM clinic_episodes e
        JOIN students s ON s.student_id = e.student_id
         AND s.school_id = e.school_id
        WHERE e.school_id = %s
          AND e.opened_at >= %s AND e.opened_at < %s
          {grade_clause}
        ORDER BY e.opened_at
        """,
        tuple(params),
    )
    by_grade: dict[int, int] = {}
    by_day: dict[str, int] = {}
    students: set[int] = set()
    for row in rows:
        student_id = int(row["student_id"])
        students.add(student_id)
        grade_level = int(row["grade_level"])
        by_grade[grade_level] = by_grade.get(grade_level, 0) + 1
        opened = row["opened_at"]
        day = opened.date().isoformat() if hasattr(opened, "date") else str(opened)[:10]
        by_day[day] = by_day.get(day, 0) + 1
    count = len(rows)
    distinct = len(students)
    as_of = datetime.now(timezone.utc).isoformat()
    if count == 0:
        summary = f"No students visited the clinic {label}; 0 clinic visit row(s)."
    else:
        summary = (
            f"{distinct} student(s) visited the clinic {label} "
            f"({count} visit(s))"
            + (f" in Grade {int(grade)}" if grade is not None else "")
            + "."
        )
    evidence = [{
        "kind": "clinic_visits",
        "id": f"clinic-visits:{start.isoformat()}:{end.isoformat()}",
        "student_count": distinct,
        "visit_count": count,
        "window": label,
        "since": start.isoformat(),
        "until": end.isoformat(),
        # The per-day breakdown is part of the observation and is routinely
        # cited by the briefing. Keep it in the evidence contract as dated
        # rows so a quoted date resolves against this id.
        "visits_by_day": [
            {"date": day, "count": visits}
            for day, visits in sorted(by_day.items())
        ],
        "source": "clinic_episodes",
    }]
    return ToolResult(ok=True, observation={
        "window": label,
        "since": start.isoformat(),
        "until": end.isoformat(),
        "student_count": distinct,
        "visit_count": count,
        "by_grade": dict(sorted(by_grade.items())),
        "by_day": dict(sorted(by_day.items())),
        "grade_level": int(grade) if grade is not None else None,
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


_SPORTS_STOP = frozenset({
    "show", "the", "team", "sheet", "and", "blockers", "which", "nominated",
    "players", "are", "not", "cleared", "play", "please", "can", "you",
    "for", "with", "from", "who", "what", "is", "of", "a", "an", "to",
})


def _sports_aggregate(ctx: ToolContext,
                      events: list[dict[str, Any]]) -> ToolResult:
    """Clearance blockers across every event in the tenant's sports calendar."""
    from alan import sports as sports_service

    as_of = datetime.now(timezone.utc).isoformat()
    entries: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    cleared = 0
    blocked = 0
    for event in events[:50]:
        sheet = sports_service.team_sheet(
            ctx.school_id, event_id=int(event["event_id"]))
        meta = sheet.get("event") or {}
        if not meta:
            continue
        cleared += int(sheet.get("cleared") or 0)
        blocked += int(sheet.get("blocked") or 0)
        event_entries = sheet.get("entries") or []
        for item in event_entries:
            entries.append({
                "event_id": int(event["event_id"]),
                "event_name": meta.get("name"),
                "student_id": item.get("student_id"),
                "grade_level": item.get("grade_level"),
                "house": item.get("house"),
                "status": item.get("status"),
                "blockers": [str(b.get("code"))
                             for b in item.get("blockers") or []],
            })
        evidence.append({
            "kind": "sports",
            "id": f"sports:{event['event_id']}",
            "source": "sports_entries",
            "as_of": sheet.get("as_of") or as_of,
            "row_count": len(event_entries),
            "event_id": int(event["event_id"]),
            "cleared": int(sheet.get("cleared") or 0),
            "blocked": int(sheet.get("blocked") or 0),
            "sheet_ready": bool(sheet.get("sheet_ready")),
        })
    if not entries:
        summary = (f"No nominations exist across {len(events)} sports "
                   "event(s); 0 entry.")
    else:
        summary = (
            f"{len(entries)} nominated player(s) across {len(evidence)} event(s): "
            f"{cleared} cleared, {blocked} blocked.")
        blocked_entries = [item for item in entries
                           if item.get("status") == "BLOCKED"]
        if blocked_entries:
            summary += " Blockers: " + "; ".join(
                f"student {item['student_id']} "
                f"({', '.join(item.get('blockers') or [])})"
                for item in blocked_entries[:10]
            ) + "."
    return ToolResult(ok=True, observation={
        "event_count": len(evidence),
        "total": len(entries),
        "cleared": cleared,
        "blocked": blocked,
        "entries": entries[:50],
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence or [{
        "kind": "sports",
        "source": "sports_entries",
        "as_of": as_of,
        "row_count": 0,
        "event_count": len(events),
    }])


_WEEKDAY_NAMES = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def _resolve_school_day(value: Any) -> tuple[int, date]:
    """Resolve 'today'/'tomorrow'/a weekday name to (weekday, date) in GST."""
    gst = ZoneInfo("Asia/Dubai")
    today = datetime.now(gst).date()
    text = str(value or "tomorrow").strip().lower()
    if isinstance(value, int):
        day = int(value)
        delta = (day - today.weekday()) % 7 or 7
        return day, today + timedelta(days=delta)
    if text.isdigit() and 0 <= int(text) <= 6:
        day = int(text)
        delta = (day - today.weekday()) % 7 or 7
        return day, today + timedelta(days=delta)
    if "today" in text:
        return today.weekday(), today
    if "tomorrow" in text:
        target = today + timedelta(days=1)
        return target.weekday(), target
    for name, day in _WEEKDAY_NAMES.items():
        if name in text:
            delta = (day - today.weekday()) % 7 or 7
            return day, today + timedelta(days=delta)
    target = today + timedelta(days=1)
    return target.weekday(), target


_LESSON_SUBJECT_WORDS = (
    "forces", "force", "physics", "motion", "algebra", "geometry",
    "chemistry", "biology", "fractions", "poetry", "grammar",
)


def _short_lesson_topic(value: Any) -> str:
    """Reduce a chat goal to a lesson topic that fits the bullet caps."""
    text = str(value or "").lower()
    for word in _LESSON_SUBJECT_WORDS:
        if word in text:
            return word.title()
    stop = {
        "please", "can", "you", "i", "need", "to", "for", "the", "leadership",
        "meeting", "make", "create", "draft", "a", "an", "slide", "slides",
        "grade", "with", "rubric", "include", "evidence", "lesson", "plan",
        "about", "on", "in", "of", "and", "show", "me",
    }
    words = [word for word in re.findall(r"[a-z]+", text) if word not in stop]
    return " ".join(words[-4:]).title() or "Lesson"


def memory_get(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Read the caller's explicit, non-authoritative preferences.

    Memory never supplies a school fact; it only shapes language, tone and
    format. The agent cannot set or delete a preference: those are explicit
    user actions on the memory API.
    """
    from alan import memory as memory_service

    rows = memory_service.list_memories(ctx.school_id, ctx.actor)
    key = str(args.get("key") or "").strip()
    if key:
        rows = [row for row in rows if str(row.get("key")) == key]
    as_of = datetime.now(timezone.utc).isoformat()
    preferences = {
        str(row.get("key")): row.get("value") for row in rows
    }
    if rows:
        summary = "Remembered preferences: " + ", ".join(
            f"{name}={value}" for name, value in sorted(preferences.items())
        ) + ". These shape presentation only, never school facts."
    else:
        summary = ("No explicit preference is remembered for this user. "
                   "Memory never supplies a school fact.")
    evidence = [{
        "kind": "memory",
        "id": f"memory:{ctx.actor}:{name}",
        "scope": "user",
        "key": name,
        "as_of": as_of,
    } for name in sorted(preferences)] or [{
        "kind": "memory",
        "id": f"memory:{ctx.actor}:none",
        "scope": "user",
        "key": "none",
        "as_of": as_of,
        "row_count": 0,
    }]
    return ToolResult(ok=True, observation={
        "scope": "user",
        "preferences": preferences,
        "count": len(preferences),
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def teacher_lesson(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Build a lesson-plan deck specification and its rubric, without a write.

    The structure, slide caps and rubric normalisation come from Teacher
    Studio. Educational wording is a draft; curriculum citations default to
    NO_EVIDENCE rather than inventing a standard. Nothing is rendered here.
    """
    from alan import teacher_studio

    topic = str(args.get("topic") or args.get("title") or "").strip()
    if not topic:
        return _fail("NO_EVIDENCE", "A lesson topic is required.")
    topic = _short_lesson_topic(topic)
    lowered = topic.lower()
    subject = str(args.get("subject") or "").strip()
    if not subject:
        subject = ("Physics" if any(word in lowered for word in
                                    ("force", "forces", "physics", "motion"))
                   else "Science")
    grade = str(args.get("grade") or (args.get("grade_level") or "")).strip() or "9"
    title = str(args.get("title") or f"Grade {grade} {subject} — {topic}").strip()
    body = {
        "title": title,
        "subject": subject,
        "grade": grade,
        "owner": ctx.actor,
        "objectives": args.get("objectives") or [
            f"Explain the core idea of {topic}",
            "Apply the key relationship to a simple problem",
            "Describe one real-world example accurately",
        ],
        "prior_knowledge": ["Relevant vocabulary", "Units and measurement"],
        "concept": [
            f"{topic} is introduced with its definition and unit",
            "The governing relationship is stated and labelled",
            "Direction and sign conventions are made explicit",
        ],
        "example": [
            "Work the first example step by step",
            "Draw and label the diagram before calculating",
        ],
        "guided_practice": [
            "Solve one problem together with the class",
            "Check units and magnitude at each step",
        ],
        "independent_practice": [
            "Solve two problems independently",
            "Explain the reasoning in one sentence",
        ],
        "differentiation": [
            "Support: a partially worked equation",
            "Stretch: a two-step applied problem",
        ],
        "homework": ["Complete the practice worksheet",
                     "Read the next section"],
        "citations": [],
        "rubric": {
            "max_marks": 20,
            "criteria": [
                {"name": f"Recall {topic} terms", "max_marks": 5,
                 "keywords": ["define", "unit"]},
                {"name": "Apply the relationship", "max_marks": 10,
                 "keywords": ["calculate", "substitute"]},
                {"name": "Analyse a diagram", "max_marks": 5,
                 "keywords": ["analyse", "diagram"]},
            ],
        },
    }
    try:
        dataset = teacher_studio.build_dataset(ctx.school_id, body)
        slides = teacher_studio._deck_slides(dataset)
    except teacher_studio.TeacherStudioError as exc:
        return _fail(exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001 - typed gap, not a crash
        return _fail("NO_EVIDENCE",
                     f"Lesson plan could not be built: {type(exc).__name__}")
    rubric = dataset.get("rubric") or {}
    criteria = rubric.get("criteria") or []
    summary = (
        f"Lesson plan draft for Grade {grade} {subject} ({topic}): "
        f"{len(slides)} slide(s), {len(criteria)} rubric criterion(s) "
        f"totalling {rubric.get('max_marks') or 0:g} marks. "
        "Not rendered; curriculum citations are NO_EVIDENCE.")
    return ToolResult(ok=True, observation={
        "title": title,
        "subject": subject,
        "grade": grade,
        "topic": topic,
        "slide_count": len(slides),
        "sections": {key: list(value)
                     for key, value in dataset["sections"].items()},
        "rubric": rubric,
        "criteria_count": len(criteria),
        "rubric_total": rubric.get("max_marks"),
        "citations": list(dataset.get("citations") or ()),
        "spec_hash": dataset.get("evidence_hash"),
        "rendered": False,
        "as_of": dataset.get("as_of"),
        "summary": summary,
    }, evidence=[{
        "kind": "artifact",
        "id": f"lesson:{dataset.get('evidence_hash')}",
        "source": "teacher_studio",
        "template_id": "PPT-TEMPLATE",
        "spec_hash": dataset.get("evidence_hash"),
        "as_of": dataset.get("as_of"),
        "row_count": len(slides),
        "slide_count": len(slides),
        "criteria_count": len(criteria),
        "rendered": False,
    }])


def comms_parent_plan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Stage a parent communication plan from real attendance risk cases.

    One approval per selected case (capped), each drafted from the loaded
    clause. Nothing is sent; the approval queue is the only effect.

    This is the compliance-scoped batch path. It calls the same staging helper
    as ``notification.draft``; the outer tool's declared permission is the
    contract, and staging (never sending) is the only effect.
    """
    limit = max(1, min(int(args.get("limit") or 1), 3))
    grade = args.get("grade_level")
    grade_clause = "AND s.grade_level = %s" if grade is not None else ""
    params: list[Any] = [ctx.school_id]
    if grade is not None:
        params.append(int(grade))
    params.append(limit)
    candidates = _pg_rows(
        ctx,
        f"""
        SELECT a.student_id, COUNT(*) AS absences
        FROM attendance_logs a
        JOIN students s ON s.student_id = a.student_id
         AND s.school_id = a.school_id
        WHERE a.school_id = %s AND a.status = 'absent'
          AND s.is_active = TRUE
          AND s.parent_email IS NOT NULL AND s.parent_email <> ''
          {grade_clause}
        GROUP BY a.student_id
        ORDER BY absences DESC, a.student_id
        LIMIT %s
        """,
        tuple(params),
    )
    if not candidates:
        return _fail(
            "NO_EVIDENCE",
            "No attendance risk case with a parent email exists in this scope.",
        )

    staged: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for row in candidates:
        student_id = int(row["student_id"])
        draft = notification_draft(
            ctx, {"student_id": student_id,
                  "risk_type": "CHRONIC_ATTENDANCE"})
        if not draft.ok:
            continue
        approval_id = ""
        for item in draft.evidence:
            identifier = str(item.get("id") or "")
            if identifier.startswith("approval:"):
                approval_id = identifier.split(":", 1)[1]
                break
        if not approval_id:
            continue
        staged.append({
            "student_id": student_id,
            "absences": int(row["absences"]),
            "approval_id": approval_id,
        })
        evidence.append({
            "kind": "approval",
            "id": f"approval:{approval_id}",
            "action_id": approval_id,
            "student_id": student_id,
            "risk_type": "CHRONIC_ATTENDANCE",
            "source": "approval_actions",
            "as_of": datetime.now(timezone.utc).isoformat(),
        })

    if not staged:
        return _fail(
            "NO_EVIDENCE",
            "No parent notification could be staged for the risk cases.",
        )
    summary = (
        f"Parent communication plan for attendance: {len(candidates)} risk "
        f"case(s) examined; staged {len(staged)} "
        "SEND_PARENT_NOTIFICATION approval(s) for human review: "
        + ", ".join(f"student {item['student_id']} ({item['approval_id']})"
                    for item in staged)
        + ". Nothing was sent."
    )
    return ToolResult(ok=True, observation={
        "concern": "attendance",
        "risk_type": "CHRONIC_ATTENDANCE",
        "candidate_count": len(candidates),
        "staged_count": len(staged),
        "staged": staged,
        "nothing_sent": True,
        "summary": summary,
    }, evidence=evidence, llm_calls=0)


def comms_teams(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Teams channels, a message draft or a calendar/channel meeting brief.

    Reads the connector fixture or Composio account through ``alan.teams``.
    A draft names its channel and is scrubbed; it creates no approval and
    sends nothing. Missing connector accounts become a typed failure.
    """
    from alan import teams as teams_service

    mode = str(args.get("mode") or "draft").strip().lower()
    try:
        channels = teams_service.channels(ctx.school_id, ctx.actor)
    except teams_service.TeamsError as exc:
        return _fail(exc.code, exc.message)
    channel_rows = channels.get("channels") or []
    hint = str(args.get("channel") or "").lower()
    chosen = None
    for row in channel_rows:
        haystack = f"{row.get('name') or ''} {row.get('channel_id') or ''}".lower()
        if hint and hint in haystack:
            chosen = row
            break
    if chosen is None and channel_rows:
        chosen = channel_rows[0]
    channel_id = str((chosen or {}).get("channel_id") or "")
    channel_name = str((chosen or {}).get("name") or channel_id)

    if mode == "channels":
        summary = (f"{len(channel_rows)} Teams channel(s) are readable"
                   + (f", including {channel_name}." if chosen else "."))
        return ToolResult(ok=True, observation={
            "mode": "channels",
            "count": len(channel_rows),
            "channels": channel_rows[:20],
            "source": channels.get("source"),
            "as_of": channels.get("as_of"),
            "summary": summary,
        }, evidence=[{
            "kind": "teams",
            "id": f"teams-channels:{ctx.school_id}",
            "source": "teams_channels",
            "as_of": channels.get("as_of"),
            "row_count": len(channel_rows),
        }])

    if not channel_id:
        return _fail("NO_EVIDENCE", "No Teams channel is readable for this account.")

    if mode == "meeting_brief":
        try:
            brief = teams_service.meeting_brief(
                ctx.school_id, ctx.actor, channel_id=channel_id)
        except teams_service.TeamsError as exc:
            return _fail(exc.code, exc.message)
        events = brief.get("events") or []
        context = brief.get("channel_context") or {}
        items = context.get("items") or []
        summary = (
            f"Meeting brief for {brief.get('day')}: {len(events)} calendar "
            f"event(s), {len(items)} recent message(s) in {channel_name}; "
            "every line names its calendar/channel source.")
        return ToolResult(ok=True, observation={
            "mode": "meeting_brief",
            "day": brief.get("day"),
            "event_count": len(events),
            "events": events[:20],
            "channels": (brief.get("channels") or [])[:20],
            "channel_id": channel_id,
            "channel_name": channel_name,
            "channel_items": items[:20],
            "calendar": brief.get("calendar"),
            "channel_source": brief.get("channel_source"),
            "agenda": brief.get("agenda") or [],
            "as_of": brief.get("as_of"),
            "summary": summary,
        }, evidence=[{
            "kind": "teams",
            "id": f"teams-brief:{brief.get('day')}:{channel_id}",
            "source": "teams_meeting_brief",
            "as_of": brief.get("as_of"),
            "row_count": len(events) + len(items),
            "event_count": len(events),
            "channel_message_count": len(items),
        }])

    body = str(args.get("body") or "").strip()
    if not body:
        topic = str(args.get("topic") or "").lower()
        if "clinic" in topic:
            try:
                result = clinic_service.scan_patterns(
                    ctx.school_id, days=int(args.get("days") or 30), limit=10)
            except Exception:  # noqa: BLE001 - degrade to a grounded zero
                result = {"patterns": []}
            patterns = result.get("patterns") or []
            if patterns:
                top = result.get("top_pattern") or patterns[0]
                body = (f"Clinic pattern review: {top.get('title')} — "
                        f"{top.get('detail')} Source: clinic_episodes.")
            else:
                body = ("Clinic pattern review: no clinic pattern matched the "
                        "last 30 days. Source: clinic_episodes.")
        else:
            body = f"Update for {channel_name}, prepared for review."
    try:
        draft = teams_service.draft(
            ctx.school_id, ctx.actor, channel_id=channel_id, body=body,
            actor=ctx.actor)
    except teams_service.TeamsError as exc:
        return _fail(exc.code, exc.message)
    redactions = int(draft.get("redaction_count") or 0)
    summary = (
        f"Teams draft for {channel_name}: {len(str(draft.get('body') or ''))} "
        f"character(s), {redactions} PII redaction(s); nothing was sent and "
        "an approval is required.")
    return ToolResult(ok=True, observation={
        "mode": "draft",
        "channel_id": channel_id,
        "channel_name": channel_name,
        "body": draft.get("body"),
        "redaction_count": redactions,
        "redacted_types": draft.get("redacted_types") or [],
        "requires_approval": bool(draft.get("requires_approval")),
        "nothing_sent": bool(draft.get("nothing_sent")),
        "writes": draft.get("writes") or {"approvals": 0, "outbox": 0},
        "as_of": draft.get("as_of"),
        "summary": summary,
    }, evidence=[{
        "kind": "teams",
        "id": f"teams-draft:{channel_id}",
        "source": "teams_draft",
        "as_of": draft.get("as_of"),
        "row_count": 1,
        "channel_id": channel_id,
        "redaction_count": redactions,
        "requires_approval": True,
    }])


def comms_whatsapp(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """A WhatsApp attendance draft or the inbound cluster, read-only.

    Draft mode resolves a real student (grade or id), renders the existing
    attendance template and names every blocker (consent, transport, curfew).
    It writes no approval and no outbox row. Inbox mode aggregates scrubbed
    inbound messages; it never exposes a phone number.
    """
    from alan import whatsapp as whatsapp_service

    mode = str(args.get("mode") or "draft").strip().lower()
    if mode == "inbox":
        summary = whatsapp_service.inbound_summary(
            ctx.school_id, limit=int(args.get("limit") or 5))
        if str(summary.get("status")) != "OK":
            return _fail(
                "NO_EVIDENCE",
                str(summary.get("detail") or "WhatsApp inbox is unavailable."),
            )
        total = int(summary.get("total") or 0)
        by_intent = summary.get("by_intent") or []
        detail = ", ".join(
            f"{item['count']} {item['intent']}" for item in by_intent
        )
        text = (f"{total} inbound parent message(s)"
                + (f" ({detail})" if detail else "") + ".")
        return ToolResult(ok=True, observation={
            "mode": "inbox",
            "total": total,
            "by_intent": by_intent,
            "by_status": summary.get("by_status") or [],
            "latest": summary.get("latest") or [],
            "as_of": summary.get("as_of"),
            "summary": text,
        }, evidence=[{
            "kind": "whatsapp",
            "id": f"whatsapp-inbox:{ctx.school_id}",
            "source": "connector_events",
            "as_of": summary.get("as_of"),
            "row_count": total,
            "intent_counts": {item["intent"]: item["count"]
                              for item in by_intent},
        }])

    student_id = args.get("student_id")
    if student_id is None:
        grade = args.get("grade_level")
        grade_clause = "AND s.grade_level = %s" if grade is not None else ""
        params: list[Any] = [ctx.school_id]
        if grade is not None:
            params.append(int(grade))
        rows = _pg_rows(
            ctx,
            f"""
            SELECT s.student_id, s.grade_level,
                   COUNT(a.attendance_date) AS absences
            FROM students s
            LEFT JOIN attendance_logs a
              ON a.school_id = s.school_id AND a.student_id = s.student_id
             AND a.status = 'absent'
             AND a.attendance_date >= CURRENT_DATE - INTERVAL '30 days'
            WHERE s.school_id = %s AND s.is_active = TRUE {grade_clause}
            GROUP BY s.student_id, s.grade_level
            ORDER BY absences DESC, s.student_id
            LIMIT 1
            """,
            tuple(params),
        )
        if not rows:
            return _fail("NO_EVIDENCE", "No active student matched the cohort.")
        student_id = int(rows[0]["student_id"])
        grade_level = int(rows[0]["grade_level"])
    else:
        grade_level = None

    try:
        draft = whatsapp_service.preview(
            ctx.school_id, student_id=int(student_id), approval_store=None)
    except Exception as exc:  # noqa: BLE001 - a connector error is a typed gap
        return _fail("NO_EVIDENCE", f"WhatsApp preview failed: {type(exc).__name__}")
    if str(draft.get("status")) != "PREVIEW":
        return _fail(
            "NO_EVIDENCE",
            str(draft.get("detail") or "No WhatsApp notice can be drafted."),
        )

    stage = str(draft.get("stage") or "unknown")
    template = draft.get("template") or {}
    blockers = [str(item) for item in draft.get("blockers") or []]
    sendable = bool(draft.get("sendable"))
    if grade_level is None:
        row = _pg_one(
            ctx, "SELECT grade_level FROM students WHERE school_id = %s "
                 "AND student_id = %s", (ctx.school_id, int(student_id)))
        grade_level = int(row["grade_level"]) if row else None
    summary = (
        f"WhatsApp draft for Grade {grade_level} student {int(student_id)}: "
        f"stage {stage}, template {template.get('name') or 'none'} "
        f"({template.get('language') or 'n/a'}); "
        f"sendable={'yes' if sendable else 'no'}"
        + (f"; blockers: {', '.join(blockers)}" if blockers else "")
        + ". Nothing was sent and no approval was created."
    )
    as_of = str(draft.get("as_of") or datetime.now(timezone.utc).isoformat())
    evidence = [{
        "kind": "whatsapp",
        "id": f"whatsapp:{int(student_id)}:{stage}",
        "source": "attendance_outreach",
        "as_of": as_of,
        "row_count": 1,
        "student_id": int(student_id),
        "stage": stage,
        "sendable": sendable,
        "blockers": blockers,
        "template": template.get("name"),
    }]
    consent = draft.get("consent") or {}
    return ToolResult(ok=True, observation={
        "mode": "draft",
        "student_id": int(student_id),
        "grade_level": grade_level,
        "stage": stage,
        "language": draft.get("language"),
        "template": template,
        "recipient": draft.get("recipient") or {},
        "body_preview": draft.get("body_preview"),
        "consent": {"granted": bool(consent.get("granted")),
                    "status": consent.get("status")},
        "curfew": draft.get("curfew") or {},
        "transport": {
            "configured": bool((draft.get("transport") or {}).get("configured")),
        },
        "sendable": sendable,
        "blockers": blockers,
        "writes": draft.get("writes") or {"approvals": 0, "outbox": 0},
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def timetable_repair(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Draft a cover plan for absent teachers without losing statutory minutes.

    Absent teachers come from the caller or from real leave rows for the
    target date. The service draft is read-only: no approval, no outbox, no
    timetable write. An uncoverable statutory lesson stays a visible gap.
    """
    from alan import timetable as timetable_service

    day, target_date = _resolve_school_day(args.get("day"))
    refs = [
        str(ref).strip()
        for ref in (args.get("absent_teacher_refs") or [])
        if str(ref).strip()
    ]
    if not refs:
        rows = _pg_rows(
            ctx,
            """
            SELECT DISTINCT s.source_staff_id
            FROM leave_requests lr
            JOIN staff s ON s.staff_id = lr.staff_id
             AND s.school_id = lr.school_id
            WHERE lr.school_id = %s AND lr.leave_date = %s
              AND lr.status NOT IN ('REJECTED','CANCELLED')
              AND s.source_staff_id IS NOT NULL
            ORDER BY 1
            """,
            (ctx.school_id, target_date),
        )
        refs = [str(row["source_staff_id"]) for row in rows]
    if not refs:
        return _fail(
            "NEEDS_INPUT",
            (f"No approved leave names a teacher for {target_date.isoformat()}; "
             "which teacher is out?"),
        )
    try:
        draft = timetable_service.repair(
            ctx.school_id, day_of_week=day, absent_teacher_refs=refs,
            term=str(args.get("term") or "TERM-1"), actor=ctx.actor,
        )
    except ValueError as exc:
        return _fail("ARGS_INVALID", str(exc))

    assignments = draft.get("assignments") or []
    uncovered = draft.get("uncovered") or []
    statutory = draft.get("statutory") or {}
    as_of = str(draft.get("as_of") or datetime.now(timezone.utc).isoformat())
    if str(draft.get("status")) == "NO_EVIDENCE":
        summary = (f"No timetable slot exists for {target_date.isoformat()}; "
                   "0 lesson(s) to repair.")
    else:
        summary = (
            f"Timetable repair for {target_date.isoformat()}: "
            f"{len(assignments)} lesson(s) covered, {len(uncovered)} uncovered; "
            f"statutory minutes {statutory.get('minutes_covered', 0)}/"
            f"{statutory.get('minutes_total', 0)} "
            f"({statutory.get('percent', 0)}%).")
        trade_offs = draft.get("trade_offs") or []
        if trade_offs:
            summary += " Trade-offs: " + " ".join(trade_offs[:5])
    evidence = [{
        "kind": "timetable",
        "id": (f"timetable-repair:{target_date.isoformat()}:"
               f"{','.join(sorted(refs))[:80]}"),
        "source": "timetable_slots",
        "as_of": as_of,
        "row_count": len(assignments),
        "day_of_week": day,
        "uncovered_count": len(uncovered),
        "statutory_percent": statutory.get("percent"),
        "absent_teacher_refs": sorted(refs)[:20],
    }]
    return ToolResult(ok=True, observation={
        "date": target_date.isoformat(),
        "day_of_week": day,
        "term": draft.get("term"),
        "absent_teacher_refs": sorted(refs),
        "assignments": assignments,
        "uncovered": uncovered,
        "cover_load": draft.get("cover_load") or {},
        "statutory": statutory,
        "trade_offs": draft.get("trade_offs") or [],
        "status": draft.get("status"),
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def sen_gaps(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """SEN profiles and regulator-visible gaps for a grade or student.

    Counts come from ``sen_profiles`` through the binder dataset; an empty
    scope is a grounded zero, never a fabricated gap. No binder artifact is
    written here — rendering stays in the approved artifact flow.
    """
    from alan import sen_binder

    grade = args.get("grade_level")
    student_id = args.get("student_id")
    try:
        dataset = sen_binder.build_dataset(
            ctx.school_id,
            grade_level=int(grade) if grade is not None else None,
            student_id=int(student_id) if student_id is not None else None,
        )
    except Exception as exc:  # noqa: BLE001 - binder errors are typed
        return _fail(str(getattr(exc, "code", "NO_EVIDENCE")), str(exc))

    profiles = dataset.get("profiles") or []
    gaps = dataset.get("gaps") or []
    counts = dataset.get("counts") or {}
    as_of = str(dataset.get("as_of") or datetime.now(timezone.utc).isoformat())
    scope = dataset.get("scope") or {}
    scope_label = (
        f"Grade {int(grade)}" if grade is not None
        else (f"student {int(student_id)}" if student_id is not None
              else "all grades")
    )
    if not profiles:
        summary = (
            f"No SEN profile matches {scope_label}; 0 profile(s), 0 gap(s).")
    else:
        summary = " ".join(str(part) for part in dataset.get("summary") or [])
        if not summary:
            summary = (f"{len(profiles)} SEN profile(s) in {scope_label}; "
                       f"{len(gaps)} gap(s).")
    evidence = [{
        "kind": "sen",
        "id": (f"sen:{scope.get('grade_level')}:{scope.get('student_id')}:"
               f"{dataset.get('evidence_hash') or 'none'}"),
        "source": "sen_profiles",
        "as_of": as_of,
        "row_count": len(profiles),
        "gap_count": len(gaps),
        "counts": counts,
    }]
    version = dataset.get("policy_pack_version")
    if version:
        evidence[0]["policy_pack_version"] = version

    return ToolResult(ok=True, observation={
        "scope": scope,
        "profile_count": len(profiles),
        "gap_count": len(gaps),
        "counts": counts,
        "profiles": [
            {"student_id": row.get("student_id"),
             "grade_level": row.get("grade_level"),
             "sen_category": row.get("sen_category"),
             "tier": row.get("tier"),
             "iep_review_date": str(row.get("iep_review_date") or ""),
             "pass_sync_status": row.get("pass_sync_status")}
            for row in profiles[:50]
        ],
        "gaps": [
            {"student_id": row.get("student_id"),
             "grade_level": row.get("grade_level"),
             "risk_type": row.get("risk_type"),
             "detail": row.get("detail")}
            for row in gaps[:50]
        ],
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def sports_entries(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """One event's nominations with clearance blockers, names stripped.

    The event is resolved by id or by the goal's own words (U14, football,
    inter-house); a query with no matching event refuses rather than reading a
    different team's sheet. Names stay out of the trace and the prompt.
    """
    from alan import sports as sports_service

    event_id = args.get("event_id")
    resolved: Optional[dict[str, Any]] = None
    events: list[dict[str, Any]] = []
    if event_id is None:
        events = _pg_rows(
            ctx,
            """
            SELECT e.event_id, e.name, e.scheduled_on,
                   c.name AS category, c.age_group
            FROM sports_events e
            LEFT JOIN sports_categories c ON c.category_id = e.category_id
            WHERE e.school_id = %s
            ORDER BY e.scheduled_on NULLS LAST, e.event_id
            """,
            (ctx.school_id,),
        )
        if not events:
            return _fail("NO_EVIDENCE", "No sports event exists in this school.")
        query = str(args.get("event_query") or "").lower()
        tokens = {
            token for token in re.findall(r"[a-z0-9]+", query)
            if len(token) > 2 and token not in _SPORTS_STOP
        }
        best: Optional[dict[str, Any]] = None
        best_score = 0
        for event in events:
            haystack = " ".join(
                str(event.get(key) or "")
                for key in ("name", "category", "age_group")
            ).lower()
            score = sum(1 for token in tokens if token in haystack)
            if score > best_score:
                best, best_score = event, score
        resolved = best
        if best is not None:
            event_id = int(best["event_id"])

    if event_id is None:
        # No event/age words ("which nominated players are not cleared?"):
        # aggregate every event rather than guessing one team.
        return _sports_aggregate(ctx, events)

    sheet = sports_service.team_sheet(ctx.school_id, event_id=int(event_id))
    event = sheet.get("event") or {}
    if not event:
        return _fail(
            "NO_EVIDENCE",
            str(sheet.get("message") or "No sports event with that id exists."),
        )
    entries = sheet.get("entries") or []
    cleared = int(sheet.get("cleared") or 0)
    blocked = int(sheet.get("blocked") or 0)
    as_of = str(sheet.get("as_of") or datetime.now(timezone.utc).isoformat())
    event_name = str(event.get("name") or "Sports event")
    if not entries:
        summary = f"No nominations exist for {event_name}; 0 entries."
    else:
        summary = (
            f"{event_name}: {len(entries)} nominated player(s), "
            f"{cleared} cleared, {blocked} blocked."
        )
        blocked_entries = [item for item in entries
                           if item.get("status") == "BLOCKED"]
        if blocked_entries:
            summary += " Blockers: " + "; ".join(
                f"student {item['student_id']} "
                f"({', '.join(str(b.get('code')) for b in item.get('blockers') or [])})"
                for item in blocked_entries[:10]
            ) + "."
    evidence = [{
        "kind": "sports",
        "id": f"sports:{event_id}",
        "source": "sports_entries",
        "as_of": as_of,
        "row_count": len(entries),
        "event_id": int(event_id),
        "cleared": cleared,
        "blocked": blocked,
        "sheet_ready": bool(sheet.get("sheet_ready")),
    }]
    return ToolResult(ok=True, observation={
        "event": {
            "event_id": int(event_id),
            "name": event.get("name"),
            "scheduled_on": event.get("scheduled_on"),
            "category": event.get("category"),
            "age_group": event.get("age_group"),
            "gender": event.get("gender"),
        },
        "total": len(entries),
        "cleared": cleared,
        "blocked": blocked,
        "sheet_ready": bool(sheet.get("sheet_ready")),
        "entries": [
            {
                "student_id": item.get("student_id"),
                "grade_level": item.get("grade_level"),
                "house": item.get("house"),
                "status": item.get("status"),
                "blockers": [str(b.get("code")) for b in item.get("blockers") or []],
            }
            for item in entries[:50]
        ],
        "resolved_by_query": bool(resolved),
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def timetable_coverage_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Classes with uncovered periods because a teacher is on leave.

    Leave dates are matched to timetable weekdays through ``staff.source_staff_id``
    -> ``timetable_slots.teacher_ref``. A day with no leave row is a real zero,
    not an assumed absence; the tool never names a cover teacher.
    """
    start, end, label = _window_bounds(args)
    leave_rows = _pg_rows(
        ctx,
        """
        SELECT lr.leave_date, lr.status, s.source_staff_id, s.full_name
        FROM leave_requests lr
        JOIN staff s ON s.staff_id = lr.staff_id
         AND s.school_id = lr.school_id
        WHERE lr.school_id = %s
          AND lr.leave_date >= %s AND lr.leave_date < %s
        ORDER BY lr.leave_date
        """,
        (ctx.school_id, start, end),
    )
    on_leave = {
        (row["leave_date"].weekday(), str(row["source_staff_id"]))
        for row in leave_rows
        if row.get("source_staff_id")
    }
    slots = _pg_rows(
        ctx,
        """
        SELECT slot_id, class_name, subject, teacher_ref, day_of_week, period
        FROM timetable_slots
        WHERE school_id = %s
        ORDER BY day_of_week, period, class_name
        """,
        (ctx.school_id,),
    )
    uncovered = [
        slot for slot in slots
        if (int(slot["day_of_week"]), str(slot.get("teacher_ref") or ""))
        in on_leave
    ]
    classes = sorted({str(slot["class_name"]) for slot in uncovered})
    teachers = sorted({
        str(row["source_staff_id"]) for row in leave_rows
        if row.get("source_staff_id")
    })
    as_of = datetime.now(timezone.utc).isoformat()
    if not leave_rows:
        summary = (
            f"No approved leave requests fall {label}; 0 uncovered period(s).")
    elif not uncovered:
        summary = (
            f"{len(teachers)} teacher(s) are on leave {label}; the timetable has "
            "0 uncovered period(s) in those slots.")
    else:
        summary = (
            f"{len(teachers)} teacher(s) are on leave {label}; "
            f"{len(uncovered)} uncovered period(s) across {len(classes)} class(es): "
            + ", ".join(classes[:8]) + ".")
    evidence = [{
        "kind": "timetable",
        "id": f"timetable-coverage:{start.isoformat()}:{end.isoformat()}",
        "domains": ["timetable", "staff"],
        "source": "timetable_slots+leave_requests",
        "as_of": as_of,
        "row_count": len(uncovered),
        "leave_days": len(leave_rows),
        "teacher_count": len(teachers),
        "class_count": len(classes),
        "window": label,
    }]
    return ToolResult(ok=True, observation={
        "window": label,
        "since": start.isoformat(),
        "until": end.isoformat(),
        "as_of": as_of,
        "leave_rows": len(leave_rows),
        "teacher_count": len(teachers),
        "uncovered_count": len(uncovered),
        "class_count": len(classes),
        "classes": classes,
        "uncovered": [
            {"class_name": slot["class_name"], "subject": slot["subject"],
             "day_of_week": int(slot["day_of_week"]),
             "period": int(slot["period"])}
            for slot in uncovered[:50]
        ],
        "summary": summary,
    }, evidence=evidence)


def campaigns_preview(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Resolve a circular cohort and show recipients, skips, languages and curfew.

    This is a dry run. It resolves real student/family rows, masks addresses,
    scrubs the draft and writes nothing: no approval, no send. Missing wording
    uses an explicit placeholder so a "who would receive this?" question is
    still answerable from the roster, not from invented copy.
    """
    from alan import campaigns as campaign_service

    request = {
        key: args[key]
        for key in (
            "audience", "grade_level", "class_name", "language", "priority",
            "subject", "body", "include_inactive", "citations",
        )
        if key in args
    }
    placeholder = not (str(args.get("subject") or "").strip()
                       and str(args.get("body") or "").strip())
    if not str(request.get("subject") or "").strip():
        request["subject"] = "Parent circular (placeholder)"
    if not str(request.get("body") or "").strip():
        request["body"] = "Parent circular (placeholder)"
    try:
        preview = campaign_service.preview(ctx.school_id, request)
    except campaign_service.CampaignError as exc:
        return _fail(str(exc.code or "INVALID_CAMPAIGN"), exc.message)
    except Exception as exc:  # noqa: BLE001 - the tool returns a typed failure
        return _fail("NO_EVIDENCE", f"Campaign preview failed: {type(exc).__name__}")

    recipients = preview.get("recipients") or []
    skips = preview.get("skips") or []
    languages = preview.get("language_counts") or {}
    recipient_count = int(preview.get("recipient_count") or 0)
    skip_count = int(preview.get("skip_count") or 0)
    grade = preview.get("grade_level")
    audience = str(preview.get("audience") or "family")
    language_detail = ", ".join(
        f"{count} {code}" for code, count in sorted(languages.items()))
    curfew = preview.get("curfew") or {}
    summary = (
        f"Campaign preview for the {audience} audience"
        + (f" in Grade {int(grade)}" if grade is not None else "")
        + f": {recipient_count} recipient(s)"
        + (f" ({language_detail})" if language_detail else "")
        + f"; {skip_count} skipped."
        + (" Wording is a placeholder; supply subject and body to preview copy."
           if placeholder else "")
        + (" Curfew is open." if curfew.get("allowed_now")
           else f" Curfew holds routine release: {curfew.get('reason') or 'held'}.")
        + " Nothing was sent and no approval was created."
    )
    evidence = [{
        "kind": "campaign",
        "id": f"campaign:{preview.get('plan_version')}",
        "source": "campaign_preview",
        "as_of": preview.get("as_of"),
        "row_count": recipient_count,
        "skip_count": skip_count,
        "plan_version": preview.get("plan_version"),
        "audience": audience,
        "grade_level": int(grade) if grade is not None else None,
        "placeholder_wording": placeholder,
        "curfew_allowed_now": bool(curfew.get("allowed_now")),
    }]
    version = preview.get("policy_pack_version")
    if version:
        evidence[0]["policy_pack_version"] = version

    return ToolResult(ok=True, observation={
        "status": preview.get("status"),
        "audience": audience,
        "grade_level": int(grade) if grade is not None else None,
        "language": preview.get("language"),
        "language_counts": languages,
        "recipient_count": recipient_count,
        "skip_count": skip_count,
        "skips": skips[:10],
        "recipients": [
            {"recipient": item.get("recipient"),
             "language": item.get("language"),
             "routing": item.get("routing")}
            for item in recipients[:10]
        ],
        "merged_siblings": preview.get("merged_siblings"),
        "redaction_count": preview.get("redaction_count"),
        "placeholder_wording": placeholder,
        "curfew": curfew,
        "plan_version": preview.get("plan_version"),
        "as_of": preview.get("as_of"),
        "summary": summary,
    }, evidence=evidence)


def overview_brief(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """The real morning brief plus a grounded "since yesterday" change view.

    The brief counts current work from the school's own tables; the change
    view counts yesterday's audit events by type. Both are reads, both carry
    their source, and neither invents a number when a table is empty.
    """
    from alan import brief as brief_service

    payload = brief_service.collect(ctx.school_id)
    if str(payload.get("status")) == "REFUSED":
        return _fail(
            "NO_EVIDENCE",
            str(payload.get("refusal_reason")
                or "The brief could not read any of its sources."),
        )

    change_rows = _pg_rows(
        ctx,
        """
        SELECT event_type, COUNT(*) AS count
        FROM audit_log
        WHERE school_id = %s
          AND (occurred_at AT TIME ZONE 'Asia/Dubai')::date =
              ((NOW() AT TIME ZONE 'Asia/Dubai')::date - 1)
        GROUP BY event_type
        ORDER BY count DESC, event_type
        """,
        (ctx.school_id,),
    )
    changes = {str(row["event_type"]): int(row["count"] or 0)
               for row in change_rows}
    change_total = sum(changes.values())

    lines = payload.get("lines") or []
    unavailable = payload.get("unavailable") or []
    summary = str(payload.get("answer") or "").strip()
    if change_total:
        detail = ", ".join(
            f"{count} {event_type}" for event_type, count in changes.items())
        summary = (summary + " " if summary else "") + (
            f"Since yesterday: {change_total} audit event(s) ({detail}).")
    elif summary:
        summary += " No audit events were recorded yesterday."

    as_of = str(payload.get("as_of") or datetime.now(timezone.utc).isoformat())
    evidence = [{
        "kind": "overview",
        "id": f"overview:{payload.get('brief_date')}",
        "source": "morning_brief+audit_log",
        "as_of": as_of,
        "row_count": len(lines),
        "change_count": change_total,
        "domains": sorted({str(line.get("domain")) for line in lines
                           if line.get("domain")}),
    }]
    version = payload.get("policy_pack_version")
    if version:
        evidence[0]["policy_pack_version"] = version

    return ToolResult(ok=True, observation={
        "brief_date": payload.get("brief_date"),
        "as_of": as_of,
        "lines": [
            {"key": line.get("key"), "label": line.get("label"),
             "count": line.get("count"), "unit": line.get("unit"),
             "domain": line.get("domain"), "source": line.get("source")}
            for line in lines
        ],
        "unavailable": unavailable,
        "changes_since_yesterday": changes,
        "change_count": change_total,
        "summary": summary,
    }, evidence=evidence)


def staff_leave_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Teacher leave-day counts for a school-week window, from real rows."""
    start, end, label = _window_bounds(args)
    status = str(args.get("status") or "").strip().upper() or None
    status_clause = "AND lr.status = %s" if status else ""
    params: list[Any] = [ctx.school_id, start, end]
    if status:
        params.append(status)
    rows = _pg_rows(
        ctx,
        f"""
        SELECT lr.leave_id, lr.staff_id, lr.leave_date, lr.periods,
               lr.reason, lr.status, s.full_name, s.role
        FROM leave_requests lr
        JOIN staff s ON s.staff_id = lr.staff_id
         AND s.school_id = lr.school_id
        WHERE lr.school_id = %s
          AND lr.leave_date >= %s AND lr.leave_date < %s
          {status_clause}
        ORDER BY lr.leave_date, s.full_name
        """,
        tuple(params),
    )
    staff: set[int] = set()
    by_status: dict[str, int] = {}
    by_role: dict[str, int] = {}
    by_day: dict[str, int] = {}
    for row in rows:
        staff.add(int(row["staff_id"]))
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + 1
        role = str(row.get("role") or "unknown")
        by_role[role] = by_role.get(role, 0) + 1
        day = row["leave_date"].isoformat() if hasattr(row["leave_date"], "isoformat") else str(row["leave_date"])
        by_day[day] = by_day.get(day, 0) + 1
    count = len(rows)
    distinct = len(staff)
    as_of = datetime.now(timezone.utc).isoformat()
    if count == 0:
        summary = f"No teacher leave requests overlap {label}; 0 leave-day row(s)."
    else:
        status_text = ", ".join(f"{k} {v}" for k, v in sorted(by_status.items()))
        summary = (
            f"{distinct} teacher(s) have {count} leave day(s) {label} "
            f"({status_text})."
        )
    evidence = [{
        "kind": "staff_leave",
        "id": f"staff-leave:{start.isoformat()}:{end.isoformat()}",
        "staff_count": distinct,
        "leave_day_count": count,
        "window": label,
        "since": start.isoformat(),
        "until": end.isoformat(),
        "source": "leave_requests",
    }]
    return ToolResult(ok=True, observation={
        "window": label,
        "since": start.isoformat(),
        "until": end.isoformat(),
        "staff_count": distinct,
        "leave_day_count": count,
        "by_status": dict(sorted(by_status.items())),
        "by_role": dict(sorted(by_role.items())),
        "by_day": dict(sorted(by_day.items())),
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def clinic_timeline(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    student_id = args.get("student_id")
    days = max(1, min(int(args.get("days") or 30), 365))
    limit = max(1, min(int(args.get("limit") or 50), 200))
    rows = clinic_service.list_episodes(
        ctx.school_id, student_id=(int(student_id) if student_id is not None else None),
        limit=limit, include_student_name=False,
    )
    if not rows:
        return _fail("NO_EVIDENCE", "No clinic episodes matched the timeline query")
    evidence = [{
        "kind": "clinic_episode",
        "id": f"episode:{row['episode_id']}",
        "student_id": int(row["student_id"]),
        "episode_id": int(row["episode_id"]),
        "status": row.get("status"),
        "path": [f"Student:{row['student_id']}",
                 f"ClinicEpisode:{row['episode_id']}"],
    } for row in rows[:50]]
    summary = (f"{len(rows)} clinic episode(s) found"
               + (f" for student {int(student_id)}" if student_id is not None else "")
               + ".")
    compact_episodes = [{
        "episode_id": int(row["episode_id"]),
        "student_id": int(row["student_id"]),
        "opened_at": row.get("opened_at"),
        "presenting_complaint": row.get("presenting_complaint"),
        "triage_level": row.get("triage_level"),
        "status": row.get("status"),
        "outcome": row.get("outcome"),
        "attendance_effect": row.get("attendance_effect"),
        "safeguarding_flag": bool(row.get("safeguarding_flag")),
    } for row in rows[:50]]
    return ToolResult(ok=True, observation={
        "student_id": int(student_id) if student_id is not None else None,
        "days": days,
        "count": len(rows),
        "episodes": compact_episodes,
        "summary": summary,
    }, evidence=evidence)


def clinic_pattern_scan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    days = max(1, min(int(args.get("days") or 30), 365))
    limit = max(1, min(int(args.get("limit") or 100), 200))
    result = clinic_service.scan_patterns(ctx.school_id, days=days, limit=limit)
    patterns = result.get("patterns") or []
    if not patterns:
        # A scan that found no pattern is a real zero, not missing evidence.
        # The window and the source travel with the answer.
        as_of = datetime.now(timezone.utc).isoformat()
        return ToolResult(ok=True, observation={
            "days": days,
            "count": 0,
            "counts": {},
            "patterns": [],
            "summary": (f"No clinic patterns matched the last {days} day(s); "
                        "0 pattern(s)."),
            "as_of": as_of,
        }, evidence=[{
            "kind": "clinic_pattern",
            "id": f"clinic-patterns:{ctx.school_id}:{days}",
            "source": "clinic_episodes",
            "as_of": as_of,
            "row_count": 0,
            "days": days,
        }])
    evidence: list[dict[str, Any]] = []
    for pattern in patterns[:30]:
        for item in pattern.get("evidence") or []:
            evidence.append({**item, "kind": "clinic_pattern"})
    top = result.get("top_pattern") or patterns[0]
    summary = (f"{len(patterns)} clinic pattern(s): "
               + ", ".join(f"{k}={v}" for k, v in result.get("counts", {}).items())
               + f". Top: {top.get('title')} — {top.get('detail')}")
    compact_keys = ("pattern_id", "kind", "severity", "title", "detail",
                    "student_id", "episode_ids", "counts", "recommended_owner",
                    "policy_risk_type", "notifiable_parent_message")
    compact_top = ({k: top.get(k) for k in compact_keys} if top else None)
    observation = {
        "days": days,
        "count": len(patterns),
        "counts": result.get("counts") or {},
        "patterns": [{k: p.get(k) for k in compact_keys}
                     for p in patterns[:20]],
        "top_pattern": compact_top,
        "top_episode_id": result.get("top_episode_id"),
        "top_notification_episode_id": result.get("top_notification_episode_id"),
        "top_needs_followup": result.get("top_needs_followup"),
        "top_student_id": result.get("top_student_id"),
        "summary": summary,
    }
    return ToolResult(ok=True, observation=observation, evidence=evidence)


def clinic_medication_check(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    student_id = int(args["student_id"])
    code = str(args["medication_code"])
    check = clinic_service.check_medication_safety(ctx.school_id, student_id, code)
    evidence = [{
        "kind": "clinic_medication_check",
        "id": f"medication_check:{student_id}:{code}",
        "student_id": student_id,
        "medication_code": code,
        "allowed": bool(check.get("allowed")),
        "path": [
            f"Student:{student_id}",
            f"ClinicProfile:{check.get('profile_id') or student_id}",
            f"Consent:{(check.get('consent') or {}).get('token_hash_prefix') or 'none'}",
            f"Policy:{(check.get('policy_clause') or {}).get('clause_number') or 'none'}",
        ],
    }]
    if not check.get("allowed"):
        return ToolResult(
            ok=False, observation=check, evidence=evidence,
            refusal_code=str(check.get("refusal_code") or "NO_EVIDENCE"),
            refusal_reason=str(check.get("reason") or "Medication check refused"),
        )
    return ToolResult(
        ok=True,
        observation={**check,
                     "summary": (f"Medication {code} is allowed for student "
                                 f"{student_id}: consent valid and no allergy conflict.")},
        evidence=evidence,
    )


def clinic_notification_draft(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    episode_id = int(args["episode_id"])
    try:
        result = clinic_service.stage_parent_notification(
            ctx.school_id, episode_id, actor=ctx.actor,
            channel=str(args.get("channel") or "email"),
            language=args.get("language"),
            priority=args.get("priority"),
            approval_store=ctx.services.approval_store,
        )
    except clinic_service.ClinicError as exc:
        return _fail(exc.code, exc.message)
    draft = result.get("draft") or {}
    approval_id = result.get("approval_id")
    evidence = [{
        "kind": "clinic_notification_draft",
        "id": f"approval:{approval_id}",
        "approval_id": approval_id,
        "episode_id": episode_id,
        "student_id": draft.get("student_id"),
        "path": [f"ClinicEpisode:{episode_id}",
                 f"Student:{draft.get('student_id')}",
                 f"Policy:{(draft.get('policy_clause') or {}).get('clause_number')}",
                 f"Approval:{approval_id}"],
    }]
    return ToolResult(
        ok=True,
        observation={
            "approval_id": approval_id,
            "episode_id": episode_id,
            "student_id": draft.get("student_id"),
            "language": draft.get("language"),
            "priority": draft.get("priority"),
            "guardrails": _guardrails("Parent (clinic)", result.get("payload") or {}),
            "summary": (f"Clinic parent notification staged as {approval_id} "
                        f"for episode {episode_id}; nothing sent."),
        },
        evidence=evidence,
        approval_id=approval_id,
    )


def clinic_evidence_pack(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    pack = clinic_service.evidence_pack(
        ctx.school_id, since=args.get("since"), until=args.get("until"),
        student_id=(int(args["student_id"]) if args.get("student_id") is not None else None),
    )
    counts = pack.get("counts") or {}
    if not counts.get("episodes"):
        return _fail("NO_EVIDENCE", "No clinic episodes matched the evidence window")
    pack_hash = pack.get("pack_hash")
    evidence = [{
        "kind": "clinic_evidence_pack",
        "id": f"evidence_pack:{pack_hash}",
        "pack_hash": pack_hash,
        "path": [f"EvidencePack:{pack_hash}"],
    }]
    return ToolResult(ok=True, observation={
        "pack_hash": pack_hash,
        "counts": counts,
        "summary": (f"Clinic evidence pack {pack_hash} covers "
                    f"{counts.get('episodes')} episode(s), "
                    f"{counts.get('medication_administrations')} administration(s) and "
                    f"{counts.get('patterns')} pattern(s)."),
    }, evidence=evidence)




# ---------------------------------------------------------------------------
# GRADING-1 — read-only grading visibility (never writes a grade)
# ---------------------------------------------------------------------------

def _grading_evidence(kind: str, evidence_id: str, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "id": evidence_id,
            "submission_id": extra.pop("submission_id", None),
            **extra}


def grading_queue_scan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    status = str(args.get("status") or "NEEDS_REVIEW").strip().upper()
    limit = max(1, min(int(args.get("limit") or 20), 100))
    rows = grading_engine.grading_queue(ctx.school_id, status=status, limit=limit)
    if not rows:
        return ToolResult(
            ok=True,
            observation={
                "status": status,
                "count": 0,
                "summary": f"No grading submissions are in {status}.",
            },
            evidence=[_grading_evidence(
                "grading_queue", f"grading_queue:{ctx.school_id}:{status}:empty",
                count=0, status=status)],
        )
    evidence = [
        _grading_evidence(
            "grading_queue",
            f"grading_queue:{ctx.school_id}:{status}:{row['submission_id']}",
            submission_id=int(row["submission_id"]),
            assessment_id=int(row["assessment_id"]),
            status=row["status"],
            percentage=_num_or_none(row.get("percentage")),
            review_reasons=row.get("review_reasons") or [],
        )
        for row in rows[:5]
    ]
    return ToolResult(ok=True, observation={
        "status": status,
        "count": len(rows),
        "assessment_ids": sorted({int(r["assessment_id"]) for r in rows}),
        "submission_ids": [int(r["submission_id"]) for r in rows[:20]],
        "review_reasons": sorted({reason for row in rows
                                  for reason in (row.get("review_reasons") or [])}),
        "summary": (f"{len(rows)} grading submission(s) in {status}; "
                    "moderation is required before publication."),
    }, evidence=evidence)


def grading_submission_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    submission_id = int(args["submission_id"])
    submission = grading_engine.get_submission(ctx.school_id, submission_id)
    if submission is None:
        return _fail(policy.REFUSAL_NO_EVIDENCE,
                     f"Grading submission {submission_id} not found")
    answers = [
        {
            "question_no": answer.get("question_no"),
            "question_type": answer.get("question_type"),
            "score": _num_or_none(answer.get("score")),
            "max_score": _num_or_none(answer.get("max_score")),
            "confidence": _num_or_none(answer.get("confidence")),
            "engine": answer.get("engine"),
            "requires_human_review": bool(answer.get("requires_human_review")),
            "review_reasons": answer.get("review_reasons") or [],
            "evidence_count": len(answer.get("evidence") or []),
        }
        for answer in submission.get("answers") or []
    ]
    evidence = [_grading_evidence(
        "grading_submission",
        f"grading_submission:{submission_id}",
        submission_id=submission_id,
        status=submission.get("status"),
        percentage=_num_or_none(submission.get("percentage")),
        requires_human_review=bool(submission.get("requires_human_review")),
    )]
    return ToolResult(ok=True, observation={
        "submission_id": submission_id,
        "assessment_id": int(submission["assessment_id"]),
        "status": submission.get("status"),
        "total_score": _num_or_none(submission.get("total_score")),
        "max_score": _num_or_none(submission.get("max_score")),
        "percentage": _num_or_none(submission.get("percentage")),
        "confidence": _num_or_none(submission.get("confidence")),
        "final_grade": submission.get("final_grade"),
        "review_reasons": submission.get("review_reasons") or [],
        "anomaly_reasons": submission.get("anomaly_reasons") or [],
        "answers": answers,
        "summary": (f"Submission {submission_id} is {submission.get('status')} at "
                    f"{_num_or_none(submission.get('percentage'))}% across "
                    f"{len(answers)} question(s); "
                    f"{sum(1 for a in answers if a['requires_human_review'])} "
                    "answer(s) need moderation."),
    }, evidence=evidence)


def grading_rubric_gap_scan(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    assessment_id = (int(args["assessment_id"])
                     if args.get("assessment_id") is not None else None)
    report = grading_engine.analytics(ctx.school_id, assessment_id=assessment_id)
    gaps = report.get("rubric_gaps") or []
    evidence_id = (f"grading_rubric_gap:{ctx.school_id}:"
                   f"{assessment_id if assessment_id is not None else 'all'}")
    evidence = [_grading_evidence(
        "grading_rubric_gap", evidence_id,
        assessment_id=assessment_id,
        gaps=len(gaps),
        criteria=[gap.get("criterion_id") for gap in gaps[:10]],
    )]
    return ToolResult(ok=True, observation={
        "assessment_id": assessment_id,
        "gap_count": len(gaps),
        "rubric_gaps": gaps[:10],
        "summary": (f"{len(gaps)} rubric criterion/criteria show weak evidence or "
                    "low awarded ratios." if gaps else
                    "No rubric gaps detected in the graded evidence."),
    }, evidence=evidence)


def grading_analytics_report(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    assessment_id = (int(args["assessment_id"])
                     if args.get("assessment_id") is not None else None)
    report = grading_engine.analytics(ctx.school_id, assessment_id=assessment_id)
    evidence_id = (f"grading_analytics:{ctx.school_id}:"
                   f"{assessment_id if assessment_id is not None else 'all'}")
    evidence = [_grading_evidence(
        "grading_analytics", evidence_id,
        assessment_id=assessment_id,
        total_submissions=report.get("total_submissions"),
        review_reasons=report.get("review_reasons") or {},
    )]
    return ToolResult(ok=True, observation={
        "assessment_id": assessment_id,
        "total_submissions": report.get("total_submissions"),
        "submission_counts": report.get("submission_counts") or {},
        "score_buckets": report.get("score_buckets") or {},
        "questions": report.get("questions") or [],
        "review_reasons": report.get("review_reasons") or {},
        "anomaly_counts": report.get("anomaly_counts") or {},
        "summary": (f"{report.get('total_submissions')} grading submission(s); "
                    f"{report.get('submission_counts', {}).get('NEEDS_REVIEW', 0)} "
                    "need moderation."),
    }, evidence=evidence)


def _num_or_none(value: Any) -> Any:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Workspace reads — approvals, audit, artifacts, worklog and ROI
# ---------------------------------------------------------------------------
#
# These tools close the read-tool parity gap in Alan Brain v2.1 Phase 2. They
# are all ``read``: no approval is staged, no outbox row is written and no file
# is delivered. Free text (a human reason, an audit detail, a filename, a
# citation heading) is deliberately not returned: those fields can carry a
# student or parent fact, and the school-facing approvals/artifact UI already
# shows the full record to the human who is allowed to see it.

def _since_utc(value: Any, *, default_days: int = 1) -> datetime:
    """Parse an ISO date/datetime into an aware UTC instant.

    A missing value means "the last ``default_days`` days"; an unparseable one
    is a typed argument refusal, never a silent fallback to a wider window.
    """
    if value in (None, ""):
        return datetime.now(timezone.utc) - timedelta(days=default_days)
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            "since must be an ISO date or datetime (e.g. 2026-11-01)") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


_APPROVAL_SAFE_PAYLOAD_KEYS: tuple[str, ...] = (
    "risk_type", "student_id", "grade_level", "channel", "language",
    "priority", "outreach_kind", "batch_id", "template_name", "assessment_id",
    "grading_submission_id", "episode_id", "attendance_date", "leave_date",
    "periods", "family_id", "event_count", "redaction_count", "source_apps",
    "stage", "window",
)
_APPROVAL_SAFE_BASIS_KEYS: tuple[str, ...] = (
    "source", "policy_title", "clause_number", "stage", "attendance_window",
)


def approvals_list(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Pending approvals for this school, without names, contacts or reasons."""
    action = str(args.get("action") or "").strip() or None
    limit = max(1, min(int(args.get("limit") or 20), 100))
    action_clause = "AND action = %s" if action else ""
    params: list[Any] = [ctx.school_id]
    if action:
        params.append(action)
    rows = _pg_rows(
        ctx,
        f"""
        SELECT action_id, action, category, created_at
        FROM approval_actions
        WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'
          {action_clause}
        ORDER BY created_at ASC, action_id ASC
        LIMIT %s
        """,
        tuple(params + [limit]),
    )
    count_rows = _pg_rows(
        ctx,
        """
        SELECT action, COUNT(*) AS count
        FROM approval_actions
        WHERE school_id = %s AND status = 'PENDING_HUMAN_APPROVAL'
        GROUP BY action ORDER BY count DESC, action ASC
        """,
        (ctx.school_id,),
    )
    by_action = {str(row["action"]): int(row["count"] or 0)
                 for row in count_rows}
    total = sum(by_action.values())
    as_of = datetime.now(timezone.utc).isoformat()

    items: list[dict[str, Any]] = []
    for row in rows:
        created = row.get("created_at")
        age_hours = None
        if isinstance(created, datetime):
            age_hours = round(
                max(0.0, (datetime.now(timezone.utc) - created).total_seconds()
                    / 3600.0), 1)
        items.append({
            "action_id": row.get("action_id"),
            "action": row.get("action"),
            "category": row.get("category"),
            "created_at": created.isoformat() if isinstance(created, datetime)
            else created,
            "age_hours": age_hours,
        })

    if total == 0:
        summary = "No approvals are pending human approval."
    else:
        detail = ", ".join(f"{count} {name}" for name, count in by_action.items())
        oldest = items[0] if items else {}
        age = oldest.get("age_hours")
        summary = (
            f"{total} approval(s) pending human approval: {detail}."
            + (f" The oldest is {oldest.get('action_id')} at {age} hour(s) old."
               if oldest and age is not None else "")
        )

    return ToolResult(ok=True, observation={
        "pending_count": total,
        "by_action": by_action,
        "items": items,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "approval",
        "id": "approvals:pending",
        "source": "approval_actions",
        "as_of": as_of,
        "row_count": total,
        "by_action": by_action,
    }])


def approvals_detail(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """One approval's status and safe payload metadata, tenant-scoped."""
    action_id = str(args.get("action_id") or "").strip()
    if not action_id:
        return _fail(policy.REFUSAL_ARGS_INVALID, "action_id is required")
    row = _pg_one(
        ctx,
        """
        SELECT action_id, action, category, status, created_at, resolved_at,
               resolution, payload,
               (reason <> '') AS reason_recorded
        FROM approval_actions
        WHERE school_id = %s AND action_id = %s
        """,
        (ctx.school_id, action_id),
    )
    if row is None:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            f"No approval '{action_id}' exists for this school.",
        )
    payload = row.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    metadata = {
        key: payload.get(key)
        for key in _APPROVAL_SAFE_PAYLOAD_KEYS
        if payload.get(key) not in (None, "", [], {})
    }
    basis = payload.get("basis")
    safe_basis = {
        key: basis.get(key)
        for key in _APPROVAL_SAFE_BASIS_KEYS
        if isinstance(basis, dict) and basis.get(key) not in (None, "", [], {})
    } if isinstance(basis, dict) else {}
    created = row.get("created_at")
    age_hours = None
    if isinstance(created, datetime):
        age_hours = round(
            max(0.0, (datetime.now(timezone.utc) - created).total_seconds()
                / 3600.0), 1)
    as_of = datetime.now(timezone.utc).isoformat()
    status = str(row.get("status") or "")
    summary = (
        f"Approval {action_id} is {row.get('action')} ({row.get('category')}), "
        f"status {status}."
        + (f" It has been waiting {age_hours} hour(s)."
           if status == "PENDING_HUMAN_APPROVAL" and age_hours is not None
           else "")
        + (f" Resolution: {row.get('resolution')}."
           if row.get("resolution") else "")
    )
    return ToolResult(ok=True, observation={
        "action_id": action_id,
        "action": row.get("action"),
        "category": row.get("category"),
        "status": status,
        "created_at": created.isoformat() if isinstance(created, datetime)
        else created,
        "resolved_at": (row.get("resolved_at").isoformat()
                        if isinstance(row.get("resolved_at"), datetime)
                        else row.get("resolved_at")),
        "resolution": row.get("resolution"),
        "age_hours": age_hours,
        "reason_recorded": bool(row.get("reason_recorded")),
        "resolution_recorded": bool(row.get("resolution")),
        "payload_metadata": metadata,
        "basis": safe_basis,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "approval",
        "id": action_id,
        "action_id": action_id,
        "source": "approval_actions",
        "as_of": as_of,
        "row_count": 1,
        "status": status,
    }])


def audit_recent(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Recent audit events by type/outcome; no actor and no free-text detail."""
    try:
        since = _since_utc(args.get("since"), default_days=1)
    except ValueError as exc:
        return _fail(policy.REFUSAL_ARGS_INVALID, str(exc))
    event_type = str(args.get("event_type") or "").strip() or None
    limit = max(1, min(int(args.get("limit") or 20), 100))
    type_clause = "AND event_type = %s" if event_type else ""
    params: list[Any] = [ctx.school_id, since]
    if event_type:
        params.append(event_type)
    rows = _pg_rows(
        ctx,
        f"""
        SELECT event_type, action, outcome, occurred_at
        FROM audit_log
        WHERE school_id = %s AND occurred_at >= %s {type_clause}
        ORDER BY occurred_at DESC, id DESC
        LIMIT %s
        """,
        tuple(params + [limit]),
    )
    by_type_rows = _pg_rows(
        ctx,
        f"""
        SELECT event_type, COUNT(*) AS count
        FROM audit_log
        WHERE school_id = %s AND occurred_at >= %s {type_clause}
        GROUP BY event_type ORDER BY count DESC, event_type ASC
        """,
        tuple(params),
    )
    by_outcome_rows = _pg_rows(
        ctx,
        f"""
        SELECT outcome, COUNT(*) AS count
        FROM audit_log
        WHERE school_id = %s AND occurred_at >= %s {type_clause}
        GROUP BY outcome ORDER BY count DESC, outcome ASC
        """,
        tuple(params),
    )
    by_type = {str(row["event_type"]): int(row["count"] or 0)
               for row in by_type_rows}
    by_outcome = {str(row["outcome"]): int(row["count"] or 0)
                  for row in by_outcome_rows}
    total = sum(by_type.values())
    as_of = datetime.now(timezone.utc).isoformat()
    events = [{
        "event_type": row.get("event_type"),
        "action": row.get("action"),
        "outcome": row.get("outcome"),
        "occurred_at": (row.get("occurred_at").isoformat()
                        if isinstance(row.get("occurred_at"), datetime)
                        else row.get("occurred_at")),
    } for row in rows]

    if total == 0:
        summary = (f"No audit events were recorded since "
                   f"{since.date().isoformat()}.")
    else:
        type_text = ", ".join(f"{count} {name}"
                              for name, count in by_type.items())
        latest = events[0] if events else {}
        summary = (
            f"{total} audit event(s) since {since.date().isoformat()}: "
            f"{type_text}."
            + (f" Most recent: {latest.get('action')} "
               f"({latest.get('outcome')})." if latest else "")
        )
    return ToolResult(ok=True, observation={
        "since": since.isoformat(),
        "event_type": event_type,
        "count": total,
        "by_type": by_type,
        "by_outcome": by_outcome,
        "events": events,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "audit",
        "id": f"audit:{since.date().isoformat()}",
        "source": "audit_log",
        "as_of": as_of,
        "row_count": total,
        "by_type": by_type,
    }])


# ---------------------------------------------------------------------------
# Grounded artifact rendering
# ---------------------------------------------------------------------------
#
# An artifact is a local workspace file, never a school-record write. Its
# content is derived from the *persisted evidence of the current run*: tool
# summaries, evidence identifiers and their own summary/label fields. The
# model chooses the kind and an optional title; it cannot supply rows, so an
# artifact can never contain a fabricated count, student or clause.

ARTIFACT_KINDS: tuple[str, ...] = ("DOCX", "XLSX", "PPTX", "PDF")
_ARTIFACT_MAX_ROWS = 40
_ARTIFACT_MAX_CITATIONS = 20
_ARTIFACT_MAX_SUMMARIES = 8
_ARTIFACT_VALUE_KEYS = ("summary", "label", "detail", "value", "description")


def _artifact_text(value: Any, limit: int = 240) -> str:
    if value is None or isinstance(value, (dict, list, tuple)):
        return ""
    text, _ = pii_guard.redact_free_text(str(value))
    return " ".join(text.split())[:limit]


def _artifact_segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


def _artifact_material(ctx: ToolContext) -> tuple[
        list[str], list[tuple[str, str, str, str]], list[str], str]:
    """Return summaries, rows, citations and as-of from this run's trace.

    Raises ``LookupError`` for a cross-tenant or unknown run: the artifact
    handler turns that into a typed refusal rather than rendering another
    school's evidence.
    """
    from . import trace as agent_trace

    run = agent_trace.get_run(ctx.run_id) or {}
    if str(run.get("school_id") or "") != ctx.school_id:
        raise LookupError("run does not belong to this school")

    summaries: list[str] = []
    rows: list[tuple[str, str, str, str]] = []
    citations: list[str] = []
    seen_rows: set[tuple[str, str]] = set()
    for step in run.get("steps") or []:
        if not isinstance(step, dict) or step.get("status") != "EXECUTED":
            continue
        observation = step.get("observation")
        if not isinstance(observation, dict):
            observation = {}
        summary = _artifact_text(observation.get("summary"), 500)
        if summary and summary not in summaries:
            summaries.append(summary)
        step_as_of = (_artifact_text(observation.get("as_of"), 40)
                      or _artifact_text(observation.get("attendance_date"), 40))
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            identifier = _artifact_text(
                item.get("id") or item.get("clause_id"), 120)
            if not identifier:
                continue
            if (identifier not in citations
                    and len(citations) < _ARTIFACT_MAX_CITATIONS):
                citations.append(identifier)
            source = (_artifact_text(item.get("source"), 80)
                      or _artifact_text(step.get("tool"), 80)
                      or "tool")
            as_of = _artifact_text(item.get("as_of"), 40) or step_as_of
            value = ""
            for key in _ARTIFACT_VALUE_KEYS:
                value = _artifact_text(item.get(key), 240)
                if value:
                    break
            if not value:
                value = _artifact_text(observation.get("summary"), 240)
            if not value:
                value = "No summary text returned"
            key = (identifier, value)
            if key in seen_rows:
                continue
            seen_rows.add(key)
            if len(rows) < _ARTIFACT_MAX_ROWS:
                rows.append((identifier, source, as_of or "Not recorded", value))
    return summaries, rows, citations, (
        datetime.now(timezone.utc) + timedelta(hours=4)).date().isoformat()


def _render_run_artifact(ctx: ToolContext, kind: str,
                         args: dict[str, Any]) -> ToolResult:
    from pathlib import Path

    from alan import artifact_service, constants
    from alan.templates import TemplateStore, TemplateError

    kind = str(kind).upper()
    if kind not in ARTIFACT_KINDS:
        return _fail(policy.REFUSAL_ARGS_INVALID,
                     f"artifact kind must be one of {ARTIFACT_KINDS}")
    try:
        summaries, rows, citations, as_of = _artifact_material(ctx)
    except LookupError:
        return _fail(policy.REFUSAL_CROSS_SCHOOL_DENIED,
                     "The run is not available to this school.")
    if not rows:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "No executed evidence exists in this run to render. "
            "An empty artifact is not created.",
        )

    title = _artifact_text(args.get("title"), 120) or (
        f"Alan {str(ctx.intent or 'school').replace('_', ' ')} evidence pack")
    slides: tuple[tuple[str, tuple[str, ...]], ...] = ()
    if kind == "PPTX":
        slides = (
            (title, (f"{ctx.school_id} · as of {as_of}",)),
            ("What the evidence shows",
             tuple(summaries[:5])
             or ("No executed evidence summary was returned.",)),
            ("Sources",
             tuple(citations[:5]) or (artifact_service.NO_EVIDENCE,)),
            ("Approval status", (artifact_service.APPROVAL_LINE,)),
        )
    request = artifact_service.ArtifactRequest(
        kind=kind,
        title=title,
        school_id=ctx.school_id,
        run_id=ctx.run_id,
        as_of=as_of,
        grade="Not specified",
        subject="Not specified",
        owner="Alan",
        summary=tuple(summaries[:_ARTIFACT_MAX_SUMMARIES]),
        headers=("Evidence", "Source", "As of", "Value"),
        rows=tuple(rows),
        evidence_rows=tuple(
            (identifier, when, value)
            for identifier, _source, when, value in rows),
        citations=tuple(citations),
        slides=slides,
    )

    root = (Path(constants.EVIDENCE_ROOT) / "binder"
            / _artifact_segment(ctx.school_id)
            / _artifact_segment(ctx.run_id))
    from . import trace as agent_trace

    run = agent_trace.get_run(ctx.run_id) or {}
    thread_id = run.get("thread_id") or None
    try:
        store = TemplateStore()
        result = store.render(kind, request, root,
                              school_id=ctx.school_id)
        registered = store.register_artifact(
            school_id=ctx.school_id,
            result=result,
            created_by=ctx.actor,
            thread_id=thread_id,
            run_id=ctx.run_id,
            citations=citations,
            as_of=as_of,
        )
    except TemplateError as exc:
        return _fail(policy.REFUSAL_NO_EVIDENCE, str(exc))
    except Exception as exc:  # noqa: BLE001 - render failure is a typed gap
        # Keep the model-facing gap typed and short, but never lose the cause:
        # a swallowed traceback turns a one-line bug into a mystery refusal.
        _LOG.exception("artifact render failed for %s", kind)
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            f"Artifact render failed: {type(exc).__name__}",
        )

    artifact_id = str(registered.get("artifact_id") or "")
    observation = {
        "artifact_id": artifact_id,
        "kind": kind,
        "bytes": int(result.bytes),
        "sha256": result.sha256,
        "template_id": result.template_id,
        "template_version": result.template_version,
        "spec_hash": result.spec_hash,
        "as_of": as_of,
        "evidence_count": len(rows),
        "citation_count": len(citations),
        "rendered": True,
        "summary": (
            f"Rendered {kind} artifact {artifact_id} from {len(rows)} "
            f"executed evidence row(s). Nothing was sent, submitted or "
            "approved."
        ),
    }
    return ToolResult(ok=True, observation=observation, evidence=[{
        "kind": "artifact",
        "id": f"artifact:{artifact_id}",
        "artifact_id": artifact_id,
        "source": "chat_artifacts",
        "as_of": as_of,
        "row_count": len(rows),
        "template_id": result.template_id,
        "template_version": result.template_version,
        "spec_hash": result.spec_hash,
        "sha256": result.sha256,
        "bytes": int(result.bytes),
    }])


def artifact_docx(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return _render_run_artifact(ctx, "DOCX", args)


def artifact_xlsx(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return _render_run_artifact(ctx, "XLSX", args)


def artifact_pptx(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return _render_run_artifact(ctx, "PPTX", args)


def artifact_pdf(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return _render_run_artifact(ctx, "PDF", args)


def artifacts_list(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Registered artifact metadata for this school; no filenames or headings."""
    kind = str(args.get("kind") or "").strip().upper() or None
    limit = max(1, min(int(args.get("limit") or 20), 100))
    kind_clause = "AND kind = %s" if kind else ""
    params: list[Any] = [ctx.school_id]
    if kind:
        params.append(kind)
    rows = _pg_rows(
        ctx,
        f"""
        SELECT artifact_id, kind, bytes, status, template_id, created_at
        FROM chat_artifacts
        WHERE school_id = %s {kind_clause}
        ORDER BY created_at DESC, artifact_id DESC
        LIMIT %s
        """,
        tuple(params + [limit]),
    )
    count_rows = _pg_rows(
        ctx,
        f"""
        SELECT kind, COUNT(*) AS count
        FROM chat_artifacts
        WHERE school_id = %s {kind_clause}
        GROUP BY kind ORDER BY kind ASC
        """,
        tuple(params),
    )
    by_kind = {str(row["kind"]): int(row["count"] or 0)
               for row in count_rows}
    total = sum(by_kind.values())
    as_of = datetime.now(timezone.utc).isoformat()
    items = [{
        "artifact_id": row.get("artifact_id"),
        "kind": row.get("kind"),
        "bytes": int(row.get("bytes") or 0),
        "status": row.get("status"),
        "template_id": row.get("template_id"),
        "created_at": (row.get("created_at").isoformat()
                       if isinstance(row.get("created_at"), datetime)
                       else row.get("created_at")),
    } for row in rows]
    if total == 0:
        summary = "No artifacts are registered for this school."
    else:
        detail = ", ".join(f"{count} {name}" for name, count in by_kind.items())
        summary = f"{total} artifact(s) registered: {detail}."
    return ToolResult(ok=True, observation={
        "count": total,
        "by_kind": by_kind,
        "items": items,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "artifact",
        "id": "artifacts:list",
        "source": "chat_artifacts",
        "as_of": as_of,
        "row_count": total,
        "by_kind": by_kind,
    }])


def artifacts_describe(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """One artifact's structural metadata. The file itself is not delivered."""
    from alan import artifact_registry

    artifact_id = str(args.get("artifact_id") or "").strip()
    if not artifact_id:
        return _fail(policy.REFUSAL_ARGS_INVALID, "artifact_id is required")
    row = artifact_registry.get_artifact(ctx.school_id, artifact_id)
    if row is None:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            f"No artifact '{artifact_id}' is registered for this school.",
        )
    detail = artifact_registry.describe(row)
    as_of = datetime.now(timezone.utc).isoformat()
    available = bool(detail.get("available"))
    observation = {
        "artifact_id": row.get("artifact_id"),
        "kind": row.get("kind"),
        "status": row.get("status"),
        "bytes": int(row.get("bytes") or 0),
        "sha256": row.get("sha256"),
        "template_id": row.get("template_id"),
        "template_version": row.get("template_version"),
        "spec_hash": row.get("spec_hash"),
        "as_of": row.get("as_of"),
        "available": available,
        "pages": int(detail.get("pages") or 0),
        "slides": int(detail.get("slides") or 0),
        "sheets": int(detail.get("sheets") or 0),
        "has_macros": bool(detail.get("has_macros")),
        "has_external_links": bool(detail.get("has_external_links")),
        "citation_count": len(row.get("citations") or []),
        "summary": (
            f"Artifact {row.get('artifact_id')} is a {row.get('kind')} "
            f"({int(row.get('bytes') or 0)} bytes)."
            + (f" It reopens as {int(detail.get('pages') or 0)} page(s), "
               f"{int(detail.get('slides') or 0)} slide(s), "
               f"{int(detail.get('sheets') or 0)} sheet(s)."
               if available else
               " Its metadata is registered but the file is not available.")
        ),
    }
    return ToolResult(ok=True, observation=observation, evidence=[{
        "kind": "artifact",
        "id": str(row.get("artifact_id")),
        "artifact_id": row.get("artifact_id"),
        "sha256": row.get("sha256"),
        "bytes": int(row.get("bytes") or 0),
        "source": "chat_artifacts",
        "as_of": as_of,
        "row_count": 1,
        "available": available,
    }])


def proactive_latest(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """The latest scheduled scans and task proposals, read-only.

    A scan that has not run is named, not rendered as a zero. The tool never
    schedules, stages, approves or sends; it reads the payloads the Phase 5
    worker already persisted.
    """
    workflow = str(args.get("workflow") or "").strip() or None
    from alan import proactive_worker

    try:
        data = proactive_worker.latest_proactive(ctx.school_id, workflow)
    except ValueError as exc:
        return _fail(policy.REFUSAL_ARGS_INVALID, str(exc))

    scans = data.get("workflows") or []
    if workflow:
        scans = [data] if data.get("workflow") else []

    readable = [scan for scan in scans
                if str(scan.get("status") or "") == "OK"]
    if not readable:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "No proactive scan has produced a readable payload yet.",
        )

    lines: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    summaries: list[str] = []
    unavailable: list[dict[str, Any]] = []
    workflow_rows: list[dict[str, Any]] = []
    for scan in scans:
        name = str(scan.get("workflow") or "")
        label = str(scan.get("label") or name)
        status = str(scan.get("status") or "")
        workflow_rows.append({
            "workflow": name,
            "label": label,
            "status": status,
            "run_status": scan.get("run_status"),
            "local_date": scan.get("local_date"),
            "stale": bool(scan.get("stale")),
            "line_count": len(scan.get("lines") or []),
            "task_count": len(scan.get("tasks") or []),
        })
        if status == "OK":
            summaries.append(f"{label}: {scan.get('summary') or 'counted scan'}")
            for line in scan.get("lines") or []:
                if not isinstance(line, dict):
                    continue
                lines.append({
                    "workflow": name,
                    "key": line.get("key"),
                    "label": line.get("label"),
                    "count": line.get("count"),
                    "unit": line.get("unit"),
                    "source": line.get("source"),
                    "as_of": line.get("as_of"),
                })
            for task in scan.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                tasks.append({
                    "workflow": name,
                    "proposal": task.get("proposal"),
                    "reason": task.get("reason"),
                    "priority": task.get("priority"),
                })
            for pill in scan.get("evidence") or []:
                if isinstance(pill, dict) and pill.get("kind"):
                    evidence.append(pill)
        else:
            unavailable.append({"workflow": name, "label": label,
                                "status": status})
            summaries.append(
                f"{label}: " + ("not run yet." if status == "NOT_YET"
                                else "refused; source not readable."))

    as_of = data.get("as_of") or datetime.now(timezone.utc).isoformat()
    summary = " ".join(summaries)
    return ToolResult(ok=True, observation={
        "status": "OK",
        "as_of": as_of,
        "local_date": data.get("local_date"),
        "workflows": workflow_rows,
        "lines": lines[:40],
        "tasks": tasks[:20],
        "unavailable": unavailable,
        "summary": summary,
    }, evidence=evidence[:24])


def worklog_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """What Alan did in a window: runs, steps, approvals staged and artifacts."""
    try:
        since = _since_utc(args.get("since"), default_days=7)
    except ValueError as exc:
        return _fail(policy.REFUSAL_ARGS_INVALID, str(exc))
    limit = max(1, min(int(args.get("limit") or 10), 50))
    run_rows = _pg_rows(
        ctx,
        """
        SELECT status, COUNT(*) AS count
        FROM agent_runs
        WHERE school_id = %s AND started_at >= %s
        GROUP BY status ORDER BY status ASC
        """,
        (ctx.school_id, since),
    )
    by_status = {str(row["status"]): int(row["count"] or 0)
                 for row in run_rows}
    total_runs = sum(by_status.values())
    step_row = _pg_one(
        ctx,
        """
        SELECT COUNT(*) AS count FROM agent_steps
        WHERE school_id = %s AND started_at >= %s
        """,
        (ctx.school_id, since),
    ) or {}
    approval_row = _pg_one(
        ctx,
        """
        SELECT COUNT(*) AS count FROM approval_actions
        WHERE school_id = %s AND created_at >= %s
        """,
        (ctx.school_id, since),
    ) or {}
    artifact_row = _pg_one(
        ctx,
        """
        SELECT COUNT(*) AS count FROM chat_artifacts
        WHERE school_id = %s AND created_at >= %s
        """,
        (ctx.school_id, since),
    ) or {}
    latest = _pg_rows(
        ctx,
        """
        SELECT run_id, status, intent, steps_used, started_at, ended_at
        FROM agent_runs
        WHERE school_id = %s AND started_at >= %s
        ORDER BY started_at DESC
        LIMIT %s
        """,
        (ctx.school_id, since, limit),
    )
    steps = int(step_row.get("count") or 0)
    approvals = int(approval_row.get("count") or 0)
    artifacts = int(artifact_row.get("count") or 0)
    as_of = datetime.now(timezone.utc).isoformat()
    if total_runs == 0:
        summary = (f"No Alan runs were recorded since "
                   f"{since.date().isoformat()}.")
    else:
        detail = ", ".join(f"{count} {name.lower()}"
                           for name, count in by_status.items())
        summary = (
            f"Since {since.date().isoformat()}: {total_runs} run(s) "
            f"({detail}), {steps} tool step(s), {approvals} approval(s) "
            f"staged and {artifacts} artifact(s) registered."
        )
    return ToolResult(ok=True, observation={
        "since": since.isoformat(),
        "run_count": total_runs,
        "runs_by_status": by_status,
        "step_count": steps,
        "approval_count": approvals,
        "artifact_count": artifacts,
        "latest_runs": [{
            "run_id": row.get("run_id"),
            "status": row.get("status"),
            "intent": row.get("intent"),
            "steps_used": int(row.get("steps_used") or 0),
            "started_at": (row.get("started_at").isoformat()
                           if isinstance(row.get("started_at"), datetime)
                           else row.get("started_at")),
            "ended_at": (row.get("ended_at").isoformat()
                         if isinstance(row.get("ended_at"), datetime)
                         else row.get("ended_at")),
        } for row in latest],
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "worklog",
        "id": f"worklog:{since.date().isoformat()}",
        "source": "agent_runs",
        "as_of": as_of,
        "row_count": total_runs,
        "steps": steps,
        "approvals": approvals,
        "artifacts": artifacts,
    }])


def roi_summary(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Minutes of recorded manual work returned, school-scoped and additive.

    This reads the ROI ledger; it never estimates a unit or invents a money
    figure. The unit basis travels with each line so a principal can redo the
    arithmetic.
    """
    try:
        since = _since_utc(args.get("since"), default_days=30)
    except ValueError as exc:
        return _fail(policy.REFUSAL_ARGS_INVALID, str(exc))
    clauses = ["school_id = %s", "created_at >= %s"]
    params: list[Any] = [ctx.school_id, since]
    engagement_id = str(args.get("engagement_id") or "").strip() or None
    service = str(args.get("service") or "").strip() or None
    if engagement_id:
        clauses.append("engagement_id = %s")
        params.append(engagement_id)
    if service:
        clauses.append("service = %s")
        params.append(service)
    where = " AND ".join(clauses)
    total_row = _pg_one(
        ctx,
        f"""
        SELECT COUNT(*) AS events, COALESCE(SUM(minutes_total), 0) AS minutes
        FROM roi_events WHERE {where}
        """,
        tuple(params),
    ) or {}
    unit_rows = _pg_rows(
        ctx,
        f"""
        SELECT unit, COUNT(*) AS events, COALESCE(SUM(minutes_total), 0) AS minutes
        FROM roi_events WHERE {where}
        GROUP BY unit ORDER BY minutes DESC, unit ASC
        """,
        tuple(params),
    )
    events = int(total_row.get("events") or 0)
    minutes = round(float(total_row.get("minutes") or 0.0), 2)
    hours = round(minutes / 60.0, 2)
    as_of = datetime.now(timezone.utc).isoformat()
    units = [{
        "unit": row.get("unit"),
        "events": int(row.get("events") or 0),
        "minutes": round(float(row.get("minutes") or 0.0), 2),
        "basis": (roi_model.TASK_UNITS.get(str(row.get("unit")), {})
                  .get("basis")),
    } for row in unit_rows]
    if events == 0:
        summary = (f"No automated work was recorded since "
                   f"{since.date().isoformat()}; 0 minutes returned.")
    else:
        summary = (
            f"{events} automated task event(s) since "
            f"{since.date().isoformat()} returned {minutes:.0f} minute(s) "
            f"({hours:.2f} hour(s)) of manual work."
        )
    return ToolResult(ok=True, observation={
        "since": since.isoformat(),
        "engagement_id": engagement_id,
        "service": service,
        "event_count": events,
        "minutes_total": minutes,
        "hours_total": hours,
        "units": units,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "roi",
        "id": f"roi:{since.date().isoformat()}",
        "source": "roi_events",
        "as_of": as_of,
        "row_count": events,
        "minutes_total": minutes,
        "hours_total": hours,
    }])


_POLICY_SEARCH_STOPWORDS: frozenset[str] = frozenset({
    "a", "about", "after", "all", "also", "am", "an", "and", "any", "are",
    "as", "at", "be", "been", "before", "being", "between", "but", "by",
    "can", "clause", "clauses", "could", "did", "do", "does", "down",
    "during", "for", "from", "had", "has", "have", "he", "her", "here",
    "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "may",
    "me", "might", "mine", "more", "most", "much", "must", "my", "no",
    "not", "of", "off", "on", "or", "other", "our", "out", "over",
    "please", "policy", "policies", "say", "says", "school", "she",
    "should", "show", "so", "some", "such", "tell", "than", "that", "the",
    "their", "them", "then", "there", "these", "they", "this", "those",
    "to", "under", "up", "us", "was", "we", "were", "what", "when",
    "where", "which", "who", "why", "will", "with", "would", "yes", "you",
    "your",
    # Arabic question words and pack nouns. A policy term such as
    # "الغياب المزمن" (chronic absence) is not in this list.
    "ما", "ماذا", "هل", "من", "في", "على", "عن", "إلى", "الى", "هي",
    "هو", "التي", "الذي", "و", "أو", "او", "مع", "كان", "كانت", "يكون",
    "هذا", "هذه", "ذلك", "تلك", "كيف", "متى", "أين", "لماذا", "كم",
    "عدد", "سياسة", "السياسة", "لائحة", "اللائحة", "بند", "المدرسة",
    "الطلاب", "الطلبة",
})


def _policy_term_present(term: str, text: str) -> bool:
    """Whole-word match so 'late' does not hit 'escalate' or 'translate'."""
    return re.search(rf"\b{re.escape(term)}\b", text,
                     re.IGNORECASE | re.UNICODE) is not None


def _policy_excerpt(body: str, terms: list[str]) -> str:
    """A short excerpt centred on the first matched term, not the preamble."""
    compact = " ".join(body.split())
    position = -1
    for term in terms:
        match = re.search(rf"\b{re.escape(term)}\b", compact,
                          re.IGNORECASE | re.UNICODE)
        if match is not None:
            position = match.start()
            break
    if position < 0:
        return compact[:240]
    start = max(0, position - 80)
    return compact[start:start + 240]


def policy_search(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Search the loaded policy pack for clauses matching a free-text query.

    Retrieval is deterministic and local: every returned clause is a real
    ``## <n>. <heading>`` in a real pack document. A query that matches nothing
    returns a grounded zero with the documents searched; it never borrows a
    clause or invents one.
    """
    clean_query = pii_guard.redact_free_text(
        str(args.get("query") or ""))[0][:200].strip()
    if not clean_query:
        return _fail(policy.REFUSAL_ARGS_INVALID, "query is required")
    limit = max(1, min(int(args.get("limit") or 5), 10))
    pack_dir = policy_pack.pack_dir_for_school(ctx.school_id)
    if pack_dir is None:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "No policy pack is loaded for this school.",
        )
    documents = policy_pack.iter_pack_documents(pack_dir)
    if not documents:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "The loaded policy pack contains no policy documents.",
        )
    terms = [term.casefold()
             for term in re.findall(r"[\w\u0600-\u06FF]+", clean_query)
             if len(term) > 1]
    meaningful = [term for term in terms if term not in _POLICY_SEARCH_STOPWORDS]
    # A question made only of question words has no policy signal; fall back to
    # the full phrase so an exact heading can still match, never to a default
    # clause.
    terms = meaningful or [clean_query.casefold()]
    phrase = " ".join(meaningful) if meaningful else clean_query.casefold()
    matches: list[dict[str, Any]] = []
    for path in documents:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
        reference_match = policy_pack.DOC_REFERENCE_RE.search(text)
        title = title_match.group(1).strip() if title_match else path.stem
        reference = (reference_match.group(1).strip()
                     if reference_match else "")
        clauses = list(policy_pack.CLAUSE_H2_RE.finditer(text))
        for index, clause in enumerate(clauses):
            end = (clauses[index + 1].start() if index + 1 < len(clauses)
                   else len(text))
            body = text[clause.end():end].strip()
            heading = clause.group(2).strip()
            score = sum(3 for term in terms
                        if _policy_term_present(term, heading))
            score += sum(1 for term in terms
                         if _policy_term_present(term, body))
            if (phrase and " " in phrase
                    and _policy_term_present(phrase, heading)):
                score += 5
            if score <= 0:
                continue
            matches.append({
                "clause_id": f"{path.name}:{clause.group(1).strip()}",
                "source_file": path.name,
                "policy_title": title,
                "policy_reference": reference,
                "clause_number": clause.group(1).strip(),
                "heading": heading,
                "excerpt": _policy_excerpt(body, terms),
                "score": score,
            })
    matches.sort(key=lambda item: (-int(item["score"]),
                                   str(item["source_file"]),
                                   int(item["clause_number"])))
    matches = matches[:limit]
    version = policy_pack.pack_version_for_dir(pack_dir)
    as_of = datetime.now(timezone.utc).isoformat()
    if not matches:
        summary = (
            f"No clause in the loaded policy pack matches '{clean_query}'; "
            f"{len(documents)} document(s) searched."
        )
        return ToolResult(ok=True, observation={
            "query": clean_query,
            "documents_searched": len(documents),
            "match_count": 0,
            "matches": [],
            "policy_pack_version": version,
            "as_of": as_of,
            "summary": summary,
        }, evidence=[{
            "kind": "policy_search",
            "id": f"policy-search:{policy.canonical_args_digest({'query': clean_query})}",
            "source": "policy_pack",
            "as_of": as_of,
            "row_count": 0,
            "documents_searched": len(documents),
            "policy_pack_version": version,
        }])
    summary = (
        f"Found {len(matches)} clause(s) matching '{clean_query}': "
        + "; ".join(
            f"“{item['heading']}” ({item['source_file']} "
            f"§{item['clause_number']})" for item in matches)
        + "."
    )
    return ToolResult(ok=True, observation={
        "query": clean_query,
        "documents_searched": len(documents),
        "match_count": len(matches),
        "matches": matches,
        "policy_pack_version": version,
        "as_of": as_of,
        "summary": summary,
    }, evidence=[{
        "kind": "policy_clause",
        "clause_id": item["clause_id"],
        "source_file": item["source_file"],
        "policy_title": item["policy_title"],
        "policy_reference": item["policy_reference"],
        "clause_number": item["clause_number"],
        "heading": item["heading"],
        # The clause body is the evidence a finding may quote. It also lets
        # the domain guard see that a clause about guardians is family
        # evidence, not an invented family claim.
        "text_content": item.get("excerpt") or "",
        "source": "policy_pack",
        "as_of": as_of,
        "row_count": 1,
        "policy_pack_version": version,
    } for item in matches])

def safeguarding_prevention_plan(ctx: ToolContext,
                                 args: dict[str, Any]) -> ToolResult:
    """A read-only prevention plan grounded in the loaded safeguarding pack.

    The pack has a safeguarding recognition clause and a reporting procedure,
    but no specific narcotics-awareness curriculum clause. The plan quotes the
    former and marks the student/family actions as proposed local actions; it
    never invents a policy requirement, a student count or an approval.
    """
    goal = pii_guard.redact_free_text(
        str(args.get("goal") or ""))[0][:300].strip()
    recognition_result = policy_search(
        ctx, {"query": "substance misuse recognition", "limit": 5})
    reporting_result = policy_search(
        ctx, {"query": "safeguarding reporting procedure", "limit": 5})
    if not recognition_result.ok and not reporting_result.ok:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "No safeguarding recognition or reporting clause is available "
            "in the loaded policy pack.",
        )

    def _clause(result: ToolResult, source: str,
                heading: str) -> Optional[dict[str, Any]]:
        for item in result.observation.get("matches") or []:
            if (item.get("source_file") == source
                    and item.get("heading") == heading):
                return item
        return None

    recognition = _clause(
        recognition_result, "staff_safeguarding_handbook.md",
        "Recognition of Concern")
    reporting = _clause(
        reporting_result, "staff_safeguarding_handbook.md",
        "Reporting Procedure")
    clauses = [item for item in (recognition, reporting) if item]
    if not clauses:
        return _fail(
            policy.REFUSAL_NO_EVIDENCE,
            "The loaded pack has no safeguarding recognition or reporting "
            "clause for this plan.",
        )

    actions: list[dict[str, Any]] = []
    if recognition:
        actions.append({
            "step": len(actions) + 1,
            "action": (
                "Brief staff on the Recognition of Concern indicators, "
                "including substance misuse and online grooming, and require "
                "same-day factual recording on the SC-01 form."
            ),
            "basis": recognition["clause_id"],
            "owner": "Designated Safeguarding Lead",
            "timeframe": "this week",
            "policy_grounded": True,
        })
    if reporting:
        actions.append({
            "step": len(actions) + 1,
            "action": (
                "Route every disclosure or concern to the DSL within 24 hours; "
                "do not interview the child; file Child Protection Unit "
                "referrals through the KHDA/ADEK portal within 48 hours."
            ),
            "basis": reporting["clause_id"],
            "owner": "Designated Safeguarding Lead",
            "timeframe": "on disclosure",
            "policy_grounded": True,
        })
    actions.append({
        "step": len(actions) + 1,
        "action": (
            "Run a year-group awareness session on substance misuse and online "
            "grooming, with the school nurse and pastoral team."
        ),
        "basis": None,
        "owner": "Head of Pastoral / school nurse",
        "timeframe": "next assembly cycle",
        "policy_grounded": False,
    })
    actions.append({
        "step": len(actions) + 1,
        "action": (
            "Share the safeguarding reporting pathway with families and invite "
            "concerns; any parent message remains approval-gated and "
            "curfew-aware."
        ),
        "basis": None,
        "owner": "Head of Pastoral",
        "timeframe": "after the staff briefing",
        "policy_grounded": False,
    })

    grounded = sum(1 for action in actions if action["policy_grounded"])
    proposed = len(actions) - grounded
    version = (recognition_result.observation.get("policy_pack_version")
               or reporting_result.observation.get("policy_pack_version"))
    as_of = (recognition_result.observation.get("as_of")
             or reporting_result.observation.get("as_of")
             or datetime.now(timezone.utc).isoformat())
    gap = (
        "The loaded pack has no specific narcotics-awareness curriculum "
        "clause. The staff and reporting actions quote the safeguarding "
        "handbook; the student awareness and family actions are proposed "
        "local actions, not quoted requirements."
    )
    summary = (
        f"Safeguarding prevention plan: {grounded} policy-grounded action(s) "
        f"and {proposed} proposed local action(s). {gap}"
    )
    plan_id = policy.canonical_args_digest({"goal": goal or "safeguarding"})
    evidence: list[dict[str, Any]] = [
        {
            "kind": "policy_clause",
            "clause_id": item["clause_id"],
            "source_file": item["source_file"],
            "policy_title": item["policy_title"],
            "policy_reference": item["policy_reference"],
            "clause_number": item["clause_number"],
            "heading": item["heading"],
            "source": "policy_pack",
            "as_of": as_of,
            "row_count": 1,
            **({"policy_pack_version": version} if version else {}),
        }
        for item in clauses
    ]
    evidence.append({
        "kind": "safeguarding_plan",
        "id": f"safeguarding-plan:{plan_id}",
        "source": "policy_pack",
        "as_of": as_of,
        "row_count": len(clauses),
        "action_count": len(actions),
        "policy_grounded_actions": grounded,
        "proposed_actions": proposed,
        "timeframes": {"dsl_hours": 24, "referral_hours": 48},
        **({"policy_pack_version": version} if version else {}),
    })
    return ToolResult(ok=True, observation={
        "status": "OK",
        "goal": goal,
        "actions": actions,
        "clauses": clauses,
        "policy_gap": gap,
        "action_count": len(actions),
        "policy_grounded_actions": grounded,
        "proposed_actions": proposed,
        "policy_pack_version": version,
        "as_of": as_of,
        "summary": summary,
    }, evidence=evidence)


def school_context(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Return the compact, permission-scoped orientation map."""
    from .context import build_school_context

    context = build_school_context(
        services=ctx.services, school_id=ctx.school_id,
        permissions=ctx.permissions)
    sections = context.get("sections") or {}
    readable = sum(1 for section in sections.values()
                   if isinstance(section, dict)
                   and section.get("status") == "OK")
    as_of = str(context.get("local_time_gst")
                or datetime.now(timezone.utc).isoformat())
    return ToolResult(
        ok=True,
        observation={
            "context": context,
            "readable_sections": readable,
            "summary": (
                f"School context loaded for {context.get('local_date')}; "
                f"{readable} readable section(s)."
            ),
        },
        evidence=[{
            "kind": "school_context",
            "id": f"school-context:{ctx.school_id}",
            "source": "school_context",
            "as_of": as_of,
            "row_count": readable,
        }],
    )


def school_catalog(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    views = school_query.catalog(ctx.permissions)
    as_of = datetime.now(timezone.utc).isoformat()
    return ToolResult(
        ok=True,
        observation={
            "views": views,
            "view_count": len(views),
            "summary": (f"{len(views)} governed school view(s) are available "
                        "to this role."),
            "as_of": as_of,
        },
        evidence=[{
            "kind": "school_catalog",
            "id": f"school-catalog:{ctx.school_id}",
            "source": "schema_registry",
            "as_of": as_of,
            "row_count": len(views),
        }],
    )


def school_data_query(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Run one declarative, tenant-scoped read over the governed views."""
    try:
        rows, evidence = school_query.execute_query(
            ctx.services, ctx.school_id, ctx.permissions, args)
    except school_query.QueryError as exc:
        return _fail(policy.REFUSAL_ARGS_INVALID, str(exc))
    except Exception as exc:  # noqa: BLE001 - a schema drift is a typed gap
        return _fail(policy.REFUSAL_NO_EVIDENCE,
                     f"The governed school view could not be read: "
                     f"{type(exc).__name__}.")
    view = str(evidence.get("view") or "")
    summary = (f"Read {len(rows)} row(s) from {view}."
               if rows else f"{view} returned zero rows.")
    return ToolResult(
        ok=True,
        observation={
            "view": view,
            "rows": rows,
            "row_count": len(rows),
            "fields": evidence.get("fields") or [],
            "filters": evidence.get("filters") or [],
            "as_of": evidence.get("as_of"),
            "summary": summary,
        },
        evidence=[{
            "kind": "school_query",
            "id": f"school-query:{evidence.get('query_hash')}",
            "source": "governed_query",
            "as_of": evidence.get("as_of"),
            "row_count": len(rows),
            "filters": evidence.get("filters") or [],
            "query_hash": evidence.get("query_hash"),
        }],
    )


def capability_list(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """List permission-filtered tool names and short descriptions."""
    available = [
        {
            "name": spec.name,
            "summary": spec.summary,
            "effect": spec.effect,
            "permission": spec.permission,
        }
        for spec in TOOLS.values()
        if spec.permission in ctx.permissions
    ]
    as_of = datetime.now(timezone.utc).isoformat()
    return ToolResult(
        ok=True,
        observation={
            "tools": available,
            "tool_count": len(available),
            "summary": f"{len(available)} capability(ies) are available.",
            "as_of": as_of,
        },
        evidence=[{
            "kind": "capability",
            "id": f"capability-list:{ctx.school_id}",
            "source": "tool_registry",
            "as_of": as_of,
            "row_count": len(available),
        }],
    )


def capability_describe(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    raw = args.get("names") or ([args["name"]] if args.get("name") else [])
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return _fail(policy.REFUSAL_ARGS_INVALID,
                     "names must be a list of tool names")
    described = []
    for name in raw[:20]:
        spec = TOOLS.get(str(name))
        if spec is None or spec.permission not in ctx.permissions:
            continue
        described.append({
            "name": spec.name,
            "summary": spec.summary,
            "params": spec.params,
            "effect": spec.effect,
            "permission": spec.permission,
        })
    as_of = datetime.now(timezone.utc).isoformat()
    return ToolResult(
        ok=True,
        observation={
            "tools": described,
            "tool_count": len(described),
            "summary": f"Described {len(described)} tool(s).",
            "as_of": as_of,
        },
        evidence=[{
            "kind": "capability",
            "id": f"capability-describe:{ctx.school_id}",
            "source": "tool_registry",
            "as_of": as_of,
            "row_count": len(described),
        }],
    )


def policy_get(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """Read one exact loaded clause by its ``file.md:number`` identifier."""
    clause_id = pii_guard.redact_free_text(
        str(args.get("clause_id") or ""))[0][:200]
    if ":" not in clause_id:
        return _fail(policy.REFUSAL_ARGS_INVALID,
                     "clause_id must look like '<source_file>:<number>'")
    source_file, clause_number = clause_id.rsplit(":", 1)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", source_file):
        return _fail(policy.REFUSAL_ARGS_INVALID, "invalid clause source")
    pack_dir = policy_pack.pack_dir_for_school(ctx.school_id)
    if pack_dir is None:
        return _fail(policy.REFUSAL_NO_EVIDENCE,
                     "No policy pack is loaded for this school.")
    path = pack_dir / source_file
    try:
        path.resolve().relative_to(pack_dir.resolve())
    except (ValueError, OSError):
        return _fail(policy.REFUSAL_ARGS_INVALID, "invalid clause source")
    if not path.is_file():
        return _fail(policy.REFUSAL_NO_EVIDENCE,
                     "That clause source is not in the loaded pack.")
    text = path.read_text(encoding="utf-8")
    clauses = list(policy_pack.CLAUSE_H2_RE.finditer(text))
    selected = None
    for index, clause in enumerate(clauses):
        if clause.group(1).strip() != clause_number.strip():
            continue
        end = (clauses[index + 1].start() if index + 1 < len(clauses)
               else len(text))
        selected = (clause, text[clause.end():end].strip())
        break
    if selected is None:
        return _fail(policy.REFUSAL_NO_EVIDENCE,
                     "That clause number is not in the loaded pack.")
    clause, body = selected
    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    reference_match = policy_pack.DOC_REFERENCE_RE.search(text)
    version = policy_pack.pack_version_for_dir(pack_dir)
    as_of = datetime.now(timezone.utc).isoformat()
    heading = clause.group(2).strip()
    return ToolResult(
        ok=True,
        observation={
            "clause_id": clause_id,
            "source_file": source_file,
            "policy_title": title_match.group(1).strip() if title_match else path.stem,
            "policy_reference": (reference_match.group(1).strip()
                                 if reference_match else ""),
            "clause_number": clause_number,
            "heading": heading,
            "excerpt": body[:1800],
            "policy_pack_version": version,
            "as_of": as_of,
            "summary": f"Loaded clause {clause_number}: {heading}.",
        },
        evidence=[{
            "kind": "policy_clause",
            "clause_id": clause_id,
            "source_file": source_file,
            "policy_title": (title_match.group(1).strip()
                             if title_match else path.stem),
            "policy_reference": (reference_match.group(1).strip()
                                 if reference_match else ""),
            "clause_number": clause_number,
            "heading": heading,
            "text_content": body[:1800],
            "source": "policy_pack",
            "as_of": as_of,
            "row_count": 1,
            "policy_pack_version": version,
        }],
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

TOOLS: dict[str, ToolSpec] = {
    "roster.query": ToolSpec(
        name="roster.query",
        summary="Count active students, optionally by grade. Returns counts only, never PII.",
        params={
            "type": "object",
            "properties": {
                "grades": {"type": "array", "items": {"type": "integer"}},
            },
            "required": [],
        },
        permission="dashboard",
        effect="read",
        idempotent=True,
        handler=roster_query,
    ),
    "risk.scan": ToolSpec(
        name="risk.scan",
        summary="Read attendance/fee/vaccination risk flags and their governing clauses.",
        params={
            "type": "object",
            "properties": {
                "grade_level": {"type": "integer"},
                "risk_type": {"type": "string", "enum": list(RISK_TYPES)},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=risk_scan,
    ),
    "policy.lookup": ToolSpec(
        name="policy.lookup",
        summary="Resolve a risk type to its governing policy clause (no fallback).",
        params={
            "type": "object",
            "properties": {
                "risk_type": {"type": "string", "enum": list(POLICY_RISK_TYPES)},
            },
            "required": ["risk_type"],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=policy_lookup,
    ),
    "graph.evidence_path": ToolSpec(
        name="graph.evidence_path",
        summary="Return the four-hop Student→RiskFlag→Standard→Policy evidence path.",
        params={
            "type": "object",
            "properties": {
                "risk_type": {"type": "string", "enum": list(RISK_TYPES)},
                "grades": {"type": "array", "items": {"type": "integer"}},
                "limit": {"type": "integer"},
            },
            "required": ["risk_type"],
        },
        permission="graph",
        effect="read",
        idempotent=True,
        handler=graph_evidence_path,
    ),
    "attendance.classify": ToolSpec(
        name="attendance.classify",
        summary="Classify a cohort's effective absence days and escalation stage.",
        params={
            "type": "object",
            "properties": {
                "grade_level": {"type": "integer"},
                "since": {"type": "string"},
                "until": {"type": "string"},
            },
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=attendance_classify,
    ),
    "rubric.evaluate": ToolSpec(
        name="rubric.evaluate",
        summary="Evaluate a response against a stored rubric; human review stays required.",
        params={
            "type": "object",
            "properties": {
                "rubric_code": {"type": "string"},
                "student_response": {"type": "string"},
                "language": {"type": "string", "enum": ["en", "ar", "fr", "hi"]},
            },
            "required": ["rubric_code", "student_response"],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=rubric_evaluate,
        redact_args=("student_response",),
    ),
    "substitute.rank": ToolSpec(
        name="substitute.rank",
        summary="Rank available cover candidates. Read-only: never stages leave or cover.",
        params={
            "type": "object",
            "properties": {
                "subject_needed": {"type": "string"},
                "periods": {"type": "integer"},
                "exclude_staff_id": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="substitutes",
        effect="read",
        idempotent=True,
        handler=substitute_rank,
    ),
    "roi.estimate": ToolSpec(
        name="roi.estimate",
        summary="Estimate minutes returned for a task unit without recording an ROI event.",
        params={
            "type": "object",
            "properties": {
                "unit": {"type": "string", "enum": sorted(roi_model.TASK_UNITS)},
                "quantity": {"type": "number"},
            },
            "required": ["unit", "quantity"],
        },
        permission="dashboard",
        effect="read",
        idempotent=True,
        handler=roi_estimate,
    ),
    "notification.draft": ToolSpec(
        name="notification.draft",
        summary="Draft a parent notification and stage it as PENDING_HUMAN_APPROVAL.",
        params={
            "type": "object",
            "properties": {
                "student_id": {"type": "integer"},
                "risk_type": {"type": "string", "enum": list(RISK_TYPES)},
                "channel": {"type": "string", "enum": ["email", "whatsapp"]},
            },
            "required": ["student_id", "risk_type"],
        },
        permission="approvals",
        effect="propose",
        idempotent=False,
        handler=notification_draft,
    ),
    "portal.sink": ToolSpec(
        name="portal.sink",
        summary="Stage a portal fill from a reviewed HTML snapshot; never saves or writes.",
        params={
            "type": "object",
            "properties": {
                "portal_target": {"type": "string", "enum": list(PORTAL_TARGETS)},
                "student_id": {"type": "integer"},
                "fields": {"type": "object"},
            },
            "required": ["portal_target", "student_id", "fields"],
        },
        permission="approvals",
        effect="propose",
        idempotent=False,
        handler=portal_sink,
    ),
    "clinic.timeline": ToolSpec(
        name="clinic.timeline",
        summary="Read recent clinic episodes; IDs and coded facts only, never names or contact details.",
        params={
            "type": "object",
            "properties": {
                "student_id": {"type": "integer"},
                "days": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="clinic",
        effect="read",
        idempotent=True,
        handler=clinic_timeline,
    ),
    "clinic.visits.summary": ToolSpec(
        name="clinic.visits.summary",
        summary="Count distinct students and clinic visits in a school-week window, with grade/day breakdown.",
        params={
            "type": "object",
            "properties": {
                "window": {"type": "string", "enum": ["this_week", "last_week", "next_week"]},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "grade_level": {"type": "integer"},
            },
            "required": [],
        },
        permission="clinic",
        effect="read",
        idempotent=True,
        handler=clinic_visits_summary,
    ),
    "memory.get": ToolSpec(
        name="memory.get",
        summary=(
            "Read this user's explicit preferences (language, tone, format, "
            "slides, voice locale). Presentation only, never a school fact."
        ),
        params={
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=memory_get,
    ),
    "lesson.plan": ToolSpec(
        name="lesson.plan",
        summary=(
            "Draft a lesson-plan deck specification and rubric from a topic; "
            "returns the slide/rubric spec, renders nothing and cites "
            "NO_EVIDENCE when no curriculum source is supplied."
        ),
        params={
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "title": {"type": "string"},
                "subject": {"type": "string"},
                "grade": {"type": "string"},
                "grade_level": {"type": "integer"},
                "objectives": {"type": "array",
                               "items": {"type": "string"}},
            },
            "required": [],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=teacher_lesson,
    ),
    "comms.parent_plan": ToolSpec(
        name="comms.parent_plan",
        summary=(
            "Stage parent notifications for real attendance risk cases as one "
            "human-approved plan. Sends nothing; each case is one approval."
        ),
        params={
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "grade_level": {"type": "integer"},
            },
            "required": [],
        },
        permission="compliance",
        effect="propose",
        idempotent=True,
        handler=comms_parent_plan,
    ),
    "comms.teams": ToolSpec(
        name="comms.teams",
        summary=(
            "Read Teams channels, draft a scrubbed channel message, or build a "
            "meeting brief from the calendar and a channel. Sends nothing."
        ),
        params={
            "type": "object",
            "properties": {
                "mode": {"type": "string",
                         "enum": ["channels", "draft", "meeting_brief"]},
                "channel": {"type": "string"},
                "body": {"type": "string"},
                "topic": {"type": "string"},
                "days": {"type": "integer"},
            },
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=comms_teams,
    ),
    "comms.whatsapp": ToolSpec(
        name="comms.whatsapp",
        summary=(
            "Draft an attendance WhatsApp notice for a real student (consent, "
            "template, curfew, blockers) or summarize the inbound cluster. "
            "Writes nothing and never exposes a phone number."
        ),
        params={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["draft", "inbox"]},
                "grade_level": {"type": "integer"},
                "student_id": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=comms_whatsapp,
    ),
    "timetable.repair": ToolSpec(
        name="timetable.repair",
        summary=(
            "Draft a cover plan for absent teachers on a school day, protecting "
            "statutory minutes and showing uncovered lessons. Writes nothing."
        ),
        params={
            "type": "object",
            "properties": {
                "day": {"type": "string"},
                "absent_teacher_refs": {"type": "array",
                                        "items": {"type": "string"}},
                "term": {"type": "string"},
            },
            "required": [],
        },
        permission="timetable.generate",
        effect="read",
        idempotent=True,
        handler=timetable_repair,
    ),
    "sen.gaps": ToolSpec(
        name="sen.gaps",
        summary=(
            "SEN profiles and IEP/intervention/PASS gaps for a grade or "
            "student, from sen_profiles. Reads only; no binder write."
        ),
        params={
            "type": "object",
            "properties": {
                "grade_level": {"type": "integer"},
                "student_id": {"type": "integer"},
            },
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=sen_gaps,
    ),
    "sports.entries": ToolSpec(
        name="sports.entries",
        summary=(
            "One sports event's nominations with clearance blockers: consent, "
            "clinic return-to-play and category eligibility. Student names stay "
            "out of the trace."
        ),
        params={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer"},
                "event_query": {"type": "string"},
            },
            "required": [],
        },
        permission="sports",
        effect="read",
        idempotent=True,
        handler=sports_entries,
    ),
    "timetable.coverage.summary": ToolSpec(
        name="timetable.coverage.summary",
        summary=(
            "Classes with uncovered periods because a teacher is on leave in a "
            "school-week window; real leave rows matched to timetable weekdays."
        ),
        params={
            "type": "object",
            "properties": {
                "window": {"type": "string",
                           "enum": ["this_week", "last_week", "next_week"]},
                "since": {"type": "string"},
                "until": {"type": "string"},
            },
            "required": [],
        },
        permission="substitutes",
        effect="read",
        idempotent=True,
        handler=timetable_coverage_summary,
    ),
    "campaigns.preview": ToolSpec(
        name="campaigns.preview",
        summary=(
            "Dry-run a family/student circular: real recipient and skip counts, "
            "languages, sibling merges, PII scrub and curfew. Writes nothing."
        ),
        params={
            "type": "object",
            "properties": {
                "audience": {"type": "string",
                             "enum": ["family", "student", "teachers"]},
                "grade_level": {"type": "integer"},
                "class_name": {"type": "string"},
                "language": {"type": "string",
                             "enum": ["auto", "en", "ar", "fr", "hi"]},
                "priority": {"type": "string",
                             "enum": ["ROUTINE", "URGENT_COMPLIANCE"]},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "include_inactive": {"type": "boolean"},
                "citations": {"type": "array", "items": {"type": "string"}},
            },
            "required": [],
        },
        permission="executive",
        effect="read",
        idempotent=True,
        handler=campaigns_preview,
    ),
    "overview.brief": ToolSpec(
        name="overview.brief",
        summary=(
            "The morning brief for the school: counted items that need a human "
            "today, plus what changed since yesterday from the audit log."
        ),
        params={
            "type": "object",
            "properties": {},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=overview_brief,
    ),
    "staff.leave.summary": ToolSpec(
        name="staff.leave.summary",
        summary="Count teacher leave days in a school-week window, by status, role and day.",
        params={
            "type": "object",
            "properties": {
                "window": {"type": "string", "enum": ["this_week", "last_week", "next_week"]},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "status": {"type": "string"},
            },
            "required": [],
        },
        permission="executive",
        effect="read",
        idempotent=True,
        handler=staff_leave_summary,
    ),
    "clinic.pattern_scan": ToolSpec(
        name="clinic.pattern_scan",
        summary="Surface repeat visits, possible outbreak, safeguarding and incomplete clinic episodes with evidence.",
        params={
            "type": "object",
            "properties": {
                "days": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="clinic",
        effect="read",
        idempotent=True,
        handler=clinic_pattern_scan,
    ),
    "clinic.medication_check": ToolSpec(
        name="clinic.medication_check",
        summary="Check consent and allergies before medication; refuses with NO_CONSENT/ALLERGY_CONFLICT.",
        params={
            "type": "object",
            "properties": {
                "student_id": {"type": "integer"},
                "medication_code": {"type": "string", "enum": sorted(clinic_service.MEDICATIONS)},
                "dose": {"type": "string"},
            },
            "required": ["student_id", "medication_code"],
        },
        permission="clinic",
        effect="read",
        idempotent=True,
        handler=clinic_medication_check,
    ),
    "clinic.notification_draft": ToolSpec(
        name="clinic.notification_draft",
        summary="Stage a parent notification from coded clinic episode facts as PENDING_HUMAN_APPROVAL.",
        params={
            "type": "object",
            "properties": {
                "episode_id": {"type": "integer"},
                "channel": {"type": "string", "enum": ["email", "whatsapp"]},
                "language": {"type": "string", "enum": ["en", "ar", "fr", "hi"]},
                "priority": {"type": "string", "enum": ["ROUTINE", "URGENT_COMPLIANCE"]},
            },
            "required": ["episode_id"],
        },
        permission="clinic",
        effect="propose",
        idempotent=False,
        handler=clinic_notification_draft,
    ),
    "clinic.evidence_pack": ToolSpec(
        name="clinic.evidence_pack",
        summary="Build a hash-stamped clinic evidence pack without writing or sending anything.",
        params={
            "type": "object",
            "properties": {
                "student_id": {"type": "integer"},
                "since": {"type": "string"},
                "until": {"type": "string"},
            },
            "required": [],
        },
        permission="clinic",
        effect="read",
        idempotent=True,
        handler=clinic_evidence_pack,
    ),
    "grading.queue_scan": ToolSpec(
        name="grading.queue_scan",
        summary="List grading submissions awaiting moderation with ids and counts (read-only).",
        params={
            "type": "object",
            "properties": {
                "status": {"type": "string",
                           "enum": ["NEEDS_REVIEW", "READY", "PENDING_APPROVAL",
                                    "PUBLISHED", "DRAFT", "RECEIVED"]},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=grading_queue_scan,
    ),
    "grading.submission_summary": ToolSpec(
        name="grading.submission_summary",
        summary="Per-question scores, confidence, review reasons and evidence counts for one submission.",
        params={
            "type": "object",
            "properties": {"submission_id": {"type": "integer"}},
            "required": ["submission_id"],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=grading_submission_summary,
    ),
    "grading.rubric_gap_scan": ToolSpec(
        name="grading.rubric_gap_scan",
        summary="Find rubric criteria whose evidence coverage or awarded ratio is weak.",
        params={
            "type": "object",
            "properties": {"assessment_id": {"type": "integer"}},
            "required": [],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=grading_rubric_gap_scan,
    ),
    "grading.analytics": ToolSpec(
        name="grading.analytics",
        summary="Aggregate score distribution, question difficulty and review rate. No student identifiers.",
        params={
            "type": "object",
            "properties": {"assessment_id": {"type": "integer"}},
            "required": [],
        },
        permission="curriculum",
        effect="read",
        idempotent=True,
        handler=grading_analytics_report,
    ),
    "approvals.list": ToolSpec(
        name="approvals.list",
        summary=(
            "Pending human approvals for this school: action, count and age. "
            "No names, contacts or free-text reasons."
        ),
        params={
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="approvals",
        effect="read",
        idempotent=True,
        handler=approvals_list,
    ),
    "approvals.detail": ToolSpec(
        name="approvals.detail",
        summary=(
            "One approval's status and safe payload metadata, tenant-scoped. "
            "The human reason stays in the approvals UI."
        ),
        params={
            "type": "object",
            "properties": {"action_id": {"type": "string"}},
            "required": ["action_id"],
        },
        permission="approvals",
        effect="read",
        idempotent=True,
        handler=approvals_detail,
    ),
    "audit.recent": ToolSpec(
        name="audit.recent",
        summary=(
            "Recent decisions, refusals and side effects by type and outcome. "
            "No actor identity and no free-text audit detail."
        ),
        params={
            "type": "object",
            "properties": {
                "since": {"type": "string"},
                "event_type": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="audit",
        effect="read",
        idempotent=True,
        handler=audit_recent,
    ),
    "artifact.docx": ToolSpec(
        name="artifact.docx",
        summary=(
            "Render a DOCX from this run's persisted evidence only. Creates a "
            "local workspace file and registry row; never writes a school "
            "record or sends anything."
        ),
        params={
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=False,
        handler=artifact_docx,
    ),
    "artifact.xlsx": ToolSpec(
        name="artifact.xlsx",
        summary=(
            "Render an XLSX evidence table from this run's persisted evidence "
            "only; no model-supplied rows."
        ),
        params={
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=False,
        handler=artifact_xlsx,
    ),
    "artifact.pptx": ToolSpec(
        name="artifact.pptx",
        summary=(
            "Render a PPTX summary deck from this run's persisted evidence "
            "only, following the deck contract."
        ),
        params={
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=False,
        handler=artifact_pptx,
    ),
    "artifact.pdf": ToolSpec(
        name="artifact.pdf",
        summary=(
            "Render a PDF evidence pack from this run's persisted evidence "
            "only; no invented facts or citations."
        ),
        params={
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=False,
        handler=artifact_pdf,
    ),
    "artifacts.list": ToolSpec(
        name="artifacts.list",
        summary=(
            "Registered DOCX/XLSX/PPTX/PDF artifacts for this school, newest "
            "first. Metadata only; filenames are not exposed."
        ),
        params={
            "type": "object",
            "properties": {
                "kind": {"type": "string",
                         "enum": ["DOCX", "XLSX", "PPTX", "PDF"]},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=artifacts_list,
    ),
    "artifacts.describe": ToolSpec(
        name="artifacts.describe",
        summary=(
            "One registered artifact's structural metadata: pages/slides/"
            "sheets, hash and availability. It does not deliver the file."
        ),
        params={
            "type": "object",
            "properties": {"artifact_id": {"type": "string"}},
            "required": ["artifact_id"],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=artifacts_describe,
    ),
    "proactive.latest": ToolSpec(
        name="proactive.latest",
        summary=(
            "Latest scheduled proactive scans and task proposals: attendance, "
            "clinic, grading and the end-of-day wrap. Read-only; never "
            "schedules, stages, approves or sends."
        ),
        params={
            "type": "object",
            "properties": {
                "workflow": {"type": "string"},
            },
            "required": [],
        },
        permission="dashboard",
        effect="read",
        idempotent=True,
        handler=proactive_latest,
    ),
    "worklog.summary": ToolSpec(
        name="worklog.summary",
        summary=(
            "What Alan did in a window: runs by status, tool steps, approvals "
            "staged and artifacts registered."
        ),
        params={
            "type": "object",
            "properties": {
                "since": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": [],
        },
        permission="dashboard",
        effect="read",
        idempotent=True,
        handler=worklog_summary,
    ),
    "roi.summary": ToolSpec(
        name="roi.summary",
        summary=(
            "Minutes of recorded manual work returned in a window, by task "
            "unit. Reads the ROI ledger; never estimates or invents a figure."
        ),
        params={
            "type": "object",
            "properties": {
                "since": {"type": "string"},
                "engagement_id": {"type": "string"},
                "service": {"type": "string"},
            },
            "required": [],
        },
        permission="dashboard",
        effect="read",
        idempotent=True,
        handler=roi_summary,
    ),
    "policy.search": ToolSpec(
        name="policy.search",
        summary=(
            "Search the loaded policy pack for real clauses matching a query. "
            "No match returns a grounded zero, never an invented clause."
        ),
        params={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=policy_search,
    ),
    "safeguarding.prevention_plan": ToolSpec(
        name="safeguarding.prevention_plan",
        summary=(
            "Build a read-only substance-misuse prevention and awareness plan "
            "from the loaded safeguarding recognition and reporting clauses. "
            "Local awareness actions are marked as proposals; no policy clause "
            "or count is invented."
        ),
        params={
            "type": "object",
            "properties": {"goal": {"type": "string"}},
            "required": [],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=safeguarding_prevention_plan,
    ),
    "school.context": ToolSpec(
        name="school.context",
        summary=(
            "Read the permission-scoped school orientation map: date, roster, "
            "attendance, clinic, grading, staffing, SEN, approvals and artifacts."
        ),
        params={"type": "object", "properties": {}, "required": []},
        permission="chat",
        effect="read",
        idempotent=True,
        handler=school_context,
    ),
    "school.catalog": ToolSpec(
        name="school.catalog",
        summary=(
            "List governed school data views and their safe fields for a novel "
            "read. A forbidden view is indistinguishable from an unknown view."
        ),
        params={"type": "object", "properties": {}, "required": []},
        permission="chat",
        effect="read",
        idempotent=True,
        handler=school_catalog,
    ),
    "school.query": ToolSpec(
        name="school.query",
        summary=(
            "Run a declarative, tenant-scoped read over allowlisted school "
            "views. Never accepts SQL, tenant predicates or raw PII columns."
        ),
        params={
            "type": "object",
            "properties": {
                "view": {"type": "string"},
                "select": {"type": "array"},
                "filters": {
                    "type": "array",
                    "description": (
                        "Each entry is {\"field\": \"<view field>\", \"op\": "
                        "\"eq|neq|gt|gte|lt|lte|in|between|contains\" (or a "
                        "symbolic form =, !=, >, >=, <, <=), \"value\": ...}. "
                        "Date fields accept ISO dates."),
                },
                "group_by": {"type": "array"},
                "aggregates": {
                    "type": "array",
                    "description": (
                        "Each entry is {\"function\": \"count|sum|avg|min|max\", "
                        "\"field\": \"<view field>\", \"alias\": "
                        "\"<lowercase_name>\"}. count may omit field. "
                        "\"fn\" and \"as\" are accepted aliases."),
                    "items": {
                        "type": "object",
                        "properties": {
                            "function": {
                                "type": "string",
                                "enum": ["count", "sum", "avg", "min", "max"],
                            },
                            "field": {"type": "string"},
                            "alias": {"type": "string"},
                        },
                        "required": ["function"],
                    },
                },
                "order_by": {"type": "array"},
                "limit": {"type": "integer"},
            },
            "required": ["view", "select"],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=school_data_query,
    ),
    "capability.list": ToolSpec(
        name="capability.list",
        summary="List the tools available to this authenticated role.",
        params={"type": "object", "properties": {}, "required": []},
        permission="chat",
        effect="read",
        idempotent=True,
        handler=capability_list,
    ),
    "capability.describe": ToolSpec(
        name="capability.describe",
        summary="Read exact schemas for selected available tools before use.",
        params={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "names": {"type": "array"},
            },
            "required": [],
        },
        permission="chat",
        effect="read",
        idempotent=True,
        handler=capability_describe,
    ),
    "policy.get": ToolSpec(
        name="policy.get",
        summary=(
            "Read one exact loaded policy clause by file:number. A missing pack "
            "or clause is a grounded gap."
        ),
        params={
            "type": "object",
            "properties": {"clause_id": {"type": "string"}},
            "required": ["clause_id"],
        },
        permission="compliance",
        effect="read",
        idempotent=True,
        handler=policy_get,
    ),
}


def catalogue() -> list[dict[str, Any]]:
    """Safe catalogue for the planner prompt and GET /agent/tools."""
    return [
        {
            "name": spec.name,
            "summary": spec.summary,
            "params": spec.params,
            "permission": spec.permission,
            "effect": spec.effect,
        }
        for spec in TOOLS.values()
    ]


def catalogue_for(permissions: frozenset[str]) -> list[dict[str, Any]]:
    return [t for t in catalogue() if t["permission"] in permissions]
