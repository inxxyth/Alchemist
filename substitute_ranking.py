"""Pure, read-only substitute ranking (M3 extraction).

The same ladder is used by ``POST /api/v1/operations/substitute-dispatch`` and
by ``agent.tools.substitute.rank``. It selects and orders candidates; it never
stages a leave request, assignment or notification.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

SUBJECT_ALIASES: dict[str, str] = {
    "math": "mathematics",
    "maths": "mathematics",
    "mathematics": "mathematics",
    "science": "science",
    "sciences": "science",
    "general science": "science",
    "physics": "physics",
    "chemistry": "chemistry",
    "biology": "biology",
    "english": "english",
    "english language": "english",
    "language arts": "english",
    "arabic": "arabic",
    "french": "french",
    "history": "history",
    "geography": "geography",
    "art": "art",
    "arts": "art",
    "visual art": "art",
    "music": "music",
    "drama": "drama",
    "computer science": "computer science",
    "computing": "computer science",
    "cs": "computer science",
    "physical education": "physical education",
    "pe": "physical education",
}

SUBJECT_GROUPS: dict[str, str] = {
    "physics": "science",
    "chemistry": "science",
    "biology": "science",
    "science": "science",
    "mathematics": "mathematics",
    "statistics": "mathematics",
    "history": "humanities",
    "geography": "humanities",
    "english": "languages",
    "arabic": "languages",
    "french": "languages",
    "art": "creative",
    "music": "creative",
    "drama": "creative",
    "computer science": "computing",
    "physical education": "physical",
}

SUBJECT_RULE_RANK = {"exact": 3, "alias": 2, "group": 1}


def norm_ws(value: str) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def subject_match(needed: str, held: str) -> Optional[str]:
    """FX.2 precedence: canonical equality -> alias -> group. None = no match."""
    n_need, n_hold = norm_ws(needed), norm_ws(held)
    if not n_need or not n_hold:
        return None
    if n_need == n_hold:
        return "exact"
    c_need = SUBJECT_ALIASES.get(n_need, n_need)
    c_hold = SUBJECT_ALIASES.get(n_hold, n_hold)
    if c_need == c_hold:
        return "alias"
    g_need, g_hold = SUBJECT_GROUPS.get(c_need), SUBJECT_GROUPS.get(c_hold)
    if g_need is not None and g_need == g_hold:
        return "group"
    return None


def rank_candidates(rows: Iterable[dict[str, Any]], subject_needed: str,
                    require_subject: bool = True) -> list[dict[str, Any]]:
    """Return candidates ordered by the FX.3 cost-aware ladder.

    ``rows`` are read-only staff dicts. The caller is responsible for the
    availability/capacity SQL filter. No write, staging or ROI event occurs.
    """
    matched: list[dict[str, Any]] = []
    for raw in rows:
        d = dict(raw)
        best_rule: Optional[str] = None
        for subject in d.get("subjects") or []:
            rule = subject_match(subject_needed, subject)
            if rule and (best_rule is None
                         or SUBJECT_RULE_RANK[rule] > SUBJECT_RULE_RANK[best_rule]):
                best_rule = rule
        if require_subject and best_rule is None:
            continue
        day_rate = None if d.get("day_rate") is None else float(d["day_rate"])
        assigned = int(d.get("assigned") or 0)
        max_periods = int(d.get("max_periods") or 0)
        matched.append({
            "staff_id": d.get("staff_id"),
            "full_name": d.get("full_name"),
            "email": d.get("email"),
            "subjects": list(d.get("subjects") or []),
            "assigned": assigned,
            "max_periods": max_periods,
            "capacity_remaining": max_periods - assigned,
            "subject_match_rule": best_rule or "any",
            "cover_class": "agency" if d.get("is_agency") else "internal",
            "day_rate": day_rate,
        })

    matched.sort(key=lambda c: (
        1 if c["cover_class"] == "agency" else 0,
        c["day_rate"] is None,
        c["day_rate"] if c["day_rate"] is not None else 0.0,
        -c["capacity_remaining"],
        c["full_name"] or "",
    ))
    return matched


def recommendation_reason(candidate: dict[str, Any]) -> str:
    rate_part = ("no day rate" if candidate["day_rate"] is None
                 else f"day rate {candidate['day_rate']}")
    return (f"{candidate['cover_class']} cover, "
            f"capacity {candidate['capacity_remaining']}, {rate_part}")
