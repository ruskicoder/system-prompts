"""The Meta worker's scratch folder and the read-back of its edits (spec 2.3, 7).

The brief holds tuning-set data only: `build` receives the tune items and reads ledger lines
of the set "tune" alone.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .candidate import is_editable, is_protected
from .evalset import Item
from .runners import excerpt
from .scoring import RUNS, slot_entries, unit_holds

MAX_CARDS = 5
MAX_EXCERPTS = 6
RULE_FILES = ("skills/communication-tone.md", "skills/prose-and-wording.md")


def write_files(base: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def build(scratch: Path, wt_po: Path, run_dir: Path, parent: str, parent_files: dict[str, bytes],
          tune_items: list[Item], entries: list[dict], cards: list[dict], budget: dict) -> None:
    write_files(scratch / "edit", parent_files)
    for rel in RULE_FILES:
        (scratch / "rules").mkdir(parents=True, exist_ok=True)
        shutil.copy2(wt_po / rel, scratch / "rules" / Path(rel).name)
    (scratch / "brief").mkdir(parents=True, exist_ok=True)
    (scratch / "brief" / "brief.md").write_text(
        render(run_dir, parent, parent_files, tune_items, entries, cards, budget), encoding="utf-8")


def render(run_dir: Path, parent: str, parent_files: dict[str, bytes], tune_items: list[Item],
           entries: list[dict], cards: list[dict], budget: dict) -> str:
    holds = unit_holds(tune_items, entries, parent, "tune")
    lines = [
        "# Skill tuning brief",
        "",
        f"Parent candidate: {parent}. Editable files are under edit/:",
        "",
        *[f"- edit/{rel}" for rel in sorted(parent_files)],
        "",
        "## Fixed rules",
        "",
        "- Edit only the files under edit/. Other files you write are ignored.",
        "- In the main skill file, change only the body and the description value. Keep every other",
        "  front-matter line byte for byte.",
        "- Follow rules/communication-tone.md and rules/prose-and-wording.md in the text you write.",
        "- The tool measures the result itself. Scores or results stated in your reply are ignored.",
        "",
        "## Size budget",
        "",
        f"- Body (main file below the front matter plus reference files): at most {budget['body_bytes_cap']} bytes,"
        f" now {budget['body_bytes']}.",
        f"- Description: at most {budget['description_cap']} characters, now {budget['description_chars']}.",
        "",
        "## Tuning items and the parent's results",
        "",
        f"A unit is met when it holds in at least 2 of {RUNS} runs.",
        "",
    ]
    for item in tune_items:
        lines.append(f"### {item.id} ({item.kind})")
        lines.append("")
        lines.append("Prompt: " + json.dumps(item.prompt, ensure_ascii=False))
        if item.kind == "trigger":
            lines.append(f"Should trigger: {'yes' if item.should_trigger else 'no'}. "
                         f"Held in {fmt(holds[item.id])} runs.")
        else:
            for unit, text in zip(item.units(), item.expectations):
                lines.append(f"- {unit}: {text} (held in {fmt(holds[unit])} runs)")
        lines.append("")

    lines += ["## Transcript excerpts of failed tuning runs", ""]
    shown = 0
    by_id = {item.id: item for item in tune_items}
    for (item_id, run), attempts in sorted(slot_entries(entries, parent, "tune").items()):
        if shown >= MAX_EXCERPTS or item_id not in by_id or by_id[item_id].kind != "behaviour":
            continue
        ok = [a for a in attempts if a["status"] == "ok"]
        if ok and not all(u["met"] for u in ok[-1]["units"].values()) and ok[-1].get("workdir"):
            text = excerpt(run_dir / ok[-1]["workdir"])
            if text:
                lines += [f"### {item_id}, run {run}", "", "```text", text.replace("```", "'''"), "```", ""]
                shown += 1
    if not shown:
        lines += ["None.", ""]

    lines += ["## Experience cards from earlier rounds", ""]
    for card in cards[-MAX_CARDS:]:
        lines += ["```json", json.dumps(card, indent=2, ensure_ascii=False), "```", ""]
    if not cards:
        lines += ["None yet.", ""]
    lines += ["## Reply", "",
              "Reply with a statement of intent of at most 600 characters: what you changed and why.", ""]
    return "\n".join(lines)


def fmt(held: int | None) -> str:
    return "unscored" if held is None else f"{held} of {RUNS}"


def collect(edit_dir: Path, kind: str, name: str) -> tuple[dict[str, bytes], list[str], dict[str, bytes]]:
    """(candidate files, ignored paths, files aimed at protected paths) from the worker's edit/ folder.

    Only regular files at editable paths become candidate files. A file aimed at a protected
    path is returned so the candidate is discarded; other stray files are ignored. A link is
    never followed.
    """
    files: dict[str, bytes] = {}
    ignored: list[str] = []
    protected: dict[str, bytes] = {}
    for path in sorted(edit_dir.rglob("*")):
        rel = path.relative_to(edit_dir).as_posix()
        if path.is_dir() and not path.is_symlink():
            continue
        regular = path.is_file() and not path.is_symlink()
        if is_protected(rel):
            protected[rel] = path.read_bytes() if regular else b"link or special file"
        elif regular and is_editable(kind, name, rel):
            files[rel] = path.read_bytes()
        else:
            ignored.append(rel)
    return files, ignored, protected
