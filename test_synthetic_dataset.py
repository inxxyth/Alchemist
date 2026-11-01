"""G6.1 synthetic Gibbon dataset contract.

The fixture is data-only: it must describe 50 synthetic students, their
parents, 10 staff, attendance, fees, absences and timetable entries with no
real PII and valid cross-references.  Run on the host or in ``msoe_api``:

    python3 test_synthetic_dataset.py
"""

from __future__ import annotations

import json
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "fixtures" / "gibbon" / "synthetic_dataset.json"


class SyntheticDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(DATASET.read_text(encoding="utf-8"))

    def test_marked_synthetic_and_has_provenance(self) -> None:
        self.assertIs(self.data.get("is_synthetic"), True)
        self.assertIn("seed", self.data)
        self.assertIn("schema_version", self.data)
        self.assertEqual(self.data.get("school_id"), "default")

    def test_students_parents_and_staff_counts(self) -> None:
        students = self.data["students"]
        parents = self.data["parents"]
        staff = self.data["staff"]
        self.assertEqual(len(students), 50)
        self.assertEqual(len(parents), 50)
        self.assertEqual(len(staff), 10)
        self.assertEqual(len({s["source_student_id"] for s in students}), 50)
        self.assertEqual(len({p["parent_id"] for p in parents}), 50)
        self.assertEqual(len({s["staff_id"] for s in staff}), 10)

    def test_students_have_synthetic_identity(self) -> None:
        for student in self.data["students"]:
            self.assertTrue(student["source_student_id"].startswith("SYN-"))
            self.assertIn("Synthetic", student["first_name"] + " " + student["last_name"])
            self.assertIn(student["gender"], {"M", "F", "U"})
            self.assertTrue(1 <= int(student["grade_level"]) <= 12)
            self.assertTrue(student["emirates_id"].startswith("SYN-"))
            self.assertNotIn("@", student.get("email", ""))

    def test_parents_are_synthetic_and_linked(self) -> None:
        student_ids = {s["source_student_id"] for s in self.data["students"]}
        linked: set[str] = set()
        for parent in self.data["parents"]:
            self.assertTrue(parent["email"].endswith("@synthetic.example"))
            self.assertTrue(parent["full_name"].startswith("Synthetic"))
            self.assertGreaterEqual(len(parent["student_ids"]), 1)
            for student_id in parent["student_ids"]:
                self.assertIn(student_id, student_ids)
                linked.add(student_id)
        self.assertEqual(linked, student_ids, "every student needs a synthetic parent")

    def test_staff_have_synthetic_identity(self) -> None:
        for staff in self.data["staff"]:
            self.assertTrue(staff["staff_id"].startswith("SYN-T-"))
            self.assertTrue(staff["full_name"].startswith("Synthetic"))
            self.assertTrue(staff["email"].endswith("@synthetic.example"))
            self.assertTrue(staff["subjects"])
            self.assertIn(staff["role"], {"teacher", "leader"})

    def test_attendance_is_complete_and_valid(self) -> None:
        student_ids = {s["source_student_id"] for s in self.data["students"]}
        seen: dict[str, int] = {}
        for row in self.data["attendance"]:
            self.assertIn(row["student_id"], student_ids)
            self.assertIn(row["status"], {"present", "late", "absent", "left"})
            date.fromisoformat(row["date"])
            self.assertLessEqual(1, int(row["period"]))
            seen[row["student_id"]] = seen.get(row["student_id"], 0) + 1
        self.assertEqual(set(seen), student_ids)
        self.assertGreaterEqual(min(seen.values()), 5)

    def test_fees_cover_every_student(self) -> None:
        student_ids = {s["source_student_id"] for s in self.data["students"]}
        covered = set()
        for fee in self.data["fees"]:
            self.assertIn(fee["student_id"], student_ids)
            self.assertGreater(float(fee["amount"]), 0)
            self.assertIn(fee["status"], {"Paid", "Issued", "Paid - Partial", "Overdue"})
            self.assertEqual(fee["currency"], "AED")
            date.fromisoformat(fee["due_date"])
            covered.add(fee["student_id"])
        self.assertEqual(covered, student_ids)

    def test_absences_reference_staff(self) -> None:
        staff_ids = {s["staff_id"] for s in self.data["staff"]}
        self.assertGreaterEqual(len(self.data["absences"]), 10)
        covered = set()
        for absence in self.data["absences"]:
            self.assertIn(absence["staff_id"], staff_ids)
            self.assertEqual(absence["coverage_required"], "Y")
            self.assertTrue(absence["reason"].startswith("Synthetic"))
            date.fromisoformat(absence["date"])
            covered.add(absence["staff_id"])
        self.assertEqual(covered, staff_ids)

    def test_timetable_links_students_staff_and_subjects(self) -> None:
        student_ids = {s["source_student_id"] for s in self.data["students"]}
        staff_ids = {s["staff_id"] for s in self.data["staff"]}
        student_coverage: set[str] = set()
        for slot in self.data["timetable"]:
            self.assertIn(slot["student_id"], student_ids)
            self.assertIn(slot["teacher_id"], staff_ids)
            self.assertTrue(slot["subject"])
            self.assertIn(slot["day"], {"Monday", "Tuesday", "Wednesday",
                                        "Thursday", "Friday"})
            self.assertLessEqual(1, int(slot["period"]))
            self.assertLessEqual(int(slot["period"]), 8)
            student_coverage.add(slot["student_id"])
        self.assertEqual(student_coverage, student_ids)

    def test_no_real_pii_patterns(self) -> None:
        payload = DATASET.read_text(encoding="utf-8")
        self.assertNotIn("@gmail.com", payload)
        self.assertNotIn("@hotmail.com", payload)
        self.assertNotIn("784-", payload)  # UAE Emirates ID prefix
        for parent in self.data["parents"]:
            self.assertTrue(parent["phone"].startswith("+97150000"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
