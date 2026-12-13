"""Experience cards from tuning-set results only (spec 3.7).

A card never reads a held-out ledger line: every function here takes the set name "tune".
"""
from __future__ import annotations

from collections import Counter

from .evalset import Item
from .runners import FAILURE_CLASSES
from .scoring import is_met, slot_entries, unit_holds

CLASSES = ("fired-wrongly", "did-not-fire") + FAILURE_CLASSES
TUNE = "tune"


def failure_class(item: Item, unit: str, held: int | None, entries: list[dict], candidate: str) -> str:
    if held is None:
        return "runner-failure"
    if item.kind == "trigger":
        return "did-not-fire" if item.should_trigger else "fired-wrongly"
    seen = Counter()
    for (item_id, _run), attempts in slot_entries(entries, candidate, TUNE).items():
        if item_id != item.id:
            continue
        for attempt in attempts:
            if attempt["status"] == "ok" and not attempt["units"][unit]["met"] and attempt["units"][unit].get("class"):
                seen[attempt["units"][unit]["class"]] += 1
    if not seen:
        return "unclassified"
    top = max(seen.values())
    return next(c for c in CLASSES if seen.get(c) == top)


def build_card(items: list[Item], entries: list[dict], record: dict, verdict: str,
               parent_record: dict | None) -> dict:
    card = {
        "candidate": record["id"],
        "parent": record.get("parent"),
        "changed": record.get("changed", {}),
        "body_bytes_delta": record["body_bytes"] - (parent_record or record)["body_bytes"],
        "description_chars_delta": record["description_chars"] - (parent_record or record)["description_chars"],
        "intent_claim": record.get("intent", ""),
        "verdict": verdict,
        "units": {},
        "net": 0,
        "classes": {},
    }
    if record["status"] == "discarded":
        card["classes"] = {"precheck": "form-violation"}
        card["problems"] = record.get("problems", [])
        return card
    mine = unit_holds(items, entries, record["id"], TUNE)
    theirs = unit_holds(items, entries, record["parent"], TUNE)
    by_unit = {u: item for item in items for u in item.units()}
    for unit in sorted(mine):
        if mine[unit] is None or theirs.get(unit) is None:
            change = "unscored"
        elif is_met(mine[unit]) == is_met(theirs[unit]):
            change = "same"
        else:
            change = "gained" if is_met(mine[unit]) else "lost"
        card["units"][unit] = change
        card["net"] += {"gained": 1, "lost": -1}.get(change, 0)
        if change in ("lost", "unscored") or not is_met(mine[unit]):
            card["classes"][unit] = failure_class(by_unit[unit], unit, mine[unit], entries, record["id"])
    return card


def apply_overrides(cards: list[dict], entries: list[dict]) -> list[dict]:
    """Lead overrides from the ledger replace the recorded class; the card notes the original."""
    overrides = {(e["candidate"], e["unit"]): e["class"] for e in entries if e.get("type") == "override"}
    out = []
    for card in cards:
        card = dict(card, classes=dict(card["classes"]))
        for unit, cls in list(card["classes"].items()):
            new = overrides.get((card["candidate"], unit))
            if new and new != cls:
                card["classes"][unit] = new
                card.setdefault("overridden", {})[unit] = cls
        out.append(card)
    return out
