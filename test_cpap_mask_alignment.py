"""Synthetic-only tests for mask review and clock-aware event matching."""
import unittest
from datetime import datetime
import pandas as pd
from cpap_mask_review import read_nightly, compare_periods
from cpap_detail_alignment import event_rows, waveform


class MaskReviewTests(unittest.TestCase):
    def test_nightly_export_validation(self):
        raw = b"Wake date,Session minutes,Valid oxygen minutes,Coverage (%),Minutes < 94%,Minutes < 92%,Minutes < 90%,Minutes < 88%\n2026-01-02,100,50,50,20,10,5,1\n"
        f = read_nightly(raw)
        self.assertEqual(len(f), 1)
        with self.assertRaises(ValueError):
            read_nightly(raw.replace(b",20,10,5,1",b",20,10,15,1"))
        with self.assertRaises(ValueError):
            read_nightly(raw.replace(b",50,50,",b",50,70,"))

    def test_before_after_no_imputation(self):
        cpap = pd.DataFrame({"date":pd.to_datetime(["2026-01-01","2026-01-02"]),
            "therapy_hours":[8.,6.],"ahi_events":[8,12],
            "High leak histogram (%)":[10.,2.],"Leak P95 (L/min)":[50.,10.]})
        oxygen = read_nightly(b"Wake date,Session minutes,Valid oxygen minutes,Coverage (%),Minutes < 94%,Minutes < 92%,Minutes < 90%,Minutes < 88%\n2026-01-02,100,50,50,20,10,5,1\n")
        result = compare_periods(cpap,oxygen,"2026-01-02",7,50)
        self.assertTrue(pd.isna(result.iloc[0]["Observed % < 90%"]))
        self.assertEqual(result.iloc[1]["Observed % < 90%"],10)
        self.assertEqual(result.iloc[1]["AHI (derived)"],2)

    def test_event_clock_shift_and_bounds(self):
        wall=datetime(2026,1,2,1,0,0)
        start=pd.Timestamp(wall).tz_localize("Europe/Berlin").tz_convert("UTC")
        marker=int(pd.Timestamp(wall,tz="UTC").timestamp())-43200
        raw=(f'<!-- started {marker} --><desc><RespEvent RespEventID="161" EndTime="300" Duration="100"/></desc>').encode()
        found=event_rows(raw,wall,start,60)
        self.assertEqual(found[0]["time"],start+pd.Timedelta(seconds=30))
        self.assertEqual(found[0]["duration_seconds"],10)
        with self.assertRaises(ValueError):
            event_rows(raw,wall,start,20)
        with self.assertRaises(ValueError):
            event_rows(raw.replace(str(marker).encode(),str(marker+3600).encode()),wall,start,60)

    def test_incomplete_waveform(self):
        with self.assertRaises(ValueError):
            waveform(b"short", "Europe/Berlin")


if __name__=="__main__":
    unittest.main()
