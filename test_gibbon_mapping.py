"""G1 data-contract tests — pure synthetic fixtures, no DB or network.

Run: python3 test_gibbon_mapping.py
"""

from __future__ import annotations

import json
import unittest

import sis_adapter
from connectors.gibbon import connector as gibbon


class ParentSelectionTests(unittest.TestCase):
    def test_prefers_contact_email_adult(self):
        adults = [
            {"gibbonPersonID": "2", "contactPriority": 1, "contactEmail": "N",
             "firstName": "Nadia", "surname": "Hassan",
             "email": "nadia@example.test", "phone1": "111"},
            {"gibbonPersonID": "3", "contactPriority": 2, "contactEmail": "Y",
             "firstName": "Omar", "surname": "Hassan",
             "email": "omar@example.test", "phone1": "222"},
        ]
        chosen = gibbon._choose_parent(adults)
        self.assertEqual(chosen["gibbonPersonID"], "3")

    def test_contact_priority_breaks_tie(self):
        adults = [
            {"gibbonPersonID": "9", "contactPriority": 3, "contactEmail": "Y",
             "firstName": "B", "surname": "B", "email": "b@x", "phone1": "2"},
            {"gibbonPersonID": "4", "contactPriority": 1, "contactEmail": "Y",
             "firstName": "A", "surname": "A", "email": "a@x", "phone1": "1"},
        ]
        self.assertEqual(gibbon._choose_parent(adults)["gibbonPersonID"], "4")

    def test_no_adult_returns_none(self):
        self.assertIsNone(gibbon._choose_parent([]))

    def test_parent_fields_fall_back_to_student_contact(self):
        name, email, phone = gibbon._parent_fields(
            None, "student@example.test", "+971500000001")
        self.assertEqual(name, "Parent/Guardian")
        self.assertEqual(email, "student@example.test")
        self.assertEqual(phone, "+971500000001")


class AttendanceAggregationTests(unittest.TestCase):
    def test_form_group_context_wins(self):
        rows = [
            {"gibbonPersonID": "10", "date": "2026-03-02", "name": "Absent",
             "context": "Class", "timestampTaken": "2026-03-02 10:00:00"},
            {"gibbonPersonID": "10", "date": "2026-03-02", "name": "Present",
             "context": "Form Group", "timestampTaken": "2026-03-02 08:00:00"},
        ]
        out = gibbon._aggregate_attendance(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "Present")

    def test_absent_beats_late_and_present(self):
        rows = [
            {"gibbonPersonID": "11", "date": "2026-03-03", "name": "Present",
             "context": "Class", "timestampTaken": "2026-03-03 09:00:00"},
            {"gibbonPersonID": "11", "date": "2026-03-03", "name": "Present - Late",
             "context": "Class", "timestampTaken": "2026-03-03 09:05:00"},
            {"gibbonPersonID": "11", "date": "2026-03-03", "name": "Absent",
             "context": "Class", "timestampTaken": "2026-03-03 09:06:00"},
        ]
        out = gibbon._aggregate_attendance(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "Absent")

    def test_same_severity_uses_latest_timestamp(self):
        rows = [
            {"gibbonPersonID": "12", "date": "2026-03-04", "name": "Absent",
             "context": "Class", "timestampTaken": "2026-03-04 09:00:00"},
            {"gibbonPersonID": "12", "date": "2026-03-04", "name": "Absent",
             "context": "Class", "timestampTaken": "2026-03-04 11:00:00"},
        ]
        out = gibbon._aggregate_attendance(rows)
        self.assertEqual(out[0]["timestampTaken"], "2026-03-04 11:00:00")

    def test_distinct_days_are_not_collapsed(self):
        rows = [
            {"gibbonPersonID": "13", "date": "2026-03-05", "name": "Present",
             "context": "Form Group", "timestampTaken": "2026-03-05 08:00:00"},
            {"gibbonPersonID": "13", "date": "2026-03-06", "name": "Absent",
             "context": "Form Group", "timestampTaken": "2026-03-06 08:00:00"},
        ]
        self.assertEqual(len(gibbon._aggregate_attendance(rows)), 2)


class VaccinationTests(unittest.TestCase):
    def test_absent_source_value_is_missing_not_up_to_date(self):
        self.assertEqual(sis_adapter._normalize_vaccination(None), "missing")
        self.assertEqual(sis_adapter._normalize_vaccination("not-a-status"), "missing")

    def test_extracts_status_from_json_object(self):
        raw = json.dumps({"Vaccination Status": "Up to Date"})
        self.assertEqual(gibbon._extract_vaccination(raw), "Up to Date")

    def test_extracts_status_from_python_dict(self):
        self.assertEqual(
            gibbon._extract_vaccination({"Immunisation Record": "Expired"}),
            "Expired")

    def test_unrelated_fields_return_none(self):
        self.assertIsNone(gibbon._extract_vaccination({"Notes": "none"}))
        self.assertIsNone(gibbon._extract_vaccination(None))
        self.assertIsNone(gibbon._extract_vaccination("not json"))


class FeeTests(unittest.TestCase):
    def test_cancelled_invoice_is_waived(self):
        mapped = sis_adapter.map_fee({
            "gibbonPersonID": "21", "invoice_number": "INV-1-21",
            "amount": 100, "amount_paid": 0, "dueDate": "2026-03-01",
            "status": "Cancelled", "days_overdue": 0}, "gibbon")
        self.assertEqual(mapped["status"], "waived")

    def test_partial_payment_status_is_partial(self):
        mapped = sis_adapter.map_fee({
            "gibbonPersonID": "22", "invoice_number": "INV-2-22",
            "amount": 100, "amount_paid": 0, "dueDate": "2026-03-01",
            "status": "Paid - Partial", "days_overdue": 0}, "gibbon")
        self.assertEqual(mapped["status"], "partial")

    def test_sibling_invoice_numbers_do_not_collide(self):
        first = gibbon._fee_invoice_number("77", "1001")
        second = gibbon._fee_invoice_number("77", "1002")
        self.assertNotEqual(first, second)
        self.assertLessEqual(len(first), 32)
        self.assertLessEqual(len(second), 32)


class CurriculumTests(unittest.TestCase):
    def test_grade_band_mapping_is_configurable(self):
        mapping = {"1-6": "British", "7-12": "IB"}
        self.assertEqual(gibbon._curriculum_for_grade(3, mapping, "British"), "British")
        self.assertEqual(gibbon._curriculum_for_grade(9, mapping, "British"), "IB")

    def test_unmapped_grade_uses_default(self):
        self.assertEqual(gibbon._curriculum_for_grade(9, {"1-6": "IB"}, "British"),
                         "British")

    def test_curriculum_map_parses_json(self):
        self.assertEqual(gibbon._parse_curriculum_map('{"7-12": "IB"}'),
                         {"7-12": "IB"})
        self.assertEqual(gibbon._parse_curriculum_map(""), {})


class StaffAvailabilityTests(unittest.TestCase):
    def test_absence_or_coverage_marks_staff_unavailable(self):
        rows = [
            {"source_staff_id": "119", "is_available": 1},
            {"source_staff_id": "120", "is_available": 1},
        ]
        out = gibbon._apply_availability(rows, {"120"})
        self.assertEqual(out[0]["is_available"], 1)
        self.assertEqual(out[1]["is_available"], 0)


class LeaveTests(unittest.TestCase):
    def test_leave_status_and_source_id(self):
        mapped = sis_adapter.map_leave({
            "source_leave_id": "9-1", "source_staff_id": "5",
            "leave_date": "2026-03-02", "periods": 2, "reason": "Sick",
            "status": "Pending Approval"}, "canonical")
        self.assertEqual(mapped["source_leave_id"], "9-1")
        self.assertEqual(mapped["source_staff_id"], "5")
        self.assertEqual(mapped["status"], "PENDING_HUMAN_APPROVAL")
        self.assertEqual(mapped["periods"], 2)

    def test_approved_leave_status(self):
        mapped = sis_adapter.map_leave({
            "source_leave_id": "9-2", "source_staff_id": "5",
            "leave_date": "2026-03-03", "status": "Approved"}, "canonical")
        self.assertEqual(mapped["status"], "APPROVED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
