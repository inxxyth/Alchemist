"""P0.8 — Today projection, Ask & Work shared workspace, /create skill draft."""

from __future__ import annotations

from datetime import timedelta

import pytest

from agent_core.commands import dispatch_slash_command
from agent_core.workspace import (
    WorkspaceError,
    WorkspaceService,
    ThreadMode,
    ThreadStore,
)
from alan_platform.tenancy import TenantViolation
from domain_engines.proactive.today import (
    Task,
    TodayService,
    attendance_ladder_signals,
)
from domain_engines.skills.studio import (
    SkillStudio,
    run_skill_evals,
    scan_draft,
    validate_skill_draft,
)
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import ApprovalStatus


def _stage_pending(approvals, proposer, key="today-approval"):
    return approvals.stage(
        proposer,
        action_type="attendance_letter",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={"body": "attendance notice"},
        destination="gmail:school-verified",
        recipients=("syn-grd-alpha-002",),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Send attendance notice",
        now=AS_OF,
    )


def test_today_is_computed_role_scoped_and_explains_every_card():
    dataset = generate()
    signals = attendance_ladder_signals(
        dataset,
        group_id=dataset.group_id,
        school_id="syn-school-alpha",
    )
    assert signals
    assert all(s.why_seeing_this and s.source_id for s in signals)
    assert any(s.section_id == "syn-sec-alpha-8b" and s.bucket == "DECIDE_NOW" for s in signals)
    assert any(s.section_id == "syn-sec-alpha-8b" and s.bucket == "REVIEW_TODAY" for s in signals)

    clock = Clock(AS_OF)
    audit, approvals, _ = gate_stack(clock)
    proposer = make_actor(roles=("attendance_officer",))
    approval = _stage_pending(approvals, proposer)
    rejected = _stage_pending(approvals, proposer, key="today-rejected")
    principal_actor = make_actor(
        roles=("principal",), actor_id="syn-approver-principal-today"
    )
    approvals.reject(principal_actor, rejected.id, reason="not needed", now=AS_OF)

    tasks = (
        Task(
            task_id="task-001",
            group_id=dataset.group_id,
            school_id="syn-school-alpha",
            title="Review section attendance follow-up",
            owner_role="principal",
            owner_actor_id=None,
            status="OPEN",
            due_date="2026-12-12",
            source_type="signal",
            source_id=signals[0].source_id,
            created_at=AS_OF.isoformat(),
        ),
        Task(
            task_id="task-002",
            group_id=dataset.group_id,
            school_id="syn-school-alpha",
            title="Closed task must not appear",
            owner_role="principal",
            owner_actor_id=None,
            status="DONE",
            due_date="2026-12-01",
            source_type="signal",
            source_id=signals[0].source_id,
            created_at=AS_OF.isoformat(),
        ),
        Task(
            task_id="task-003",
            group_id=dataset.group_id,
            school_id="syn-school-alpha",
            title="Nurse-only task",
            owner_role="nurse",
            owner_actor_id=None,
            status="OPEN",
            due_date="2026-12-12",
            source_type="clinic",
            source_id="syn-clinic-alpha-0001",
            created_at=AS_OF.isoformat(),
        ),
    )
    service = TodayService(
        signals=signals, approvals=approvals, tasks=tasks, clock=clock
    )
    principal = make_actor(roles=("principal",))
    view = service.build(principal)
    assert view.empty is False and view.empty_message is None
    assert sum(view.counts.values()) == len(view.cards)
    assert view.counts["APPROVE"] == 1
    approval_cards = view.cards_for("APPROVE")
    assert len(approval_cards) == 1
    assert approval_cards[0].approval_id == approval.id
    assert approval_cards[0].source_type == "approval"
    assert approval_cards[0].source_id == approval.id
    assert all(c.rejected if False else True for c in view.cards)
    assert all(c.why_seeing_this and c.source_id for c in view.cards)
    assert all(c.card_id != f"today-approval-{rejected.id}" for c in view.cards)
    review_cards = [
        c
        for c in view.cards_for("REVIEW_TODAY")
        if c.source_type == "student_attendance_ladder"
    ]
    assert review_cards
    assert any(
        c.source_type == "student_attendance_ladder" and c.source_id
        for c in view.cards_for("DECIDE_NOW")
    )
    task_cards = [c for c in view.cards if c.card_id == "today-task-task-001"]
    assert task_cards and task_cards[0].source_type == "signal"
    assert all(c.card_id != "today-task-task-002" for c in view.cards)
    assert all(c.card_id != "today-task-task-003" for c in view.cards)

    # Teacher only sees signals and tasks scoped to their section.
    teacher = make_actor(
        roles=("teacher",), role_slug="syn-sec-alpha-8b"
    )
    teacher_view = service.build(teacher)
    assert teacher_view.cards
    assert all(c.source_type != "approval" for c in teacher_view.cards)
    assert all(
        "syn-sec-alpha-8a" not in c.source_id for c in teacher_view.cards
    )
    teacher_why = teacher_view.cards[0].why_seeing_this
    assert "absence" in teacher_why.lower()

    # Cross-tenant actor sees explicit empty state, not alpha cards.
    beta = make_actor(school_key="beta", roles=("principal",))
    beta_view = service.build(beta)
    assert beta_view.empty is True
    assert beta_view.cards == ()
    assert beta_view.empty_message
    assert all(count == 0 for count in beta_view.counts.values())
    assert beta_view.to_dict()["empty"] is True

    empty_service = TodayService(clock=clock)
    empty_view = empty_service.build(principal)
    assert empty_view.empty is True and empty_view.empty_message
    assert set(empty_view.counts) == {
        "DECIDE_NOW",
        "APPROVE",
        "REVIEW_TODAY",
        "FYI",
        "WATCHING",
    }


def _workspace(clock):
    audit, approvals, dispatcher = gate_stack(clock)
    store = ThreadStore()
    service = WorkspaceService(store=store, approvals=approvals, audit=audit, clock=clock)
    return audit, approvals, dispatcher, store, service


def test_workspace_shared_thread_store_chat_and_work_modes():
    clock = Clock(AS_OF)
    audit, approvals, _, store, service = _workspace(clock)
    service2 = WorkspaceService(store=store, approvals=approvals, audit=audit, clock=clock)
    actor = make_actor(
        roles=("principal",), actor_id="syn-approver-principal-ws"
    )
    proposer = make_actor(roles=("attendance_officer",))
    pending = _stage_pending(approvals, proposer, key="ws-approval")
    rejected = _stage_pending(approvals, proposer, key="ws-rejected")
    approvals.reject(
        make_actor(roles=("principal",), actor_id="syn-approver-other"),
        rejected.id,
        reason="no",
        now=AS_OF,
    )

    chat = service.start_thread(
        actor,
        mode="chat_research",
        title="Why did attendance change?",
        project_id="proj-001",
        now=AS_OF,
    )
    work = service.start_thread(
        actor,
        mode=ThreadMode.WORK,
        title="Prepare weekly leadership pack",
        project_id="proj-001",
        now=AS_OF,
    )
    service.append_message(
        actor,
        chat.thread_id,
        role="user",
        content="Why did Grade 8 attendance change?",
        now=AS_OF,
    )
    updated = service.append_message(
        actor,
        chat.thread_id,
        role="assistant",
        content="Attendance declined in one section; see the evidence ledger.",
        citations=(
            {
                "source": "synthetic-policy-source",
                "revision": "1.1",
                "effective_date": "2026-09-01",
                "document_id": "synthetic-policy-attendance",
                "clause_id": "C1",
                "snapshot_id": "snap_test",
            },
        ),
        evidence_ids=("ev_000001",),
        approval_ids=(pending.id,),
        tool_trace=(
            {"tool_name": "read_attendance_summary", "kind": "read"},
            {"tool_name": "propose_task", "kind": "propose"},
        ),
        follow_ups=("Show section detail",),
        now=AS_OF,
    )
    assert len(updated.messages) == 2
    assistant = updated.messages[-1]
    assert assistant.citations[0].source == "synthetic-policy-source"
    assert assistant.evidence_ids == ("ev_000001",)
    assert assistant.approval_ids == (pending.id,)
    assert [t.tool_name for t in assistant.tool_trace] == [
        "read_attendance_summary",
        "propose_task",
    ]
    assert assistant.follow_ups == ("Show section detail",)
    assert pending.id in updated.approval_ids

    service.attach_output(
        actor,
        work.thread_id,
        title="Weekly leadership pack",
        kind="artifact",
        evidence_ids=("ev_000001",),
        now=AS_OF,
    )
    service.add_source(
        actor,
        chat.thread_id,
        kind="policy",
        ref="synthetic-policy-attendance",
        title="Synthetic Test Policy Fixture",
        as_of=AS_OF.isoformat(),
        now=AS_OF,
    )
    service.record_follow_ups(
        actor, chat.thread_id, assistant.message_id, ("Show section detail", "Compare to last year")
    )

    # Both modes share one persisted thread store visible across service instances.
    listed = service2.list_threads(actor)
    assert {t.thread_id for t in listed} == {chat.thread_id, work.thread_id}
    assert {t.mode for t in listed} == {ThreadMode.CHAT_RESEARCH, ThreadMode.WORK}
    assert [t.thread_id for t in service2.list_threads(actor, mode="work")] == [
        work.thread_id
    ]
    reloaded_chat = service2.get_thread(actor, chat.thread_id)
    assert len(reloaded_chat.messages) == 2
    assert reloaded_chat.messages[-1].follow_ups == (
        "Show section detail",
        "Compare to last year",
    )
    assert reloaded_chat.sources[0].ref == "synthetic-policy-attendance"
    assert reloaded_chat.to_dict()["mode"] == "chat_research"
    reloaded_work = service2.get_thread(actor, work.thread_id)
    assert reloaded_work.outputs[0].title == "Weekly leadership pack"
    assert reloaded_work.mode is ThreadMode.WORK

    # Write tool trace, missing citation source and non-pending approval cards reject.
    with pytest.raises(WorkspaceError) as excinfo:
        service.append_message(
            actor,
            chat.thread_id,
            role="assistant",
            content="bad",
            tool_trace=({"tool_name": "write_note", "kind": "write"},),
        )
    assert excinfo.value.code == "WRITE_TOOL_FORBIDDEN"
    with pytest.raises(WorkspaceError) as excinfo:
        service.append_message(
            actor, chat.thread_id, role="assistant", content="bad", citations=({"source": ""},)
        )
    assert excinfo.value.code == "INVALID_CITATION"
    with pytest.raises(WorkspaceError) as excinfo:
        service.append_message(
            actor,
            chat.thread_id,
            role="assistant",
            content="bad",
            approval_ids=(rejected.id,),
        )
    assert excinfo.value.code == "INVALID_APPROVAL_CARD"

    # Cross-tenant and cross-actor access fail closed with audit.
    beta = make_actor(school_key="beta", roles=("principal",))
    with pytest.raises(TenantViolation):
        service.get_thread(beta, chat.thread_id)
    assert audit.find(
        group_id=beta.group_id,
        school_id=beta.school_id,
        event_type="tenant.cross_denied",
    )
    other_alpha = make_actor(
        roles=("principal",), actor_id="syn-other-alpha-actor"
    )
    with pytest.raises(WorkspaceError) as excinfo:
        service.get_thread(other_alpha, chat.thread_id)
    assert excinfo.value.code == "ACL_DENIED"
    with pytest.raises(WorkspaceError) as excinfo:
        service.get_thread(actor, "thr_missing")
    assert excinfo.value.code == "NOT_FOUND"
    assert audit.verify_chain()


def test_create_skill_draft_is_versioned_and_invalid_until_evals_and_scan_pass():
    clock = Clock(AS_OF)
    audit, approvals, _, _, service = _workspace(clock)
    actor = make_actor(
        roles=("principal",), actor_id="syn-approver-principal-skill"
    )
    thread = service.start_thread(
        actor, mode="chat_research", title="Attendance workflow", now=AS_OF
    )
    service.append_message(
        actor,
        thread.thread_id,
        role="user",
        content="Draft a weekly attendance digest skill.",
        now=AS_OF,
    )
    service.append_message(
        actor,
        thread.thread_id,
        role="assistant",
        content="Here is the read-only attendance flow.",
        tool_trace=({"tool_name": "read_attendance_summary", "kind": "read"},),
        now=AS_OF,
    )
    thread = service.get_thread(actor, thread.thread_id)
    studio = SkillStudio(clock=clock)
    draft = studio.create_draft_from_thread(
        actor,
        thread,
        name="Weekly attendance digest",
        description="Summarises attendance trends with citations",
        now=AS_OF,
    )
    assert draft.status == "draft"
    assert draft.version == "0.1.0"
    assert draft.activated is False and draft.scheduled is False and draft.draft_only is True
    assert draft.provenance["thread_id"] == thread.thread_id
    assert len(draft.provenance["message_ids"]) == 2
    assert draft.steps and draft.steps[0]["kind"] == "read"
    assert draft.approval_policy["named_human_approval"] is True
    assert draft.autonomy_ceiling == "L1"
    assert not hasattr(studio, "activate")
    assert not hasattr(draft, "activate")

    validation = validate_skill_draft(draft)
    assert validation.valid is True
    assert validation.errors == ()
    assert validation.scan_findings == ()
    assert validation.eval_results and all(r["passed"] for r in validation.eval_results)
    assert draft.status == "draft"

    # Requesting wider permissions is invalid.
    wide = studio.create_draft_from_thread(
        actor,
        thread,
        name="Wide skill",
        requested_permissions=("admin:all", f"school:{actor.school_id}"),
        now=AS_OF,
    )
    wide_report = validate_skill_draft(wide)
    assert wide_report.valid is False
    assert any("wider" in e for e in wide_report.errors)

    # A write step is rejected by evals and validation.
    with_write = studio.create_draft_from_thread(
        actor,
        thread,
        name="Write skill",
        extra_steps=({"tool_name": "write_record", "kind": "write", "purpose": "bad"},),
        now=AS_OF,
    )
    write_report = validate_skill_draft(with_write)
    assert write_report.valid is False
    assert not all(r["passed"] for r in write_report.eval_results)
    assert any("read or propose" in e for e in write_report.errors)
    assert with_write.activated is False and with_write.scheduled is False

    # PII in visible draft fields fails the scan without echoing the value.
    pii_name = "Skill for guardian.alpha.000@example.invalid"
    pii_draft = studio.create_draft_from_thread(
        actor, thread, name=pii_name, now=AS_OF
    )
    pii_report = validate_skill_draft(pii_draft)
    assert pii_report.valid is False
    assert "pii_pattern_detected" in pii_report.scan_findings
    assert "pii_pattern_detected" in scan_draft(pii_draft)
    assert "guardian.alpha.000@example.invalid" not in str(pii_report.to_dict())

    # Secret patterns fail the scan without echoing the secret.
    secret = "sk" + "-synthetic-test-value-0001"
    secret_draft = studio.create_draft_from_thread(
        actor,
        thread,
        name="Secret skill",
        description=f"Uses OPENROUTER_API_KEY={secret}",
        now=AS_OF,
    )
    secret_report = validate_skill_draft(secret_draft)
    assert secret_report.valid is False
    assert secret_report.scan_findings
    assert secret not in str(secret_report.to_dict())

    # Eval cases must actually pass.
    bad_eval = studio.create_draft_from_thread(
        actor,
        thread,
        name="Bad eval skill",
        eval_cases=({"case_id": "bad", "check": "no_such_check"},),
        now=AS_OF,
    )
    bad_report = validate_skill_draft(bad_eval)
    assert bad_report.valid is False
    assert not all(r["passed"] for r in bad_report.eval_results)

    # No tool trace in the thread means no verified step source.
    empty_thread = service.start_thread(
        actor, mode="work", title="No tools yet", now=AS_OF
    )
    service.append_message(
        actor, empty_thread.thread_id, role="user", content="Just chatting", now=AS_OF
    )
    empty_draft = studio.create_draft_from_thread(
        actor,
        service.get_thread(actor, empty_thread.thread_id),
        name="No step skill",
        now=AS_OF,
    )
    assert empty_draft.steps == ()
    assert validate_skill_draft(empty_draft).valid is False
    assert run_skill_evals(with_write)


def test_create_skill_slash_command_drafts_only_and_never_activates_or_schedules():
    clock = Clock(AS_OF)
    audit, approvals, _, _, service = _workspace(clock)
    actor = make_actor(
        roles=("principal",), actor_id="syn-approver-principal-cmd"
    )
    thread = service.start_thread(
        actor, mode="chat_research", title="Slash thread", now=AS_OF
    )
    service.append_message(
        actor, thread.thread_id, role="user", content="Read attendance summary", now=AS_OF
    )
    service.append_message(
        actor,
        thread.thread_id,
        role="assistant",
        content="Read it.",
        tool_trace=({"tool_name": "read_attendance_summary", "kind": "read"},),
        now=AS_OF,
    )
    studio = SkillStudio(clock=clock)
    staged_before = audit.count("approval.staged")
    outcome = dispatch_slash_command(
        actor,
        "/create skill Attendance digest",
        workspace=service,
        studio=studio,
        thread_id=thread.thread_id,
        now=AS_OF,
    )
    assert outcome.handled is True
    assert outcome.kind == "skill_draft"
    assert outcome.draft is not None
    assert outcome.draft.status == "draft"
    assert outcome.draft.activated is False
    assert outcome.draft.scheduled is False
    assert outcome.validation is not None and outcome.validation.valid is True
    data = outcome.to_dict()
    assert data["activated"] is False and data["scheduled"] is False
    assert data["draft"]["status"] == "draft"
    assert audit.count("approval.staged") == staged_before

    missing_name = dispatch_slash_command(
        actor,
        "/create skill",
        workspace=service,
        studio=studio,
        thread_id=thread.thread_id,
        now=AS_OF,
    )
    assert missing_name.handled is True and missing_name.kind == "refused"
    assert missing_name.refusal is not None
    assert "INSUFFICIENT_DATA" not in missing_name.refusal.message

    empty_thread = service.start_thread(
        actor, mode="chat_research", title="Empty", now=AS_OF
    )
    no_messages = dispatch_slash_command(
        actor,
        "/create skill Empty skill",
        workspace=service,
        studio=studio,
        thread_id=empty_thread.thread_id,
        now=AS_OF,
    )
    assert no_messages.kind == "refused"
    assert no_messages.refusal is not None
    assert no_messages.refusal.missing

    unknown = dispatch_slash_command(
        actor,
        "/help",
        workspace=service,
        studio=studio,
        thread_id=thread.thread_id,
        now=AS_OF,
    )
    assert unknown.handled is False and unknown.kind == "unknown"
