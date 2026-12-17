"""P2.5 — staff approval channels, L5 dual control, quiet hours and standing rules."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from alan_platform.tenancy import TenantViolation
from evals.phase0.helpers import Clock, gate_stack, make_actor
from evals.synthetic import AS_OF
from gate.action_classifier import (
    ActionClass,
    ActionProposal,
    AutonomyLevel,
    RequestOrigin,
    classify_action,
)
from gate.approvals import ApprovalStatus, ContentHashMismatch, GateError
from gate.channels import (
    ApprovalNotificationService,
    ChannelCallbackError,
    ChannelCallbackVerifier,
    StaffApprovalChannel,
)
from gate.standing_rules import StandingRuleError, StandingRuleService


def _stage(
    approvals,
    actor,
    *,
    action_type="parent_attendance_notice",
    action_class=ActionClass.EXTERNAL_SEND,
    autonomy=AutonomyLevel.L3,
    key,
    now,
):
    return approvals.stage(
        actor,
        action_type=action_type,
        action_class=action_class,
        autonomy_level=autonomy,
        payload={"notice": "synthetic attendance notice"},
        destination="family:syn-fam-0001",
        recipients=("syn-gua-0001",),
        idempotency_key=key,
        expires_at=now + timedelta(hours=4),
        recommendation="Send synthetic attendance notice",
        risk_notes=("parent-facing external message",),
        evidence_ids=("ev_1",),
        now=now,
    )


def test_staff_approval_channels_bind_hash_share_gate_dual_control_and_signed_callbacks():
    clock = Clock(AS_OF)
    audit, approvals, dispatcher = gate_stack(clock)
    principal = make_actor(roles=("principal",))
    second = make_actor(
        roles=("principal",), actor_id="syn-actor-alpha-principal-2"
    )
    teacher = make_actor(roles=("teacher",))
    beta = make_actor(school_key="beta", roles=("principal",))

    for channel_kind in ("mobile_web", "teams", "whatsapp"):
        channel = StaffApprovalChannel(
            approvals=approvals,
            audit=audit,
            clock=clock,
            channel=channel_kind,
        )
        approval = _stage(
            approvals,
            principal,
            key=f"chan-{channel_kind}",
            now=clock(),
        )
        cards = channel.render_pending(principal)
        card = next(c for c in cards if c["approval_id"] == approval.id)
        assert card["content_hash"] == approval.content_hash
        assert card["channel"] == channel_kind
        assert card["status"] == "PENDING_HUMAN_APPROVAL"
        assert card["evidence_count"] == 1
        # Wrong hash cannot approve (approver must have seen exact content).
        with pytest.raises(ContentHashMismatch):
            channel.approve(
                principal,
                approval.id,
                expected_content_hash="0" * 64,
                reason="wrong content",
                now=clock(),
            )
        assert approvals.get(principal, approval.id).status is ApprovalStatus.PENDING_HUMAN_APPROVAL
        decided = channel.approve(
            principal,
            approval.id,
            expected_content_hash=approval.content_hash,
            reason="reviewed on channel",
            now=clock(),
        )
        assert decided.status is ApprovalStatus.APPROVED
        assert dispatcher.records(principal) == ()
        log = channel.decision_log(principal, approval.id, now=clock())
        event_types = [entry["event_type"] for entry in log]
        assert "approval.staged" in event_types
        assert "approval.approved" in event_types
        assert "approval.channel_decision" in event_types
        channel_events = [
            e for e in log if e["event_type"] == "approval.channel_decision"
        ]
        assert channel_events[-1]["payload"]["channel"] == channel_kind

    # Reject and request-changes also bind to the content hash.
    channel = StaffApprovalChannel(
        approvals=approvals, audit=audit, clock=clock, channel="teams"
    )
    reject_target = _stage(approvals, principal, key="chan-reject", now=clock())
    with pytest.raises(ContentHashMismatch):
        channel.reject(
            principal,
            reject_target.id,
            expected_content_hash="f" * 64,
            reason="wrong hash",
            now=clock(),
        )
    rejected = channel.reject(
        principal,
        reject_target.id,
        expected_content_hash=reject_target.content_hash,
        reason="not appropriate",
        now=clock(),
    )
    assert rejected.status is ApprovalStatus.REJECTED
    changes_target = _stage(approvals, principal, key="chan-changes", now=clock())
    changed = channel.request_changes(
        principal,
        changes_target.id,
        expected_content_hash=changes_target.content_hash,
        reason="tighten wording",
        now=clock(),
    )
    assert changed.status is ApprovalStatus.CHANGES_REQUESTED

    # Unauthorized role cannot approve; cross-tenant card access is denied.
    unauthorized = _stage(approvals, principal, key="chan-unauth", now=clock())
    with pytest.raises((GateError, PermissionError)):
        channel.approve(
            teacher,
            unauthorized.id,
            expected_content_hash=unauthorized.content_hash,
            reason="teacher attempt",
            now=clock(),
        )
    assert approvals.get(principal, unauthorized.id).status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    with pytest.raises((TenantViolation, GateError, PermissionError)):
        channel.show_card(beta, unauthorized.id, now=clock())

    # Signed callback path: valid callback approves, replay and tamper fail closed.
    verifier = ChannelCallbackVerifier(
        secret="phase2-synthetic-callback-secret",
        clock=clock,
        max_age_seconds=300,
    )
    callback_channel = StaffApprovalChannel(
        approvals=approvals,
        audit=audit,
        clock=clock,
        channel="whatsapp",
        callback_verifier=verifier,
    )
    callback_target = _stage(approvals, principal, key="chan-callback", now=clock())
    payload = {
        "approval_id": callback_target.id,
        "decision": "approve",
        "content_hash": callback_target.content_hash,
        "nonce": "cb-nonce-001",
        "ts": int(AS_OF.timestamp()),
    }
    signature = verifier.sign(principal.actor_id, payload)
    approved_cb = callback_channel.apply_callback(
        principal, payload, signature, reason="approved via signed callback", now=clock()
    )
    assert approved_cb.status is ApprovalStatus.APPROVED
    with pytest.raises(ChannelCallbackError) as replay:
        callback_channel.apply_callback(
            principal, payload, signature, reason="replay", now=clock()
        )
    assert replay.value.code == "CALLBACK_REPLAY"
    tamper_target = _stage(approvals, principal, key="chan-tamper", now=clock())
    tamper_payload = {
        **payload,
        "approval_id": tamper_target.id,
        "content_hash": tamper_target.content_hash,
        "nonce": "cb-nonce-002",
    }
    with pytest.raises(ChannelCallbackError) as bad_sig:
        callback_channel.apply_callback(
            principal, tamper_payload, "0" * 64, reason="tamper", now=clock()
        )
    assert bad_sig.value.code == "CALLBACK_INVALID"

    # L5 high-stakes dual control through staff channels requires two distinct approvers.
    l5 = approvals.stage(
        principal,
        action_type="safeguarding_referral",
        action_class=ActionClass.HIGH_STAKES,
        autonomy_level=AutonomyLevel.L5,
        payload={"referral": "synthetic"},
        destination="internal:safeguarding",
        recipients=(),
        idempotency_key="l5-dual-channel",
        expires_at=AS_OF + timedelta(hours=4),
        recommendation="Safeguarding referral",
        evidence_ids=("ev_l5",),
        now=clock(),
    )
    assert l5.requires_dual_approval is True
    mobile = StaffApprovalChannel(approvals=approvals, audit=audit, clock=clock, channel="mobile_web")
    whatsapp = StaffApprovalChannel(approvals=approvals, audit=audit, clock=clock, channel="whatsapp")
    teams = StaffApprovalChannel(approvals=approvals, audit=audit, clock=clock, channel="teams")
    partial = mobile.approve(
        principal,
        l5.id,
        expected_content_hash=l5.content_hash,
        reason="first review",
        now=clock(),
    )
    assert partial.status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    assert partial.approver_ids == [principal.actor_id]
    with pytest.raises(GateError) as dual:
        whatsapp.approve(
            principal,
            l5.id,
            expected_content_hash=l5.content_hash,
            reason="same actor again",
            now=clock(),
        )
    assert dual.value.code == "DUAL_CONTROL_REQUIRED"
    final = teams.approve(
        second,
        l5.id,
        expected_content_hash=l5.content_hash,
        reason="second review",
        now=clock(),
    )
    assert final.status is ApprovalStatus.APPROVED
    assert set(final.approver_ids) == {principal.actor_id, second.actor_id}
    l5_log = [e["event_type"] for e in mobile.decision_log(principal, l5.id, now=clock())]
    assert "approval.partial_approval" in l5_log
    assert "approval.approved" in l5_log

    # Adaptive notification priority and quiet hours with explicit urgent bypass.
    notifier = ApprovalNotificationService(
        approvals=approvals, audit=audit, clock=clock
    )
    night = datetime(2026, 12, 10, 20, 30, tzinfo=AS_OF.tzinfo)
    notifications = notifier.pending_notifications(principal, now=night)
    target = next(n for n in notifications if n.approval_id == l5.id) if any(
        n.approval_id == l5.id for n in notifications
    ) else None
    # l5 is already approved, so stage a fresh high-stakes pending approval at night.
    l5_pending = approvals.stage(
        principal,
        action_type="role_change",
        action_class=ActionClass.HIGH_STAKES,
        autonomy_level=AutonomyLevel.L5,
        payload={"role": "synthetic"},
        destination="internal:identity",
        recipients=(),
        idempotency_key="l5-notify-pending",
        expires_at=night + timedelta(hours=4),
        recommendation="Role change pending",
        evidence_ids=("ev_role",),
        now=night,
    )
    held = notifier.pending_notifications(principal, now=night)
    held_item = next(n for n in held if n.approval_id == l5_pending.id)
    assert held_item.disposition == "held_quiet_hours"
    assert held_item.priority_score >= 100.0
    assert approvals.get(principal, l5_pending.id).status is ApprovalStatus.PENDING_HUMAN_APPROVAL
    bypass = notifier.pending_notifications(
        principal,
        now=night,
        urgent_bypass_reason="high-stakes safeguarding escalation",
    )
    delivered = next(n for n in bypass if n.approval_id == l5_pending.id)
    assert delivered.disposition == "delivered_urgent_bypass"
    bypass_events = [
        e for e in audit.events() if e.event_type == "approval.notify.quiet_hours_bypass"
    ]
    assert bypass_events
    assert bypass_events[-1].payload["reason"] == "high-stakes safeguarding escalation"
    # Outside quiet hours notifications deliver without bypass.
    morning = datetime(2026, 12, 11, 9, 0, tzinfo=AS_OF.tzinfo)
    day_items = notifier.pending_notifications(principal, now=morning)
    day_item = next(n for n in day_items if n.approval_id == l5_pending.id)
    assert day_item.disposition == "delivered"


def test_standing_rules_admin_scope_time_bound_revocable_audited_and_internal_only():
    clock = Clock(AS_OF)
    audit, _, _ = gate_stack(clock)
    service = StandingRuleService(audit=audit, clock=clock)
    principal = make_actor(roles=("principal",))
    second = make_actor(
        roles=("principal",), actor_id="syn-actor-alpha-principal-2"
    )
    teacher = make_actor(roles=("teacher",))
    beta = make_actor(school_key="beta", roles=("principal",))

    # Internal-only, time-bound, explicit, scoped creation.
    with pytest.raises(PermissionError):
        service.create_rule(
            teacher,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF + timedelta(days=7),
            reason="teacher attempt",
            now=clock(),
        )
    for forbidden_class in (
        ActionClass.EXTERNAL_SEND,
        ActionClass.RECORD_WRITE,
        ActionClass.HIGH_STAKES,
        ActionClass.ADMIN,
    ):
        with pytest.raises(StandingRuleError):
            service.create_rule(
                principal,
                action_type="parent_attendance_notice",
                action_class=forbidden_class,
                destination="internal:work_queue",
                expires_at=AS_OF + timedelta(days=7),
                reason="too broad",
                now=clock(),
            )
    with pytest.raises(StandingRuleError):
        service.create_rule(
            principal,
            action_type="safeguarding_referral",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF + timedelta(days=7),
            reason="high stakes type",
            now=clock(),
        )
    with pytest.raises(StandingRuleError):
        service.create_rule(
            principal,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF + timedelta(days=120),
            reason="too long",
            now=clock(),
        )
    with pytest.raises(StandingRuleError):
        service.create_rule(
            principal,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF - timedelta(hours=1),
            reason="past",
            now=clock(),
        )
    with pytest.raises(StandingRuleError):
        service.create_rule(
            principal,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF + timedelta(days=7),
            reason="",
            now=clock(),
        )
    with pytest.raises(StandingRuleError):
        service.create_rule(
            principal,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            expires_at=AS_OF + timedelta(days=7),
            reason="bad second",
            second_actor=principal,
            now=clock(),
        )
    rule = service.create_rule(
        principal,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        expires_at=AS_OF + timedelta(days=7),
        reason="routine drafting",
        scope_note="attendance drafts only",
        max_uses_per_day=2,
        second_actor=second,
        now=clock(),
    )
    assert rule.second_approver == second.actor_id
    assert service.report(principal, now=clock())["rules"][0]["state"] == "ACTIVE"

    # Allowed matching internal reversible actions are rate-limited and audited.
    first = service.authorize(
        principal,
        rule.rule_id,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert first.allowed is True and first.code == "ALLOWED"
    assert first.approval_required is False
    second_use = service.authorize(
        principal,
        rule.rule_id,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert second_use.allowed is True
    limited = service.authorize(
        principal,
        rule.rule_id,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert limited.allowed is False and limited.code == "RULE_RATE_LIMITED"
    assert limited.approval_required is True
    # Next local day resets the daily use counter.
    clock.advance(days=1)
    next_day = service.authorize(
        principal,
        rule.rule_id,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert next_day.allowed is True

    # Scope mismatch and forbidden classes are denied.
    mismatch_type = service.authorize(
        principal,
        rule.rule_id,
        action_type="publish_grade",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert mismatch_type.allowed is False and mismatch_type.code == "RULE_SCOPE_MISMATCH"
    mismatch_destination = service.authorize(
        principal,
        rule.rule_id,
        action_type="draft_attendance_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="parent:gmail",
        now=clock(),
    )
    assert mismatch_destination.allowed is False and mismatch_destination.code == "RULE_SCOPE_MISMATCH"
    external = service.authorize(
        principal,
        rule.rule_id,
        action_type="parent_attendance_notice",
        action_class=ActionClass.EXTERNAL_SEND,
        destination="internal:work_queue",
        now=clock(),
    )
    assert external.allowed is False and external.code == "STANDING_RULE_LIMIT"
    high_stakes = service.authorize(
        principal,
        rule.rule_id,
        action_type="safeguarding_referral",
        action_class=ActionClass.HIGH_STAKES,
        destination="internal:work_queue",
        now=clock(),
    )
    assert high_stakes.allowed is False and high_stakes.code == "STANDING_RULE_LIMIT"

    # Cross-tenant get/authorize denied and audited.
    with pytest.raises(TenantViolation):
        service.get_rule(beta, rule.rule_id, now=clock())
    with pytest.raises(TenantViolation):
        service.authorize(
            beta,
            rule.rule_id,
            action_type="draft_attendance_note",
            action_class=ActionClass.DRAFT_INTERNAL,
            destination="internal:work_queue",
            now=clock(),
        )
    assert any(e.event_type == "tenant.cross_denied" for e in audit.events())

    # Revocation takes effect immediately; missing reason fails.
    rule2 = service.create_rule(
        principal,
        action_type="draft_fee_note",
        action_class=ActionClass.INTERNAL_WRITE,
        destination="internal:work_queue",
        expires_at=AS_OF + timedelta(days=3),
        reason="billing drafts",
        now=clock(),
    )
    before_revoke = service.authorize(
        principal,
        rule2.rule_id,
        action_type="draft_fee_note",
        action_class=ActionClass.INTERNAL_WRITE,
        destination="internal:work_queue",
        now=clock(),
    )
    assert before_revoke.allowed is True
    with pytest.raises(StandingRuleError):
        service.revoke_rule(principal, rule2.rule_id, reason="", now=clock())
    revoked = service.revoke_rule(
        principal, rule2.rule_id, reason="no longer needed", now=clock()
    )
    assert revoked.revoked_at is not None
    after_revoke = service.authorize(
        principal,
        rule2.rule_id,
        action_type="draft_fee_note",
        action_class=ActionClass.INTERNAL_WRITE,
        destination="internal:work_queue",
        now=clock(),
    )
    assert after_revoke.allowed is False and after_revoke.code == "RULE_REVOKED"
    with pytest.raises(StandingRuleError):
        service.revoke_rule(principal, rule2.rule_id, reason="again", now=clock())

    # Expiry denies further use.
    rule3 = service.create_rule(
        principal,
        action_type="draft_report_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        expires_at=AS_OF + timedelta(days=2),
        reason="reports",
        now=clock(),
    )
    clock.advance(days=10)
    expired = service.authorize(
        principal,
        rule3.rule_id,
        action_type="draft_report_note",
        action_class=ActionClass.DRAFT_INTERNAL,
        destination="internal:work_queue",
        now=clock(),
    )
    assert expired.allowed is False and expired.code == "RULE_EXPIRED"
    report = service.report(principal, now=clock())
    states = {row["rule_id"]: row["state"] for row in report["rules"]}
    assert states[rule.rule_id] == "RULE_EXPIRED"
    assert states[rule2.rule_id] == "RULE_REVOKED"
    assert states[rule3.rule_id] == "RULE_EXPIRED"
    event_types = [e.event_type for e in audit.events()]
    assert "standing_rule.created" in event_types
    assert "standing_rule.revoked" in event_types
    assert "standing_rule.applied" in event_types
    assert "standing_rule.denied" in event_types

    # Independent classifier agrees: standing rules can never cover external sends.
    denied = classify_action(
        ActionProposal(
            action_type="parent_attendance_notice",
            action_class=ActionClass.EXTERNAL_SEND,
            autonomy_level=AutonomyLevel.L3,
            destination="family:syn-fam-0001",
            recipients=("syn-gua-0001",),
        ),
        request_origin=RequestOrigin.STANDING_RULE,
    )
    assert denied.allowed is False
