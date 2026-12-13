"""Eval items, split groups and eval file digests for one skill (spec sections 3.1 and 3.2)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import Refusal, sha256

EVAL_FILES = ("evals.json", "trigger.json", "groups.json")
STRATA = ("behaviour", "trigger-positive", "trigger-negative")


@dataclass(frozen=True)
class Item:
    id: str
    kind: str  # "trigger" or "behaviour"
    prompt: str
    should_trigger: bool = False
    expectations: tuple[str, ...] = ()
    files: tuple[str, ...] = ()

    @property
    def stratum(self) -> str:
        if self.kind == "behaviour":
            return "behaviour"
        return "trigger-positive" if self.should_trigger else "trigger-negative"

    def units(self) -> list[str]:
        """A trigger query is one unit; a behaviour case has one unit per expectation."""
        if self.kind == "trigger":
            return [self.id]
        return [f"{self.id}#{n}" for n in range(1, len(self.expectations) + 1)]


@dataclass(frozen=True)
class Group:
    name: str
    items: tuple[str, ...]
    stratum: str


def query_id(query: str) -> str:
    return "query:" + sha256(query)[:12]


def case_id(case) -> str:
    return f"case:{case}"


def load_items(eval_dir: Path) -> list[Item]:
    items: list[Item] = []
    behaviour = eval_dir / "evals.json"
    if behaviour.exists():
        for case in json.loads(behaviour.read_text(encoding="utf-8"))["evals"]:
            items.append(Item(case_id(case["id"]), "behaviour", case["prompt"],
                              expectations=tuple(case.get("expectations", [])),
                              files=tuple(case.get("files", []))))
    trigger = eval_dir / "trigger.json"
    if trigger.exists():
        for query in json.loads(trigger.read_text(encoding="utf-8")):
            items.append(Item(query_id(query["query"]), "trigger", query["query"],
                              should_trigger=bool(query["should_trigger"])))
    if not items:
        raise Refusal("no-evals", f"{eval_dir} holds no evals.json or trigger.json")
    ids = [item.id for item in items]
    if len(set(ids)) != len(ids):
        raise Refusal("evals-invalid", "duplicate case id or duplicate query")
    return items


def load_named_groups(eval_dir: Path) -> dict[str, list]:
    path = eval_dir / "groups.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def eval_digests(eval_dir: Path) -> dict[str, str | None]:
    return {name: sha256((eval_dir / name).read_bytes()) if (eval_dir / name).exists() else None
            for name in EVAL_FILES}


def build_groups(items: list[Item], named: dict[str, list]) -> list[Group]:
    """Cases sharing a fixture path, and the members of one named group, form one group.

    A named group lists case ids (numbers) and query strings. A group must stay inside one
    stratum, so a held-out share can be taken per stratum.
    """
    by_id = {item.id: item for item in items}
    parent = {item.id: item.id for item in items}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    owner_of_file: dict[str, str] = {}
    for item in items:
        for path in item.files:
            if path in owner_of_file:
                union(item.id, owner_of_file[path])
            else:
                owner_of_file[path] = item.id

    names_of: dict[str, set[str]] = {}
    for name, members in named.items():
        ids = []
        for member in members:
            member_id = case_id(member) if isinstance(member, int) else query_id(str(member))
            if member_id not in by_id:
                raise Refusal("groups-invalid", f"group {name!r} names unknown member {member!r}")
            ids.append(member_id)
        for member_id in ids[1:]:
            union(member_id, ids[0])
        if ids:
            names_of.setdefault(ids[0], set()).add(name)

    members: dict[str, list[str]] = {}
    for item in items:
        members.setdefault(find(item.id), []).append(item.id)
    labels: dict[str, set[str]] = {}
    for first, names in names_of.items():
        labels.setdefault(find(first), set()).update(names)

    groups = []
    for root, ids in members.items():
        ids = sorted(ids)
        strata = {by_id[i].stratum for i in ids}
        if len(strata) != 1:
            raise Refusal("groups-invalid", f"group {ids} mixes strata {sorted(strata)}")
        names = sorted(labels.get(root, ()))
        name = names[0] if len(names) == 1 else "+".join(ids)
        groups.append(Group(name, tuple(ids), strata.pop()))
    return sorted(groups, key=lambda g: g.name)
