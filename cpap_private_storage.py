"""Opt-in, owner-gated daily CPAP persistence.

This module is disabled by default. Configure a dedicated private Postgres database
and verified Streamlit OIDC owner identity only after hosting access review.
No raw archives, waveform files, or device serial numbers are stored.
"""
import hashlib
import hmac
import os
from collections import defaultdict
from datetime import date

CREATE = """
CREATE TABLE IF NOT EXISTS cpap_daily_v1 (
    device_key TEXT NOT NULL,
    therapy_day DATE NOT NULL,
    snapshot_date BIGINT NOT NULL,
    snapshot_hash BIGINT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY (device_key, therapy_day)
)
"""


def secret(name):
    value = os.getenv(name)
    if value:
        return value
    import streamlit as st
    try:
        return st.secrets.get(name)
    except Exception:
        return None


def owner_config():
    import streamlit as st
    if str(secret("CPAP_STORAGE_ENABLED")).lower() != "true":
        return None
    dsn, key, sub, issuer = (secret(k) for k in (
        "CPAP_DATABASE_URL", "CPAP_DEVICE_HMAC_KEY",
        "CPAP_OWNER_SUB", "CPAP_OWNER_ISSUER"))
    if not all((dsn, key, sub, issuer)):
        return None
    try:
        if not st.user.is_logged_in or st.user.get("sub") != sub or st.user.get("iss") != issuer:
            return None
    except Exception:
        return None
    if len(str(key)) < 32:
        return None
    return str(dsn), str(key)


def require_owner():
    cfg = owner_config()
    if cfg is None:
        raise PermissionError("Private CPAP storage is not available")
    return cfg


def pseudonymize(snapshots, key):
    return [(hmac.new(key.encode(), device.encode(), hashlib.sha256).hexdigest(),
             stamp, rows) for device, stamp, rows in snapshots]


def encode_row(row):
    return {**row, "date": row["date"].isoformat()}


def decode_row(row):
    return {**row, "date": date.fromisoformat(row["date"])}


def load_saved():
    import psycopg
    dsn, _ = require_owner()
    with psycopg.connect(dsn, connect_timeout=10) as con:
        if con.execute("SELECT to_regclass('cpap_daily_v1')").fetchone()[0] is None:
            return []
        rows = con.execute("""
            SELECT device_key, therapy_day, snapshot_date, snapshot_hash, payload
            FROM cpap_daily_v1 ORDER BY therapy_day
        """).fetchall()
    grouped = defaultdict(dict)
    for device, day, stamp, digest, payload in rows:
        grouped[(device, stamp, digest)][day] = decode_row(payload)
    return [(device, (stamp, digest), daily)
            for (device, stamp, digest), daily in grouped.items()]


def save_snapshots(snapshots):
    import psycopg
    from psycopg.types.json import Jsonb
    from cpap_prisma import combine_snapshots
    dsn, key = require_owner()
    snapshots = pseudonymize(snapshots, key)
    if not snapshots:
        raise ValueError("No validated snapshots")
    combine_snapshots(snapshots)
    device_key = snapshots[0][0]
    with psycopg.connect(dsn, connect_timeout=10) as con:
        # Serialize imports, including first-time table creation.
        con.execute("SELECT pg_advisory_xact_lock(68415071)")
        con.execute(CREATE)
        stored_devices = con.execute("SELECT DISTINCT device_key FROM cpap_daily_v1").fetchall()
        if any(device != device_key for device, in stored_devices):
            raise ValueError("Dedicated store already contains another machine")
        changed = 0
        for device, stamp, rows in sorted(snapshots, key=lambda x: x[1]):
            for day, row in rows.items():
                payload = encode_row(row)
                old = con.execute("""
                    SELECT snapshot_date, snapshot_hash, payload FROM cpap_daily_v1
                    WHERE device_key = %s AND therapy_day = %s
                """, (device, day)).fetchone()
                if old and tuple(old[:2]) == stamp:
                    if old[2] != payload:
                        raise ValueError("Conflicting equal-version record")
                    continue
                if old and tuple(old[:2]) > stamp:
                    continue
                result = con.execute("""
                    INSERT INTO cpap_daily_v1
                        (device_key, therapy_day, snapshot_date, snapshot_hash, payload)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (device_key, therapy_day) DO UPDATE SET
                        snapshot_date = EXCLUDED.snapshot_date,
                        snapshot_hash = EXCLUDED.snapshot_hash,
                        payload = EXCLUDED.payload
                    WHERE (cpap_daily_v1.snapshot_date, cpap_daily_v1.snapshot_hash)
                        < (EXCLUDED.snapshot_date, EXCLUDED.snapshot_hash)
                """, (device, day, *stamp, Jsonb(payload)))
                changed += result.rowcount
    return changed
