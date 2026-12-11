"""Fictional data only; no API, database or production secrets."""
import unittest
import pandas as pd

from powerlifting_club import eligible_sets, summarize, combined, logged_single_totals, GOAL_KG


def row(title, kg, reps, session="a", day="2026-01-01", kind="normal"):
    return dict(exercise_title=title, weight_kg=kg, reps=reps, workout_id=session,
                start_time=day, set_type=kind)


class PowerliftingClubTests(unittest.TestCase):
    def test_exact_matching_and_exclusions(self):
        frame = pd.DataFrame([
            row("Barbell Squat", 100, 3),
            row("Bench Press (Barbell)", 60, 1),
            row("Deadlift (Barbell)", 120, 5),
            row("Squat (Barbell)", 500, 3, kind="warmup"),
            row("Incline Bench Press (Barbell)", 500, 2),
            row("Deadlift (Band)", 500, 2),
            row("Barbell Deadlift", 500, 11),
            row("Barbell Deadlift", 500, 2.5),
            row("Barbell Squat", float("inf"), 3),
            row("Barbell Squat", None, 3),
        ])
        result = eligible_sets(frame)
        self.assertEqual(len(result), 3)
        self.assertAlmostEqual(combined(summarize(result, "2026-01-02"), "latest_kg"), 310)
        self.assertEqual(len(logged_single_totals(result)), 0)

    def test_best_latest_and_missing_recent(self):
        sets = eligible_sets(pd.DataFrame([
            row("Squat (Barbell)", 100, 3, "a", "2026-01-01"),
            row("Squat (Barbell)", 80, 3, "b", "2026-06-01"),
            row("Barbell Bench Press", 60, 3, "b", "2026-06-01"),
            row("Barbell Deadlift", 120, 1, "a", "2026-01-01"),
        ]))
        s = summarize(sets, "2026-06-02")
        self.assertAlmostEqual(combined(s, "latest_kg"), 274)
        self.assertAlmostEqual(combined(s, "best_kg"), 296)
        self.assertTrue(pd.isna(combined(s, "recent_best_kg")))

    def test_no_false_same_session_total(self):
        sets = eligible_sets(pd.DataFrame([
            row("Barbell Squat", 160, 1, "a"),
            row("Barbell Bench Press", 110, 1, "a"),
            row("Barbell Deadlift", 190, 1, "b"),
        ]))
        self.assertTrue(logged_single_totals(sets).empty)
        extra = eligible_sets(pd.DataFrame([row("Barbell Deadlift", 190, 1, "a")]))
        total = logged_single_totals(pd.concat([sets, extra])).iloc[0].total_kg
        self.assertEqual(total, 460)
        self.assertGreater(total, GOAL_KG)

    def test_missing_lift_never_zero_total(self):
        sets = eligible_sets(pd.DataFrame([row("Barbell Squat", 100, 3)]))
        self.assertTrue(pd.isna(combined(summarize(sets), "latest_kg")))
        self.assertTrue(eligible_sets(pd.DataFrame()).empty)


if __name__ == "__main__":
    unittest.main()
