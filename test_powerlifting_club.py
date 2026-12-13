"""Fictional data only; no API, database or production secrets."""
import unittest
import pandas as pd

from powerlifting_club import eligible_sets, summarize, combined, logged_single_totals, GOAL_KG, training_priorities
from fitness_goals import strength_1rm_records, build_goal_progress, DEFAULT_ALIAS_RULES, strength_goal_card_text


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

    def test_demonstrated_and_estimated_all_history(self):
        frame = pd.DataFrame([
            row("Barbell Squat", 140, 3, "a", "2025-01-01"),
            row("Barbell Squat", 75, 4, "b", "2026-06-01"),
            row("Barbell Bench Press", 90, 2, "a", "2025-01-01"),
            row("Barbell Bench Press", 85, 1, "b", "2026-06-01"),
            row("Barbell Deadlift", 160, 1, "b", "2026-06-01"),
            row("Deadlift (Band)", 300, 1, "b", "2026-06-01"),
        ])
        s = summarize(eligible_sets(frame), "2026-06-02").set_index("lift")
        self.assertEqual(s.loc["Squat", "demonstrated_kg"], 140)
        self.assertEqual(s.loc["Squat", "demonstrated_set"], "140 × 3")
        self.assertEqual(s.loc["Bench press", "demonstrated_kg"], 85)
        self.assertAlmostEqual(combined(s, "demonstrated_kg"), 385)
        self.assertAlmostEqual(combined(s, "best_kg"), 410)
        self.assertAlmostEqual(s.loc["Squat", "best_kg"], 154)
        self.assertAlmostEqual(s.loc["Squat", "recent_best_kg"], 85)

    def test_high_rep_fallback_does_not_inflate_estimate(self):
        f = pd.DataFrame([row("Barbell Squat", 80, 12)])
        self.assertTrue(eligible_sets(f).empty)
        s = summarize(eligible_sets(f, include_high_reps=True), "2026-06-02").set_index("lift")
        self.assertEqual(s.loc["Squat", "demonstrated_kg"], 80)
        self.assertTrue(pd.isna(s.loc["Squat", "best_kg"]))
        self.assertTrue(pd.isna(combined(s, "demonstrated_kg")))

    def test_priority_uses_relative_gap_and_recent_evidence(self):
        f = pd.DataFrame([
            row("Barbell Squat", 150, 3, "a", "2025-01-01"),
            row("Barbell Squat", 80, 3, "b", "2026-06-01"),
            row("Barbell Bench Press", 80, 3, "b", "2026-06-01"),
            row("Barbell Deadlift", 170, 1, "b", "2026-06-01"),
        ])
        s = summarize(eligible_sets(f), "2026-06-02")
        p = training_priorities(s, "2026-06-02").set_index("lift")
        self.assertEqual(p.loc["Bench press", "priority"], "Primary development")
        self.assertEqual(p.loc["Deadlift", "priority"], "Secondary development")
        self.assertEqual(p.loc["Squat", "priority"], "Recover / reassess")

    def test_strength_goal_matching(self):
        f = pd.DataFrame([
            row("Squat (Barbell)", 130, 3),
            row("Dumbbell Front Squat", 250, 1),
            row("Bench Press (Barbell)", 90, 2),
            row("Bench Press (Barbell)", 85, 1),
            row("Deadlift (Band)", 300, 1),
            row("Deadlift (Barbell)", 160, 1),
            row("Standing Military Press (Barbell)", 60, 3),
            row("Seated Overhead Press (Barbell)", 100, 1),
            row("Cable Seated Row", 85, 5),
        ])
        records = strength_1rm_records(f)
        self.assertEqual(records["back_squat"]["demonstrated_kg"], 130)
        self.assertEqual(records["bench_press"]["demonstrated_kg"], 85)
        self.assertAlmostEqual(records["bench_press"]["estimated_kg"], 96)
        self.assertEqual(records["deadlift"]["demonstrated_kg"], 160)
        self.assertAlmostEqual(records["overhead_press"]["estimated_kg"], 66)
        self.assertEqual(records["row"]["demonstrated_kg"], 85)
        goals = [{"id": "bench_press", "goal": "Bench", "metric": "demonstrated_1rm_kg",
                  "target": 95, "direction": "minimum", "unit": "kg"}]
        progress = build_goal_progress(goals, pd.DataFrame(), f, pd.DataFrame(), DEFAULT_ALIAS_RULES)
        self.assertEqual(progress.iloc[0]["current"], 85)
        self.assertIn("e1RM 96.0 kg", progress.iloc[0]["current_display"])

    def test_compact_strength_goal_card(self):
        goals = [{"id": "back_squat", "goal": "Back squat — 1RM target",
                  "metric": "demonstrated_1rm_kg", "target": 130,
                  "direction": "minimum", "unit": "kg"}]
        frame = pd.DataFrame([row("Barbell Squat", 140, 3)])
        progress = build_goal_progress(goals, pd.DataFrame(), frame, pd.DataFrame(), DEFAULT_ALIAS_RULES)
        goal = progress.iloc[0]
        card = strength_goal_card_text(goal)
        self.assertEqual(card["label"], "Back squat")
        self.assertEqual(card["value"], "140 kg")
        self.assertEqual(card["detail"], "Best set: 140 × 3 · Est. 1RM: 154 kg")
        self.assertEqual(card["target"], "Goal: 130 kg × 1")
        self.assertEqual(goal["status"], "Achieved")
        single = strength_goal_card_text({"goal": "Bench press — 1RM target",
            "current": 90, "recorded_reps": 1, "estimated_1rm_kg": 96, "target": 110})
        self.assertEqual(single["detail"], "Recorded single · Est. 1RM: 96 kg")
        empty = strength_goal_card_text({"goal": "Bench press — 1RM target",
            "current": float("nan"), "recorded_reps": None, "estimated_1rm_kg": None, "target": 110})
        self.assertEqual(empty["value"], "Not recorded")
        self.assertEqual(empty["detail"], "")

    def test_missing_lift_never_zero_total(self):
        sets = eligible_sets(pd.DataFrame([row("Barbell Squat", 100, 3)]))
        self.assertTrue(pd.isna(combined(summarize(sets), "latest_kg")))
        self.assertTrue(eligible_sets(pd.DataFrame()).empty)


if __name__ == "__main__":
    unittest.main()
