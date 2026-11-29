"""Read-only sleep and respiratory metrics, isolated from coaching."""
from datetime import timedelta
import math

import pandas as pd

from google_health_data import WEARABLES, _list_all, _date_dict_to_timestamp, _interval_end_timestamp

THRESHOLDS = (94, 92, 90, 88)


def utc(value):
    return pd.to_datetime(value, utc=True, errors="coerce")


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def points(client, kind, field, start, end, page_size=1000):
    filt = f'{field} >= "{start}" AND {field} < "{end}"'
    return _list_all(client, kind, filt, reconciled=True,
                     data_source_family=WEARABLES, page_size=page_size)


def sleep_sessions(client, start, end):
    rows = {}
    for point in points(client, "sleep", "sleep.interval.civil_end_time",
                        start.isoformat(), end.isoformat(), 25):
        s = point.get("sleep", {})
        interval = s.get("interval", {})
        a, z = utc(interval.get("startTime")), utc(interval.get("endTime"))
        local = _interval_end_timestamp(interval)
        meta = s.get("metadata", {})
        if pd.isna(a) or pd.isna(z) or local is None or z <= a or meta.get("nap") or meta.get("mainSleep") is False:
            continue
        summary = s.get("summary", {})
        day = local.date()
        stages = {v.get("type"): number(v.get("minutes")) for v in summary.get("stagesSummary", [])}
        row = dict(date=day, start=a, end=z, asleep_min=number(summary.get("minutesAsleep")),
                   awake_min=number(summary.get("minutesAwake")), deep_min=stages.get("DEEP"),
                   rem_min=stages.get("REM"), light_min=stages.get("LIGHT"))
        if day not in rows or (row["asleep_min"] or 0) > (rows[day]["asleep_min"] or 0):
            rows[day] = row
    return sorted(rows.values(), key=lambda x: x["date"])


DAILY = {
    "daily-oxygen-saturation": ("dailyOxygenSaturation", {
        "averagePercentage": "SpO2 daily average (%)",
        "lowerBoundPercentage": "SpO2 confidence lower (%)",
        "upperBoundPercentage": "SpO2 confidence upper (%)"}),
    "daily-respiratory-rate": ("dailyRespiratoryRate", {"breathsPerMinute": "Breaths/min"}),
    "daily-heart-rate-variability": ("dailyHeartRateVariability", {
        "averageHeartRateVariabilityMilliseconds": "HRV (ms)",
        "deepSleepRootMeanSquareOfSuccessiveDifferencesMilliseconds": "Deep HRV (ms)",
        "nonRemHeartRateBeatsPerMinute": "Non-REM HR (bpm)"}),
    "daily-resting-heart-rate": ("dailyRestingHeartRate", {"beatsPerMinute": "Resting HR (bpm)"}),
    "daily-sleep-temperature-derivations": ("dailySleepTemperatureDerivations", {
        "nightlyTemperatureCelsius": "Skin temperature (C)",
        "baselineTemperatureCelsius": "Skin baseline (C)"}),
}


def load_history(client, start, end):
    days = {d.date(): {"date": d.date()} for d in pd.date_range(start, end - timedelta(days=1))}
    errors = {}
    sessions = []
    try:
        sessions = sleep_sessions(client, start, end)
        for s in sessions:
            if s["date"] in days:
                days[s["date"]].update({k: v for k, v in s.items() if k not in ("start", "end")})
    except Exception:
        errors["sleep"] = "Unavailable (API request or parsing failed)."
    for kind, (payload, fields) in DAILY.items():
        try:
            for point in points(client, kind, kind.replace("-", "_") + ".date",
                                start.isoformat(), end.isoformat()):
                v = point.get(payload, {})
                d = _date_dict_to_timestamp(v.get("date"))
                if d is None or d.date() not in days:
                    continue
                days[d.date()].update({label: number(v.get(key)) for key, label in fields.items()})
        except Exception:
            errors[kind] = "Unavailable (API request or parsing failed)."
    frame = pd.DataFrame(days.values())
    if {"Skin temperature (C)", "Skin baseline (C)"}.issubset(frame.columns):
        frame["Skin deviation (C)"] = pd.to_numeric(frame["Skin temperature (C)"], errors="coerce") - pd.to_numeric(frame["Skin baseline (C)"], errors="coerce")
    return frame, sessions, errors


def samples(client, kind, payload, value_key, start, end, lower, upper, page_size=1000):
    field = kind.replace("-", "_") + ".sample_time.physical_time"
    rows = []
    for point in points(client, kind, field, start.isoformat(), end.isoformat(), page_size):
        value = point.get(payload, {})
        t = utc(value.get("sampleTime", {}).get("physicalTime"))
        n = number(value.get(value_key))
        if pd.notna(t) and start <= t < end and n is not None and lower <= n <= upper:
            rows.append((t, n))
    frame = pd.DataFrame(rows, columns=["time", "value"])
    if frame.empty:
        return frame
    # Multiple values at a timestamp are not independent minutes.
    return frame.groupby("time", as_index=False)["value"].median().sort_values("time")


def oxygen_minutes(frame, start, end):
    # UTC buckets preserve actual elapsed time on daylight-saving changes.
    # Missing buckets stay NaN and are never counted as normal.
    grid = pd.date_range(start.floor("min"), end.ceil("min"), freq="min", inclusive="left")
    if frame.empty:
        values = pd.Series(index=grid, dtype=float)
    else:
        f = frame[(frame["time"] >= start) & (frame["time"] < end)].copy()
        values = f.groupby(f["time"].dt.floor("min"))["value"].median().reindex(grid)
    observed = values.dropna()
    stats = {"observed": len(observed), "expected": len(grid),
             "coverage": len(observed) / len(grid) if len(grid) else None,
             "min": observed.min() if len(observed) else None,
             "max": observed.max() if len(observed) else None,
             "mean": observed.mean() if len(observed) else None}
    for threshold in THRESHOLDS:
        stats[f"below_{threshold}"] = int((observed < threshold).sum()) if len(observed) else None
    return values, stats


def load_night(client, start, end):
    data, errors = {}, {}
    for kind, payload, key, lo, hi in [
        ("oxygen-saturation", "oxygenSaturation", "percentage", 1, 100),
        ("heart-rate", "heartRate", "beatsPerMinute", 1, 300),
    ]:
        try:
            data[kind] = samples(client, kind, payload, key, start, end, lo, hi)
        except Exception:
            errors[kind] = "Unavailable (API request or parsing failed)."
    try:
        kind = "respiratory-rate-sleep-summary"
        field = "respiratory_rate_sleep_summary.sample_time.physical_time"
        matches = []
        # A summary may be stamped at the session end; allow that exact instant.
        for p in points(client, kind, field, start.isoformat(),
                        (end + pd.Timedelta(seconds=1)).isoformat()):
            v = p.get("respiratoryRateSleepSummary", {})
            t = utc(v.get("sampleTime", {}).get("physicalTime"))
            if pd.notna(t) and start <= t <= end:
                matches.append(v)
        if len(matches) == 1:
            data[kind] = {stage: number(matches[0].get(stage + "SleepStats", {}).get("breathsPerMinute"))
                          for stage in ("full", "deep", "light", "rem")}
        elif len(matches) > 1:
            errors[kind] = "Multiple matching summaries; no unambiguous session match."
    except Exception:
        errors["respiratory-rate-sleep-summary"] = "Unavailable (API request or parsing failed)."
    return data, errors
