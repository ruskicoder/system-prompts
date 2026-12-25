"""Child processes: memory floor, parallel limit, recorded process ids and halt (spec 2.5, 6.1, 7).

POSIX only, like the trigger runner it wraps. Every child starts in its own session, so its
process id is also its process group id and halt can stop the child with everything it started.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import read_json, write_json

MIN_AVAILABLE_MB = 3072  # the floor run_eval.py uses
MEMORY_MAX_WAIT = 3600
MEMORY_POLL_SECONDS = 5


class RunnerError(Exception):
    """A slot failed for a reason outside the skill: timeout, crash, memory wait or bad output."""


def child_env() -> dict[str, str]:
    """os.environ minus CLAUDECODE, with the harness governance gates off, as run_eval.py does.
    Never written to disk."""
    return {**{k: v for k, v in os.environ.items() if k != "CLAUDECODE"}, "PO_HARNESS_GATES": "off"}


def available_mb() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


def wait_for_memory(floor_mb: int, max_wait: int = MEMORY_MAX_WAIT) -> None:
    deadline = time.monotonic() + max_wait
    while True:
        free = available_mb()
        if floor_mb <= 0 or free is None or free >= floor_mb:
            return
        if time.monotonic() >= deadline:
            raise RunnerError(f"memory wait limit: {free} MB available, floor {floor_mb} MB")
        time.sleep(MEMORY_POLL_SECONDS)


def start_time(pid: int) -> str | None:
    """Process start time from /proc, used to tell a recorded process from a reused id."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return stat.rsplit(")", 1)[1].split()[19]


class ProcessTable:
    """The process ids this tool started for one run, kept in <run>/procs.json."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    @property
    def floor_mb(self) -> int:
        return MIN_AVAILABLE_MB

    def _update(self, pid: int, record: dict | None) -> None:
        with self._lock:
            table = read_json(self.path, {})
            if record is None:
                table.pop(str(pid), None)
            else:
                table[str(pid)] = record
            write_json(self.path, table)

    def run(self, cmd: list[str], cwd: Path, stdout: Path, stderr: Path, timeout: float,
            label: str) -> int:
        """Run one child to completion and return its exit status; a timeout raises RunnerError."""
        wait_for_memory(self.floor_mb)
        with open(stdout, "wb") as out, open(stderr, "wb") as err:
            child = subprocess.Popen(cmd, cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL,
                                     stdout=out, stderr=err, start_new_session=True)
            self._update(child.pid, {"start": start_time(child.pid), "label": label})
            try:
                return child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                stop_group(child.pid)
                child.wait()
                raise RunnerError(f"timeout after {timeout:.0f} s: {label}") from None
            finally:
                self._update(child.pid, None)


def stop_group(pid: int) -> bool:
    try:
        os.killpg(pid, signal.SIGKILL)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def halt(path: Path) -> list[int]:
    """Stop the recorded process groups and nothing else.

    A recorded id whose start time no longer matches belongs to another process and is left
    alone. Where /proc is missing (macOS) the start time cannot be compared and the id is
    trusted; revisit if the tool runs on such a host for long runs.
    """
    stopped = []
    for pid_text, record in sorted(read_json(path, {}).items()):
        pid = int(pid_text)
        now = start_time(pid)
        if record.get("start") is not None and now != record["start"]:
            continue
        if stop_group(pid):
            stopped.append(pid)
    write_json(path, {})
    return stopped


def run_parallel(tasks: list, worker, max_parallel: int) -> list:
    """Run worker(task) for each task with at most max_parallel at once; results in task order."""
    if max_parallel < 1:
        raise ValueError("max_parallel must be at least 1")
    with ThreadPoolExecutor(max_workers=max_parallel) as pool:
        return list(pool.map(worker, tasks))
