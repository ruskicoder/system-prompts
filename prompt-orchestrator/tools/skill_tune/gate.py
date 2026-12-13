"""Nominee choice and the champion gate (spec 4.2, 4.3, 4.4, 3.8).

Inputs are ledger results only. A statement of intent or a score the Meta worker reports is
never an input here.
"""
from __future__ import annotations

import math

from . import Refusal
from .scoring import RUNS, compare, score

USES_CAP = 3


def gain_threshold(scored_units: int) -> int:
    return max(2, math.ceil(0.1 * scored_units))


def rank_key(candidate: dict, tune_score: int) -> tuple:
    """Higher tuning score first, then the smaller body, then the earlier candidate."""
    return (-tune_score, candidate["body_bytes"], candidate["seq"])


def best_candidate(candidates: list[dict], tune_holds: dict[str, dict]) -> dict | None:
    pool = [c for c in candidates if c["status"] == "evaluated"]
    if not pool:
        return None
    return min(pool, key=lambda c: rank_key(c, score(tune_holds[c["id"]])))


def pick_nominee(candidates: list[dict], champion: str, tune_holds: dict[str, dict]) -> tuple[str | None, dict]:
    """The best evaluated candidate other than the champion, if its gain over the champion is enough."""
    best = best_candidate([c for c in candidates if c["id"] != champion], tune_holds)
    if best is None:
        return None, {"reason": "no evaluated candidate"}
    cmp = compare(tune_holds[champion], tune_holds[best["id"]])
    need = gain_threshold(cmp["scored"])
    info = {"best": best["id"], "champion_score": cmp["a"], "best_score": cmp["b"],
            "scored": cmp["scored"], "dropped": cmp["dropped"], "threshold": need}
    if cmp["b"] - cmp["a"] < need:
        return None, dict(info, reason="tuning gain below the threshold")
    return best["id"], info


def nominee_recorded_first(entries: list[dict], nominee: str) -> bool:
    """True when one nominee line names `nominee` and it precedes every held-out slot line."""
    first_nominee = first_holdout = None
    names = set()
    for index, entry in enumerate(entries):
        if entry.get("type") == "nominee":
            names.add(entry["candidate"])
            first_nominee = index if first_nominee is None else first_nominee
        elif entry.get("type") == "slot" and entry["set"] == "holdout" and first_holdout is None:
            first_holdout = index
    if names != {nominee} or first_nominee is None:
        return False
    return first_holdout is None or first_nominee < first_holdout


def hard_regressions(champion: dict[str, int | None], nominee: dict[str, int | None]) -> list[str]:
    """Units the champion held in 3 of 3 runs that the nominee holds in 1 of 3 or fewer."""
    return sorted(u for u in champion
                  if champion[u] == RUNS and nominee.get(u) is not None and nominee[u] <= 1)


def decide(entries: list[dict], candidate: str, champion_holds: dict, nominee_holds: dict,
           prechecks: list[str]) -> dict:
    """Apply the four conditions of section 4.3 and return the gate record."""
    cmp = compare(champion_holds, nominee_holds)
    need = gain_threshold(cmp["scored"])
    regressions = hard_regressions(champion_holds, nominee_holds)
    conditions = {
        "nominee_fixed_first": nominee_recorded_first(entries, candidate),
        "gain": cmp["b"] - cmp["a"] >= need,
        "no_hard_regression": not regressions,
        "prechecks": not prechecks,
    }
    return {
        "result": "gate-pass" if all(conditions.values()) else "gate-fail",
        "candidate": candidate,
        "conditions": conditions,
        "champion_score": cmp["a"],
        "nominee_score": cmp["b"],
        "scored_units": cmp["scored"],
        "dropped_units": cmp["dropped"],
        "threshold": need,
        "hard_regressions": regressions,
        "precheck_problems": prechecks,
        "units": {u: {"champion": champion_holds[u], "nominee": nominee_holds.get(u)}
                  for u in sorted(champion_holds)},
    }


def check_uses(uses: dict[str, int], version: str) -> None:
    if uses.get(version, 0) >= USES_CAP:
        raise Refusal("holdout-spent", f"held-out version {version} has {uses[version]} gate runs")
