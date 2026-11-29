"""Fictional-only tests for long-term oxygen statistics."""
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd

from sleep_oxygen_history import load_oxygen_history, period_summary, rolling_summary, COUNT_FIELDS


def session(day, duration=3):
    start = pd.Timestamp(day, tz="UTC") - pd.Timedelta(minutes=4)
    return {"date": day, "start": start, "end": start + pd.Timedelta(minutes=4), "asleep_min": duration}


def readings(s, values):
    return pd.DataFrame({"time": [s["start"] + pd.Timedelta(minutes=i) for i in range(len(values))],
                         "value": values})


class HistoricalOxygenTests(unittest.TestCase):
    def test_counts_coverage_sleep_duration_and_missing(self):
        start = date(2026, 1, 1)
        s1, s2, s3 = [session(start + timedelta(days=i), duration=3+i) for i in range(3)]
        data = pd.concat([readings(s1, [87, 89, 91, 93]), readings(s2, [96])], ignore_index=True)
        with patch("sleep_oxygen_history.sleep_sessions", return_value=[s1, s2, s3]), patch("sleep_oxygen_history.samples", return_value=data):
            frame, errors = load_oxygen_history(object(), start, start + timedelta(days=4))
        self.assertEqual(errors, [])
        self.assertEqual(frame["status"].tolist(), ["observed", "observed", "no_valid_oxygen", "no_recorded_sleep"])
        self.assertEqual(frame.loc[0, COUNT_FIELDS].tolist(), [4, 3, 2, 1])
        self.assertEqual(frame.loc[1, COUNT_FIELDS].tolist(), [0, 0, 0, 0])
        self.assertTrue(frame.loc[2, COUNT_FIELDS].isna().all())
        self.assertTrue(frame.loc[3, COUNT_FIELDS].isna().all())
        self.assertEqual(frame.loc[1, "coverage_pct"], 25)
        self.assertEqual(frame.loc[2, "coverage_pct"], 0)
        self.assertTrue(pd.isna(frame.loc[3, "coverage_pct"]))
        result = period_summary(frame, 70)
        self.assertEqual(result["sleep_nights"], 3)
        self.assertEqual(result["eligible_nights"], 1)
        self.assertAlmostEqual(result["avg_sleep_hours"], 4/60)
        self.assertEqual(result["avg_below_94"], 4)
        self.assertEqual(result["pct_below_88"], 25)
        all_valid = period_summary(frame, 0)
        self.assertEqual(all_valid["eligible_nights"], 2)
        self.assertEqual(all_valid["avg_below_94"], 2)
        self.assertEqual(all_valid["pct_below_94"], 80)
        self.assertEqual(all_valid["eligible_coverage_pct"], 62.5)

    def test_request_error_stops_older_queries(self):
        start = date(2026, 1, 1)
        sessions = [session(start + timedelta(days=i)) for i in (0, 7, 14)]
        with patch("sleep_oxygen_history.sleep_sessions", return_value=sessions), patch(
                "sleep_oxygen_history.samples", side_effect=[readings(sessions[-1], [95]*4), RuntimeError("fictional API error")]) as fetch:
            frame, errors = load_oxygen_history(object(), start, start + timedelta(days=15))
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(frame.loc[14, "status"], "observed")
        self.assertEqual(frame.loc[7, "status"], "oxygen_query_failed")
        self.assertEqual(frame.loc[0, "status"], "not_retrieved")
        self.assertTrue(pd.isna(frame.loc[7, "below_94"]))
        self.assertTrue(pd.isna(frame.loc[0, "below_94"]))
        self.assertEqual(len(errors), 1)

    def test_no_sleep_data_or_error(self):
        start = date(2026, 1, 1)
        with patch("sleep_oxygen_history.sleep_sessions", side_effect=RuntimeError("fictional failure")):
            frame, errors = load_oxygen_history(object(), start, start + timedelta(days=3))
        self.assertEqual(len(errors), 1)
        self.assertTrue(frame["status"].eq("sleep_query_failed").all())
        result = period_summary(frame)
        self.assertEqual(result["eligible_nights"], 0)
        self.assertTrue(pd.isna(result["avg_below_90"]))
        self.assertIsNone(result["pct_below_90"])

    def test_threshold_strict_and_rolling_calendar_window(self):
        start = date(2026, 1, 1)
        sessions = [session(start + timedelta(days=i)) for i in (0, 2, 3)]
        data = pd.concat([readings(s, [88, 90, 92, 94]) for s in sessions], ignore_index=True)
        with patch("sleep_oxygen_history.sleep_sessions", return_value=sessions), patch("sleep_oxygen_history.samples", return_value=data):
            frame, errors = load_oxygen_history(object(), start, start + timedelta(days=5))
        self.assertEqual(frame.loc[0, COUNT_FIELDS].tolist(), [3, 2, 1, 0])
        trend = rolling_summary(frame, 3, 70)
        self.assertTrue(pd.isna(trend.loc[1, "avg_below_94"]))
        self.assertEqual(trend.loc[2, "avg_below_94"], 3)
        self.assertEqual(trend.loc[2, "eligible_nights"], 2)
        self.assertEqual(trend.loc[4, "avg_below_94"], 3)


if __name__ == "__main__":
    unittest.main()
