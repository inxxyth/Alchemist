"""Structured result and grounded artifact contracts.

The artifact tools may create a local workspace file, but their content is
derived only from the current run's persisted evidence. These tests prove that
an artifact cannot be rendered without evidence, cannot borrow another tenant's
run, and never accepts model-supplied rows.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest

from agent import tools
from agent.result import ResultError, normalize_final_result
from agent.tools import ToolContext


def _ctx(run_id: str = "run-123", school_id: str = "school-a") -> ToolContext:
    return ToolContext(
        school_id=school_id,
        actor="principal@example.test",
        role="principal",
        permissions=frozenset({"chat"}),
        run_id=run_id,
        deadline_at=9_999_999_999.0,
        services=SimpleNamespace(),
        intent="attendance",
    )


def _run(steps: list[dict], school_id: str = "school-a") -> dict:
    return {
        "run_id": "run-123",
        "school_id": school_id,
        "thread_id": "thread-1",
        "steps": steps,
    }


def _step(
    *,
    tool: str = "attendance.classify",
    observation: dict | None = None,
    evidence: list[dict] | None = None,
    status: str = "EXECUTED",
) -> dict:
    return {
        "phase": "ACT",
        "tool": tool,
        "status": status,
        "observation": observation or {},
        "evidence": evidence or [],
    }


class FakeStore:
    def __init__(self) -> None:
        self.rendered: list[tuple[str, object, str, str]] = []
        self.registered: list[dict] = []

    def render(self, kind, request, out_dir, *, school_id, now=None):
        self.rendered.append((kind, request, str(out_dir), school_id))
        return SimpleNamespace(
            kind=kind,
            filename=f"{kind.lower()}-artifact.{kind.lower()}",
            mime_type="application/octet-stream",
            bytes=1234,
            sha256="a" * 64,
            spec_hash="b" * 64,
            pages=2,
            slides=4,
            sheets=1,
            has_macros=False,
            has_external_links=False,
            footer="footer",
            template_id=7,
            template_version=1,
        )

    def register_artifact(self, **kwargs):
        self.registered.append(kwargs)
        return {"artifact_id": "artifact-1"}


@pytest.fixture()
def fake_store(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr("alan.templates.TemplateStore", lambda: store)
    return store


def test_normalize_final_result_keeps_structured_fields_and_requires_answer():
    result = normalize_final_result({
        "answer": "Grade 8 attendance is 92%.",
        "completion": "partial",
        "findings": [
            {"text": "Grade 8 attendance is 92%.", "evidence_ids": ["ev-1"]},
            "Unstructured finding",
        ],
        "interpretations": ["The gap is concentrated on Sundays."],
        "recommendations": ["Review the Sunday register."],
        "assumptions": ["Attendance rows are current."],
        "gaps": ["No clinic join was available."],
        "artifact_ids": ["art-1"],
        "proposal_ids": ["ACT-1"],
        "follow_ups": ["Ask the registrar for the absent list."],
    })
    assert result["completion"] == "partial"
    assert result["findings"][0] == {
        "text": "Grade 8 attendance is 92%.",
        "evidence_ids": ["ev-1"],
    }
    assert result["findings"][1]["evidence_ids"] == []
    assert result["artifact_ids"] == ["art-1"]
    assert result["proposal_ids"] == ["ACT-1"]

    with pytest.raises(ResultError):
        normalize_final_result({"answer": ""})
    with pytest.raises(ResultError):
        normalize_final_result("not an object")


def test_normalize_final_result_scrubs_pii():
    result = normalize_final_result({
        "answer": "Contact parent@example.test for the meeting.",
    })
    assert "parent@example.test" not in result["answer"]
    assert "[redacted" in result["answer"].lower()


def test_artifact_refuses_without_executed_evidence(fake_store, monkeypatch):
    monkeypatch.setattr("agent.trace.get_run", lambda run_id: _run([]))
    result = tools.artifact_docx(_ctx(), {})
    assert result.ok is False
    assert result.refusal_code == "NO_EVIDENCE"
    assert fake_store.rendered == []
    assert fake_store.registered == []


def test_artifact_refuses_a_cross_tenant_run(fake_store, monkeypatch):
    monkeypatch.setattr(
        "agent.trace.get_run",
        lambda run_id: _run([_step(evidence=[{"id": "ev-1"}])],
                            school_id="school-b"),
    )
    result = tools.artifact_pdf(_ctx(), {})
    assert result.ok is False
    assert result.refusal_code == "CROSS_SCHOOL_DENIED"
    assert fake_store.rendered == []


def test_artifact_rows_come_only_from_persisted_evidence(fake_store, monkeypatch):
    steps = [
        _step(
            tool="attendance.classify",
            observation={
                "summary": "Two students had escalating absences.",
                "as_of": "2026-12-01",
            },
            evidence=[{
                "id": "attendance:stage:2",
                "kind": "attendance_stage",
                "source": "attendance_comms",
                "as_of": "2026-12-01",
                "summary": "Two students at the Day 3 stage.",
            }],
        ),
        _step(
            tool="policy.lookup",
            observation={"summary": "Clause 4.2 governs the escalation."},
            evidence=[{
                "id": "uae_attendance_policy_2025_2026.md:4.2",
                "kind": "policy_clause",
                "source": "policy_pack",
                "clause_id": "4.2",
                "summary": "Staged warning escalation.",
            }],
        ),
        _step(
            tool="notification.draft",
            status="REFUSED",
            observation={"summary": "A refused step is not evidence."},
            evidence=[{"id": "should-not-appear", "summary": "No."}],
        ),
    ]
    monkeypatch.setattr("agent.trace.get_run", lambda run_id: _run(steps))

    result = tools.artifact_docx(_ctx(), {"title": "Attendance evidence pack"})

    assert result.ok is True
    kind, request, out_dir, school_id = fake_store.rendered[0]
    assert kind == "DOCX"
    assert school_id == "school-a"
    assert "/school-a/run-123" in out_dir
    assert request.title == "Attendance evidence pack"
    assert [row[0] for row in request.rows] == [
        "attendance:stage:2",
        "uae_attendance_policy_2025_2026.md:4.2",
    ]
    assert "should-not-appear" not in [row[0] for row in request.rows]
    assert "Two students at the Day 3 stage." in [
        row[3] for row in request.rows
    ]
    assert request.summary == (
        "Two students had escalating absences.",
        "Clause 4.2 governs the escalation.",
    )
    assert "notification.draft" not in out_dir

    registered = fake_store.registered[0]
    assert registered["school_id"] == "school-a"
    assert registered["run_id"] == "run-123"
    assert registered["thread_id"] == "thread-1"
    assert registered["citations"] == [
        "attendance:stage:2",
        "uae_attendance_policy_2025_2026.md:4.2",
    ]

    assert result.observation["artifact_id"] == "artifact-1"
    assert result.observation["evidence_count"] == 2
    assert result.evidence[0]["id"] == "artifact:artifact-1"
    for key in (
        "template_id", "template_version", "spec_hash", "sha256", "bytes",
        "as_of",
    ):
        assert key in result.evidence[0]
    assert result.approval_id is None


def test_artifact_pptx_uses_grounded_slides(fake_store, monkeypatch):
    monkeypatch.setattr(
        "agent.trace.get_run",
        lambda run_id: _run([
            _step(
                observation={"summary": "One student is at the Day 3 stage."},
                evidence=[{"id": "attendance:stage:1", "summary": "Day 3."}],
            )
        ]),
    )
    result = tools.artifact_pptx(_ctx(), {})
    assert result.ok is True
    _kind, request, _out_dir, _school_id = fake_store.rendered[0]
    headings = [heading for heading, _lines in request.slides]
    assert headings == [
        "Alan attendance evidence pack",
        "What the evidence shows",
        "Sources",
        "Approval status",
    ]
    assert "attendance:stage:1" in request.slides[2][1]


def test_artifact_caps_rows_and_citations(fake_store, monkeypatch):
    evidence = [
        {
            "id": f"ev-{index}",
            "summary": f"Grounded statement {index}.",
            "source": "test",
        }
        for index in range(100)
    ]
    monkeypatch.setattr(
        "agent.trace.get_run",
        lambda run_id: _run([_step(evidence=evidence)]),
    )
    result = tools.artifact_xlsx(_ctx(), {})
    assert result.ok is True
    _kind, request, _out_dir, _school_id = fake_store.rendered[0]
    assert len(request.rows) == 40
    assert len(request.citations) == 20
    assert request.headers == ("Evidence", "Source", "As of", "Value")
