"""Opt-in historical Fitbit export; bounded, independent metric requests.

No shared cache or live database writes in the retrieval layer.
Only validated API estimates, not optical sensor data.
"""
from datetime import timedelta
import pandas as pd

from sleep_respiratory_data import samples, sleep_sessions, oxygen_minutes, THRESHOLDS

METRICS = {
    "spo2": ("oxygen-saturation", "oxygenSaturation", "percentage", 1, 100),
    "heart_rate": ("heart-rate", "heartRate", "beatsPerMinute", 1, 300),
}
SAMPLE_COLUMNS = ["metric", "timestamp_utc", "value"]
NIGHT_COLUMNS = ["wake_date", "start_utc", "end_utc", "asleep_min",
                 "awake_min", "deep_min", "rem_min", "light_min",
                 "spo2_status", "heart_rate_status", "expected_minutes",
                 "observed_minutes", "coverage_pct", "mean_spo2", "min_spo2",
                 *[f"below_{t}" for t in THRESHOLDS]]


def collect_history(client, start, end, include_hr=False):
    """Date bounds are local wake dates, end exclusive, max 31 days per call."""
    if not 0 < (end - start).days <= 31:
        raise ValueError("Choose 1–31 days per import")
    sessions = sleep_sessions(client, start, end)
    selected = [s for s in sessions if start <= s["date"] < end]
    groups = {}
    for s in selected:
        groups.setdefault((s["date"] - start).days // 7, []).append(s)
    rows, blocks, errors = [], [], []
    for group in groups.values():
        a, z = min(s["start"] for s in group), max(s["end"] for s in group)
        data, status = {}, {}
        for metric, spec in METRICS.items():
            if metric == "heart_rate" and not include_hr:
                status[metric] = "not_requested"
                continue
            try:
                data[metric] = samples(client, *spec[:3], a, z, *spec[3:], page_size=1000)
                status[metric] = "retrieved"
            except Exception:
                status[metric] = "query_failed"
                errors.append(f"{metric}: request failed for {group[0]['date']} to {group[-1]['date']}")
        for s in group:
            begin, finish = s["start"], s["end"]
            row = {"wake_date": s["date"], "start_utc": begin, "end_utc": finish,
                   **{k: s.get(k) for k in ("asleep_min", "awake_min", "deep_min", "rem_min", "light_min")}}
            for metric in METRICS:
                row[metric + "_status"] = status[metric]
                if metric not in data:
                    continue
                f = data[metric]
                subset = f.loc[(f["time"] >= begin) & (f["time"] < finish)] if not f.empty else f
                row[metric + "_status"] = "observed" if not subset.empty else "no_valid_samples"
                if not subset.empty:
                    blocks.append(subset.rename(columns={"time": "timestamp_utc"}).assign(metric=metric)[SAMPLE_COLUMNS])
                if metric == "spo2":
                    _, stats = oxygen_minutes(subset, begin, finish)
                    row.update(expected_minutes=stats["expected"], observed_minutes=stats["observed"],
                               coverage_pct=100 * stats["coverage"] if stats["coverage"] is not None else None,
                               mean_spo2=stats["mean"], min_spo2=stats["min"],
                               **{f"below_{t}": stats[f"below_{t}"] for t in THRESHOLDS})
            rows.append(row)
    # Include missing sleep dates explicitly. Never infer normal oxygen.
    present = {row["wake_date"] for row in rows}
    for day in pd.date_range(start, end - timedelta(days=1)):
        if day.date() not in present:
            rows.append({"wake_date": day.date(), "spo2_status": "no_recorded_sleep",
                         "heart_rate_status": "no_recorded_sleep"})
    nights = pd.DataFrame(rows, columns=NIGHT_COLUMNS).sort_values("wake_date")
    points = pd.concat(blocks, ignore_index=True) if blocks else pd.DataFrame(columns=SAMPLE_COLUMNS)
    if not points.empty:
        # Overlapping sleep windows can repeat the same API point.
        points = points.groupby(["metric", "timestamp_utc"], as_index=False)["value"].median()
        points = points.sort_values(["timestamp_utc", "metric"])
    return nights, points, errors
