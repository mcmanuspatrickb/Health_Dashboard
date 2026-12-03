"""Synthetic tests only. No authenticated API, DB, or user data."""
from datetime import date
import unittest
from unittest.mock import patch
import pandas as pd

from fitbit_intraday_history import collect_history
from fitbit_private_storage import prepare_records, save_history


class TestIntradayHistory(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 1, 2)
        self.a = pd.Timestamp("2026-01-02T00:00:00Z")
        self.z = self.a + pd.Timedelta(minutes=4)
        self.session = {"date": self.day, "start": self.a, "end": self.z, "asleep_min": 3}
        self.samples = pd.DataFrame({"time": [self.a, self.a + pd.Timedelta(seconds=30),
                                              self.a + pd.Timedelta(minutes=2)],
                                     "value": [92., 94., 87.]})

    @patch("fitbit_intraday_history.sleep_sessions")
    @patch("fitbit_intraday_history.samples")
    def test_observed_only_and_missing_days(self, fetch, sessions):
        sessions.return_value = [self.session]
        fetch.return_value = self.samples
        nights, points, errors = collect_history(None, self.day, date(2026, 1, 4))
        first = nights.iloc[0]
        self.assertEqual(len(points), 3)
        self.assertEqual(first["observed_minutes"], 2)
        self.assertEqual(first["coverage_pct"], 50)
        self.assertEqual(first["below_94"], 2)
        self.assertEqual(first["below_92"], 1)
        self.assertEqual(first["below_88"], 1)
        self.assertEqual(nights.iloc[1]["spo2_status"], "no_recorded_sleep")
        self.assertTrue(pd.isna(nights.iloc[1]["below_94"]))
        self.assertEqual(errors, [])
        self.assertEqual(fetch.call_count, 1)
        p, n = prepare_records(nights, points)
        self.assertEqual(len(p), 3)
        self.assertEqual({row[1] for row in n}, {"sleep", "spo2"})

    @patch("fitbit_intraday_history.sleep_sessions")
    @patch("fitbit_intraday_history.samples")
    def test_independent_metric_failure(self, fetch, sessions):
        sessions.return_value = [self.session]
        fetch.side_effect = [RuntimeError("fictional"), self.samples]
        nights, points, errors = collect_history(None, self.day, date(2026, 1, 3), True)
        self.assertEqual(nights.iloc[0]["spo2_status"], "query_failed")
        self.assertEqual(nights.iloc[0]["heart_rate_status"], "observed")
        self.assertTrue(pd.isna(nights.iloc[0]["below_90"]))
        self.assertEqual(set(points["metric"]), {"heart_rate"})
        self.assertEqual(len(errors), 1)
        _, n = prepare_records(nights, points)
        self.assertNotIn("spo2", {row[1] for row in n})

    def test_range_limit_and_storage_gate(self):
        with self.assertRaises(ValueError):
            collect_history(None, self.day, date(2026, 3, 1))
        with patch("fitbit_private_storage.require_owner", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                save_history(None, None)


if __name__ == "__main__":
    unittest.main()
