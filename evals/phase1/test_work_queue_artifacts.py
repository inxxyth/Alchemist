"""Phase 1 P1.9 — work queue outcome gating and deterministic artifacts."""

from __future__ import annotations

import hashlib
import io
import zipfile
import xml.etree.ElementTree as ET
from datetime import timedelta

import pytest

from agent_core.work_queue import (
    WorkItemStatus,
    WorkQueueError,
    WorkQueueService,
)
from alan_platform.tenancy import PrivilegeViolation, TenantViolation
from domain_engines.investigation.artifacts import (
    SUPPORTED_FORMATS,
    ArtifactBranding,
    ArtifactError,
    ArtifactProvenance,
    ArtifactSection,
    ArtifactSpec,
    export_artifact,
)
from evals.phase0.helpers import Clock, RecordingHandler, gate_stack, make_actor, recipient_for
from evals.synthetic import AS_OF, generate
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.outbox import OutboxStatus


def _stage_approval(approvals, actor, *, key="work-approval-1"):
    recipient, family_id = recipient_for(generate(), school_key="alpha", family_index=0)
    return approvals.stage(
        actor,
        action_type="parent_attendance_notice",
        action_class=ActionClass.EXTERNAL_SEND,
        autonomy_level=AutonomyLevel.L3,
        payload={
            "channel": "gmail",
            "template_id": "attendance_notice",
            "family_id": family_id,
            "body": "Please contact the school about attendance.",
            "recipient_details": [
                {
                    "recipient_id": recipient.recipient_id,
                    "role": "guardian",
                    "relationship": "parent",
                }
            ],
        },
        destination="gmail:school-verified",
        recipients=(recipient.recipient_id,),
        idempotency_key=key,
        expires_at=AS_OF + timedelta(hours=4),
        evidence_ids=("ev_000009",),
        now=AS_OF,
    )


def test_work_queue_requires_verified_approval_and_outbox_before_completion():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    dispatcher.register(RecordingHandler("parent_attendance_notice"))
    queue = WorkQueueService(audit=audit, approvals=approvals, outbox=dispatcher, clock=clock)
    owner = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("principal",))
    approval = _stage_approval(approvals, owner)

    item = queue.create(
        owner,
        title="Follow up on Grade 8 attendance letters",
        source="attendance",
        due_at=AS_OF + timedelta(days=1),
        evidence_refs=("ev_000009",),
        approval_id=approval.id,
        now=AS_OF,
    )
    assert item.status is WorkItemStatus.WAITING_APPROVAL
    assert item.owner_id == owner.actor_id
    assert item.requires_gate is True
    assert item.decision_log[0].event == "created"

    # Not approved yet -> cannot complete.
    with pytest.raises(WorkQueueError) as exc:
        queue.complete(owner, item.item_id, note="done", now=AS_OF)
    assert exc.value.code == "GATE_BLOCKED"

    approved = approvals.approve(approver, approval.id, reason="Checked", now=AS_OF)
    # Approved but not executed -> still cannot complete.
    with pytest.raises(WorkQueueError) as exc:
        queue.complete(owner, item.item_id, note="done", now=AS_OF)
    assert exc.value.code == "OUTCOME_UNVERIFIED"

    result = dispatcher.dispatch(
        approver, approval.id, approved.approval_token or "", now=AS_OF
    )
    assert result.record is not None and result.record.status is OutboxStatus.SUCCEEDED

    done = queue.complete(
        owner,
        item.item_id,
        note="Letter dispatched after approval",
        outcome_ref="ref-1",
        now=AS_OF,
    )
    assert done.status is WorkItemStatus.DONE
    last = done.decision_log[-1]
    assert last.event == "completed"
    assert last.approval_id == approval.id
    assert last.outbox_id == result.record.id
    assert last.outcome_ref == "ref-1"
    # Append-only log keeps all earlier entries.
    assert [entry.event for entry in done.decision_log] == [
        "created",
        "completed",
    ]
    completed_events = [
        e for e in audit.events() if e.event_type == "work_item.completed"
    ]
    assert len(completed_events) == 1
    assert completed_events[0].payload["approval_id"] == approval.id
    assert completed_events[0].payload["outbox_id"] == result.record.id

    with pytest.raises(WorkQueueError):
        queue.complete(owner, item.item_id, now=AS_OF)


def test_failed_outbox_cannot_complete_and_queue_enforces_tenancy_and_handoff():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    dispatcher.register(RecordingHandler("parent_attendance_notice", fail_times=5))
    queue = WorkQueueService(audit=audit, approvals=approvals, outbox=dispatcher, clock=clock)
    owner = make_actor(roles=("attendance_officer",))
    approver = make_actor(roles=("principal",))
    approval = _stage_approval(approvals, owner, key="work-approval-fail")
    item = queue.create(
        owner,
        title="Failing dispatch item",
        source="attendance",
        approval_id=approval.id,
        now=AS_OF,
    )
    approved = approvals.approve(approver, approval.id, now=AS_OF)
    failed = dispatcher.dispatch(
        approver, approval.id, approved.approval_token or "", now=AS_OF
    )
    assert failed.record is not None and failed.record.status is OutboxStatus.FAILED
    with pytest.raises(WorkQueueError) as exc:
        queue.complete(owner, item.item_id, now=AS_OF)
    assert exc.value.code == "OUTCOME_UNVERIFIED"

    # Tenant isolation for reads and writes.
    beta = make_actor(school_key="beta", roles=("principal",))
    assert queue.list_items(beta) == ()
    with pytest.raises(TenantViolation):
        queue.get(beta, item.item_id)
    with pytest.raises(TenantViolation):
        queue.complete(beta, item.item_id)

    # External/parent identities never get staff workspace access.
    parent = make_actor(actor_type="external_recipient", roles=("principal",))
    with pytest.raises(PrivilegeViolation):
        queue.list_items(parent)

    # Handoff records who gave the item to whom and restricts completion.
    colleague_id = "syn-actor-alpha-colleague"
    with pytest.raises(PrivilegeViolation):
        queue.handoff(
            colleague_id and make_actor(roles=("teacher",), actor_id=colleague_id),
            item.item_id,
            to_owner_id=owner.actor_id,
            reason="not owner",
        )
    transferred = queue.handoff(
        owner,
        item.item_id,
        to_owner_id=colleague_id,
        reason="Attendance officer is on leave",
        now=AS_OF,
    )
    assert transferred.owner_id == colleague_id
    assert transferred.decision_log[-1].event == "handoff"
    assert transferred.decision_log[-1].note == "Attendance officer is on leave"

    # Non-gate internal work can start and complete directly.
    teacher = make_actor(roles=("teacher",))
    internal = queue.create(
        teacher,
        title="Prepare Grade 8 attendance summary",
        source="request",
        requires_gate=False,
        now=AS_OF,
    )
    started = queue.start(teacher, internal.item_id, now=AS_OF)
    assert started.status is WorkItemStatus.IN_PROGRESS
    noted = queue.add_note(teacher, internal.item_id, "Waiting on roster check", now=AS_OF)
    assert noted.decision_log[-1].event == "note"
    finished = queue.complete(teacher, internal.item_id, note="Summary ready", now=AS_OF)
    assert finished.status is WorkItemStatus.DONE
    assert finished.decision_log[-1].outbox_id is None


def _spec() -> ArtifactSpec:
    return ArtifactSpec(
        artifact_id="attendance-summary-2026-12-10",
        title="Attendance Summary",
        title_ar="ملخص الحضور",
        subtitle="Grade 8 · Week of 7 December 2026",
        subtitle_ar="الصف الثامن · أسبوع 7 ديسمبر 2026",
        sections=(
            ArtifactSection(
                heading="Summary",
                heading_ar="الملخص",
                paragraphs=("Effective absence days follow the school calendar.",),
                paragraphs_ar=("تُحسب أيام الغياب الفعلية وفق تقويم المدرسة.",),
                bullets=("Day 1 notice staged for review.",),
                bullets_ar=("تم تجهيز إشعار اليوم الأول للمراجعة.",),
                table=(
                    ("Measure", "Value"),
                    ("Students reviewed", "12"),
                ),
            ),
            ArtifactSection(heading="Next steps", heading_ar="الخطوات التالية"),
        ),
        branding=ArtifactBranding(
            school_name="Synthetic School Alpha",
            school_name_ar="مدرسة ألفا الاصطناعية",
            logo_text="ALPHA",
            primary_color="#0F4C5C",
            footer_note="For staff review",
        ),
        provenance=ArtifactProvenance(
            source_refs=("attendance_logs:2026-12-10", "sis:students"),
            generated_by="Alan",
            generated_at=AS_OF.isoformat(),
            evidence_ids=("ev_000009",),
        ),
    )


def test_all_artifact_formats_are_deterministic_branded_bilingual_with_provenance():
    spec = _spec()
    footer = spec.footer_text()
    footer_ar = spec.footer_text_ar()
    assert "Synthetic School Alpha" in footer
    assert "Sources: attendance_logs:2026-12-10, sis:students" in footer
    assert "Generated by Alan" in footer
    assert "ev_000009" in footer
    assert "تم الإنشاء بواسطة Alan" in footer_ar

    for fmt in SUPPORTED_FORMATS:
        first = export_artifact(spec, fmt)
        second = export_artifact(spec, fmt)
        assert first.artifact_format == fmt
        assert first.filename.endswith("." + fmt)
        assert first.byte_size == len(first.content) > 0
        assert first.checksum == hashlib.sha256(first.content).hexdigest()
        assert first.content == second.content
        assert first.checksum == second.checksum

    html_file = export_artifact(spec, "html")
    html = html_file.content.decode("utf-8")
    assert 'lang="en"' in html and 'dir="ltr"' in html
    assert "Attendance Summary" in html and "ملخص الحضور" in html
    assert "Synthetic School Alpha" in html and "مدرسة ألفا الاصطناعية" in html
    assert footer in html and footer_ar in html
    assert "#0F4C5C" in html
    assert "data-provenance=\"true\"" in html
    assert "Students reviewed" in html and "12" in html
    assert "<table>" in html

    expected_parts = {
        "docx": {
            "word/document.xml",
            "word/footer1.xml",
            "word/_rels/document.xml.rels",
            "[Content_Types].xml",
        },
        "pptx": {
            "ppt/presentation.xml",
            "ppt/slides/slide1.xml",
            "ppt/_rels/presentation.xml.rels",
            "[Content_Types].xml",
        },
        "xlsx": {
            "xl/workbook.xml",
            "xl/worksheets/sheet1.xml",
            "xl/styles.xml",
            "xl/_rels/workbook.xml.rels",
            "[Content_Types].xml",
        },
    }
    for fmt, parts in expected_parts.items():
        exported = export_artifact(spec, fmt)
        assert zipfile.is_zipfile(io.BytesIO(exported.content))
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            names = set(archive.namelist())
            assert parts.issubset(names)
            combined = ""
            for name in sorted(names):
                raw = archive.read(name).decode("utf-8")
                ET.fromstring(raw)  # every part is well-formed XML
                combined += raw
        assert "Attendance Summary" in combined
        assert "ملخص الحضور" in combined
        assert "Synthetic School Alpha" in combined
        assert "مدرسة ألفا الاصطناعية" in combined
        assert "Generated by Alan" in combined
        assert "attendance_logs:2026-12-10" in combined
        assert "تم الإنشاء بواسطة Alan" in combined

    pdf = export_artifact(spec, "pdf").content
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"startxref" in pdf
    assert b"/Producer (Alan)" in pdf
    assert b"Generated by Alan" in pdf
    assert b"attendance_logs:2026-12-10" in pdf
    assert spec.title_ar.encode("utf-16-be").hex().upper().encode("ascii") in pdf
    assert spec.branding.school_name_ar.encode("utf-16-be").hex().upper().encode("ascii") in pdf


def test_artifact_validation_fails_closed():
    spec = _spec()
    with pytest.raises(ArtifactError):
        export_artifact(spec, "exe")
    with pytest.raises(ArtifactError):
        ArtifactProvenance(source_refs=(), generated_at=AS_OF.isoformat())
    with pytest.raises(ArtifactError):
        ArtifactProvenance(source_refs=("sis:students",), generated_at="not-a-date")
    with pytest.raises(ArtifactError):
        ArtifactBranding(school_name="Synthetic", primary_color="blue")
    with pytest.raises(ArtifactError):
        ArtifactSpec(
            title="x",
            sections=(),
            branding=spec.branding,
            provenance=spec.provenance,
        )
