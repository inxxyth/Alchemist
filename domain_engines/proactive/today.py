"""Live, role-scoped Today projection computed from records (never canned)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, TenantViolation
from data.csdm.schema import SyntheticDataset
from gate.action_classifier import CLASSROOM_REVISION_WORKSHEET, GMAIL_REPLY_DRAFT, OUTLOOK_REPLY, TEAMS_REPLY, WHATSAPP_REPLY, actor_is_authorised_approver
from gate.approvals import ApprovalService
from domain_engines.proactive.rhythm import RhythmError, SchoolRhythm

BUCKETS = ("DECIDE_NOW", "APPROVE", "REVIEW_TODAY", "FYI", "WATCHING")
BUCKET_ORDER = {name: idx for idx, name in enumerate(BUCKETS)}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Signal:
    signal_id: str
    group_id: str
    school_id: str
    role_ids: tuple[str, ...]
    section_id: Optional[str]
    bucket: str
    title: str
    summary: str
    why_seeing_this: str
    source_type: str
    source_id: str
    priority_score: float
    created_at: str

    def __post_init__(self) -> None:
        if self.bucket not in BUCKET_ORDER:
            raise ValueError(f"unknown Today bucket: {self.bucket!r}")
        if not self.why_seeing_this.strip():
            raise ValueError("every signal must explain why the actor sees it")
        if not self.source_id.strip():
            raise ValueError("every signal must link to a source object")


@dataclass(frozen=True)
class Task:
    task_id: str
    group_id: str
    school_id: str
    title: str
    owner_role: str
    owner_actor_id: Optional[str]
    status: str
    due_date: str
    source_type: str
    source_id: str
    section_id: Optional[str] = None
    evidence_ids: tuple[str, ...] = ()
    created_at: str = ""


@dataclass(frozen=True)
class TodayCard:
    card_id: str
    bucket: str
    title: str
    summary: str
    why_seeing_this: str
    source_type: str
    source_id: str
    priority: float
    created_at: str
    approval_id: Optional[str] = None
    evidence_ids: tuple[str, ...] = ()
    due_date: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "bucket": self.bucket,
            "title": self.title,
            "summary": self.summary,
            "why_seeing_this": self.why_seeing_this,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "priority": self.priority,
            "created_at": self.created_at,
            "approval_id": self.approval_id,
            "evidence_ids": list(self.evidence_ids),
            "due_date": self.due_date,
        }


@dataclass(frozen=True)
class TodayView:
    actor_id: str
    group_id: str
    school_id: str
    generated_at: str
    cards: tuple[TodayCard, ...]
    counts: Mapping[str, int]
    empty: bool
    empty_message: Optional[str]
    school_day: Optional[bool] = None
    rhythm_note: Optional[str] = None
    local_date: Optional[str] = None

    def cards_for(self, bucket: str) -> tuple[TodayCard, ...]:
        return tuple(c for c in self.cards if c.bucket == bucket)

    def to_dict(self) -> dict[str, Any]:
        return {
            "actor_id": self.actor_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "generated_at": self.generated_at,
            "cards": [c.to_dict() for c in self.cards],
            "counts": dict(self.counts),
            "empty": self.empty,
            "empty_message": self.empty_message,
            "school_day": self.school_day,
            "rhythm_note": self.rhythm_note,
            "local_date": self.local_date,
        }


def _actor_scope_allows(
    actor: ActorContext,
    *,
    group_id: str,
    school_id: str,
    section_id: Optional[str],
) -> bool:
    if actor.group_id != group_id or actor.school_id != school_id:
        return False
    if actor.has_scope(f"school:{actor.school_id}"):
        return True
    if section_id is not None and actor.has_scope(f"section:{section_id}"):
        return True
    return False


def _signal_visible(actor: ActorContext, signal: Signal) -> bool:
    if actor.actor_type != "staff":
        return False
    if not _actor_scope_allows(
        actor,
        group_id=signal.group_id,
        school_id=signal.school_id,
        section_id=signal.section_id,
    ):
        return False
    if "all_staff" in signal.role_ids:
        return True
    return any(role in actor.role_ids for role in signal.role_ids)


def attendance_ladder_signals(
    dataset: SyntheticDataset,
    *,
    group_id: str,
    school_id: str,
    day3_threshold: int = 3,
    day6_threshold: int = 6,
) -> tuple[Signal, ...]:
    """Compute attendance-ladder signals deterministically from CSDM events."""
    absences: dict[str, set[str]] = {}
    for event in sorted(dataset.attendance_events, key=lambda e: e.event_id):
        if (
            event.group_id != group_id
            or event.school_id != school_id
            or event.code != "A"
        ):
            continue
        absences.setdefault(event.student_id, set()).add(event.session_date)
    section_labels = {
        s.section_id: s.label
        for s in dataset.sections
        if s.group_id == group_id and s.school_id == school_id
    }
    signals: list[Signal] = []
    for student_id in sorted(absences):
        days = len(absences[student_id])
        if days < day3_threshold:
            continue
        student = next(
            (
                s
                for s in dataset.students
                if s.student_id == student_id
                and s.group_id == group_id
                and s.school_id == school_id
            ),
            None,
        )
        if student is None:
            continue
        label = section_labels.get(student.section_id, student.section_id)
        bucket = "DECIDE_NOW" if days >= day6_threshold else "REVIEW_TODAY"
        notices: list[str] = []
        if days >= day3_threshold:
            notices.append("Day 3")
        if days >= day6_threshold:
            notices.append("Day 6")
        signals.append(
            Signal(
                signal_id=f"sig-att-ladder-{student.student_id}",
                group_id=group_id,
                school_id=school_id,
                role_ids=(
                    "attendance_officer",
                    "head_of_year",
                    "principal",
                    "teacher",
                ),
                section_id=student.section_id,
                bucket=bucket,
                title=(
                    f"Effective absence threshold reached for "
                    f"{student.display_name} ({label})"
                ),
                summary=(
                    f"{days} effective absence days in the term; "
                    f"notice stage(s): {', '.join(notices)}."
                ),
                why_seeing_this=(
                    f"Computed from {days} distinct unexcused absence dates for "
                    f"student {student.student_id} in section {label}; ladder "
                    f"thresholds are {day3_threshold} and {day6_threshold} days."
                ),
                source_type="student_attendance_ladder",
                source_id=f"{student.student_id}:{label}",
                priority_score=round(min(100.0, 10.0 * days), 2),
                created_at=dataset.as_of.isoformat(),
            )
        )
    return tuple(sorted(signals, key=lambda s: s.signal_id))


class TodayService:
    def __init__(
        self,
        *,
        signals: Sequence[Signal] = (),
        approvals: Optional[ApprovalService] = None,
        tasks: Sequence[Task] = (),
        clock: Callable[[], datetime] = _utcnow,
        rhythm: Optional[SchoolRhythm] = None,
    ) -> None:
        self._signals = tuple(signals)
        self._approvals = approvals
        self._tasks = tuple(tasks)
        self._clock = clock
        self._rhythm = rhythm

    def build(
        self, actor: ActorContext, *, now: Optional[datetime] = None
    ) -> TodayView:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("Today requires a timezone-aware clock")
        school_day: Optional[bool] = None
        rhythm_note: Optional[str] = None
        local_date: Optional[str] = None
        if self._rhythm is not None:
            if (
                self._rhythm.group_id != actor.group_id
                or self._rhythm.school_id != actor.school_id
            ):
                raise TenantViolation("school rhythm does not match the actor tenant")
            local_day = self._rhythm.local_date(ts)
            local_date = local_day.isoformat()
            school_day = self._rhythm.is_school_day(ts)
            if school_day:
                rhythm_note = "School day"
            else:
                try:
                    next_day = self._rhythm.next_school_day(local_day).isoformat()
                except RhythmError:
                    next_day = "not scheduled"
                rhythm_note = (
                    f"Not a school day. Next school day: {next_day}."
                )
        if actor.actor_type != "staff":
            cards: list[TodayCard] = []
        else:
            cards = []
            for signal in self._signals:
                if signal.bucket not in BUCKET_ORDER:
                    continue
                if not _signal_visible(actor, signal):
                    continue
                cards.append(
                    TodayCard(
                        card_id=signal.signal_id,
                        bucket=signal.bucket,
                        title=signal.title,
                        summary=signal.summary,
                        why_seeing_this=signal.why_seeing_this,
                        source_type=signal.source_type,
                        source_id=signal.source_id,
                        priority=signal.priority_score,
                        created_at=signal.created_at,
                    )
                )
            if self._approvals is not None:
                for approval in self._approvals.list_pending(actor):
                    if not actor_is_authorised_approver(
                        actor,
                        action_type=approval.action_type,
                        action_class=approval.action_class,
                    ):
                        continue
                    cards.append(
                        TodayCard(
                            card_id=f"today-approval-{approval.id}",
                            bucket="APPROVE",
                            title={
                                CLASSROOM_REVISION_WORKSHEET: "Review revision worksheet",
                                GMAIL_REPLY_DRAFT: "Review Gmail reply",
                                WHATSAPP_REPLY: "Review WhatsApp reply",
                                OUTLOOK_REPLY: "Review Outlook reply",
                                TEAMS_REPLY: "Review Microsoft Teams reply",
                            }.get(
                                approval.action_type, f"Approval waiting: {approval.action_type}",
                            ),
                            summary=approval.recommendation
                            or f"Staged {approval.action_class.value} action awaits a named human.",
                            why_seeing_this=(
                                f"Staged for {approval.school_id} with status "
                                f"{approval.status.value}; a named human with "
                                "authority must decide it."
                            ),
                            source_type="approval",
                            source_id=approval.id,
                            priority=90.0,
                            created_at=(
                                approval.created_at.isoformat()
                                if approval.created_at
                                else ts.isoformat()
                            ),
                            approval_id=approval.id,
                            evidence_ids=approval.evidence_ids,
                        )
                    )
            for task in self._tasks:
                if task.group_id != actor.group_id or task.school_id != actor.school_id:
                    continue
                if task.status.upper() not in ("OPEN", "IN_PROGRESS"):
                    continue
                if not _actor_scope_allows(
                    actor,
                    group_id=task.group_id,
                    school_id=task.school_id,
                    section_id=task.section_id,
                ):
                    continue
                if (
                    task.owner_actor_id != actor.actor_id
                    and task.owner_role not in actor.role_ids
                    and "all_staff" not in (task.owner_role,)
                ):
                    continue
                cards.append(
                    TodayCard(
                        card_id=f"today-task-{task.task_id}",
                        bucket="REVIEW_TODAY",
                        title=task.title,
                        summary=f"Task owned by {task.owner_role}; due {task.due_date}.",
                        why_seeing_this=(
                            f"You are assigned or role-eligible for task "
                            f"{task.task_id} sourced from {task.source_type} "
                            f"{task.source_id}."
                        ),
                        source_type=task.source_type,
                        source_id=task.source_id,
                        priority=50.0,
                        created_at=task.created_at or ts.isoformat(),
                        evidence_ids=task.evidence_ids,
                        due_date=task.due_date,
                    )
                )
        cards.sort(key=lambda c: (BUCKET_ORDER[c.bucket], -c.priority, c.card_id))
        counts = {name: 0 for name in BUCKETS}
        for card in cards:
            counts[card.bucket] += 1
        empty = not cards
        return TodayView(
            actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            generated_at=ts.isoformat(),
            cards=tuple(cards),
            counts=counts,
            empty=empty,
            empty_message="No items need your attention right now." if empty else None,
            school_day=school_day,
            rhythm_note=rhythm_note,
            local_date=local_date,
        )
