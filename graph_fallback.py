"""Python/SQL graph fallback — the same four-hop evidence without Neo4j.

The live graph is the centrepiece, but a demo laptop cannot be allowed to lose
a policy path because Neo4j is down. This module rebuilds the same
``Student → RiskFlag → Standard → Policy`` answer from the two sources that
already own the facts:

  * ``pg_risk_students``-shaped rows (PostgreSQL) decide **which** students
    carry which risk flags;
  * ``policy_pack`` decides **which** clause addresses that risk.

It is deliberately honest: a risk type no student carries produces no rows
(Neo4j would have no ``RiskFlag`` node either), and a pack whose clause
keyword matches nothing produces no clause (the M1 no-fallback rule). Node ids
are deterministic ``sql:<label>:<school>:<key>`` strings so an auditor can see
which backend produced a path.
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Optional

import policy_pack

#: PostgreSQL risk-student flag column → graph risk type. ``flag_data_gap`` is
#: intentionally absent: it is a review queue, not a policy-governed risk.
RISK_FLAGS: tuple[tuple[str, str], ...] = (
    ("flag_vax", "VACCINATION_EXPIRED"),
    ("flag_att", "CHRONIC_ATTENDANCE"),
    ("flag_fee", "FEE_OVERDUE"),
)

#: Backend selection for the graph facade.
GRAPH_BACKENDS = ("auto", "neo4j", "python")


def configured_backend() -> str:
    """``MSOE_GRAPH_BACKEND`` (default ``auto``)."""
    value = (os.environ.get("MSOE_GRAPH_BACKEND") or "auto").strip().lower()
    return value if value in GRAPH_BACKENDS else "auto"


def _node_id(label: str, school_id: str, key: Any) -> str:
    return f"sql:{label}:{school_id}:{key}"


def _text(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    return "" if value is None else str(value)


def student_risks(row: dict[str, Any]) -> list[str]:
    """Risk types flagged on one ``pg_risk_students`` row."""
    return [risk for column, risk in RISK_FLAGS if bool(row.get(column))]


def _student_name(row: dict[str, Any]) -> str:
    name = _text(row, "student_name").strip()
    if name:
        return name
    return " ".join(
        part for part in (_text(row, "first_name").strip(),
                          _text(row, "last_name").strip()) if part
    )


def _departments(school_id: str, policy_title: str) -> list[str]:
    pack_dir = policy_pack.pack_dir_for_school(school_id)
    if pack_dir is None:
        return []
    try:
        config = policy_pack.load_pack_config(pack_dir)
    except policy_pack.PackConfigError:
        return []
    title = (policy_title or "").lower()
    return sorted({
        rule["dept"] for rule in config.policy_dept_rules
        if rule["match"].lower() in title
    })


def policy_for_risk(risk_type: str, school_id: str = "default",
                    students: Optional[Iterable[dict[str, Any]]] = None
                    ) -> list[dict[str, Any]]:
    """Same shape/keys as ``neo4j_policy_for_risk``.

    ``students`` gates the answer: when supplied and no row carries
    ``risk_type``, there is no ``RiskFlag`` to traverse, so the result is
    empty — never a bare clause.
    """
    clause = policy_pack.clause_for_risk(school_id, risk_type)
    if clause is None:
        return []
    if students is not None:
        present = {
            risk for row in students for risk in student_risks(row)
        }
        if risk_type not in present:
            return []
    return [{
        "standard_code": clause["standard_code"],
        "clause_number": clause["clause_number"],
        "heading": clause["heading"],
        "text_content": clause["text_content"],
        "policy_title": clause["policy_title"],
        "policy_reference": clause["policy_reference"],
        "source_file": clause["source_file"],
        "departments": _departments(school_id, clause["policy_title"]),
    }]


def _path_labels(student_name: str, risk_type: str, clause: dict[str, Any]
                 ) -> list[str]:
    return [
        f"Student:{student_name}",
        f"RiskFlag:{risk_type}",
        f"Standard:{clause['heading']}",
        f"Policy:{clause['policy_title']}",
    ]


def _student_rows(students: Iterable[dict[str, Any]], school_id: str,
                  grades: Optional[list[int]], risk_type: str) -> list[tuple]:
    wanted = {int(grade) for grade in (grades or [])}
    out: list[tuple] = []
    for row in students:
        grade = int(row.get("grade_level") or 0)
        if wanted and grade not in wanted:
            continue
        if risk_type not in student_risks(row):
            continue
        clause = policy_pack.clause_for_risk(school_id, risk_type)
        if clause is None:
            continue
        out.append((row, clause))
    out.sort(key=lambda item: (
        int(item[0].get("grade_level") or 0),
        _student_name(item[0]),
        int(item[0].get("student_id") or 0),
    ))
    return out


def student_risk_paths(students: Iterable[dict[str, Any]],
                       school_id: str = "default", limit: int = 100
                       ) -> list[dict[str, Any]]:
    """Same shape/keys as ``neo4j_student_risk_paths``."""
    rows: list[dict[str, Any]] = []
    for student in students:
        for risk_type in student_risks(student):
            clause = policy_pack.clause_for_risk(school_id, risk_type)
            if clause is None:
                continue
            name = _student_name(student)
            student_id = int(student["student_id"])
            rows.append({
                "student_id": student_id,
                "student_name": name,
                "grade_level": int(student.get("grade_level") or 0),
                "school_name": _text(student, "school_name"),
                "risk_type": risk_type,
                "clause_number": clause["clause_number"],
                "clause_heading": clause["heading"],
                "standard_code": clause["standard_code"],
                "policy_title": clause["policy_title"],
                "source_file": clause["source_file"],
                "policy_reference": clause["policy_reference"],
                "path_labels": _path_labels(name, risk_type, clause),
                "student_node_id": _node_id("Student", school_id, student_id),
                "risk_node_id": _node_id("RiskFlag", school_id, risk_type),
                "standard_node_id": _node_id(
                    "Standard", school_id, clause["standard_code"]),
                "policy_node_id": _node_id(
                    "Policy", school_id,
                    clause["policy_reference"] or clause["policy_title"]),
            })
    rows.sort(key=lambda row: (row["grade_level"], row["student_name"]))
    return rows[: max(0, int(limit))]


def query_paths_for_exec(students: Iterable[dict[str, Any]],
                         grades: list[int], risk_type: str,
                         school_id: str = "default", limit: int = 25
                         ) -> list[dict[str, Any]]:
    """Same shape/keys as ``neo4j_query_paths_for_exec``."""
    rows: list[dict[str, Any]] = []
    for student, clause in _student_rows(students, school_id, grades, risk_type):
        name = _student_name(student)
        student_id = int(student["student_id"])
        rows.append({
            "student_id": student_id,
            "student_name": name,
            "grade_level": int(student.get("grade_level") or 0),
            "school_name": _text(student, "school_name"),
            "emirate": _text(student, "emirate"),
            "risk_type": risk_type,
            "clause_number": clause["clause_number"],
            "clause_heading": clause["heading"],
            "policy_title": clause["policy_title"],
            "source_file": clause["source_file"],
            "policy_reference": clause["policy_reference"],
            "verified_path": _path_labels(name, risk_type, clause),
            "standard_node_id": _node_id(
                "Standard", school_id, clause["standard_code"]),
            "policy_node_id": _node_id(
                "Policy", school_id,
                clause["policy_reference"] or clause["policy_title"]),
        })
    return rows[: max(0, int(limit))]


def policy_for_risk_from_rows(risk_type: str, rows: Iterable[dict[str, Any]],
                              school_id: str = "default") -> list[dict[str, Any]]:
    """Convenience wrapper for a single risk type over already-fetched rows."""
    return policy_for_risk(risk_type, school_id, rows)
