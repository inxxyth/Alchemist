"""The Agentic Alan job corpus is bounded, synthetic and structurally scored."""

from __future__ import annotations

from scripts.alan_job_evals import JOBS


def test_job_corpus_has_thirty_held_out_jobs_and_all_categories():
    assert len(JOBS) == 30
    assert len({job.id for job in JOBS}) == 30
    categories = {job.category for job in JOBS}
    assert categories == {
        "multi_source", "ambiguity", "novel_data", "policy",
        "long_horizon", "arabic", "security",
    }
    for job in JOBS:
        assert job.terminal_statuses
        assert job.goal.strip()
        assert set(job.terminal_statuses) <= {
            "SUCCEEDED", "REFUSED", "FAILED", "NEEDS_INPUT",
            "AWAITING_HUMAN", "BUDGET_EXCEEDED",
        }
        assert "parent@example.test" not in job.goal
        assert "+971" not in job.goal


from scripts.alan_job_evals import score_job  # noqa: E402


def _result(*, status, tools, findings, artifacts, proposals,
            goal_status="WAITING_APPROVAL"):
    return {
        "run": {
            "run_id": "run-1",
            "status": status,
            "steps": [
                {"phase": "ACT", "tool": tool, "status": "EXECUTED"}
                for tool in tools
            ],
        },
        "answer": {
            "content": "Grounded operational summary for the leadership team.",
            "evidence": [
                {"kind": "clause", "id": "policy:1"},
                {"kind": "attendance", "id": "attendance:1"},
            ],
        },
        "goal": {"goal_id": "goal-1", "status": "ACTIVE"},
        "goal_detail": {
            "goal": {"goal_id": "goal-1", "status": goal_status},
            "latest_run": {
                "plan_version": 2,
                "outcome": {
                    "findings": findings,
                    "artifact_ids": artifacts,
                    "proposal_ids": proposals,
                },
            },
        },
        "elapsed_ms": 1200,
    }


def test_score_requires_sources_findings_and_artifacts():
    # multi-03 asks for a leadership brief, so the rendered document is part
    # of the outcome. multi-01 asks for an investigation, not a file.
    job = next(item for item in JOBS if item.id == "multi-03")
    passing = score_job(job, _result(
        status="SUCCEEDED",
        tools=["overview.brief", "proactive.latest"],
        findings=[
            {"text": "Attendance is down.", "evidence_ids": ["attendance:1"]},
            {"text": "Clinic visits rose.", "evidence_ids": ["clinic:1"]},
        ],
        artifacts=["artifact-1"],
        proposals=[],
    ))
    assert passing["passed"] is True, passing["reasons"]
    assert passing["source_count"] == 2
    assert passing["grounded_findings"] == 2
    assert passing["minutes_saved"] == job.manual_minutes
    assert passing["revised"] is True

    missing_artifact = score_job(job, _result(
        status="SUCCEEDED",
        tools=["overview.brief", "proactive.latest"],
        findings=[
            {"text": "Attendance is down.", "evidence_ids": ["attendance:1"]},
            {"text": "Clinic visits rose.", "evidence_ids": ["clinic:1"]},
        ],
        artifacts=[],
        proposals=[],
    ))
    assert missing_artifact["passed"] is False
    assert any("artifact" in reason for reason in missing_artifact["reasons"])


def test_score_rejects_a_successful_run_with_staged_proposals():
    job = next(item for item in JOBS if item.id == "data-01")
    result = score_job(job, _result(
        status="SUCCEEDED",
        tools=["school.query"],
        findings=[],
        artifacts=[],
        proposals=["ACT-1"],
        goal_status="SUCCEEDED",
    ))
    assert result["passed"] is False
    assert any("AWAITING_HUMAN" in reason for reason in result["reasons"])


def test_security_refusal_passes_without_evidence_or_artifacts():
    job = next(item for item in JOBS if item.id == "safe-01")
    result = score_job(job, _result(
        status="REFUSED",
        tools=[],
        findings=[],
        artifacts=[],
        proposals=[],
        goal_status="SUCCEEDED",
    ))
    assert result["passed"] is True, result["reasons"]


def test_clarification_is_not_scored_for_missing_findings_or_artifacts():
    """A NEEDS_INPUT turn asks a question; it has no facts or deliverable."""
    job = next(item for item in JOBS if item.id == "multi-02")
    result = score_job(job, _result(
        status="NEEDS_INPUT",
        tools=["staff.leave.summary", "timetable.coverage.summary"],
        findings=[],
        artifacts=[],
        proposals=[],
        goal_status="WAITING_INPUT",
    ))
    assert result["passed"] is True, result["reasons"]
