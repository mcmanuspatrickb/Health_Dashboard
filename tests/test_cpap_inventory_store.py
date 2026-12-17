import sqlite3
import unittest
from cpap_inventory_store import initialize, import_inventory

def row(session="1", event="fiction-event", signal="fiction-signal"):
    return dict(device_key="fiction-device", recording_date="20990101",
                session=session, event_hash=event, signal_hash=signal,
                complete=bool(event and signal))

class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        initialize(self.conn)
        self.addCleanup(self.conn.close)

    def test_repeat_and_conflict(self):
        self.assertEqual(import_inventory(self.conn, [row()])["new"], 1)
        self.assertEqual(import_inventory(self.conn, [row()])["unchanged"], 1)
        self.assertEqual(import_inventory(self.conn, [row(event="changed")])["conflict"], 1)
        self.assertEqual(self.conn.execute("SELECT event_hash FROM cpap_inventory").fetchone()[0], "fiction-event")

    def test_incomplete(self):
        self.assertEqual(import_inventory(self.conn, [row(signal=None)])["incomplete"], 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM cpap_inventory").fetchone()[0], 0)
        self.assertEqual(import_inventory(self.conn, [row()])["new"], 1)

    def test_rollback(self):
        self.conn.execute("CREATE TRIGGER reject_second BEFORE INSERT ON cpap_inventory WHEN NEW.session = '2' BEGIN SELECT RAISE(ABORT, 'fictional failure'); END")
        self.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            import_inventory(self.conn, [row(), row(session="2")])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM cpap_inventory").fetchone()[0], 0)

    def test_duplicate_input(self):
        with self.assertRaises(ValueError):
            import_inventory(self.conn, [row(), row()])
        self.assertFalse(self.conn.in_transaction)
