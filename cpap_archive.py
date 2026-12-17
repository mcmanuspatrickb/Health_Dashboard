"""Read-only CPAP archive inventory; no clinical decoding or persistence."""
import hashlib
import re
import stat
from pathlib import PurePosixPath
from zipfile import ZipFile

MAX_BYTES = 256 * 1024 * 1024
MAX_FILES = 10000
PATTERN = re.compile(r"(event|signal)_(\d+)\.(xml|wmedf)$")

def inspect_archive(source):
    sessions = {}
    seen = set()
    with ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_BYTES:
            raise ValueError("Archive exceeds safety limits")
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in entry.filename
                    or ":" in entry.filename or stat.S_ISLNK(entry.external_attr >> 16)
                    or entry.flag_bits & 1 or path in seen):
                raise ValueError("Unsafe or duplicate archive entry")
            seen.add(path)
            if entry.is_dir():
                continue
            match = PATTERN.fullmatch(path.name)
            if not match or len(path.parts) < 3:
                continue
            kind, number, extension = match.groups()
            if (kind, extension) not in {("event", "xml"), ("signal", "wmedf")}:
                continue
            day = path.parent.name
            from datetime import datetime
            datetime.strptime(day, "%Y%m%d")
            device = hashlib.sha256(path.parent.parent.name.encode()).hexdigest()
            key = (device, day, number)
            row = sessions.setdefault(key, {})
            if kind in row:
                raise ValueError("Duplicate session component")
            with archive.open(entry) as stream:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
            row[kind] = digest.hexdigest()
    return [{"device_key": key[0], "recording_date": key[1], "session": key[2],
             "event_hash": row.get("event"), "signal_hash": row.get("signal"),
             "complete": "event" in row and "signal" in row}
            for key, row in sorted(sessions.items())]
