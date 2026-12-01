"""Deterministic answer blocks for the chat transcript (Day 2 extension).

Alan's answers are data, not prose.  A *block* is a closed, typed
presentation of one fact that is already in the run trace:

* ``metric`` — one counted value with its label and unit;
* ``table``  — a small, captioned table of counts;
* ``clause`` — a resolved policy clause (id, number, title);
* ``graph``  — the four-hop evidence path template and how many paths matched.

Blocks are built only from ``SUCCEEDED`` runs and only from values the tools
returned.  A missing count produces no block; nothing is estimated.  The UI
chooses the layout from the block kind, never from a model.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from . import evidence

BLOCK_KINDS: frozenset[str] = frozenset({"metric", "table", "clause", "graph"})
MAX_BLOCKS = 8

GRAPH_PATH_TEMPLATE = "Student→RiskFlag→Standard→Policy"


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _base(kind: str, *, source: str, as_of: str,
          version: Optional[str]) -> dict[str, Any]:
    block: dict[str, Any] = {"kind": kind, "source": source, "as_of": as_of}
    if version:
        block["policy_pack_version"] = version
    return block


def _blocks_for_step(step: Mapping[str, Any], *, as_of: str,
                     version: Optional[str]) -> list[dict[str, Any]]:
    tool = str(step.get("tool") or "")
    observation = step.get("observation") or {}
    items = step.get("evidence") or []
    blocks: list[dict[str, Any]] = []

    for item in items:
        if not isinstance(item, Mapping):
            continue
        if item.get("kind") == "roster_count":
            count = _int(item.get("student_count"))
            if count is None:
                continue
            grade = _int(item.get("grade_level"))
            blocks.append({
                **_base("metric", source="students", as_of=as_of,
                        version=version),
                "label": (f"Grade {grade} students" if grade is not None
                          else "Active students"),
                "value": count,
                "unit": "students",
            })
        elif item.get("kind") == "clinic_visits":
            count = _int(item.get("student_count"))
            if count is not None:
                blocks.append({
                    **_base("metric", source="clinic_episodes", as_of=as_of,
                            version=version),
                    "label": "Clinic visitors",
                    "value": count,
                    "unit": "students",
                })
        elif item.get("kind") == "staff_leave":
            count = _int(item.get("staff_count"))
            if count is not None:
                blocks.append({
                    **_base("metric", source="leave_requests", as_of=as_of,
                            version=version),
                    "label": "Teachers on leave",
                    "value": count,
                    "unit": "teachers",
                })
        elif item.get("kind") == "policy_clause":
            clause_id = str(item.get("clause_id") or "").strip()
            if not clause_id:
                continue
            block = _base("clause", source=str(item.get("source_file")
                                               or "policy_pack"),
                          as_of=as_of, version=version)
            block.update({
                "clause_id": clause_id,
                "clause_number": item.get("clause_number"),
                "title": item.get("policy_title"),
            })
            for key in ("heading", "title_ar", "heading_ar"):
                if item.get(key) not in (None, ""):
                    block[key] = item[key]
            if item.get("risk_type"):
                block["risk_type"] = item["risk_type"]
            blocks.append(block)

    if tool == "attendance.classify":
        by_stage = observation.get("by_stage") or {}
        if isinstance(by_stage, Mapping) and by_stage:
            rows = [
                [str(stage), int(count)]
                for stage, count in sorted(by_stage.items())
                if _int(count) is not None
            ]
            if rows:
                examined = _int(observation.get("students_examined"))
                block = _base("table", source="attendance_logs", as_of=as_of,
                              version=version)
                block.update({
                    "title": "Attendance by escalation stage",
                    "columns": ["Stage", "Students"],
                    "rows": rows,
                })
                if examined is not None:
                    block["row_count"] = examined
                blocks.append(block)

    if tool == "graph.evidence_path":
        path_count = _int(observation.get("path_count"))
        risk_type = observation.get("risk_type")
        if path_count is not None and risk_type:
            block = _base("graph", source="graph", as_of=as_of,
                          version=version)
            block.update({
                "path": GRAPH_PATH_TEMPLATE,
                "path_count": path_count,
                "risk_type": str(risk_type),
            })
            blocks.append(block)

    return blocks


def _dedupe_key(block: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        block.get("kind"), block.get("label"), block.get("title"),
        block.get("clause_id"), block.get("risk_type"), block.get("value"),
        block.get("row_count"),
    )


def blocks_for_run(run: Mapping[str, Any],
                   school_id: str | None) -> list[dict[str, Any]]:
    """The blocks persisted on one assistant message.  Refusals get none."""
    if str(run.get("status") or "") != "SUCCEEDED":
        return []
    as_of = (evidence.as_iso(run.get("ended_at"))
             or evidence.as_iso(run.get("started_at"))
             or evidence.as_iso(evidence.utc_now()))
    version = evidence.pack_version(school_id)

    blocks: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for step in run.get("steps") or []:
        # A synthesis step carries the combined evidence of parallel
        # specialists, so its metrics/blocks are as real as a direct ACT row.
        if step.get("phase") not in {"ACT", "SYNTHESIS"}:
            continue
        if step.get("status") != "EXECUTED":
            continue
        for block in _blocks_for_step(step, as_of=as_of, version=version):
            key = _dedupe_key(block)
            if key in seen:
                continue
            seen.add(key)
            blocks.append(block)
            if len(blocks) >= MAX_BLOCKS:
                return blocks
    return blocks


__all__ = ["BLOCK_KINDS", "GRAPH_PATH_TEMPLATE", "MAX_BLOCKS", "blocks_for_run"]
