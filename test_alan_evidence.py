"""ALAN-1 Day 2 — the evidence contract.

Pure tests: no database, no network, no model.  They pin the shape every
assistant answer must satisfy — a pill per cited row, the loaded pack version,
and a typed refusal when there is nothing to cite.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import policy_pack
from alan import evidence

PACK = Path(__file__).resolve().parent / "policy_vault"


# ---------------------------------------------------------------------------
# Pack version
# ---------------------------------------------------------------------------

def test_pack_version_is_derived_from_the_loaded_pack() -> None:
    version = evidence.pack_version("default")
    assert version is not None
    assert version.startswith("sha256:")
    assert len(version) == len("sha256:") + 64
    # Stable within one process.
    assert evidence.pack_version("default") == version


def test_pack_version_is_none_without_a_pack() -> None:
    assert evidence.pack_version("school_without_a_pack") is None


def test_pack_version_changes_when_a_clause_changes(tmp_path) -> None:
    pack_dir = tmp_path / "pack"
    shutil.copytree(PACK, pack_dir)
    school = "pytest_evidence_pack"
    policy_pack.register_school_pack(school, pack_dir)
    try:
        before = evidence.pack_version(school)
        assert before is not None
        target = pack_dir / "uae_attendance_policy_2025_2026.md"
        target.write_text(
            target.read_text(encoding="utf-8") + "\n\nA new reviewed sentence.\n",
            encoding="utf-8",
        )
        after = evidence.pack_version(school)
        assert after is not None
        assert after != before, "the version must move when the bytes move"
    finally:
        policy_pack.clear_school_pack_registry()


# ---------------------------------------------------------------------------
# Pills
# ---------------------------------------------------------------------------

VERSION = evidence.pack_version("default")


def test_roster_pill_carries_source_count_hash_and_pack_version() -> None:
    pill = evidence.pill_from_evidence(
        {"kind": "roster_count", "grade_level": 7, "student_count": 412,
         "source": "postgres.students"},
        as_of="2026-11-13T06:30:00+00:00",
        qhash="abc123def456",
        version=VERSION,
    )
    assert pill is not None
    assert pill["kind"] == "roster"
    assert pill["source"] == "students"
    assert pill["row_count"] == 412
    assert pill["grade_level"] == 7
    assert pill["as_of"] == "2026-11-13T06:30:00+00:00"
    assert pill["query_hash"] == "abc123def456"
    assert pill["policy_pack_version"] == VERSION
    assert "clause_id" not in pill, "a headcount has no governing clause"


def test_policy_pill_carries_the_clause_and_the_pack_version() -> None:
    pill = evidence.pill_from_evidence(
        {"kind": "policy_clause",
         "clause_id": "uae_attendance_policy_2025_2026.md:4",
         "clause_number": "4",
         "policy_title": "UAE Attendance Policy",
         "source_file": "uae_attendance_policy_2025_2026.md"},
        as_of="2026-11-13T06:30:00+00:00",
        qhash="q",
        version=VERSION,
    )
    assert pill is not None
    assert pill["clause_id"] == "uae_attendance_policy_2025_2026.md:4"
    assert pill["clause_number"] == "4"
    assert pill["policy_pack_version"] == VERSION


def test_graph_pill_carries_the_four_hop_path() -> None:
    pill = evidence.pill_from_evidence(
        {"kind": "student_risk", "student_id": 12, "grade_level": 9,
         "risk_type": "CHRONIC_ATTENDANCE",
         "clause_number": "4", "source_file": "attendance.md",
         "verified_path": "Student:12 -> RiskFlag:CHRONIC_ATTENDANCE -> ..."},
        as_of="2026-11-13T06:30:00+00:00",
        qhash="q",
        version=VERSION,
    )
    assert pill is not None
    assert pill["graph_path"] == "Student→RiskFlag→Standard→Policy"
    assert pill["clause_id"] == "attendance.md:4"


def test_a_row_without_its_count_is_skipped_never_guessed() -> None:
    assert evidence.pill_from_evidence(
        {"kind": "roster_count", "grade_level": 7},
        as_of="x", qhash="q", version=VERSION,
    ) is None
    assert evidence.pill_from_evidence(
        {"kind": "policy_clause", "clause_number": "4"},
        as_of="x", qhash="q", version=VERSION,
    ) is None


def test_pills_are_deduplicated_across_trace_phases() -> None:
    run = {
        "status": "SUCCEEDED",
        "ended_at": "2026-11-13T06:30:00+00:00",
        "steps": [
            {"phase": "ACT", "status": "EXECUTED", "tool": "roster.query",
             "args": {"grades": [7]}, "args_digest": "d1",
             "evidence": [{"kind": "roster_count", "grade_level": 7,
                            "student_count": 3}]},
            {"phase": "OBSERVE", "status": "EXECUTED", "tool": "roster.query",
             "args": {"grades": [7]}, "args_digest": "d1",
             "evidence": [{"kind": "roster_count", "grade_level": 7,
                            "student_count": 3}]},
            {"phase": "VERIFY", "status": "EXECUTED", "tool": "roster.query",
             "args": {"grades": [7]}, "args_digest": "d1",
             "evidence": [{"kind": "roster_count", "grade_level": 7,
                            "student_count": 3}]},
        ],
    }
    pills = evidence.pills_for_run(run, "default")
    assert len(pills) == 1
    assert pills[0]["row_count"] == 3


def test_refused_tool_rows_never_become_pills() -> None:
    run = {
        "status": "REFUSED",
        "steps": [{
            "phase": "ACT", "status": "REFUSED", "tool": "roster.query",
            "args": {}, "evidence": [{"kind": "roster_count",
                                       "student_count": 9}],
        }],
    }
    assert evidence.pills_for_run(run, "default") == []


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

def test_refusal_is_typed_and_carries_the_pack_version() -> None:
    pill = evidence.refusal_pill("NO_EVIDENCE", "No active students matched",
                                 "default")
    assert pill["kind"] == "refusal"
    assert pill["code"] == "NO_EVIDENCE"
    assert "No active students matched" in pill["reason"]
    assert pill["policy_pack_version"] == VERSION


def test_refusal_text_is_pii_scrubbed() -> None:
    pill = evidence.refusal_pill(
        "NO_EVIDENCE", "Contact parent@example.com or +971 50 123 4567",
        "default")
    assert "parent@example.com" not in pill["reason"]
    assert "+971 50 123 4567" not in pill["reason"]


def test_a_success_without_pills_becomes_a_refusal() -> None:
    pills = evidence.evidence_for_run(
        {"status": "SUCCEEDED", "ended_at": "2026-11-13T06:30:00+00:00",
         "steps": []},
        "default",
    )
    assert len(pills) == 1
    assert pills[0]["kind"] == "refusal"
    assert pills[0]["code"] == "NO_EVIDENCE"


def test_every_terminal_status_has_an_evidence_shape() -> None:
    refused = evidence.evidence_for_run(
        {"status": "REFUSED", "refusal_code": "NO_EVIDENCE",
         "refusal_reason": "No clause"}, "default")
    assert refused[0]["code"] == "NO_EVIDENCE"

    cancelled = evidence.evidence_for_run(
        {"status": "CANCELLED", "outcome": {"reason": "Stopped by the user"}},
        "default")
    assert cancelled[0]["kind"] == "cancelled"

    waiting = evidence.evidence_for_run({"status": "AWAITING_HUMAN"}, "default")
    assert waiting[0]["kind"] == "approval"
    assert waiting[0]["code"] == "AWAITING_APPROVAL"

    failed = evidence.evidence_for_run(
        {"status": "FAILED", "refusal_reason": "worker died"}, "default")
    assert failed[0]["kind"] == "refusal"


def test_query_hash_is_stable_and_argument_sensitive() -> None:
    a = evidence.query_hash("roster.query", {"grades": [7]})
    b = evidence.query_hash("roster.query", {"grades": [7]})
    c = evidence.query_hash("roster.query", {"grades": [8]})
    assert a == b
    assert a != c
    assert len(a) == 12


def test_refusal_pill_is_a_three_part_human_answer() -> None:
    pill = evidence.refusal_pill(
        "NO_EVIDENCE",
        "No admissible evidence source for this goal; refusing before "
        "running an unrelated tool.",
        "default",
        intent="clinic",
    )
    assert pill["title"] == "I couldn't confirm that from the school data"
    assert "clinic records" in pill["reason"]
    assert pill["try_next"], "a refusal must offer at least one next step"
    visible = " ".join(
        [pill["title"], pill["reason"], *pill["try_next"]])
    assert "NO_EVIDENCE" not in visible
    assert "admissible evidence source" not in visible
    # The machine detail stays available for support and the audit, but not
    # as the answer a principal reads.
    assert "admissible evidence source" in pill["detail"]


def test_send_refusal_explains_the_approval_gate() -> None:
    from agent.refusal_text import explain_refusal

    explanation = explain_refusal("SEND_REQUIRES_APPROVAL")
    assert "named human approval" in explanation.reason
    assert explanation.try_next
    assert "SEND_REQUIRES_APPROVAL" not in explanation.title
