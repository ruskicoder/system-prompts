"""Append-only JSON-lines ledger (spec 3.5).

A crash can leave a last line without its newline. Reading ignores that line, and the next
append cuts it off first, so a resumed run never sees half a record. Any other unreadable
line is an error: the ledger is evidence and is never repaired silently.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        raw = self.path.read_bytes()
        lines = raw.split(b"\n")
        complete = lines[:-1]  # the part after the last newline is empty or truncated
        entries = []
        for number, line in enumerate(complete, start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise LedgerError(f"{self.path}:{number}: unreadable line ({exc})") from exc
        return entries

    def append(self, entry: dict) -> None:
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a+b") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                if size:
                    handle.seek(max(0, size - 65536))
                    tail = handle.read()
                    if not tail.endswith(b"\n"):
                        cut = tail.rfind(b"\n")
                        keep = size - len(tail) + cut + 1 if cut >= 0 else (0 if size <= 65536 else None)
                        if keep is None:
                            raise LedgerError(f"{self.path}: last line longer than 64 KiB and truncated")
                        handle.truncate(keep)
                handle.seek(0, os.SEEK_END)
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
