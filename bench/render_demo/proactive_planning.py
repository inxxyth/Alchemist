"""Use the ERP-only Work planner to investigate synthetic sentinel cases."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from alan_platform.tenancy import ActorContext
from data.csdm.schema import SyntheticDataset
from domain_engines.investigation.work_agent import ProactiveTrigger, work_with_ai
from gate.approvals import ApprovalService

_INVESTIGATION_GOALS = {
    "attendance": (
        "Read Grade 7 attendance records or run a Grade 7 attendance investigation. "
        "Use the sentinel's three distinct absence days as the case evidence, "
        "and check the attendance register before recommending a staff review."
    ),
    "clinic": (
        "Read aggregate clinic visits for Grade 8, section A. Compare the count "
        "with the sentinel finding and propose reviewing the aggregate pattern. "
        "Avoid individual details, medical conclusions and external communication."
    ),
    "finance": (
        "Read synthetic finance records for the school. Use the overdue count in "
        "by_status.overdue, which measures invoice status, for this change. The "
        "aggregate due-date count is separate. Prepare an internal reconciliation task."
    ),
}


def plan_follow_up(
    operation: Mapping[str, Any],
    dataset: SyntheticDataset,
    actor: ActorContext,
    approvals: ApprovalService,
    env: Mapping[str, str],
    now: datetime,
) -> dict[str, Any]:
    domain = operation["scenario"]
    signal = operation["signal"]
    case = operation["case"]
    owner = case["owner"].replace("_", " ")
    goal = (
        f"A sentinel opened this synthetic ERP case: {signal['summary']} "
        f"{_INVESTIGATION_GOALS[domain]} "
        f"After reading those records, stage one internal follow-up task for the {owner} "
        "for human review, then finish the plan. Do not request clarification about this scenario."
    )
    answer = work_with_ai(
        dataset, actor, goal, now=now, approvals=approvals, env=env, timeout=25, max_steps=5,
        trigger=ProactiveTrigger(case["id"], domain, case["owner"], tuple(signal["evidence"])),
    )
    if not answer.actions:
        return {"status": "unavailable", "message": "Alan could not prepare an AI follow-up for this case."}

    findings = []
    for result in answer.results:
        if result.artifact:
            facts = next((
                item.data.get("tiles", []) for item in result.artifact.decompositions if item.id == "kpi"
            ), [])
            findings.append({
                "scope": result.scope_summary,
                "facts": [
                    {"label": tile["label"], "value": f"{tile['value']} {tile['unit']}"}
                    for tile in facts if tile.get("value") is not None
                ],
            })
        elif result.kind == "school_records" and result.data:
            values = result.data["facts"]
            if domain == "finance":
                overdue = values["by_status"].get("overdue", {})
                facts = [
                    {"label": "Invoices marked overdue", "value": overdue.get("count", 0)},
                    {"label": "Overdue invoice total", "value": f"AED {overdue.get('amount_aed', 0):,.2f}"},
                ]
            elif domain == "clinic":
                facts = [{"label": "Clinic visits in scope", "value": values["clinic_visits"]}]
            else:
                facts = [
                    {"label": "Marked attendance records in scope", "value": values["events"]},
                    {"label": "Unexcused absence marks in scope", "value": values["code_counts"].get("A", 0)},
                ]
            findings.append({"scope": result.scope_summary, "facts": facts})
    action = answer.actions[0]
    return {
        "status": "prepared",
        "summary": answer.message,
        "findings": findings,
        "follow_up": {key: action[key] for key in ("approval_id", "title", "body", "status")},
    }
