"""Historical oxygen observations. Read-only; no inference through missing samples."""
from datetime import timedelta
import math

import pandas as pd

from sleep_respiratory_data import THRESHOLDS, oxygen_minutes, samples, sleep_sessions

COUNT_FIELDS = [f"below_{t}" for t in THRESHOLDS]


def load_oxygen_history(client, start, end):
    """One row per requested wake date; end exclusive. Load newest weeks first."""
    if end <= start:
        raise ValueError("End date must follow start date.")
    rows = {
        day.date(): {
            "date": day.date(), "sleep_hours": None, "window_minutes": None,
            "valid_minutes": None, "missing_minutes": None, "coverage_pct": None,
            "observed_mean": None, "observed_min": None, "observed_max": None,
            **dict.fromkeys(COUNT_FIELDS), "status": "no_recorded_sleep",
        }
        for day in pd.date_range(start, end - timedelta(days=1))
    }
    errors = []
    try:
        sessions = sleep_sessions(client, start, end)
    except Exception:
        for row in rows.values():
            row["status"] = "sleep_query_failed"
        return pd.DataFrame(rows.values()), ["Sleep session request failed; no oxygen counts can be calculated."]
    grouped = {}
    for s in sessions:
        day = s["date"]
        if day not in rows:
            continue
        a, z = s["start"], s["end"]
        expected = len(pd.date_range(a.floor("min"), z.ceil("min"), freq="min", inclusive="left"))
        duration = s.get("asleep_min")
        row = rows[day]
        row.update(sleep_hours=duration / 60 if duration is not None and duration > 0 else None,
                   window_minutes=expected, status="not_retrieved")
        # Group wake dates into seven-day batches; fetch only the span of actual sessions.
        index = (end - timedelta(days=1) - day).days // 7
        grouped.setdefault(index, []).append(s)
    for index in sorted(grouped):
        group = grouped[index]
        first = min(s["start"] for s in group)
        last = max(s["end"] for s in group)
        try:
            data = samples(client, "oxygen-saturation", "oxygenSaturation", "percentage",
                           first, last, 1, 100, page_size=10000)
        except Exception:
            for s in group:
                rows[s["date"]]["status"] = "oxygen_query_failed"
            dates = sorted(s["date"] for s in group)
            errors.append(f"Oxygen request failed for {dates[0]} to {dates[-1]}. Older batches were not attempted to avoid repeated API failures.")
            break
        for s in group:
            _, stats = oxygen_minutes(data, s["start"], s["end"])
            row = rows[s["date"]]
            row.update(valid_minutes=stats["observed"],
                       missing_minutes=stats["expected"] - stats["observed"],
                       coverage_pct=100 * stats["coverage"] if stats["coverage"] is not None else None,
                       observed_mean=stats["mean"], observed_min=stats["min"],
                       observed_max=stats["max"],
                       status="observed" if stats["observed"] else "no_valid_oxygen",
                       **{field: stats[field] for field in COUNT_FIELDS})
    return pd.DataFrame(rows.values()).sort_values("date").reset_index(drop=True), errors


def numeric(frame):
    result = frame.copy()
    for col in ["sleep_hours", "window_minutes", "valid_minutes", "missing_minutes",
                "coverage_pct", "observed_mean", "observed_min", "observed_max", *COUNT_FIELDS]:
        result[col] = pd.to_numeric(result[col], errors="coerce")
    return result


def eligible_nights(frame, minimum_coverage=70):
    return (frame["status"].eq("observed") & frame["valid_minutes"].gt(0)
            & frame["coverage_pct"].ge(minimum_coverage))


def period_summary(frame, minimum_coverage=70):
    """Averages use observed nights only; sleep duration uses all recorded nights."""
    frame = numeric(frame)
    eligible = frame.loc[eligible_nights(frame, minimum_coverage)]
    valid = eligible["valid_minutes"].sum()
    expected = eligible["window_minutes"].sum()
    result = dict(calendar_days=len(frame), sleep_nights=int(frame["sleep_hours"].count()),
                  oxygen_nights=int(frame["status"].eq("observed").sum()),
                  eligible_nights=len(eligible), avg_sleep_hours=frame["sleep_hours"].mean(),
                  avg_matched_sleep_hours=eligible["sleep_hours"].mean(),
                  eligible_coverage_pct=100 * valid / expected if expected else None)
    for threshold, field in zip(THRESHOLDS, COUNT_FIELDS):
        result[f"avg_below_{threshold}"] = eligible[field].mean()
        result[f"pct_below_{threshold}"] = 100 * eligible[field].sum() / valid if valid else None
    return result


def rolling_summary(frame, window_days, minimum_coverage=70):
    """Calendar-day rolling mean. Require at least half the window to contain data."""
    frame = numeric(frame).sort_values("date")
    good = eligible_nights(frame, minimum_coverage)
    minimum = max(1, math.ceil(window_days / 2))
    result = frame[["date"]].copy()
    result["eligible_nights"] = good.astype(int).rolling(window_days, min_periods=1).sum()
    result["avg_sleep_hours"] = frame["sleep_hours"].rolling(window_days, min_periods=minimum).mean()
    for threshold, field in zip(THRESHOLDS, COUNT_FIELDS):
        result[f"avg_below_{threshold}"] = frame[field].where(good).rolling(window_days, min_periods=minimum).mean()
    return result
