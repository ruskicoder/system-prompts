"""Candidate ids, the path check, front-matter keys, third-party files, sizes and edit/ read-back (AC 3, 7, 8)."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import FIXTURES
from tools.skill_tune import brief
from tools.skill_tune import candidate as c

DEMO_PO = FIXTURES / "repo" / "prompt-orchestrator"


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.parent = c.read_files(DEMO_PO, "skill", "demo")
        self.main = "skills/demo.md"

    def edited(self, old: str, new: str) -> dict:
        files = dict(self.parent)
        text = files[self.main].decode()
        self.assertIn(old, text)
        files[self.main] = text.replace(old, new).encode()
        return files

    def test_reads_the_editable_files_only(self):
        self.assertEqual({"skills/demo.md", "skills/demo/references/notes.md"}, set(self.parent))
        self.assertEqual(["skill"], list(c.EDITABLE))

    def test_candidate_id(self):
        same = dict(reversed(list(self.parent.items())))
        self.assertEqual(c.candidate_id(self.parent), c.candidate_id(same))
        self.assertEqual(16, len(c.candidate_id(self.parent)))
        one_byte = dict(self.parent, **{self.main: self.parent[self.main] + b" "})
        self.assertNotEqual(c.candidate_id(self.parent), c.candidate_id(one_byte))
        moved = {"skills/demo.mdx": self.parent[self.main], "skills/demo/references/notes.md": b""}
        self.assertNotEqual(c.candidate_id({self.main: self.parent[self.main] + b"x"}), c.candidate_id(moved))

    def test_body_and_description_edits_pass(self):
        files = self.edited("- flags a swallowed exception", "- flags a swallowed exception\n- keeps functions short")
        files = dict(files, **{self.main: files[self.main].replace(b"kw-beta.", b"kw-beta and kw-gamma.")})
        files["skills/demo/references/new.md"] = b"# New\n"
        self.assertEqual([], c.path_problems("skill", "demo", self.parent, files))

    def test_paths_outside_the_editable_files_are_rejected(self):  # AC 7
        for path in ("skills/other.md", "skills/demo/scripts/run.py", "skills/demo/references/sub/x.md"):
            files = dict(self.parent, **{path: b"x"})
            self.assertTrue(any(p.startswith("outside-editable") for p in c.path_problems("skill", "demo", self.parent, files)), path)

    def test_protected_paths(self):  # AC 7
        for path in ("evals/demo/groups.json", "skills/skill-creator.md", "skills/skill-creator/agents/grader.md",
                     "skills/prose-and-wording.md", "tools/skill_tune/run.py", ".claude/skills/demo/SKILL.md",
                     "harness/HARNESS.md", "packs/x/pack.json", "../outside.md", "/etc/passwd", "AGENTS.md"):
            self.assertTrue(c.is_protected(path), path)
        self.assertFalse(c.is_protected("skills/demo.md", self.parent[self.main]))
        vendored = (DEMO_PO / "skills" / "vendored.md").read_bytes()
        self.assertTrue(c.is_protected("skills/vendored.md", vendored))
        files = dict(self.parent, **{"skills/demo/references/vendored.md": vendored})
        self.assertIn("protected: skills/demo/references/vendored.md", c.path_problems("skill", "demo", self.parent, files))

    def test_front_matter_keys_other_than_description_are_fixed(self):  # AC 7
        for old, new in (("name: demo", "name: demo2"), ("license: MIT", "license: Apache-2.0"),
                         ("license: MIT\n", "license: MIT\norigin: in-house\n")):
            problems = c.path_problems("skill", "demo", self.parent, self.edited(old, new))
            self.assertTrue(any(p.startswith("front-matter") for p in problems), (old, new))
        missing = dict(self.parent)
        del missing[self.main]
        self.assertIn("missing: skills/demo.md", c.path_problems("skill", "demo", self.parent, missing))

    def test_description_parsing(self):
        self.assertEqual("a b c", c.description("---\nname: x\ndescription: >\n  a\n  b\n  c\n---\nbody"))
        self.assertEqual("quoted text", c.description('---\ndescription: "quoted   text"\n---\n'))
        self.assertEqual("", c.description("no front matter"))

    def test_size_budget(self):  # AC 8, unit level
        body = c.body_bytes("skill", "demo", self.parent)
        grown = dict(self.parent, **{"skills/demo/references/notes.md":
                                     self.parent["skills/demo/references/notes.md"] + b"x" * (body // 10 + 1)})
        self.assertTrue(any("body" in p for p in c.size_problems("skill", "demo", self.parent, grown)))
        within = dict(self.parent, **{"skills/demo/references/notes.md":
                                      self.parent["skills/demo/references/notes.md"] + b"x" * (body // 10 - 5)})
        self.assertEqual([], c.size_problems("skill", "demo", self.parent, within))
        long_desc = self.edited("kw-beta.", "kw-beta. " + "word " * 4)
        self.assertTrue(any("description" in p for p in c.size_problems("skill", "demo", self.parent, long_desc)))
        big = self.edited("Demo skill for the tuning tests. Fires on kw-alpha and kw-beta.", "d" * 1100)
        self.assertTrue(any("description" in p for p in c.size_problems("skill", "demo", big, big)))

    def test_edit_folder_read_back(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        brief.write_files(tmp, self.parent)
        (tmp / "notes.txt").write_text("scratch")
        (tmp / "evals" / "demo").mkdir(parents=True)
        (tmp / "evals" / "demo" / "evals.json").write_text("{}")
        os.symlink("/etc/hostname", tmp / "skills" / "demo" / "references" / "link.md")
        files, ignored, protected = brief.collect(tmp, "skill", "demo")
        self.assertEqual(self.parent, files)
        self.assertEqual(["notes.txt", "skills/demo/references/link.md"], ignored)
        self.assertEqual({"evals/demo/evals.json": b"{}"}, protected)


if __name__ == "__main__":
    unittest.main()
