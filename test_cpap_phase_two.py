"""Synthetic-only tests for phase 2; no live services or personal data."""
import unittest
from unittest.mock import patch
import pandas as pd

from cpap_prisma import histogram_metrics, histogram_percentile, LEAK_BINS
from external_oximetry import read_oximetry, minute_summary, matched_minutes
from cpap_cross_source import join_sources
from cpap_private_storage import pseudonymize, encode_row, decode_row, require_owner
from datetime import date


class PhaseTwoTests(unittest.TestCase):
    def test_histograms(self):
        leak = [0] * 20
        leak[2], leak[14] = 90, 10
        pressure = [0] * 33
        pressure[8], pressure[10] = 90, 10
        row = histogram_metrics({"10": leak, "21": pressure})
        self.assertEqual(row["Leak P50 (L/min)"], 5)
        self.assertEqual(row["Leak P95 (L/min)"], 50)
        self.assertEqual(row["High leak histogram (%)"], 10)
        self.assertEqual(row["Pressure demand P90 (cmH2O)"], 8)
        self.assertEqual(row["Pressure demand P95 (cmH2O)"], 9)
        self.assertIsNone(histogram_percentile([0]*20, LEAK_BINS, .95))
        self.assertIsNone(histogram_percentile([-1]*20, LEAK_BINS, .95))

    def test_oximetry_minute_gaps_and_matching(self):
        raw = b"timestamp,spo2,pulse\n2024-01-02T01:00:00+01:00,96,60\n2024-01-02T01:00:10+01:00,92,62\n2024-01-02T01:02:00+01:00,87,70\n"
        values, stats = minute_summary(read_oximetry(raw))
        self.assertEqual(stats["observed"], 2)
        self.assertEqual(stats["expected"], 3)
        self.assertEqual(stats["below_90"], 1)
        self.assertEqual(stats["below_94"], 1)
        self.assertTrue(pd.isna(values.iloc[1]))
        wearable = pd.Series([95, 98, 89], index=values.index)
        paired, bias, error = matched_minutes(values, wearable)
        self.assertEqual(len(paired), 2)
        self.assertEqual(bias, -1.5)
        self.assertEqual(error, 1.5)

    def test_reject_ambiguous_time_and_conflicts(self):
        with self.assertRaises(ValueError):
            read_oximetry(b"timestamp,spo2\n2024-01-02T01:00:00,96\n")
        with self.assertRaises(ValueError):
            read_oximetry(b"timestamp,spo2\n2024-01-02T01:00:00Z,96\n2024-01-02T01:00:00Z,90\n")

    def test_date_match_no_imputation(self):
        cpap = pd.DataFrame({"date": pd.to_datetime(["2024-01-02", "2024-01-03"]), "therapy_hours":[8, 7]})
        wearable = pd.DataFrame({"date":[date(2024,1,2)], "asleep_min":[450]})
        scale = pd.DataFrame({"date": pd.to_datetime(["2024-01-02 07:00", "2024-01-02 09:00"]), "weight_kg":[90,92]})
        result = join_sources(cpap, wearable, scale)
        self.assertEqual(result["weight_kg"].iloc[0], 91)
        self.assertTrue(pd.isna(result["weight_kg"].iloc[1]))
        self.assertTrue(pd.isna(result["asleep_min"].iloc[1]))

    def test_storage_identity_and_serialization(self):
        day = date(2024, 1, 1)
        row = {"date": date(2024, 1, 2), "therapy_minutes": 480}
        snapshots = [("fictional-device", (1, 1), {day: row})]
        a = pseudonymize(snapshots, "fictional-key")
        b = pseudonymize(snapshots, "fictional-key")
        self.assertEqual(a, b)
        self.assertNotEqual(a[0][0], "fictional-device")
        self.assertEqual(decode_row(encode_row(row)), row)
        with patch("cpap_private_storage.owner_config", return_value=None):
            with self.assertRaises(PermissionError):
                require_owner()


if __name__ == "__main__":
    unittest.main()
