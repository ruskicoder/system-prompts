"""Gate: threshold boundary, hard regression, nominee fixed first, wrong candidate, use cap (AC 10, 11, 13)."""
import unittest

import helpers  # noqa: F401  (import path)
from tools.skill_tune import Refusal
from tools.skill_tune import gate as g

NOMINEE = {"type": "nominee", "candidate": "n"}
HELD = {"type": "slot", "set": "holdout", "candidate": "n"}


def holds(met: int, total: int, value_met: int = 3, value_missed: int = 0) -> dict:
    return {f"u{i}": value_met if i < met else value_missed for i in range(total)}


class GateTest(unittest.TestCase):
    def test_gain_threshold(self):
        self.assertEqual(2, g.gain_threshold(0))
        self.assertEqual(2, g.gain_threshold(20))
        self.assertEqual(3, g.gain_threshold(21))
        self.assertEqual(3, g.gain_threshold(30))

    def test_gain_at_the_boundary(self):  # AC 11
        champion = holds(10, 20, value_missed=1)
        exact = holds(12, 20)
        short = holds(11, 20)
        self.assertEqual("gate-pass", g.decide([NOMINEE, HELD], "n", champion, exact, [])["result"])
        record = g.decide([NOMINEE, HELD], "n", champion, short, [])
        self.assertEqual("gate-fail", record["result"])
        self.assertFalse(record["conditions"]["gain"])

    def test_hard_regression(self):  # AC 11
        champion = {"u0": 3, "u1": 0, "u2": 0, "u3": 0}
        nominee = {"u0": 1, "u1": 3, "u2": 3, "u3": 3}
        record = g.decide([NOMINEE], "n", champion, nominee, [])
        self.assertEqual(["u0"], record["hard_regressions"])
        self.assertEqual("gate-fail", record["result"])
        self.assertEqual([], g.hard_regressions({"u0": 3}, {"u0": 2}))
        self.assertEqual([], g.hard_regressions({"u0": 2}, {"u0": 0}))

    def test_nominee_must_be_fixed_before_the_held_out_run(self):  # AC 10, 11
        champion, nominee = holds(0, 10), holds(10, 10)
        self.assertTrue(g.nominee_recorded_first([NOMINEE, HELD], "n"))
        late = g.decide([HELD, NOMINEE], "n", champion, nominee, [])
        self.assertFalse(late["conditions"]["nominee_fixed_first"])
        self.assertEqual("gate-fail", late["result"])
        self.assertFalse(g.nominee_recorded_first([HELD], "n"))
        self.assertFalse(g.nominee_recorded_first([NOMINEE, {"type": "nominee", "candidate": "m"}], "n"))

    def test_refusal_when_the_candidate_is_not_the_nominee(self):  # AC 11
        record = g.decide([NOMINEE, HELD], "other", holds(0, 10), holds(10, 10), [])
        self.assertFalse(record["conditions"]["nominee_fixed_first"])
        self.assertEqual("gate-fail", record["result"])

    def test_prechecks_on_the_base_tree(self):  # AC 11
        record = g.decide([NOMINEE], "n", holds(0, 10), holds(10, 10), ["prose gate: em dash"])
        self.assertEqual("gate-fail", record["result"])
        self.assertFalse(record["conditions"]["prechecks"])

    def test_use_cap(self):  # AC 13
        g.check_uses({"v": 2}, "v")
        with self.assertRaises(Refusal) as ctx:
            g.check_uses({"v": 3}, "v")
        self.assertEqual("holdout-spent", ctx.exception.code)

    def test_nominee_choice(self):
        champion = {"id": "c0", "status": "evaluated", "body_bytes": 100, "seq": 0}
        a = {"id": "a", "status": "evaluated", "body_bytes": 120, "seq": 1}
        b = {"id": "b", "status": "evaluated", "body_bytes": 110, "seq": 2}
        d = {"id": "d", "status": "discarded", "body_bytes": 1, "seq": 3}
        tune = {"c0": holds(5, 20), "a": holds(9, 20), "b": holds(9, 20)}
        nominee, info = g.pick_nominee([champion, a, b, d], "c0", tune)
        self.assertEqual("b", nominee)  # tie on score: the smaller body
        tune["b"] = holds(6, 20)
        self.assertEqual("a", g.pick_nominee([champion, a, b], "c0", tune)[0])
        same = dict(b, body_bytes=120)
        tune["b"] = holds(9, 20)
        self.assertEqual("a", g.pick_nominee([champion, a, same], "c0", tune)[0])  # then the earlier one
        tune = {"c0": holds(5, 20), "a": holds(6, 20)}
        nominee, info = g.pick_nominee([champion, a], "c0", tune)
        self.assertIsNone(nominee)
        self.assertEqual(2, info["threshold"])


if __name__ == "__main__":
    unittest.main()
