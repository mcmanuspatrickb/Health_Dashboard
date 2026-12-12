"""Synthetic-only regression tests for unassisted pull-up goal matching."""
import unittest
from pathlib import Path

import pandas as pd

from fitness_goals import DEFAULT_ALIAS_RULES, build_lift_records, load_alias_rules


class PullupGoalTests(unittest.TestCase):
    def rules(self):
        return [
            DEFAULT_ALIAS_RULES,
            load_alias_rules(Path(__file__).resolve().parents[1] / "data" / "goal_exercise_aliases.csv"),
        ]

    def test_only_unassisted_sets_count(self):
        rows = [
            ("Pull Up", 3, None, ""),
            ("Pull Up (Weighted)", 4, 5, ""),
            ("Pull Up (Band)", 8, None, ""),
            ("Assisted Pull Up", 10, 20, ""),
            ("Pull Up (Machine)", 11, 20, ""),
            ("Negative Pull Up", 12, None, ""),
            ("Pull Up", 13, None, "green resistance band"),
            ("Pull Up", 14, -15, ""),
            ("Lat Pulldown", 15, 50, ""),
            ("Chin Up", 2, None, ""),
            ("Pull Up", 5, None, "no band"),
            ("Push Up", 20, None, ""),
        ]
        frame = pd.DataFrame(rows, columns=["exercise_title", "reps", "weight_kg", "exercise_notes"])
        before = frame.copy(deep=True)
        for rules in self.rules():
            with self.subTest(rules=rules):
                records = build_lift_records(frame, rules)
                self.assertEqual(records["pull_ups"]["best_reps"], 5)
                self.assertEqual(records["pushups"]["best_reps"], 20)
        pd.testing.assert_frame_equal(frame, before)

    def test_only_assisted_means_no_record(self):
        frame = pd.DataFrame([
            {"exercise_title": "Pull Up (Band)", "reps": 8},
            {"exercise_title": "Pull Up", "reps": 9, "exercise_notes": "band assisted"},
        ])
        for rules in self.rules():
            self.assertNotIn("pull_ups", build_lift_records(frame, rules))

    def test_missing_optional_notes_and_load(self):
        frame = pd.DataFrame([{"exercise_title": "Pull Up", "reps": 2}])
        for rules in self.rules():
            self.assertEqual(build_lift_records(frame, rules)["pull_ups"]["best_reps"], 2)


if __name__ == "__main__":
    unittest.main()
