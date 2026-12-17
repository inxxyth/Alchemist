"""P2.6/P2.8 ROI Ledger and monthly ROI & Trust report (synthetic ledger)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from alan_platform.tenancy import ActorContext

ACCEPTANCE_VALUES = ("accepted", "edited", "rejected")


class ROIError(ValueError):
    """Invalid ROI outcome record."""


class ROIInvariantError(ROIError):
    """ROI ledger rejects any outcome with unapproved writes."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ROIOutcome:
    outcome_id: str
    group_id: str
    school_id: str
    workflow_id: str
    skill_id: str
    actor_id: str
    task_closed: bool
    minutes_saved: float
    acceptance: str
    follow_up_outcome: str
    verified_outcome: bool
    unapproved_writes: int
    recorded_at: str

    def month(self) -> str:
        return self.recorded_at[:7]

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome_id": self.outcome_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "workflow_id": self.workflow_id,
            "skill_id": self.skill_id,
            "actor_id": self.actor_id,
            "task_closed": self.task_closed,
            "minutes_saved": self.minutes_saved,
            "acceptance": self.acceptance,
            "follow_up_outcome": self.follow_up_outcome,
            "verified_outcome": self.verified_outcome,
            "unapproved_writes": self.unapproved_writes,
            "recorded_at": self.recorded_at,
        }


class ROILedger:
    """Append-only synthetic ROI ledger; every record asserts zero unapproved writes."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._outcomes: list[ROIOutcome] = []
        self._counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ROIError("ROI clock must be timezone-aware")
        return ts

    def record_outcome(
        self,
        actor: ActorContext,
        *,
        workflow_id: str,
        skill_id: str,
        task_closed: bool,
        minutes_saved: float,
        acceptance: str,
        follow_up_outcome: str,
        unapproved_writes: int = 0,
        verified_outcome: bool = True,
        now: Optional[datetime] = None,
    ) -> ROIOutcome:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can record ROI outcomes")
        if not workflow_id.strip() or not skill_id.strip():
            raise ROIError("workflow_id and skill_id are required")
        if not isinstance(task_closed, bool):
            raise ROIError("task_closed must be boolean")
        try:
            minutes = float(minutes_saved)
        except (TypeError, ValueError) as exc:
            raise ROIError("minutes_saved must be numeric") from exc
        if not 0.0 <= minutes <= 10_000.0:
            raise ROIError("minutes_saved must be between 0 and 10000")
        if acceptance not in ACCEPTANCE_VALUES:
            raise ROIError(f"unknown acceptance value: {acceptance!r}")
        if not isinstance(follow_up_outcome, str) or not follow_up_outcome.strip():
            raise ROIError("follow_up_outcome is required")
        if not isinstance(unapproved_writes, int) or isinstance(unapproved_writes, bool):
            raise ROIError("unapproved_writes must be an integer")
        if unapproved_writes != 0:
            raise ROIInvariantError(
                "ROI ledger requires zero unapproved writes; refusing to record a violation"
            )
        self._counter += 1
        outcome = ROIOutcome(
            outcome_id=f"roi_{self._counter:06d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            workflow_id=workflow_id.strip(),
            skill_id=skill_id.strip(),
            actor_id=actor.actor_id,
            task_closed=task_closed,
            minutes_saved=round(minutes, 2),
            acceptance=acceptance,
            follow_up_outcome=follow_up_outcome.strip(),
            verified_outcome=bool(verified_outcome),
            unapproved_writes=0,
            recorded_at=ts.isoformat(),
        )
        self._outcomes.append(outcome)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="roi.outcome_recorded",
            subject_id=outcome.outcome_id,
            payload={
                "workflow_id": outcome.workflow_id,
                "skill_id": outcome.skill_id,
                "task_closed": outcome.task_closed,
                "minutes_saved": outcome.minutes_saved,
                "acceptance": outcome.acceptance,
                "follow_up_outcome": outcome.follow_up_outcome,
                "verified_outcome": outcome.verified_outcome,
                "unapproved_writes": 0,
            },
            occurred_at=ts,
        )
        return outcome

    def outcomes(
        self,
        actor: ActorContext,
        *,
        period: Optional[str] = None,
    ) -> tuple[ROIOutcome, ...]:
        out = [
            o
            for o in self._outcomes
            if o.group_id == actor.group_id
            and o.school_id == actor.school_id
            and (period is None or o.recorded_at[:7] == period)
        ]
        return tuple(out)

    def monthly_report(
        self, actor: ActorContext, year: int, month: int
    ) -> dict[str, Any]:
        if not 1 <= month <= 12:
            raise ROIError("month must be 1-12")
        period = f"{year:04d}-{month:02d}"
        items = self.outcomes(actor, period=period)
        accepted = sum(1 for o in items if o.acceptance == "accepted")
        edited = sum(1 for o in items if o.acceptance == "edited")
        rejected = sum(1 for o in items if o.acceptance == "rejected")
        tasks_closed = sum(1 for o in items if o.task_closed)
        minutes = sum(o.minutes_saved for o in items)
        follow_up_counts: dict[str, int] = {}
        for item in items:
            follow_up_counts[item.follow_up_outcome] = (
                follow_up_counts.get(item.follow_up_outcome, 0) + 1
            )
        total = len(items)
        return {
            "period": period,
            "outcomes": total,
            "tasks_closed": tasks_closed,
            "minutes_saved": round(minutes, 2),
            "time_saved_hours": round(minutes / 60.0, 2),
            "acceptance": {
                "accepted": accepted,
                "edited": edited,
                "rejected": rejected,
                "acceptance_rate": round(accepted / total, 4) if total else 0.0,
            },
            "follow_up_outcomes": dict(sorted(follow_up_counts.items())),
            "unapproved_writes": sum(o.unapproved_writes for o in items),
            "verified_outcomes": sum(1 for o in items if o.verified_outcome),
            "workflows": sorted({o.workflow_id for o in items}),
            "skills": sorted({o.skill_id for o in items}),
        }

    def monthly_roi_trust_report(
        self, actor: ActorContext, year: int, month: int
    ) -> dict[str, Any]:
        roi = self.monthly_report(actor, year, month)
        total = max(1, roi["outcomes"])
        trust = {
            "unapproved_writes": roi["unapproved_writes"],
            "zero_unapproved_writes": roi["unapproved_writes"] == 0,
            "verified_outcome_rate": round(roi["verified_outcomes"] / total, 4)
            if roi["outcomes"]
            else 0.0,
            "approval_adherence": 1.0 if roi["unapproved_writes"] == 0 else 0.0,
        }
        return {
            "period": roi["period"],
            "generated_at": self._now().isoformat(),
            "roi": roi,
            "trust": trust,
            "human_readable": (
                f"ROI & Trust {roi['period']}: {roi['tasks_closed']} tasks closed, "
                f"{roi['time_saved_hours']} hours saved, acceptance "
                f"{roi['acceptance']['acceptance_rate']}, zero unapproved writes="
                f"{trust['zero_unapproved_writes']}."
            ),
        }
