import unittest
from datetime import date
import pandas as pd

from sleep_respiratory_data import oxygen_minutes, load_history, load_night


class FakeClient:
    def reconcile_data_points(self, kind, **kwargs):
        if kind == "daily-respiratory-rate":
            raise RuntimeError("fictional permission error")
        if kind == "daily-oxygen-saturation":
            return {"dataPoints": [{"dailyOxygenSaturation": {
                "date": {"year": 2026, "month": 1, "day": 2},
                "averagePercentage": 96, "lowerBoundPercentage": 94,
                "upperBoundPercentage": 98}}]}
        if kind == "sleep":
            return {"dataPoints": [{"sleep": {
                "interval": {"startTime": "2026-01-01T23:00:00Z",
                             "endTime": "2026-01-02T07:00:00Z",
                             "civilEndTime": {"date": {"year": 2026, "month": 1, "day": 2}}},
                "metadata": {"mainSleep": True},
                "summary": {"minutesAsleep": 420}}}]}
        return {"dataPoints": []}


class SleepRespiratoryTests(unittest.TestCase):
    def test_missing_minutes_and_duplicate_samples(self):
        start = pd.Timestamp("2026-01-02T00:00:00Z")
        end = start + pd.Timedelta(minutes=5)
        frame = pd.DataFrame({"time": [start, start, start + pd.Timedelta(minutes=2),
                                       start + pd.Timedelta(minutes=3), end],
                              "value": [86, 86, 90, 96, 70]})
        values, stats = oxygen_minutes(frame, start, end)
        self.assertEqual(stats["observed"], 3)
        self.assertEqual(stats["expected"], 5)
        self.assertAlmostEqual(stats["coverage"], .6)
        self.assertEqual(stats["below_90"], 1)
        self.assertEqual(stats["below_92"], 2)
        self.assertEqual(stats["min"], 86)
        self.assertEqual(stats["max"], 96)
        self.assertTrue(pd.isna(values.iloc[1]))

    def test_no_data_unknown_not_zero(self):
        a = pd.Timestamp("2026-01-02T00:00:00Z")
        values, stats = oxygen_minutes(pd.DataFrame(), a, a + pd.Timedelta(minutes=3))
        self.assertEqual(stats["observed"], 0)
        self.assertIsNone(stats["below_88"])
        self.assertIsNone(stats["min"])
        self.assertTrue(values.isna().all())

    def test_history_partial_failure_and_confidence_bounds(self):
        frame, sessions, errors = load_history(FakeClient(), date(2026,1,1), date(2026,1,3))
        self.assertEqual(len(frame), 2)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["date"], date(2026,1,2))
        self.assertIn("daily-respiratory-rate", errors)
        self.assertEqual(frame.iloc[1]["SpO2 confidence lower (%)"], 94)
        self.assertTrue(pd.isna(frame.iloc[0]["SpO2 daily average (%)"]))

    def test_no_night_samples(self):
        a = pd.Timestamp("2026-01-02T00:00:00Z")
        data, errors = load_night(FakeClient(), a, a + pd.Timedelta(hours=8))
        self.assertFalse(errors)
        self.assertTrue(data["oxygen-saturation"].empty)
        self.assertTrue(data["heart-rate"].empty)


if __name__ == "__main__":
    unittest.main()
