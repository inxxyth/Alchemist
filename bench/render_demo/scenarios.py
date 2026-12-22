"""Bounded updates to the simulated ERP and its incremental change feed."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from simulated_erp.generator import SimulationConfig, generate_erp_dataset

GROUP = "syn-group-001"
SCHOOL = "syn-school-alpha"
ATTENDANCE_STUDENT = "syn-stu-alpha-7a-0001"
CLINIC_SECTION = "syn-sec-alpha-8a"
SCENARIOS = {
    "attendance": ("Attendance", "Record a third unexcused absence for one student."),
    "clinic": ("Clinic", "Log visits from five students in the same section."),
    "finance": ("Fees", "Mark five unpaid invoices overdue."),
}
EXPECTED_SIGNALS = {
    "attendance": f"sig-attendance-ladder-{ATTENDANCE_STUDENT}",
    "clinic": f"sig-clinic-cluster-{CLINIC_SECTION}",
    "finance": "sig-finance-overdue-aging",
}


def seed_erp() -> dict[str, Any]:
    erp = generate_erp_dataset(SimulationConfig(profile="compact"))
    # Start the scenario student just below the attendance ladder threshold.
    absences = [
        row for row in erp["attendance_events"]
        if row["student_id"] == ATTENDANCE_STUDENT and row["code"] == "A"
    ]
    for row in absences[2:]:
        row["code"] = "P"
    # Begin the fee scenario before the synthetic payment grace period ends.
    for row in erp["fee_invoices"]:
        if row["school_id"] == SCHOOL and row["status"] == "overdue":
            row["status"] = "pending"
    return erp


def apply_scenario(erp: dict[str, Any], scenario: str, now: datetime) -> list[dict[str, Any]]:
    timestamp = now.isoformat()
    if scenario == "attendance":
        row = next(
            row for row in reversed(erp["attendance_events"])
            if row["student_id"] == ATTENDANCE_STUDENT and row["code"] == "P"
        )
        row.update(code="A", minutes_late=None, updated_at=timestamp)
        changes = [("attendance/events", row["event_id"])]
    elif scenario == "clinic":
        template = next(row for row in erp["clinic_visits"] if row["school_id"] == SCHOOL)
        students = [row for row in erp["students"] if row["section_id"] == CLINIC_SECTION]
        changes = []
        for index, student in enumerate(students[:5], 1):
            visit_id = f"syn-clinic-panel-{index}"
            erp["clinic_visits"].append({
                **template,
                "visit_id": visit_id,
                "student_id": student["student_id"],
                "section_id": CLINIC_SECTION,
                "visit_date": erp["reference_date"],
                "outcome": "returned_to_class",
                "notes": "Synthetic visit entered by the ERP testing panel.",
                "updated_at": timestamp,
            })
            changes.append(("clinic/visits", visit_id))
    elif scenario == "finance":
        invoices = [
            row for row in erp["fee_invoices"]
            if row["school_id"] == SCHOOL and row["status"] in {"pending", "partial"}
        ]
        changes = []
        for row in invoices[:5]:
            row.update(status="overdue", updated_at=timestamp)
            changes.append(("finance/invoices", row["invoice_id"]))
    else:
        raise ValueError("Unknown ERP scenario")

    cursor = erp["changes"][-1]["cursor"]
    events = [
        {
            "cursor": cursor + index,
            "group_id": GROUP,
            "school_id": SCHOOL,
            "entity": entity,
            "entity_id": entity_id,
            "operation": "upsert",
            "changed_at": timestamp,
        }
        for index, (entity, entity_id) in enumerate(changes, 1)
    ]
    erp["changes"].extend(events)
    return events
