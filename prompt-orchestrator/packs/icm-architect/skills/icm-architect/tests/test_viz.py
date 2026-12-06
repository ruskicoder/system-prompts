# In-house tests of the prompt-orchestrator icm-architect pack for scripts/viz.py.
# Standard library only. Run from the skill folder:
#   python3 -B -m unittest discover -s tests -t tests
# The tests build viz.html from a fixture workspace and read the HTML text. No browser runs.
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import viz  # noqa: E402

HEADING = "</script><script>alert(1)</script>"
RAW_HTML = '<img src=x onerror="alert(2)">'


def build(heading: str, body: str) -> str:
    """Write a two-note fixture and its graph file, run viz.main, and return the HTML."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "workspace"
        root.mkdir()
        (root / "AGENTS.md").write_text(f"# {heading}\n", encoding="utf-8")
        (root / "note.md").write_text(f"---\ntype: concept\n---\n# Note\n\n{body}\n\n[Other](other.md)\n",
                                      encoding="utf-8")
        (root / "other.md").write_text("---\ntype: concept\n---\n# Other\n\nPlain text.\n", encoding="utf-8")
        graph = Path(tmp) / "graph.jsonl"
        lines = [{"root": "workspace"},
                 {"node": "note.md", "type": "concept", "title": "Note", "description": "", "tags": ""},
                 {"node": "other.md", "type": "concept", "title": "Other", "description": "", "tags": ""},
                 {"edge": ["note.md", "other.md"]}]
        graph.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        out = Path(tmp) / "viz.html"
        argv = sys.argv
        sys.argv = ["viz.py", str(graph), "-o", str(out)]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                viz.main()
        finally:
            sys.argv = argv
        return out.read_text(encoding="utf-8")


class VizEscapingTest(unittest.TestCase):
    def test_script_close_in_heading_is_escaped(self):
        html = build(HEADING, "Body.")
        self.assertNotIn(HEADING, html)
        self.assertIn('window.BUNDLE_NAME = "\\u003c/script>\\u003cscript>alert(1)\\u003c/script>";', html)
        self.assertEqual(html.count("</script>"), 4)

    def test_raw_html_in_note_is_escaped(self):
        html = build("Workspace", RAW_HTML)
        self.assertNotIn("<img", html)
        self.assertIn('&lt;img src=x onerror=\\"alert(2)\\">', html)

    def test_placeholder_text_in_heading_is_not_replaced(self):
        html = build("__DATA__", "Body.")
        self.assertIn('window.BUNDLE_NAME = "__DATA__";', html)
        self.assertEqual(html.count("window.BUNDLE = {"), 1)

    def test_cdn_scripts_carry_integrity_and_crossorigin(self):
        html = build("Workspace", "Body.")
        for src in ("cytoscape@3.28.1/dist/cytoscape.min.js", "marked@12.0.0/marked.min.js"):
            tag = next(line for line in html.splitlines() if src in line)
            self.assertRegex(tag, r'integrity="sha384-[A-Za-z0-9+/]{64}"')
            self.assertIn('crossorigin="anonymous"', tag)


if __name__ == "__main__":
    unittest.main()
