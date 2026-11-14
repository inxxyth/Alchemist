"""ALAN-1 Day 2 extension — deterministic answer blocks.

Pins the closed block contract: a metric is a counted value, a table is the
tool's own counts, a clause is a resolved clause, and a graph block is the
four-hop template.  Nothing is estimated, and a refused run renders no blocks.
"""

from __future__ import annotations

import json

from alan import blocks, evidence

VERSION = evidence.pack_version("default")


def _run(*steps: dict, status: str = "SUCCEEDED") -> dict:
    return {
        "status": status,
        "started_at": "2026-11-13T06:30:00+00:00",
        "ended_at": "2026-11-13T06:30:02+00:00",
        "steps": list(steps),
    }


def test_roster_tool_becomes_one_metric_block() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "roster.query",
        "args": {"grades": [7]},
        "evidence": [{"kind": "roster_count", "grade_level": 7,
                      "student_count": 412}],
    })
    result = blocks.blocks_for_run(run, "default")
    assert len(result) == 1
    block = result[0]
    assert block["kind"] == "metric"
    assert block["label"] == "Grade 7 students"
    assert block["value"] == 412
    assert block["unit"] == "students"
    assert block["source"] == "students"
    assert block["as_of"] == "2026-11-13T06:30:02+00:00"
    assert block["policy_pack_version"] == VERSION


def test_attendance_tool_becomes_a_captioned_table() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "attendance.classify",
        "args": {"grade_level": 7},
        "observation": {
            "students_examined": 40,
            "students_with_absences": 6,
            "by_stage": {"DAY_1_NOTICE": 4, "DAY_3_NOTICE": 2},
        },
        "evidence": [{"kind": "attendance_stage", "student_id": 1,
                      "effective_days": 2.0, "stage": "DAY_1_NOTICE"}],
    })
    result = blocks.blocks_for_run(run, "default")
    tables = [block for block in result if block["kind"] == "table"]
    assert len(tables) == 1
    table = tables[0]
    assert table["columns"] == ["Stage", "Students"]
    assert table["rows"] == [["DAY_1_NOTICE", 4], ["DAY_3_NOTICE", 2]]
    assert table["row_count"] == 40
    assert table["source"] == "attendance_logs"


def test_policy_tool_becomes_a_clause_block() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "policy.lookup",
        "args": {"risk_type": "ATTENDANCE_STAGE_ESCALATION"},
        "evidence": [{
            "kind": "policy_clause",
            "clause_id": "uae_attendance_policy_2025_2026.md:4",
            "clause_number": "4",
            "policy_title": "UAE Attendance Policy",
            "source_file": "uae_attendance_policy_2025_2026.md",
            "risk_type": "ATTENDANCE_STAGE_ESCALATION",
        }],
    })
    result = blocks.blocks_for_run(run, "default")
    clauses = [block for block in result if block["kind"] == "clause"]
    assert len(clauses) == 1
    clause = clauses[0]
    assert clause["clause_id"].endswith(":4")
    assert clause["clause_number"] == "4"
    assert clause["title"] == "UAE Attendance Policy"
    assert clause["risk_type"] == "ATTENDANCE_STAGE_ESCALATION"
    assert clause["policy_pack_version"] == VERSION


def test_graph_tool_becomes_the_four_hop_template() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "graph.evidence_path",
        "args": {"risk_type": "CHRONIC_ATTENDANCE"},
        "observation": {"risk_type": "CHRONIC_ATTENDANCE", "path_count": 3},
        "evidence": [{"kind": "student_risk", "student_id": 9,
                      "verified_path": "Student:9 -> ..."}],
    })
    result = blocks.blocks_for_run(run, "default")
    graphs = [block for block in result if block["kind"] == "graph"]
    assert len(graphs) == 1
    assert graphs[0]["path"] == blocks.GRAPH_PATH_TEMPLATE
    assert graphs[0]["path_count"] == 3
    assert graphs[0]["risk_type"] == "CHRONIC_ATTENDANCE"


def test_a_refused_run_has_no_blocks() -> None:
    run = _run({
        "phase": "ACT", "status": "REFUSED", "tool": "roster.query",
        "evidence": [{"kind": "roster_count", "student_count": 9}],
    }, status="REFUSED")
    assert blocks.blocks_for_run(run, "default") == []


def test_a_missing_count_is_skipped_never_guessed() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "roster.query",
        "args": {}, "evidence": [{"kind": "roster_count", "grade_level": 7}],
    })
    assert blocks.blocks_for_run(run, "default") == []


def test_non_executed_rows_are_ignored() -> None:
    run = _run({
        "phase": "OBSERVE", "status": "EXECUTED", "tool": "roster.query",
        "evidence": [{"kind": "roster_count", "student_count": 5}],
    })
    assert blocks.blocks_for_run(run, "default") == []


def test_identical_blocks_are_deduplicated() -> None:
    step = {
        "phase": "ACT", "status": "EXECUTED", "tool": "policy.lookup",
        "evidence": [{"kind": "policy_clause",
                      "clause_id": "a.md:1", "clause_number": "1"}],
    }
    result = blocks.blocks_for_run(_run(step, dict(step)), "default")
    assert len(result) == 1


def test_blocks_carry_no_student_identifier() -> None:
    run = _run({
        "phase": "ACT", "status": "EXECUTED", "tool": "attendance.classify",
        "observation": {"by_stage": {"DAY_1_NOTICE": 1}},
        "evidence": [{"kind": "attendance_stage", "student_id": 77}],
    })
    payload = json.dumps(blocks.blocks_for_run(run, "default"))
    assert "student_id" not in payload
    assert "77" not in payload
