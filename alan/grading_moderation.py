"""Grading moderation, summarised for Alan (Day 7).

The engine already owns the queue, the moderation decisions and the two-key
publish gate.  Alan needs a **count-only** view so the Overview card can say
"4 submissions need moderation, 2 are ready, 1 waits for approval" without
carrying a student name, a mark or an answer into the payload.

Read-only: every query is an aggregate over ``grading_submissions`` and
``grading_answers``.  No approval row, no outbox row, no publish.  The two-key
rule is not reimplemented here; the typed refusals and their meaning come from
the engine and ``agent.policy``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from agent.policy import (
    REFUSAL_GRADING_NEEDS_REVIEW,
    REFUSAL_GRADING_NOT_READY,
)

from . import evidence
from .chat_service import _one, _rows

#: The states the moderation card reports.  A status with no row is a real
#: zero, not a missing key: the card renders all five.
QUEUE_STATUSES: tuple[str, ...] = (
    "NEEDS_REVIEW",
    "READY",
    "PENDING_APPROVAL",
    "PUBLISHED",
    "REFUSED",
)

TWO_KEY_RULE = (
    "Publishing is two-key: a teacher moderates the submission first, then a "
    "named human approves PUBLISH_GRADING_RESULT. Alan cannot moderate, "
    "approve or publish."
)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _next_action(queue: dict[str, int], unresolved: int) -> str:
    """What a human must do next, or an honest "nothing"."""
    if queue["NEEDS_REVIEW"]:
        return (
            f"{queue['NEEDS_REVIEW']} submission(s) need a teacher's moderation "
            "decision; publish is refused until each flagged answer is "
            "accepted or overridden."
        )
    if queue["READY"]:
        return (
            f"{queue['READY']} moderated submission(s) are ready; a named human "
            "can stage PUBLISH_GRADING_RESULT for each."
        )
    if queue["PENDING_APPROVAL"]:
        return (
            f"{queue['PENDING_APPROVAL']} submission(s) are moderated and "
            "waiting for a named human to approve or reject "
            "PUBLISH_GRADING_RESULT."
        )
    if unresolved:
        return (
            f"{unresolved} submission(s) still have an unresolved answer; "
            "moderation is required before anything can be published."
        )
    return (
        "No grading submission is waiting for moderation or approval; "
        "nothing needs a human in this queue."
    )


def summary(school_id: str = "default") -> dict[str, Any]:
    """Counts and two-key state only.  Never a student, mark or answer."""
    sid = str(school_id or "default")[:64]
    now = datetime.now(timezone.utc)
    as_of = now.isoformat()

    rows = _rows(
        "SELECT status, COUNT(*) AS count FROM grading_submissions "
        "WHERE school_id = %s GROUP BY status",
        (sid,),
    )
    counts = {str(row["status"]): _int(row["count"]) for row in rows}
    queue = {status: counts.get(status, 0) for status in QUEUE_STATUSES}
    total = sum(counts.values())

    anomaly_rows = _rows(
        """
        SELECT reason AS code, COUNT(*) AS count
          FROM grading_submissions s
          CROSS JOIN LATERAL jsonb_array_elements_text(
              CASE WHEN jsonb_typeof(s.anomaly_reasons) = 'array'
                   THEN s.anomaly_reasons ELSE '[]'::jsonb END
          ) AS reason
         WHERE s.school_id = %s
         GROUP BY reason
         ORDER BY count DESC, code ASC
        """,
        (sid,),
    )
    anomalies = [
        {"code": str(row["code"]), "count": _int(row["count"])}
        for row in anomaly_rows
        if str(row.get("code") or "").strip()
    ]

    unresolved_row = _one(
        "SELECT COUNT(DISTINCT submission_id) AS count FROM grading_answers "
        "WHERE school_id = %s AND (score IS NULL OR requires_human_review)",
        (sid,),
    )
    unresolved = _int((unresolved_row or {}).get("count"))

    two_key = {
        "unmoderated": queue["NEEDS_REVIEW"],
        "moderated_unpublished": queue["READY"],
        "pending_approval": queue["PENDING_APPROVAL"],
        "published": queue["PUBLISHED"],
        "rule": TWO_KEY_RULE,
    }

    # The engine's typed refusals, exposed so the card can explain why a
    # publish cannot be staged.  No new code is invented.
    refusals = [
        {
            "code": REFUSAL_GRADING_NEEDS_REVIEW,
            "count": queue["NEEDS_REVIEW"],
            "reason": (
                "A teacher must accept or override each flagged answer before "
                "the submission can be published."
            ),
        },
        {
            "code": REFUSAL_GRADING_NOT_READY,
            "count": unresolved,
            "reason": (
                "PUBLISH_GRADING_RESULT refuses while an answer still needs "
                "moderation or has no score."
            ),
        },
    ]

    return {
        "status": "OK",
        "school_id": sid,
        "as_of": as_of,
        "timezone": "Asia/Dubai",
        "policy_pack_version": evidence.pack_version(sid),
        "queue": queue,
        "total": total,
        "anomalies": anomalies,
        "unresolved_answers": unresolved,
        "two_key": two_key,
        "refusals": refusals,
        "next_action": _next_action(queue, unresolved),
        "evidence": {
            "source": "grading_submissions",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "grading.moderation", {"school": sid}),
            "row_count": total,
        },
        "alan_can_write": False,
    }


__all__ = ["QUEUE_STATUSES", "TWO_KEY_RULE", "summary"]
