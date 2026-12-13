"""Slot bookkeeping and scoring from ledger entries (spec 3.5, 3.6, 4.1).

A slot is one run (1 to 3) of one item for one candidate on one set. A slot is done when it
has an ok result, or two runner errors (then the item is unscored for that candidate). A unit
is met when it holds in at least 2 of its 3 runs.
"""
from __future__ import annotations

from .evalset import Item

RUNS = 3
MET_AT = 2
ATTEMPTS = 2  # a runner error is retried once


def slot_entries(entries: list[dict], candidate: str, set_name: str) -> dict[tuple[str, int], list[dict]]:
    slots: dict[tuple[str, int], list[dict]] = {}
    for entry in entries:
        if entry.get("type") == "slot" and entry["candidate"] == candidate and entry["set"] == set_name:
            slots.setdefault((entry["item"], entry["run"]), []).append(entry)
    return slots


def slot_done(attempts: list[dict]) -> bool:
    return any(a["status"] == "ok" for a in attempts) or len(attempts) >= ATTEMPTS


def missing_slots(entries: list[dict], candidate: str, set_name: str, item_ids: list[str]) -> list[tuple[str, int, int]]:
    """(item, run, attempt) for every slot that still needs a process."""
    slots = slot_entries(entries, candidate, set_name)
    missing = []
    for item in item_ids:
        for run in range(1, RUNS + 1):
            attempts = slots.get((item, run), [])
            if not slot_done(attempts):
                missing.append((item, run, len(attempts) + 1))
    return missing


def run_holds(item: Item, entry: dict) -> dict[str, bool]:
    """Unit to holds-or-not for one ok slot entry."""
    if item.kind == "trigger":
        return {item.id: entry["triggered"] == item.should_trigger}
    return {unit: bool(entry["units"][unit]["met"]) for unit in item.units()}


def unit_holds(items: list[Item], entries: list[dict], candidate: str, set_name: str) -> dict[str, int | None]:
    """Unit to the number of runs it held in, or None when the unit is unscored."""
    slots = slot_entries(entries, candidate, set_name)
    holds: dict[str, int | None] = {}
    for item in items:
        counts = dict.fromkeys(item.units(), 0)
        scored = True
        for run in range(1, RUNS + 1):
            ok = [a for a in slots.get((item.id, run), []) if a["status"] == "ok"]
            if not ok:
                scored = False
                break
            for unit, held in run_holds(item, ok[-1]).items():
                counts[unit] += held
        for unit in item.units():
            holds[unit] = counts[unit] if scored else None
    return holds


def is_met(held: int | None) -> bool:
    return held is not None and held >= MET_AT


def score(holds: dict[str, int | None]) -> int:
    return sum(is_met(h) for h in holds.values())


def compare(a: dict[str, int | None], b: dict[str, int | None]) -> dict:
    """Scores of a and b over the units scored for both; units unscored on either side drop out."""
    units = sorted(set(a) & set(b))
    scored = [u for u in units if a[u] is not None and b[u] is not None]
    return {
        "a": sum(is_met(a[u]) for u in scored),
        "b": sum(is_met(b[u]) for u in scored),
        "scored": len(scored),
        "dropped": len(units) - len(scored),
    }
