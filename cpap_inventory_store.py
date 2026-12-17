"""SQLite inventory storage for isolated development; no raw clinical data."""
import sqlite3
from cpap_reconcile import reconcile

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cpap_inventory (
        device_key TEXT NOT NULL, recording_date TEXT NOT NULL,
        session TEXT NOT NULL, event_hash TEXT, signal_hash TEXT,
        complete INTEGER NOT NULL CHECK (complete IN (0,1)),
        PRIMARY KEY (device_key, recording_date, session)
    )""")
    conn.commit()

def import_inventory(conn, incoming):
    """Own transaction; callers must not have an active transaction."""
    if conn.in_transaction:
        raise ValueError("Active transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        fields = ("device_key", "recording_date", "session", "event_hash", "signal_hash", "complete")
        existing = [dict(zip(fields, row)) for row in conn.execute(
            "SELECT device_key, recording_date, session, event_hash, signal_hash, complete FROM cpap_inventory")]
        changes = reconcile(existing, incoming)
        for row in changes["new"] + changes["completed"]:
            conn.execute("""INSERT INTO cpap_inventory VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_key, recording_date, session) DO UPDATE SET
                event_hash=excluded.event_hash, signal_hash=excluded.signal_hash,
                complete=excluded.complete""", tuple(row[k] for k in fields))
        conn.commit()
        return {key: len(rows) for key, rows in changes.items()}
    except BaseException:
        conn.rollback()
        raise
