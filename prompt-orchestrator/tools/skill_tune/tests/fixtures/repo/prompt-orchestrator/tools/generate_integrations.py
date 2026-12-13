"""Fixture generator: skills/<name>.md and skills/<name>/ to .claude/skills/<name>/."""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
out = ROOT / ".claude" / "skills"
shutil.rmtree(out, ignore_errors=True)
for source in sorted((ROOT / "skills").glob("*.md")):
    target = out / source.stem
    if (ROOT / "skills" / source.stem).is_dir():
        shutil.copytree(ROOT / "skills" / source.stem, target)
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
