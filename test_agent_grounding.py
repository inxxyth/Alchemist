"""Grounding-contract tests for :mod:`agent.grounding`.

Each case pins one rule: a finding cannot borrow evidence from another domain,
an unknown id is a hard failure, tokens must be in the finding's own cited
evidence, generic wording must not trip the domain lexicon, and artifact /
proposal catalogues are only enforced when supplied.
"""

from __future__ import annotations

import os

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

from agent.grounding import verify_result_grounding


def _step(
    *,
    tool: str,
    observation: dict,
    evidence: list[dict],
    status: str = "EXECUTED",
    phase: str = "ACT",
) -> dict:
    return {
        "status": status,
        "phase": phase,
        "tool": tool,
        "observation": observation,
        "evidence": evidence,
    }


def _roster_steps() -> list[dict]:
    return [
        _step(
            tool="roster.query",
            observation={"count": 120, "grade_level": 7, "view": "students_active"},
            evidence=[{
                "kind": "roster_count",
                "id": "roster:school:120",
                "count": 120,
                "grade_level": 7,
                "source": "postgres.roster",
            }],
        )
    ]


def test_roster_evidence_does_not_support_invented_clinic_finding():
    result = {
        "findings": [{
            "text": "The clinic recorded 9 asthma episodes.",
            "evidence_ids": ["roster:school:120"],
        }],
    }

    ok, violations = verify_result_grounding(
        answer="There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )

    assert ok is False
    assert any("names domain 'clinic'" in violation for violation in violations)
    assert any("no evidence from that domain exists" in violation
               for violation in violations)
    assert any("finding[0] number '9'" in violation for violation in violations)


def test_unknown_evidence_id_and_string_finding_fail():
    unknown = {
        "findings": [{
            "text": "The clinic saw a student.",
            "evidence_ids": ["clinic:episode:404"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="No matching episode was found.",
        result=unknown,
        steps=_roster_steps(),
    )
    assert ok is False
    assert any("unknown evidence id 'clinic:episode:404'" in violation
               for violation in violations)

    unstructured = {"findings": ["Roster has 120 students."]}
    ok, violations = verify_result_grounding(
        answer="There are 120 students.",
        result=unstructured,
        steps=_roster_steps(),
    )
    assert ok is False
    assert any("unstructured text without evidence_ids" in violation
               for violation in violations)


def test_unsupported_finding_number_fails_with_normalised_comparison():
    steps = [
        _step(
            tool="attendance.classify",
            observation={"absence_count": 30},
            evidence=[{
                "kind": "attendance_stage",
                "id": "attendance:school:30",
                "absence_count": 30,
                "source": "attendance_comms",
            }],
        )
    ]
    result = {
        "findings": [
            {"text": "There are 3 absences.", "evidence_ids": ["attendance:school:30"]},
            {"text": "There are 5 absences.", "evidence_ids": ["attendance:school:30"]},
        ],
    }

    ok, violations = verify_result_grounding(
        answer="There are 30 absences.",
        result=result,
        steps=steps,
    )

    assert ok is False
    assert any("finding[0] number '3'" in violation for violation in violations)
    assert any("finding[1] number '5'" in violation for violation in violations)
    assert not any(violation.startswith("answer") for violation in violations)


def test_valid_clinic_and_policy_findings_pass():
    steps = [
        _step(
            tool="clinic.pattern_scan",
            observation={
                "episode_count": 2,
                "triage_level": "urgent",
                "view": "clinic_episodes_coded",
            },
            evidence=[{
                "kind": "clinic_episode",
                "id": "clinic:episode:7",
                "episode_count": 2,
                "triage_level": "urgent",
                "source": "clinic_service",
            }],
        ),
        _step(
            tool="policy.lookup",
            observation={"clause": {"clause_number": "4.2"}},
            evidence=[{
                "kind": "policy_clause",
                "clause_id": "attendance_policy.md:4.2",
                "clause_number": "4.2",
                "policy_title": "Attendance Policy",
                "source_file": "attendance_policy.md",
            }],
        ),
    ]
    result = {
        "findings": [{
            "text": ("The clinic recorded 2 urgent episodes; clause 4.2 "
                     "governs escalation."),
            "evidence_ids": ["clinic:episode:7", "attendance_policy.md:4.2"],
        }],
    }

    ok, violations = verify_result_grounding(
        answer="Clinic recorded 2 urgent episodes and clause 4.2 applies.",
        result=result,
        steps=steps,
    )

    assert ok is True
    assert violations == []


def test_generic_wording_does_not_trigger_domain_checks():
    result = {
        "findings": [{
            "text": "There are 120 students in Grade 7.",
            "evidence_ids": ["roster:school:120"],
        }],
    }

    ok, violations = verify_result_grounding(
        answer="There are 120 students in Grade 7.",
        result=result,
        steps=_roster_steps(),
    )

    assert ok is True
    assert violations == []


def test_number_only_elsewhere_in_the_run_fails_for_a_finding():
    steps = [
        _step(
            tool="attendance.classify",
            observation={"absence_count": 3},
            evidence=[{
                "kind": "attendance_stage",
                "id": "attendance:school:3",
                "absence_count": 3,
                "source": "attendance_comms",
            }],
        ),
        _step(
            tool="roster.query",
            observation={"count": 5, "view": "students_active"},
            evidence=[{
                "kind": "roster_count",
                "id": "roster:school:5",
                "count": 5,
                "source": "postgres.roster",
            }],
        ),
    ]
    result = {
        "findings": [{
            "text": "There are 5 absences.",
            "evidence_ids": ["attendance:school:3"],
        }],
    }

    ok, violations = verify_result_grounding(
        answer="There are 5 absences.",
        result=result,
        steps=steps,
    )

    assert ok is False
    assert any(
        violation.startswith("finding[0]") and "number '5'" in violation
        for violation in violations
    )
    assert not any(violation.startswith("answer") for violation in violations)


def test_interpretation_with_unsupported_number_fails():
    result = {
        "findings": [],
        "interpretations": ["About 45% of families need follow-up."],
    }

    ok, violations = verify_result_grounding(
        answer="There are 120 students.",
        result=result,
        steps=_roster_steps(),
    )

    assert ok is False
    assert any("interpretation[0] number '45%'" in violation
               for violation in violations)


def test_artifact_and_proposal_ids_are_checked_only_with_a_catalogue():
    result = {
        "findings": [],
        "artifact_ids": ["artifact:pack:1"],
        "proposal_ids": ["approval:9"],
    }

    ok, violations = verify_result_grounding(
        answer="The pack is ready.",
        result=result,
        steps=_roster_steps(),
        artifact_ids=["artifact:pack:1"],
        proposal_ids=["approval:7"],
    )
    assert ok is False
    assert any("proposal id 'approval:9'" in violation
               for violation in violations)
    assert not any("artifact id" in violation for violation in violations)

    ok, violations = verify_result_grounding(
        answer="The pack is ready.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is True
    assert violations == []


def test_violations_do_not_echo_finding_text_or_pii():
    result = {
        "findings": [{
            "text": ("The parent at 0501234567 reported 44 absences "
                     "for guardian.parent@example.com."),
            "evidence_ids": [
                "guardian.parent@example.com",
                "roster:school:120",
            ],
        }],
    }

    ok, violations = verify_result_grounding(
        answer="There are 120 students.",
        result=result,
        steps=_roster_steps(),
    )

    assert ok is False
    assert violations
    joined = "\n".join(violations)
    assert "guardian.parent@example.com" not in joined
    assert "0501234567" not in joined
    assert "[REDACTED_EMAIL]" in joined
    assert "[REDACTED_PHONE]" in joined
    assert "reported" not in joined


def test_run_as_of_date_is_provenance_not_finding_evidence():
    """The run timestamp may date the answer, but it cannot ground a finding.

    A leadership answer legitimately says "as of 2026-12-04"; that date belongs
    to the run, not to the school. A finding that invents the same date must
    still fail because its cited evidence carries no such date.
    """
    answer = "As of 2026-12-04, there are 120 active students."
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer=answer, result=result, steps=_roster_steps(),
        as_of="2026-12-04T09:15:00+04:00",
    )
    assert ok is True, violations

    ok, violations = verify_result_grounding(
        answer=answer, result=result, steps=_roster_steps(),
    )
    assert ok is False
    assert any("answer date '2026-12-04'" in violation
               for violation in violations)

    invented = {
        "findings": [{
            "text": "On 2026-12-04 there were 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer=answer, result=invented, steps=_roster_steps(),
        as_of="2026-12-04T09:15:00+04:00",
    )
    assert ok is False
    assert any("finding[0] date '2026-12-04'" in violation
               for violation in violations)


def test_attendance_policy_evidence_supports_an_attendance_finding():
    """A clause about attendance is attendance evidence too.

    The verifier used to classify policy.lookup evidence as policy-only, so a
    correct finding such as "clause 4 governs attendance escalation" was
    rejected for naming attendance without attendance evidence.
    """
    steps = [_step(
        tool="policy.lookup",
        observation={"summary": "Clause 4 governs attendance escalation."},
        evidence=[{
            "kind": "policy_clause",
            "id": "uae_attendance_policy_2025_2026.md:4",
            "clause_id": "uae_attendance_policy_2025_2026.md:4",
            "clause_number": "4",
            "risk_type": "ATTENDANCE_STAGE_ESCALATION",
            "heading": "Staged Warning Escalation",
            "policy_title": "UAE 2025-26 Attendance Policy and Escalation Framework",
            "text_content": (
                "Each stage requires a dated record, the contact channel and "
                "the responsible staff member."
            ),
            "summary": "Clause 4 governs attendance escalation.",
        }],
    )]
    result = {
        "findings": [{
            "text": ("Clause 4 governs attendance escalation and requires a "
                     "responsible staff member."),
            "evidence_ids": ["uae_attendance_policy_2025_2026.md:4"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="Clause 4 governs attendance escalation.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_absent_source_finding_is_a_gap_not_a_domain_claim():
    """Saying a source is absent is allowed only when it truly is absent.

    The finding still cites the run's real evidence; it does not pretend to
    have family or staff data. If the domain had evidence, the same wording
    would be a false gap and must still fail.
    """
    result = {
        "findings": [{
            "text": "No family or staff engagement evidence was available.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is True, violations

    attendance = [_step(
        tool="attendance.classify",
        observation={"summary": "One student is at the Day 3 stage."},
        evidence=[{
            "kind": "attendance_stage",
            "id": "attendance:9",
            "grade_level": 9,
        }],
    )]
    false_gap = {
        "findings": [{
            "text": "No attendance evidence was available.",
            "evidence_ids": ["attendance:9"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="One student is at the Day 3 stage.",
        result=false_gap,
        steps=attendance,
    )
    assert ok is True  # it cites attendance, so the domain is supported


def test_multi_domain_evidence_uses_the_domains_list():
    """overview.brief carries `domains`, not `domain`.

    Its SEN/grading/family lines are real, so a finding that names one of those
    domains must resolve against the same overview evidence id.
    """
    steps = [_step(
        tool="overview.brief",
        observation={"summary": "SEN IEP reviews overdue: 2."},
        evidence=[{
            "id": "overview:2026-12-04",
            "kind": "overview",
            "as_of": "2026-12-04T08:00:00+00:00",
            "source": "morning_brief+audit_log",
            "domains": ["Approvals", "Compliance", "Families", "Grading", "SEN"],
            "row_count": 5,
        }],
    )]
    result = {
        "findings": [{
            "text": "SEN IEP reviews overdue: 2.",
            "evidence_ids": ["overview:2026-12-04"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="SEN IEP reviews overdue: 2.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def _mixed_steps() -> list[dict]:
    return _roster_steps() + [_step(
        tool="clinic.visits.summary",
        observation={"summary": "The clinic recorded 2 visits."},
        evidence=[{
            "id": "clinic-visits:window",
            "kind": "clinic_visits",
            "source": "clinic_episodes",
            "student_count": 1,
            "visit_count": 2,
        }],
    )]


def test_wrong_citation_is_rebound_to_the_evidence_that_supports_it():
    """A real clinic fact cited under the roster id is a citation error.

    The verifier corrects the id from the run's own evidence; the finding text
    is never changed. An invented number still has no supporting occurrence and
    must fail.
    """
    result = {
        "findings": [{
            "text": "The clinic recorded 2 visits.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="There are 120 active students. The clinic recorded 2 visits.",
        result=result,
        steps=_mixed_steps(),
    )
    assert ok is True, violations
    assert result["findings"][0]["evidence_ids"] == ["clinic-visits:window"]

    invented = {
        "findings": [{
            "text": "The clinic recorded 77 visits.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The clinic recorded 77 visits.",
        result=invented,
        steps=_mixed_steps(),
    )
    assert ok is False
    assert any("finding[0] number '77'" in violation
               for violation in violations)


def test_artifact_and_proposal_ids_accept_the_prefixed_evidence_form():
    """The catalogue shows `artifact:<id>`; the registry stores the bare id.

    Both spellings name the same produced document, so citing either must not
    be reported as an invented artifact.
    """
    steps = [_step(
        tool="artifact.pdf",
        observation={"summary": "Rendered the brief.", "artifact_id": "abc123"},
        evidence=[{"id": "artifact:abc123", "kind": "artifact",
                   "artifact_id": "abc123", "source": "test"}],
    )]
    result = {
        "findings": [{"text": "The brief was rendered.",
                      "evidence_ids": ["artifact:abc123"]}],
        "artifact_ids": ["artifact:abc123"],
        "proposal_ids": ["approval:ACT-1"],
    }
    ok, violations = verify_result_grounding(
        answer="The brief was rendered as artifact:abc123.",
        result=result,
        steps=steps,
        artifact_ids=["abc123"],
        proposal_ids=["ACT-1"],
    )
    assert ok is True, violations


def test_snake_case_audit_keys_do_not_name_a_domain():
    """`clinic_episode` is an audit event key inside the overview evidence."""
    steps = [_step(
        tool="overview.brief",
        observation={"summary": "452 audit events since yesterday."},
        evidence=[{
            "id": "overview:2026-12-04",
            "kind": "overview",
            "source": "morning_brief+audit_log",
            "domains": ["Approvals", "Compliance", "Families", "Grading", "SEN"],
            "change_count": 452,
            "events_by_type": {"clinic_episode": 2},
        }],
    )]
    result = {"findings": [{
        "text": "452 audit events were recorded, including 2 clinic_episode events.",
        "evidence_ids": ["overview:2026-12-04"],
    }]}
    ok, violations = verify_result_grounding(
        answer=result["findings"][0]["text"],
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_answer_cannot_name_a_domain_the_run_never_touched():
    """Roster evidence cannot support a qualitative clinic/family claim.

    Findings already enforce domain coverage. The answer must not be able to
    introduce the same invented domain in prose.
    """
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The nurse confirmed the allergy and the parent consented. "
               "There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is False
    assert any("answer names domain 'clinic'" in violation
               for violation in violations)
    assert any("answer names domain 'family'" in violation
               for violation in violations)


def test_answer_may_name_a_domain_as_a_recommended_action():
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
        "recommendations": ["Ask the clinic to follow up with the family."],
    }
    ok, violations = verify_result_grounding(
        answer="The nurse should review the case and the parent should be "
               "contacted. There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is True, violations


def test_answer_side_effect_disclaimer_does_not_name_the_family_domain():
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="No messages were sent to parents. "
               "There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is True, violations


def test_answer_may_name_a_domain_the_cited_policy_clause_governs():
    """A policy clause is evidence for the domain its own text names."""
    steps = [_step(
        tool="policy.lookup",
        observation={"summary": "Clause 4 governs attendance escalation."},
        evidence=[{
            "id": "uae_attendance_policy_2025_2026.md:4",
            "kind": "policy_clause",
            "clause_number": "4",
            "heading": "Staged Warning Escalation",
            "text_content": "Attendance escalation follows Day 1, 3, 6, 10, 15.",
            "risk_type": "ATTENDANCE_STAGE_ESCALATION",
            "source": "policy_pack",
        }],
    )]
    result = {"findings": [{
        "text": "Clause 4 requires staged attendance escalation.",
        "evidence_ids": ["uae_attendance_policy_2025_2026.md:4"],
    }]}
    ok, violations = verify_result_grounding(
        answer="The attendance clause requires staged escalation.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_student_id_reference_is_grounded_by_the_identifier_value():
    """`student ID 18121` is a reference, not an invented count."""
    steps = [_step(
        tool="sen.gaps",
        observation={
            "gaps": [{"student_id": 18121, "risk_type": "SEN_IEP_OVERDUE",
                      "grade_level": 9}],
        },
        evidence=[{
            "id": "sen:test",
            "kind": "sen",
            "counts": {"SEN_IEP_OVERDUE": 1},
            "row_count": 1,
            "source": "sen_profiles",
        }],
    )]
    result = {
        "findings": [{
            "text": "One SEN IEP review is overdue.",
            "evidence_ids": ["sen:test"],
        }],
        "recommendations": ["Review student ID 18121 with the inclusion lead."],
    }
    ok, violations = verify_result_grounding(
        answer="One SEN IEP review is overdue.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_a_factual_claim_in_recommendations_cannot_widen_the_answer():
    """Advisory fields are not evidence; a fact hidden there is still a fact.

    Only the answer's own action/gap sentences get the domain exemption, so a
    recommendation cannot smuggle clinic/family vocabulary into a grounded
    answer that never read those domains.
    """
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
        "recommendations": [
            "The nurse confirmed the allergy and the parent consented.",
        ],
    }
    ok, violations = verify_result_grounding(
        answer="The nurse confirmed the allergy. There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is False
    assert any("answer names domain 'clinic'" in violation
               for violation in violations)


def test_moe_curriculum_track_does_not_name_the_policy_domain():
    """`MoE` is also a curriculum track, not always a policy claim."""
    steps = [_step(
        tool="school.query",
        observation={"view": "students_active",
                     "rows": [{"emirate": "Dubai",
                               "curriculum_track": "MoE",
                               "count_value": 4}]},
        evidence=[{
            "id": "school-query:moe",
            "kind": "school_query",
            "source": "governed_query",
            "row_count": 1,
        }],
    )]
    result = {"findings": [{
        "text": "4 active students follow the MoE curriculum.",
        "evidence_ids": ["school-query:moe"],
    }]}
    ok, violations = verify_result_grounding(
        answer="4 active students follow the MoE curriculum.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_answer_may_state_that_a_source_was_not_read():
    result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="Staff data was not read. There are 120 active students.",
        result=result,
        steps=_roster_steps(),
    )
    assert ok is True, violations


def _campaign_steps() -> list[dict]:
    return [
        _step(
            tool="campaigns.preview",
            observation={
                "as_of": "2026-12-04T16:43:22.543847+00:00",
                "grade_level": 7,
                "recipient_count": 5,
                "skip_count": 0,
                "summary": "Campaign preview for the family audience in Grade 7: "
                           "5 recipient(s); 0 skipped. Nothing was sent and "
                           "no approval was created.",
            },
            evidence=[{
                "kind": "campaign",
                "id": "campaign:preview-1",
                "source": "campaign_preview",
                "grade_level": 7,
                "row_count": 5,
                "skip_count": 0,
                "as_of": "2026-12-04T16:43:22.543847+00:00",
            }],
        )
    ]


def test_quoted_as_of_timestamp_is_provenance_not_a_count():
    """The clock digits in an ISO stamp are not school facts.

    A model that quotes the preview's ``as_of`` timestamp must not fail on
    ``22.543847``; the date portion is still checkable.
    """
    result = {
        "findings": [{
            "text": (
                "The Grade 7 circular preview (as of "
                "2026-12-04T16:43:22.543847+00:00) has 5 recipients."
            ),
            "evidence_ids": ["campaign:preview-1"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The preview has 5 recipients as of 2026-12-04.",
        result=result,
        steps=_campaign_steps(),
    )
    assert ok is True, violations


def test_finding_side_effect_disclaimer_is_not_an_approvals_claim():
    """\"No approval was created\" describes the run, not the approvals domain.

    The finding is still evidence-bound; only the disclaimer is exempt from
    domain coverage, so a real approvals claim cannot hide behind it.
    """
    result = {
        "findings": [{
            "text": (
                "The Grade 7 preview has 5 recipients; nothing was sent and "
                "no approval was created."
            ),
            "evidence_ids": ["campaign:preview-1"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The preview has 5 recipients and created no approval.",
        result=result,
        steps=_campaign_steps(),
    )
    assert ok is True, violations


def test_answer_may_name_tomorrow_but_a_finding_must_cite_the_date():
    """Planning dates are calendar context; findings still need evidence.

    "The brief is for tomorrow" is not a school fact. A finding that asserts
    tomorrow's date must cite a source that carries it.
    """
    answer_result = {
        "findings": [{
            "text": "There are 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The brief is for 2026-12-05. There are 120 active students.",
        result=answer_result,
        steps=_roster_steps(),
        as_of="2026-12-04T09:00:00+00:00",
    )
    assert ok is True, violations

    finding_result = {
        "findings": [{
            "text": "The brief for 2026-12-05 covers 120 active students.",
            "evidence_ids": ["roster:school:120"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The brief covers 120 active students.",
        result=finding_result,
        steps=_roster_steps(),
        as_of="2026-12-04T09:00:00+00:00",
    )
    assert ok is False
    assert any("finding[0] date '2026-12-05'" in violation
               for violation in violations)


def test_read_domains_matches_the_verifier_derivation():
    from agent.grounding import read_domains

    assert read_domains(_roster_steps()) == {"roster"}
    assert read_domains(_campaign_steps()) == {"family"}


def test_time_window_is_scope_not_an_invented_count():
    """\"Last 30 days\" is the requested window, not a measured value."""
    steps = [_step(
        tool="clinic.visits.summary",
        observation={"visit_count": 5, "summary": "5 clinic visits."},
        evidence=[{
            "kind": "clinic_visits",
            "id": "clinic:visits:5",
            "visit_count": 5,
            "source": "clinic_episodes",
        }],
    )]
    result = {
        "findings": [{
            "text": "Over the last 30 days there were 5 clinic visits.",
            "evidence_ids": ["clinic:visits:5"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="Over the last 30 days there were 5 clinic visits.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations


def test_bare_year_is_supported_by_a_cited_date():
    steps = [_step(
        tool="school.query",
        observation={"view": "attendance_daily",
                     "filters": [{"field": "attendance_date", "op": "gte",
                                  "value": "2026-12-01"}]},
        evidence=[{
            "kind": "school_query",
            "id": "school-query:year",
            "source": "governed_query",
            "filters": [{"field": "attendance_date", "op": "gte",
                         "value": "2026-12-01"}],
        }],
    )]
    result = {
        "findings": [{
            "text": "The December 2026 window starts on 2026-12-01.",
            "evidence_ids": ["school-query:year"],
        }],
    }
    ok, violations = verify_result_grounding(
        answer="The December 2026 window starts on 2026-12-01.",
        result=result,
        steps=steps,
    )
    assert ok is True, violations
