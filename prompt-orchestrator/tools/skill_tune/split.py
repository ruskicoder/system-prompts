"""Tuning and held-out split, held-out versions and the minimum held-out size (spec 3.2 to 3.3, 3.8)."""
from __future__ import annotations

from pathlib import Path

from . import Refusal, sha256
from .evalset import STRATA, Group, Item, build_groups, eval_digests, load_items, load_named_groups

# One salt for every held-out version. A new salt would not make a new version (spec 3.8):
# exposed items stay in the tuning set, so only new human-written items change the held-out set.
SALT = "skill-tune-1"
HOLDOUT_SHARE = 3  # the held-out side takes at most one third of the groups of each stratum
MIN_CASES, MIN_EXPECTATIONS = 2, 10
MIN_QUERIES, MIN_NEGATIVES = 6, 2


def order_key(skill: str, group: Group, salt: str) -> str:
    return sha256(f"{skill}/{group.name}/{salt}")


def assign(skill: str, groups: list[Group], exposed: set[str], salt: str = SALT) -> dict[str, list[str]]:
    """Exposed groups go to tune; per stratum, the first third of the rest by hash goes to holdout."""
    sides: dict[str, list[str]] = {"tune": [], "holdout": []}
    for stratum in STRATA:
        in_stratum = [g for g in groups if g.stratum == stratum]
        fresh = sorted((g for g in in_stratum if not exposed.intersection(g.items)),
                       key=lambda g: order_key(skill, g, salt))
        take = min(len(in_stratum) // HOLDOUT_SHARE, len(fresh))
        held = {g.name for g in fresh[:take]}
        for group in in_stratum:
            sides["holdout" if group.name in held else "tune"].extend(group.items)
    return {side: sorted(ids) for side, ids in sides.items()}


def holdout_version(salt: str, holdout: list[str]) -> str:
    return sha256(salt + "\n" + "\n".join(sorted(holdout)))[:12]


def holdout_too_small(items: list[Item], holdout: list[str]) -> bool:
    held = [item for item in items if item.id in set(holdout)]
    cases = [i for i in held if i.kind == "behaviour"]
    queries = [i for i in held if i.kind == "trigger"]
    behaviour_ok = len(cases) >= MIN_CASES and sum(len(i.expectations) for i in cases) >= MIN_EXPECTATIONS
    trigger_ok = len(queries) >= MIN_QUERIES and sum(not i.should_trigger for i in queries) >= MIN_NEGATIVES
    return not (behaviour_ok or trigger_ok)


def make_split(skill: str, eval_dir: Path, exposed: set[str], salt: str = SALT) -> dict:
    """The split file content: salt, eval digests, groups and the item ids on each side."""
    items = load_items(eval_dir)
    groups = build_groups(items, load_named_groups(eval_dir))
    sides = assign(skill, groups, exposed, salt)
    return {
        "skill": skill,
        "salt": salt,
        "digests": eval_digests(eval_dir),
        "groups": {g.name: list(g.items) for g in groups},
        "tune": sides["tune"],
        "holdout": sides["holdout"],
        "holdout_version": holdout_version(salt, sides["holdout"]),
    }


def check_digests(split: dict, eval_dir: Path) -> None:
    if eval_digests(eval_dir) != split["digests"]:
        raise Refusal("evals-changed", f"the files in {eval_dir} differ from the split file")
