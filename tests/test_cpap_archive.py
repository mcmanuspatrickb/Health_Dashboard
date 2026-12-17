import io
import unittest
from zipfile import ZipFile
from cpap_archive import inspect_archive

def fixture(entries):
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        for name, value in entries:
            archive.writestr(name, value)
    data.seek(0)
    return data

class ArchiveTests(unittest.TestCase):
    def test_pair_and_stable_identity(self):
        entries = [("fictional/20990101/event_1.xml", "fiction"),
                   ("fictional/20990101/signal_1.wmedf", "fiction")]
        first = inspect_archive(fixture(entries))
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0]["complete"])
        self.assertEqual(first, inspect_archive(fixture(
            [("backup/" + n, v) for n, v in entries])))
    def test_missing_signal(self):
        rows = inspect_archive(fixture([("fictional/20990101/event_1.xml", "fiction")]))
        self.assertFalse(rows[0]["complete"])
    def test_traversal(self):
        with self.assertRaises(ValueError):
            inspect_archive(fixture([("../escape", "fiction")]))
