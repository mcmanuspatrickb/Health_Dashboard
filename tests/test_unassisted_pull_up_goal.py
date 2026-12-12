"""Fictional regression cases for the unassisted pull-up goal."""
import unittest
from pathlib import Path

import pandas as pd

from fitness_goals import DEFAULT_ALIAS_RULES, build_lift_records, load_alias_rules

ROOT = Path(__file__).resolve().parents[1]


class UnassistedPullUpGoalTests(unittest.TestCase):
    def rules(self):
        return [
            DEFAULT_ALIAS_RULES,
            load_alias_rules(ROOT / "data" / "goal_exercise_aliases.csv"),
        ]

    def test_mixed_sets(self):
        frame = pd.DataFrame([
            {"exercise_title": "Pull Up", "reps": 3, "weight_kg": 0},
            {"exercise_title": "Pull Up (Band Assisted)", "reps": 8},
            {"exercise_title": "Pull Up (Assisted)", "reps": 12, "weight_kg": 25},
            {"exercise_title": "Pull Up", "reps": 9, "exercise_notes": "with resistance band"},
            {"exercise_title": "Pull Up", "reps": 10, "weight_kg": -20},
            {"exercise_title": "Pull Up", "reps": 4, "exercise_notes": "no band"},
            {"exercise_title": "Pull Up (Weighted)", "reps": 2, "weight_kg": 10},
            {"exercise_title": "Lat Pulldown", "reps": 15},
            {"exercise_title": "Push Up", "reps": 20},
        ])
        original = frame.copy(deep=True)
        for rules in self.rules():
            records = build_lift_records(frame, rules)
            self.assertEqual(records["pull_ups"]["best_reps"], 4)
            self.assertEqual(records["pushups"]["best_reps"], 20)
        pd.testing.assert_frame_equal(frame, original)

    def test_only_assisted(self):
        frame = pd.DataFrame([
            {"exercise_title": "Band-Assisted Pull Up", "reps": 8},
            {"exercise_title": "Chin Up (Machine Assisted)", "reps": 10},
        ])
        for rules in self.rules():
            self.assertNotIn("pull_ups", build_lift_records(frame, rules))

    def test_band_label_and_missing_load(self):
        frame = pd.DataFrame([
            {"exercise_title": "Pull Up", "reps": 3},
            {"exercise_title": "Pull Up (Band)", "reps": 8},
        ])
        for rules in self.rules():
            self.assertEqual(build_lift_records(frame, rules)["pull_ups"]["best_reps"], 3)

    def test_weighted_unassisted_is_valid(self):
        frame = pd.DataFrame([
            {"exercise_title": "Pull Up (Weighted)", "reps": 5, "weight_kg": 10},
        ])
        for rules in self.rules():
            self.assertEqual(build_lift_records(frame, rules)["pull_ups"]["best_reps"], 5)


if __name__ == "__main__":
    unittest.main()
