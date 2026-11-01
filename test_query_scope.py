"""Executive roster-question parsing tests (deterministic, no services)."""

from __future__ import annotations

import unittest

from llm_client import DeterministicLLM, parse_grade_scope


class GradeScopeTest(unittest.TestCase):
    def test_highschool_range_from_ordinals(self):
        parsed = parse_grade_scope(
            "How many highschoolers do we have from 9th to 12th?"
        )
        self.assertEqual(parsed["grades"], [9, 10, 11, 12])
        self.assertTrue(parsed["count_question"])
        self.assertFalse(parsed["grade_exists"])

    def test_ordinal_grade_existence(self):
        parsed = parse_grade_scope("Is there 7th Grade in this school?")
        self.assertEqual(parsed["grades"], [7])
        self.assertTrue(parsed["grade_exists"])

    def test_numeric_range_and_band(self):
        self.assertEqual(parse_grade_scope("students in grades 9-12")["grades"],
                         [9, 10, 11, 12])
        self.assertEqual(parse_grade_scope("How many middle schoolers?")["grades"],
                         [6, 7, 8])

    def test_single_grade_and_invalid_values(self):
        self.assertEqual(parse_grade_scope("Tell me about Grade 8")["grades"], [8])
        self.assertEqual(parse_grade_scope("grade 13 and grade 0")["grades"], [])


class ExecutiveClassifierTest(unittest.TestCase):
    def test_roster_count_intent_is_classified(self):
        parsed = DeterministicLLM.classify_executive_query(
            "How many highschoolers do we have from 9th to 12th?"
        )
        self.assertIn("roster_count", parsed["intents"])
        self.assertEqual(parsed["grades"], [9, 10, 11, 12])

    def test_grade_exists_intent_is_classified(self):
        parsed = DeterministicLLM.classify_executive_query(
            "Is there 7th Grade in this school?"
        )
        self.assertIn("grade_exists", parsed["intents"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
