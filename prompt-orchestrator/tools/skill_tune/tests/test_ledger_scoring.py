"""Ledger and scoring: append-only, truncated tail, recorded slots, 2-of-3, retry, unscored (AC 9, 16)."""
import shutil
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (import path)
from tools.skill_tune.evalset import Item
from tools.skill_tune.ledger import Ledger, LedgerError
from tools.skill_tune.scoring import compare, is_met, missing_slots, score, unit_holds

TRIG = Item("query:a", "trigger", "q", should_trigger=True)
NEG = Item("query:b", "trigger", "q", should_trigger=False)
CASE = Item("case:1", "behaviour", "p", expectations=("e1", "e2"))


def slot(item: str, run: int, status: str = "ok", attempt: int = 1, cand: str = "c", set_name: str = "tune", **kw) -> dict:
    return {"type": "slot", "candidate": cand, "set": set_name, "item": item, "run": run,
            "attempt": attempt, "status": status, **kw}


def behaviour(run: int, e1: bool, e2: bool, **kw) -> dict:
    return slot("case:1", run, units={"case:1#1": {"met": e1}, "case:1#2": {"met": e2}}, **kw)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.ledger = Ledger(self.tmp / "ledger.jsonl")

    def test_append_only(self):
        self.ledger.append({"n": 1})
        before = self.ledger.path.read_bytes()
        self.ledger.append({"n": 2})
        self.assertTrue(self.ledger.path.read_bytes().startswith(before))
        self.assertEqual([{"n": 1}, {"n": 2}], self.ledger.read())

    def test_resume_after_a_truncated_last_line(self):
        self.ledger.append({"n": 1})
        with open(self.ledger.path, "ab") as handle:
            handle.write(b'{"n": 2, "par')
        self.assertEqual([{"n": 1}], self.ledger.read())
        self.ledger.append({"n": 3})
        self.assertEqual([{"n": 1}, {"n": 3}], self.ledger.read())

    def test_only_line_truncated(self):
        self.ledger.path.write_bytes(b'{"n": 1')
        self.assertEqual([], self.ledger.read())
        self.ledger.append({"n": 2})
        self.assertEqual([{"n": 2}], self.ledger.read())

    def test_corrupt_middle_line_is_an_error(self):
        self.ledger.path.write_bytes(b'{"n": 1}\nnot json\n{"n": 2}\n')
        with self.assertRaises(LedgerError):
            self.ledger.read()


class ScoringTest(unittest.TestCase):
    def test_recorded_slots_are_skipped(self):  # AC 16, unit level
        entries = [slot("query:a", 1, triggered=True), slot("query:a", 3, triggered=False)]
        self.assertEqual([("query:a", 2, 1)], missing_slots(entries, "c", "tune", ["query:a"]))
        self.assertEqual([("query:a", 1, 1), ("query:a", 2, 1), ("query:a", 3, 1)],
                         missing_slots(entries, "other", "tune", ["query:a"]))
        self.assertEqual(3, len(missing_slots(entries, "c", "holdout", ["query:a"])))

    def test_two_of_three(self):  # AC 9
        two = [slot("query:a", 1, triggered=True), slot("query:a", 2, triggered=False), slot("query:a", 3, triggered=True)]
        self.assertEqual({"query:a": 2}, unit_holds([TRIG], two, "c", "tune"))
        self.assertTrue(is_met(2))
        one = [slot("query:b", r, triggered=r == 1) for r in (1, 2, 3)]
        self.assertEqual({"query:b": 2}, unit_holds([NEG], one, "c", "tune"))
        self.assertFalse(is_met(1))
        self.assertFalse(is_met(None))
        runs = [behaviour(1, True, True), behaviour(2, True, False), behaviour(3, False, False)]
        holds = unit_holds([CASE], runs, "c", "tune")
        self.assertEqual({"case:1#1": 2, "case:1#2": 1}, holds)
        self.assertEqual(1, score(holds))

    def test_runner_error_is_retried_once(self):
        entries = [slot("query:a", 1, "runner-error"), slot("query:a", 2, triggered=True), slot("query:a", 3, triggered=True)]
        self.assertEqual([("query:a", 1, 2)], missing_slots(entries, "c", "tune", ["query:a"]))
        self.assertEqual({"query:a": None}, unit_holds([TRIG], entries, "c", "tune"))
        retried = entries + [slot("query:a", 1, attempt=2, triggered=True)]
        self.assertEqual([], missing_slots(retried, "c", "tune", ["query:a"]))
        self.assertEqual({"query:a": 3}, unit_holds([TRIG], retried, "c", "tune"))

    def test_second_failure_marks_the_item_unscored(self):
        entries = [behaviour(1, True, True), behaviour(2, True, True), slot("case:1", 3, "runner-error"),
                   slot("case:1", 3, "runner-error", attempt=2)]
        self.assertEqual([], missing_slots(entries, "c", "tune", ["case:1"]))
        self.assertEqual({"case:1#1": None, "case:1#2": None}, unit_holds([CASE], entries, "c", "tune"))

    def test_unscored_units_drop_out_of_a_comparison(self):
        result = compare({"u1": 3, "u2": None, "u3": 0}, {"u1": 0, "u2": 3, "u3": 3})
        self.assertEqual({"a": 1, "b": 1, "scored": 2, "dropped": 1}, result)


if __name__ == "__main__":
    unittest.main()
