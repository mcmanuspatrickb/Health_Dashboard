"""Optional owner-only storage for validated wearable samples.

Uses the same explicitly configured private database and verified owner gate
as CPAP imports. No writes on retrieval, no automatic schema migration on read.
"""
import math
import pandas as pd
from cpap_private_storage import require_owner

CREATE = """
CREATE TABLE IF NOT EXISTS fitbit_intraday_v1 (
    metric TEXT NOT NULL CHECK (metric IN ('spo2', 'heart_rate')),
    timestamp_utc TIMESTAMPTZ NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (metric, timestamp_utc),
    CHECK ((metric = 'spo2' AND value BETWEEN 1 AND 100) OR
           (metric = 'heart_rate' AND value BETWEEN 1 AND 300))
)
"""
CREATE_NIGHTS = """
CREATE TABLE IF NOT EXISTS fitbit_sleep_night_v1 (
    wake_date DATE NOT NULL,
    section TEXT NOT NULL CHECK (section IN ('sleep', 'spo2', 'heart_rate')),
    payload JSONB NOT NULL,
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (wake_date, section)
)
"""


def clean_json(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):
        return clean_json(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def prepare_records(nights, points):
    sample_rows = []
    for row in points.itertuples(index=False):
        stamp = pd.Timestamp(row.timestamp_utc)
        value = float(row.value)
        limit = {"spo2": 100, "heart_rate": 300}.get(row.metric)
        if limit is None or stamp.tzinfo is None or not math.isfinite(value) or not 1 <= value <= limit:
            raise ValueError("Invalid sample")
        sample_rows.append((row.metric, stamp.to_pydatetime(), value))
    night_rows = []
    for row in nights.to_dict("records"):
        day = pd.Timestamp(row["wake_date"]).date()
        if pd.notna(row["start_utc"]) and pd.notna(row["end_utc"]):
            night_rows.append((day, "sleep", {k: clean_json(row[k]) for k in (
                "start_utc", "end_utc", "asleep_min", "awake_min", "deep_min", "rem_min", "light_min")}))
        # Do not replace previous observations with failed or empty retrievals.
        if row["spo2_status"] == "observed":
            night_rows.append((day, "spo2", {k: clean_json(row[k]) for k in (
                "expected_minutes", "observed_minutes", "coverage_pct", "mean_spo2", "min_spo2",
                "below_94", "below_92", "below_90", "below_88")}))
        if row["heart_rate_status"] == "observed":
            night_rows.append((day, "heart_rate", {"status": "observed"}))
    return sample_rows, night_rows


def save_history(nights, points):
    dsn, _ = require_owner()
    import psycopg
    from psycopg.types.json import Jsonb
    sample_rows, night_rows = prepare_records(nights, points)
    if not sample_rows and not night_rows:
        return 0, 0
    with psycopg.connect(dsn, connect_timeout=10) as con:
        con.execute("SELECT pg_advisory_xact_lock(68415072)")
        con.execute(CREATE)
        con.execute(CREATE_NIGHTS)
        with con.cursor() as cur:
            cur.executemany("""
                INSERT INTO fitbit_intraday_v1 (metric, timestamp_utc, value)
                VALUES (%s, %s, %s)
                ON CONFLICT (metric, timestamp_utc) DO UPDATE
                SET value = EXCLUDED.value, retrieved_at = now()
                WHERE fitbit_intraday_v1.value IS DISTINCT FROM EXCLUDED.value
            """, sample_rows)
            cur.executemany("""
                INSERT INTO fitbit_sleep_night_v1 (wake_date, section, payload)
                VALUES (%s, %s, %s)
                ON CONFLICT (wake_date, section) DO UPDATE
                SET payload = EXCLUDED.payload, retrieved_at = now()
                WHERE fitbit_sleep_night_v1.payload IS DISTINCT FROM EXCLUDED.payload
            """, [(day, section, Jsonb(payload)) for day, section, payload in night_rows])
    return len(sample_rows), len(night_rows)


def load_saved_samples(start, end):
    dsn, _ = require_owner()
    import psycopg
    if not 0 < (end - start).days <= 31:
        raise ValueError("Choose at most 31 days")
    # Include adjacent UTC dates, since requested boundaries are local wake dates.
    from datetime import datetime, time, timedelta, timezone
    a = datetime.combine(start - timedelta(days=1), time.min, tzinfo=timezone.utc)
    z = datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    with psycopg.connect(dsn, connect_timeout=10) as con:
        if con.execute("SELECT to_regclass('fitbit_intraday_v1')").fetchone()[0] is None:
            return pd.DataFrame(columns=["metric", "timestamp_utc", "value"])
        rows = con.execute("""
            SELECT metric, timestamp_utc, value FROM fitbit_intraday_v1
            WHERE timestamp_utc >= %s AND timestamp_utc < %s ORDER BY timestamp_utc, metric
        """, (a, z)).fetchall()
    return pd.DataFrame(rows, columns=["metric", "timestamp_utc", "value"])
