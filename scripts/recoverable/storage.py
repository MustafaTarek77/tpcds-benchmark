"""Durable files, a single-writer lock, and a checksummed event journal."""

import contextlib
import fcntl
import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path


class IntegrityError(ValueError):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_bytes(path, contents):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path, value):
    atomic_bytes(path, json.dumps(value, indent=2, allow_nan=False).encode() + b"\n")


@contextlib.contextmanager
def run_lock(run_dir):
    with (Path(run_dir) / ".lock").open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise IntegrityError("Another coordinator holds this run's writer lock") from error
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class Journal:
    def __init__(self, run_dir, repair=False):
        self.path = Path(run_dir) / "attempts.jsonl"
        self.events = []
        self.partial_tail = False
        self.write_failed = False
        data = self.path.read_bytes() if self.path.exists() else b""
        committed_length = 0
        for line in data.splitlines(keepends=True):
            if not line.endswith(b"\n"):
                self.partial_tail = True
                break
            try:
                event = json.loads(line)
                checksum = event.pop("checksum")
                previous = self.events[-1]["checksum"] if self.events else None
                if event["sequence"] != len(self.events) + 1 or event["previous"] != previous:
                    raise IntegrityError("Journal sequence or hash chain is broken")
                if digest(event) != checksum:
                    raise IntegrityError("Journal record checksum mismatch")
                event["checksum"] = checksum
            except (ValueError, KeyError, TypeError) as error:
                raise IntegrityError(f"Invalid committed journal record {len(self.events) + 1}: {error}") from error
            self.events.append(event)
            committed_length += len(line)
        if self.partial_tail and repair:
            # Archive an uncommitted final fragment before repairing the append boundary.
            archive = self.path.parent / f"journal-tail-{uuid.uuid4().hex}.bin"
            atomic_bytes(archive, data[committed_length:])
            with self.path.open("r+b") as output:
                output.truncate(committed_length)
                output.flush()
                os.fsync(output.fileno())
            self.partial_tail = False
            self.append("journal_tail_recovered", archive=archive.name)

    def append(self, event_type, **fields):
        if self.write_failed:
            raise IntegrityError("A journal write failed; stop and reload the run before further appends")
        if self.partial_tail:
            raise IntegrityError("Repair the incomplete journal tail under the writer lock first")
        event = {
            "sequence": len(self.events) + 1,
            "previous": self.events[-1]["checksum"] if self.events else None,
            "timestamp": utc_now(),
            "event": event_type,
            **fields,
        }
        event["checksum"] = digest(event)
        try:
            with self.path.open("ab") as output:
                output.write(canonical(event) + b"\n")
                output.flush()
                os.fsync(output.fileno())
            self.events.append(event)
        except OSError:
            self.write_failed = True
            raise
        return event
