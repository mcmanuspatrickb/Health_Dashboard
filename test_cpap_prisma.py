"""Fictional-only regression cases for the prisma daily importer."""
import io
import json
import unittest
import zipfile
from datetime import datetime, timezone

from cpap_prisma import read_prisma, combine_snapshots, period_summary


def fixture(day=2, hour=2, minutes=480, oa_total=12, ca_total=4,
            oa=3, ca=2, stamp=100, device="fictional"):
    ts = int(datetime(2024, 1, day, hour, tzinfo=timezone.utc).timestamp())
    doc = {"version": "1.2.0", "dev": {"devid": "0x92", "sn": device},
           "date": str(stamp), "hash": str(stamp),
           "days": [{"day": {"5": ts, "6": minutes, "16": oa_total,
                              "17": ca_total, "18": 8, "37": oa, "38": ca}}]}
    return json.dumps(doc).encode()


class PrismaTests(unittest.TestCase):
    def test_noon_boundary_and_rates(self):
        frame = combine_snapshots([read_prisma(fixture())])
        row = frame.iloc[0]
        self.assertEqual(str(row["date"].date()), "2024-01-02")
        self.assertEqual(row["AHI (derived)"], 2)
        self.assertEqual(row["OAI"], 3 / 8)
        self.assertEqual(row["CAI"], 2 / 8)
        self.assertEqual(row["HI"], 11 / 8)
        evening = combine_snapshots([read_prisma(fixture(day=1, hour=22))])
        self.assertEqual(str(evening.iloc[0]["date"].date()), "2024-01-02")

    def test_dedup_and_newer_snapshot(self):
        old = read_prisma(fixture())
        new = read_prisma(fixture(minutes=600, stamp=101))
        frame = combine_snapshots([new, old, old])
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0]["therapy_minutes"], 600)
        with self.assertRaises(ValueError):
            combine_snapshots([old, read_prisma(fixture(minutes=600))])

    def test_zero_and_weighted_summary(self):
        frame = combine_snapshots([read_prisma(fixture()),
            read_prisma(fixture(day=3, minutes=240)),
            read_prisma(fixture(day=4, minutes=0, oa_total=0, ca_total=0, oa=0, ca=0))])
        self.assertEqual(period_summary(frame)["AHI (derived)"], 32 / 12)
        self.assertEqual(period_summary(frame)["Therapy nights"], 2)
        self.assertTrue(frame["AHI (derived)"].isna().iloc[-1])

    def test_zip_and_invalid_inputs(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("backup/statistic.psstat", fixture())
            z.writestr("backup/ignore.dll", b"never execute")
        self.assertEqual(len(combine_snapshots([read_prisma(archive.getvalue())])), 1)
        with self.assertRaises(ValueError):
            read_prisma(fixture(oa=13))
        with self.assertRaises(ValueError):
            combine_snapshots([read_prisma(fixture()), read_prisma(fixture(device="other"))])


if __name__ == "__main__":
    unittest.main()
