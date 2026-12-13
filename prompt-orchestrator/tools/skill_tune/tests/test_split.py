"""Split: groups, strata, one-third share, determinism, exposure, digests, minimum size (AC 2, 4, 5, 6)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import FIXTURES
from tools.skill_tune import Refusal
from tools.skill_tune import split as s
from tools.skill_tune.evalset import Item, build_groups, load_items, query_id

DEMO = FIXTURES / "repo" / "prompt-orchestrator" / "evals" / "demo"


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.evals = self.tmp / "demo"
        shutil.copytree(DEMO, self.evals)

    def test_cases_sharing_a_fixture_form_one_group(self):
        groups = {g.name: g.items for g in build_groups(load_items(DEMO), {})}
        self.assertIn(("case:1", "case:2"), groups.values())
        self.assertIn(("case:3",), groups.values())

    def test_named_groups_join_queries_and_cases(self):
        (self.evals / "groups.json").write_text(json.dumps({
            "paraphrase": ["please check kw-q2", "please check kw-q3"], "pair": [3, 4]}))
        groups = {g.name: g.items for g in build_groups(load_items(self.evals), s.load_named_groups(self.evals))}
        self.assertEqual(tuple(sorted([query_id("please check kw-q2"), query_id("please check kw-q3")])),
                         groups["paraphrase"])
        self.assertEqual(("case:3", "case:4"), groups["pair"])

    def test_named_group_across_strata_or_unknown_member_is_refused(self):
        (self.evals / "groups.json").write_text(json.dumps({"bad": ["please check kw-q2", "unrelated request kw-n1"]}))
        with self.assertRaises(Refusal) as ctx:
            build_groups(load_items(self.evals), s.load_named_groups(self.evals))
        self.assertEqual("groups-invalid", ctx.exception.code)
        (self.evals / "groups.json").write_text(json.dumps({"bad": ["no such query"]}))
        with self.assertRaises(Refusal):
            build_groups(load_items(self.evals), s.load_named_groups(self.evals))

    def test_every_item_of_a_group_lands_on_one_side_for_any_salt(self):  # AC 4
        (self.evals / "groups.json").write_text(json.dumps({"paraphrase": ["please check kw-q2", "please check kw-q3"]}))
        for n in range(40):
            split = s.make_split("demo", self.evals, set(), salt=f"salt-{n}")
            for members in split["groups"].values():
                sides = {"tune" if m in split["tune"] else "holdout" for m in members}
                self.assertEqual(1, len(sides), members)

    def test_one_third_per_stratum(self):
        items = [Item(f"case:{n}", "behaviour", "p", expectations=("e",)) for n in range(1, 8)]
        items += [Item(f"query:p{n}", "trigger", "q", should_trigger=True) for n in range(10)]
        items += [Item(f"query:n{n}", "trigger", "q", should_trigger=False) for n in range(8)]
        sides = s.assign("x", build_groups(items, {}), set())
        held = set(sides["holdout"])
        self.assertEqual(2, sum(i.id in held for i in items if i.stratum == "behaviour"))
        self.assertEqual(3, sum(i.id in held for i in items if i.stratum == "trigger-positive"))
        self.assertEqual(2, sum(i.id in held for i in items if i.stratum == "trigger-negative"))

    def test_deterministic_for_a_fixed_salt(self):
        self.assertEqual(s.make_split("demo", DEMO, set()), s.make_split("demo", DEMO, set()))

    def test_exposed_items_go_to_tune(self):  # AC 5
        first = s.make_split("demo", DEMO, set())
        exposed = set(first["holdout"])
        second = s.make_split("demo", DEMO, exposed)
        self.assertTrue(exposed.issubset(second["tune"]))
        self.assertFalse(exposed & set(second["holdout"]))
        self.assertNotEqual(first["holdout_version"], second["holdout_version"])

    def test_digest_mismatch_is_detected(self):  # AC 6, unit level
        split = s.make_split("demo", self.evals, set())
        s.check_digests(split, self.evals)
        data = json.loads((self.evals / "trigger.json").read_text())
        data[0]["query"] += " changed"
        (self.evals / "trigger.json").write_text(json.dumps(data))
        with self.assertRaises(Refusal) as ctx:
            s.check_digests(split, self.evals)
        self.assertEqual("evals-changed", ctx.exception.code)
        (self.evals / "groups.json").write_text("{}")
        with self.assertRaises(Refusal):
            s.check_digests(s.make_split("demo", DEMO, set()), self.evals)

    def test_minimum_held_out_size(self):  # AC 2, unit level
        def case(n, k):
            return Item(f"case:{n}", "behaviour", "p", expectations=tuple("e" * k))

        def query(n, positive):
            return Item(f"query:{n}", "trigger", "q", should_trigger=positive)
        items = [case(1, 5), case(2, 5), case(3, 4)]
        self.assertFalse(s.holdout_too_small(items, ["case:1", "case:2"]))
        self.assertTrue(s.holdout_too_small(items, ["case:1", "case:3"]))  # 9 expectations
        queries = [query(n, n < 4) for n in range(6)]
        self.assertFalse(s.holdout_too_small(queries, [q.id for q in queries]))
        self.assertTrue(s.holdout_too_small(queries, [q.id for q in queries[:5]]))  # 5 queries
        few_negatives = [query(n, n != 0) for n in range(6)]
        self.assertTrue(s.holdout_too_small(few_negatives, [q.id for q in few_negatives]))


if __name__ == "__main__":
    unittest.main()
