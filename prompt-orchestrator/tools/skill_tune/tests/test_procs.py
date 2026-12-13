"""Processes: the parallel cap, halt of recorded ids only, reused ids, timeouts (AC 15, 17)."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (import path)
from tools.skill_tune import procs

SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"


class ProcsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        floor = procs.MIN_AVAILABLE_MB
        procs.MIN_AVAILABLE_MB = 0
        self.addCleanup(setattr, procs, "MIN_AVAILABLE_MB", floor)
        self.table = procs.ProcessTable(self.tmp / "procs.json")

    def test_never_more_than_max_parallel(self):  # AC 15
        lock = threading.Lock()
        state = {"now": 0, "peak": 0}

        def work(_):
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.05)
            with lock:
                state["now"] -= 1
        procs.run_parallel(list(range(12)), work, 3)
        self.assertEqual(3, state["peak"])
        with self.assertRaises(ValueError):
            procs.run_parallel([1], work, 0)

    def test_parallel_children_respect_the_cap(self):  # AC 15 with real child processes
        log = self.tmp / "log"
        script = ("import os,sys,time;"
                  "open(sys.argv[1],'a').write(f's {time.time()}\\n');time.sleep(0.2);"
                  "open(sys.argv[1],'a').write(f'e {time.time()}\\n')")

        def work(n):
            self.table.run([sys.executable, "-c", script, str(log)], self.tmp, self.tmp / f"o{n}", self.tmp / f"e{n}",
                           30, f"child {n}")
        procs.run_parallel(list(range(6)), work, 2)
        events = sorted((float(t), kind) for kind, t in (line.split() for line in log.read_text().splitlines()))
        running = peak = 0
        for _, kind in events:
            running += 1 if kind == "s" else -1
            peak = max(peak, running)
        self.assertLessEqual(peak, 2)
        self.assertEqual({}, json.loads((self.tmp / "procs.json").read_text()))

    def test_halt_stops_only_recorded_processes(self):  # AC 17
        stranger = subprocess.Popen(SLEEPER)
        self.addCleanup(stranger.wait)
        self.addCleanup(stranger.kill)
        result = {}
        worker = threading.Thread(target=lambda: result.update(code=self.table.run(
            SLEEPER, self.tmp, self.tmp / "out", self.tmp / "err", 60, "sleeper")))
        worker.start()
        for _ in range(100):
            if json.loads((self.tmp / "procs.json").read_text() if (self.tmp / "procs.json").exists() else "{}"):
                break
            time.sleep(0.05)
        recorded = [int(p) for p in json.loads((self.tmp / "procs.json").read_text())]
        stopped = procs.halt(self.tmp / "procs.json")
        worker.join(10)
        self.assertEqual(recorded, stopped)
        self.assertEqual(-signal.SIGKILL, result["code"])
        self.assertTrue(alive(stranger.pid))

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "needs /proc to compare start times")
    def test_halt_skips_a_reused_process_id(self):  # AC 17
        stranger = subprocess.Popen(SLEEPER, start_new_session=True)
        self.addCleanup(stranger.wait)
        self.addCleanup(stranger.kill)
        (self.tmp / "procs.json").write_text(json.dumps({str(stranger.pid): {"start": "1", "label": "old"}}))
        self.assertEqual([], procs.halt(self.tmp / "procs.json"))
        self.assertTrue(alive(stranger.pid))

    def test_timeout_is_a_runner_error(self):
        with self.assertRaises(procs.RunnerError):
            self.table.run(SLEEPER, self.tmp, self.tmp / "out", self.tmp / "err", 0.3, "slow")
        self.assertEqual({}, json.loads((self.tmp / "procs.json").read_text()))

    def test_child_environment_drops_claudecode(self):
        os.environ["CLAUDECODE"] = "1"
        self.addCleanup(os.environ.pop, "CLAUDECODE", None)
        self.assertNotIn("CLAUDECODE", procs.child_env())

    def test_memory_wait_limit(self):
        with self.assertRaises(procs.RunnerError):
            procs.wait_for_memory(10 ** 9, max_wait=0)


if __name__ == "__main__":
    unittest.main()
