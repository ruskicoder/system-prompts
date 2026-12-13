"""Run state and the subcommands (spec 3.5, 3.8, 3.9, 4, 6).

State lives under ignore/skill-tune/<skill>/. Every function takes `root`, the shared
prompt-orchestrator/ folder; nothing is written outside the state folder, the run's worktree
and temporary folders.
"""
from __future__ import annotations

import fcntl
import math
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

from . import RUNNER_VERSION, Refusal, read_json, sha256, write_json
from . import brief as briefs
from . import candidate as cand
from . import gate as gates
from . import split as splits
from . import worktree as wt
from .cards import CLASSES, apply_overrides, build_card
from .evalset import Item, load_items, query_id
from .ledger import Ledger
from .procs import ProcessTable, RunnerError, halt as halt_procs, run_parallel
from .runners import ALWAYS_ON, excerpt, preflight, run_behaviour, run_meta, run_trigger
from .scoring import ATTEMPTS, RUNS, is_met, missing_slots, score, unit_holds

STATE_DIR = "ignore/skill-tune"
KIND = "skill"
MODELS = {"target": "sonnet", "grader_tune": "sonnet", "grader_gate": "opus", "meta_tier": "worker", "meta": "sonnet"}
MODES = ("surplus", "normal", "conserve", "critical")
PROCESS_MARGIN = 0.10
MAX_NEIGHBOURS = 2
MAX_PER_ROUND = 2
INTENT_CHARS = 600
TUNE, HOLDOUT = "tune", "holdout"


# ------------------------------------------------------------------ per-skill state

def skill_state(root: Path, skill: str) -> Path:
    return root / STATE_DIR / skill


def exposed(root: Path, skill: str) -> set[str]:
    return set(read_json(skill_state(root, skill) / "exposure.json", {"items": []})["items"])


def add_exposure(root: Path, skill: str, ids: list[str]) -> None:
    write_json(skill_state(root, skill) / "exposure.json", {"items": sorted(exposed(root, skill) | set(ids))})


def holdout_uses(root: Path, skill: str) -> dict[str, int]:
    return read_json(skill_state(root, skill) / "holdout-uses.json", {})


def eval_dir(po: Path, skill: str) -> Path:
    return po / cand.EDITABLE[KIND]["evals"].format(name=skill)


# ------------------------------------------------------------------ estimate

def plan(items: list[Item], split: dict, rounds: int, per_round: int, neighbour_queries: int) -> dict:
    def size(side: str) -> tuple[int, int]:
        ids = set(split[side])
        chosen = [i for i in items if i.id in ids]
        return sum(i.kind == "trigger" for i in chosen), sum(i.kind == "behaviour" for i in chosen)

    tt, tb = size(TUNE)
    ht, hb = size(HOLDOUT)
    candidates = rounds * per_round
    one_tune = RUNS * (tt + tb)
    target = one_tune * (1 + candidates) + 2 * RUNS * (ht + hb) + 2 * RUNS * neighbour_queries
    return {
        "tune": {"trigger_queries": tt, "behaviour_cases": tb},
        "holdout": {"trigger_queries": ht, "behaviour_cases": hb},
        "per_round": {"target_processes": one_tune * per_round, "grader_calls": RUNS * tb * per_round,
                      "meta_spawns": per_round},
        "run": {"target_processes": target,
                "grader_calls": RUNS * tb * (1 + candidates) + 2 * RUNS * hb,
                "meta_spawns": candidates},
        "budget": {"rounds": rounds, "candidates_per_round": per_round,
                   "target_processes": math.ceil(target * (1 + PROCESS_MARGIN))},
    }


def neighbour_items(po: Path, neighbour: str) -> list[Item]:
    """The neighbour's positive queries, which the tuned skill should not take."""
    return [Item(query_id(i.prompt), "trigger", i.prompt, should_trigger=False)
            for i in load_items(eval_dir(po, neighbour)) if i.kind == "trigger" and i.should_trigger]


def estimate(root: Path, skill: str, rounds: int = 3, per_round: int = 1,
             neighbours: tuple[str, ...] = ()) -> dict:
    """Split, size and protection checks and the planned cost. Writes only the draft split file."""
    main = cand.EDITABLE[KIND]["front_matter_file"].format(name=skill)
    if not (root / main).is_file():
        raise Refusal("unknown-skill", main)
    if cand.is_protected(main, (root / main).read_bytes()):
        raise Refusal("target-protected", main)
    if rounds < 1 or not 1 <= per_round <= MAX_PER_ROUND:
        raise Refusal("bad-budget", f"rounds at least 1, candidates per round 1 to {MAX_PER_ROUND}")
    if len(neighbours) > MAX_NEIGHBOURS or skill in neighbours:
        raise Refusal("bad-neighbours", f"at most {MAX_NEIGHBOURS} other skills")
    warnings = []
    if not skill_state(root, skill).exists():
        warnings.append(f"no state folder {STATE_DIR}/{skill}: the split assumes no item was exposed before")
    split = splits.make_split(skill, eval_dir(root, skill), exposed(root, skill))
    items = load_items(eval_dir(root, skill))
    neighbour_count = 0
    for name in neighbours:
        if not (eval_dir(root, name) / "trigger.json").is_file():
            raise Refusal("bad-neighbours", f"{name} has no trigger.json")
        neighbour_count += len(neighbour_items(root, name))
    report = {"skill": skill, "warnings": warnings, "blocking": None, "neighbours": list(neighbours),
              "holdout_version": split["holdout_version"],
              **plan(items, split, rounds, per_round, neighbour_count)}
    if splits.holdout_too_small(items, split["holdout"]):
        report["blocking"] = "holdout-too-small"
    elif holdout_uses(root, skill).get(split["holdout_version"], 0) >= gates.USES_CAP:
        report["blocking"] = "holdout-spent"
    if not report["blocking"]:
        write_json(skill_state(root, skill) / "split-draft.json",
                   {"split": split, "budget": report["budget"], "neighbours": list(neighbours)})
    return report


# ------------------------------------------------------------------ the run folder

class Run:
    def __init__(self, root: Path, path: Path):
        self.root = root
        self.dir = path
        self.ledger = Ledger(path / "ledger.jsonl")
        self.procs = ProcessTable(path / "procs.json")

    @classmethod
    def find(cls, root: Path, run_id: str) -> "Run":
        found = sorted((root / STATE_DIR).glob(f"*/runs/{run_id}/run.json"))
        if len(found) != 1:
            raise Refusal("unknown-run", run_id)
        return cls(root, found[0].parent)

    @property
    def data(self) -> dict:
        return read_json(self.dir / "run.json")

    @contextmanager
    def lock(self):
        with open(self.dir / "run.lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def mutate(self, change) -> dict:
        with self.lock():
            data = self.data
            change(data)
            write_json(self.dir / "run.json", data)
            return data

    def set_state(self, state: str) -> None:
        self.mutate(lambda d: d.update(state=state))

    @property
    def skill(self) -> str:
        return self.data["skill"]

    @property
    def wt_po(self) -> Path:
        prefix = self.data["prefix"]
        return self.dir / "worktree" / prefix if prefix else self.dir / "worktree"

    @property
    def split(self) -> dict:
        return read_json(self.dir / "split.json")

    def items(self, check: bool = True) -> list[Item]:
        evals = eval_dir(self.wt_po, self.skill)
        if check:
            splits.check_digests(self.split, evals)
        return load_items(evals)

    def side(self, name: str) -> list[Item]:
        ids = set(self.split[name])
        return [i for i in self.items(check=False) if i.id in ids]

    def files(self, cid: str) -> dict[str, bytes]:
        base = self.dir / "candidates" / cid / "files"
        return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}

    def record(self, cid: str) -> dict:
        return next(c for c in self.data["candidates"] if c["id"] == cid)

    def cards(self) -> list[dict]:
        path = self.dir / "cards.jsonl"
        raw = Ledger(path).read()
        nominee = self.data.get("nominee")
        cards = [dict(c, verdict="nominated") if c["candidate"] == nominee else c for c in raw]
        return apply_overrides(cards, self.ledger.read())

    def paused(self) -> bool:
        return self.data["state"] == "paused"


def snapshot(run: Run, cid: str, files: dict[str, bytes]) -> None:
    """Keep the candidate's files and its generated skill folder in candidates/<id>/."""
    target = run.dir / "candidates" / cid
    if (target / "skill" / "SKILL.md").exists():
        return
    briefs.write_files(target / "files", files)
    wt.write_candidate(run.wt_po, KIND, run.skill, files)
    wt.generate(run.wt_po)
    shutil.rmtree(target / "skill", ignore_errors=True)
    shutil.copytree(run.wt_po / ".claude" / "skills" / run.skill, target / "skill")


# ------------------------------------------------------------------ slot runs

def evaluate(run: Run, cid: str, set_name: str, items: list[Item], max_parallel: int, grader: str) -> bool:
    """Run every missing slot of `items` for `cid`. False when a halt stopped the work."""
    by_id = {item.id: item for item in items}
    data = run.data
    skill_dir = run.dir / "candidates" / cid / "skill"
    always_on = run.dir / "always-on"
    todo = missing_slots(run.ledger.read(), cid, set_name, list(by_id))
    if todo:
        try:
            preflight(run.procs, data["models"]["target"], run.dir / "preflight")
        except RunnerError as exc:
            raise Refusal("auth-failed", str(exc)) from None

    def work(slot: tuple[str, int, int]) -> None:
        item_id, run_no, attempt = slot
        item = by_id[item_id]
        while attempt <= ATTEMPTS and not run.paused():
            rel = f"slots/{cid}/{set_name.replace(':', '-')}/{item_id.replace(':', '-')}-r{run_no}-a{attempt}"
            entry = {"type": "slot", "candidate": cid, "set": set_name, "item": item_id, "run": run_no,
                     "attempt": attempt, "runner": RUNNER_VERSION, "workdir": rel}
            try:
                if item.kind == "trigger":
                    entry.update(status="ok", exit=0, triggered=run_trigger(
                        run.procs, run.wt_po, skill_dir, item, data["models"]["target"], run.dir / rel))
                else:
                    entry.update(status="ok", exit=0, graded=True, units=run_behaviour(
                        run.procs, run.wt_po, run.skill, skill_dir, always_on, item,
                        data["models"]["target"], grader, run.dir / rel))
            except RunnerError as exc:
                entry.update(status="runner-error", detail=str(exc)[:300])
            if run.paused():
                return  # a halted slot is not recorded, so continue runs it again
            run.ledger.append(entry)
            if entry["status"] == "ok":
                return
            attempt += 1

    run_parallel(todo, work, max_parallel)
    return not run.paused() and not missing_slots(run.ledger.read(), cid, set_name, list(by_id))


# ------------------------------------------------------------------ start

def start(root: Path, skill: str, max_parallel: int) -> dict:
    draft = read_json(skill_state(root, skill) / "split-draft.json")
    if draft is None:
        raise Refusal("no-estimate", f"run estimate --skill {skill} first")
    base = wt.base_commit(root)
    _, prefix = wt.layout(root)
    run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    runs = skill_state(root, skill) / "runs"
    while (runs / run_id).exists():
        run_id += "x"
    run_dir = runs / run_id
    run_dir.mkdir(parents=True)
    wt_po = wt.add(root, run_dir / "worktree", base)
    split = splits.make_split(skill, eval_dir(wt_po, skill), exposed(root, skill))
    if {k: split[k] for k in ("digests", "tune", "holdout")} != {k: draft["split"][k] for k in ("digests", "tune", "holdout")}:
        wt.remove(root, run_dir / "worktree")
        shutil.rmtree(run_dir)
        raise Refusal("split-changed", "the base commit or the exposure list differs from the estimate; run estimate again")
    write_json(run_dir / "split.json", split)
    write_json(run_dir / "run.json", {
        "run_id": run_id, "skill": skill, "kind": KIND, "base_commit": base, "prefix": prefix,
        "split_digest": sha256((run_dir / "split.json").read_bytes()),
        "holdout_version": split["holdout_version"], "models": MODELS, "budget": draft["budget"],
        "neighbours": draft["neighbours"], "state": "planned", "result": None,
        "champion": None, "parent": None, "candidates": [], "briefs": [], "rounds": [],
        "nominee": None, "gate": None,
    })
    add_exposure(root, skill, split[TUNE])
    run = Run(root, run_dir)
    files = cand.read_files(wt_po, KIND, skill)
    cid = cand.candidate_id(files)
    snapshot(run, cid, files)
    for name in ALWAYS_ON:
        shutil.copytree(wt_po / ".claude" / "skills" / name, run_dir / "always-on" / name)
    record = {"id": cid, "parent": None, "seq": 0, "round": 0, "status": "evaluating",
              "body_bytes": cand.body_bytes(KIND, skill, files),
              "description_chars": cand.description_chars(KIND, skill, files)}
    run.mutate(lambda d: d.update(champion=cid, parent=cid, state="running", candidates=[record]))
    resume(run, max_parallel)
    return run.data


def resume(run: Run, max_parallel: int) -> bool:
    """Finish every candidate still being evaluated on the tuning set."""
    for record in run.data["candidates"]:
        if record["status"] != "evaluating":
            continue
        snapshot(run, record["id"], run.files(record["id"]))
        if not evaluate(run, record["id"], TUNE, run.side(TUNE), max_parallel, run.data["models"]["grader_tune"]):
            return False
        run.mutate(lambda d, cid=record["id"]: next(c for c in d["candidates"] if c["id"] == cid).update(status="evaluated"))
        close_round(run)
    return True


# ------------------------------------------------------------------ rounds, stop rule, brief

def tune_holds(run: Run) -> dict[str, dict]:
    items, entries = run.side(TUNE), run.ledger.read()
    return {c["id"]: unit_holds(items, entries, c["id"], TUNE)
            for c in run.data["candidates"] if c["status"] == "evaluated"}


def close_round(run: Run) -> None:
    """When every brief of the open round is ingested and evaluated, pick the next parent and write the cards."""
    data = run.data
    if any(c["status"] == "evaluating" for c in data["candidates"]):
        return
    holds = tune_holds(run)
    if not data["rounds"]:
        run.mutate(lambda d: d.update(baseline=score(holds[d["champion"]])))
        return
    current = data["rounds"][-1]
    done = [b for b in data["briefs"] if b["round"] == current["number"] and b["ingested"]]
    if current.get("closed") or len(done) < current["size"]:
        return
    best = gates.best_candidate(data["candidates"], holds)
    items, entries = run.side(TUNE), run.ledger.read()
    cards = Ledger(run.dir / "cards.jsonl")
    records = {c["id"]: c for c in data["candidates"]}
    new = []
    for b in done:
        record = records[b["ingested"]]
        if record["round"] == current["number"] and record["id"] not in new:
            new.append(record["id"])
            verdict = "kept-as-parent" if record["id"] == best["id"] else "discarded"
            cards.append(build_card(items, entries, record, verdict, records.get(record["parent"])))

    def change(d: dict) -> None:
        d["parent"] = best["id"]
        r = d["rounds"][-1]
        r.update(closed=True, best_score=score(holds[best["id"]]), parent_after=best["id"])
    run.mutate(change)


def stop_reason(run: Run) -> str | None:
    data = run.data
    closed = [r for r in data["rounds"] if r.get("closed")]
    open_round = data["rounds"] and not data["rounds"][-1].get("closed")
    if not open_round and len(closed) >= data["budget"]["rounds"]:
        return "round budget used"
    used = sum(1 for e in run.ledger.read() if e.get("type") == "slot")
    tune = run.side(TUNE)
    holdout = run.side(HOLDOUT)
    neighbours = sum(len(neighbour_items(run.wt_po, n)) for n in data["neighbours"])
    needed = RUNS * len(tune) + 2 * RUNS * (len(holdout) + neighbours)
    if used + needed > data["budget"]["target_processes"]:
        return "process budget would be exceeded by the next candidate"
    scores = [data.get("baseline", 0)] + [r["best_score"] for r in closed]
    if not open_round and len(scores) >= 3 and scores[-1] <= scores[-2] <= scores[-3]:
        return "tuning score has not risen for 2 rounds"
    parent_holds = tune_holds(run)[data["parent"]]
    if not open_round and all(is_met(h) for h in parent_holds.values()):
        return "every tuning unit is met"
    return None


def require_state(run: Run, *states: str) -> dict:
    data = run.data
    if data["state"] not in states:
        raise Refusal("wrong-state", f"run is {data['state']}; this step needs {' or '.join(states)}")
    return data


def brief(root: Path, run_id: str, mode: str) -> dict:
    """Prepare the scratch folder, then run the Meta worker there and record its statement of intent."""
    run = Run.find(root, run_id)
    data = require_state(run, "running")
    if mode == "critical":
        run.set_state("paused")
        raise Refusal("power-critical", "no round starts in Critical mode; the run is paused and resumable")
    if any(c["status"] == "evaluating" for c in data["candidates"]):
        raise Refusal("evaluation-open", "run continue first")
    reason = stop_reason(run)
    if reason:
        raise Refusal("tuning-stopped", reason + "; run gate next")
    rounds = data["rounds"]
    if not rounds or rounds[-1].get("closed"):
        size = 1 if mode == "conserve" else data["budget"]["candidates_per_round"]
        rounds = rounds + [{"number": len(rounds) + 1, "size": size, "parent": data["parent"]}]
    current = rounds[-1]
    if sum(b["round"] == current["number"] for b in data["briefs"]) >= current["size"]:
        raise Refusal("round-full", "ingest the open briefs first")
    brief_id = f"brief-{len(data['briefs']) + 1:03d}"
    scratch = run.dir / "scratch" / brief_id
    parent = current["parent"]
    parent_files = run.files(parent)
    champion = run.files(data["champion"])
    cap = math.floor(cand.body_bytes(KIND, run.skill, champion) * (1 + cand.BODY_GROWTH))
    desc_cap = min(cand.DESCRIPTION_MAX,
                   math.floor(cand.description_chars(KIND, run.skill, champion) * (1 + cand.DESCRIPTION_GROWTH)))
    budget = {"body_bytes": cand.body_bytes(KIND, run.skill, parent_files), "body_bytes_cap": cap,
              "description_chars": cand.description_chars(KIND, run.skill, parent_files),
              "description_cap": desc_cap}
    briefs.build(scratch, run.wt_po, run.dir, parent, parent_files, run.side(TUNE), run.ledger.read(),
                 run.cards(), budget)

    def change(d: dict) -> None:
        d["rounds"] = rounds
        d["briefs"].append({"id": brief_id, "round": current["number"], "parent": parent, "ingested": None,
                            "intent": None})
    run.mutate(change)
    try:
        reply = run_meta(run.procs, scratch, run.data["models"]["meta"], run.dir / "meta" / brief_id)
    except RunnerError as exc:
        # The brief is withdrawn so the next brief call opens it again; the ledger keeps the spawn.
        run.ledger.append({"type": "meta", "brief": brief_id, "status": "runner-error", "detail": str(exc)[:300]})
        run.mutate(lambda d: d.update(briefs=[b for b in d["briefs"] if b["id"] != brief_id]))
        shutil.rmtree(scratch, ignore_errors=True)
        raise Refusal("meta-failed", f"{exc}; run brief again") from None
    run.ledger.append({"type": "meta", "brief": brief_id, "status": "ok"})
    intent = reply.strip()[:INTENT_CHARS]
    run.mutate(lambda d: next(b for b in d["briefs"] if b["id"] == brief_id).update(intent=intent))
    return {"scratch": str(scratch), "intent": intent}


# ------------------------------------------------------------------ ingest

def ingest(root: Path, run_id: str, scratch: Path, max_parallel: int) -> dict:
    run = Run.find(root, run_id)
    data = require_state(run, "running")
    scratch = scratch.resolve()
    entry = next((b for b in data["briefs"] if (run.dir / "scratch" / b["id"]).resolve() == scratch), None)
    if entry is None or entry["ingested"]:
        raise Refusal("unknown-brief", f"{scratch} is not an open brief of run {run_id}")
    if entry.get("intent") is None:
        raise Refusal("meta-running", f"the Meta worker of {entry['id']} has not returned")
    files, ignored, protected = briefs.collect(scratch / "edit", KIND, run.skill)
    produced = {**files, **protected}  # a write aimed at a protected path makes a distinct, discarded candidate
    cid = cand.candidate_id(produced)
    known = {c["id"] for c in data["candidates"]}

    def mark_brief(d: dict) -> None:
        next(b for b in d["briefs"] if b["id"] == entry["id"]).update(ingested=cid, ignored=ignored)

    if cid in known:
        run.mutate(mark_brief)
        close_round(run)
        return {"candidate": cid, "verdict": "duplicate", "ignored": ignored}
    parent = run.files(entry["parent"])
    champion = run.files(data["champion"])
    problems = cand.path_problems(KIND, run.skill, parent, produced)
    problems += cand.size_problems(KIND, run.skill, champion, files)
    changed = cand.diff_stats(parent, produced)
    if not problems:
        wt.write_candidate(run.wt_po, KIND, run.skill, files)
        problems += wt.prechecks(run.wt_po, KIND, run.skill, list(changed))
    record = {"id": cid, "parent": entry["parent"], "seq": len(data["candidates"]), "round": entry["round"],
              "status": "discarded" if problems else "evaluating", "problems": problems,
              "changed": changed, "body_bytes": cand.body_bytes(KIND, run.skill, files),
              "description_chars": cand.description_chars(KIND, run.skill, files),
              "intent": "claim: " + entry["intent"], "brief": entry["id"]}
    briefs.write_files(run.dir / "candidates" / cid / "files", files)

    def add(d: dict) -> None:
        d["candidates"].append(record)
        mark_brief(d)
    run.mutate(add)
    if not problems and not resume(run, max_parallel):
        return {"candidate": cid, "verdict": "halted", "ignored": ignored}
    close_round(run)
    return {"candidate": cid, "verdict": "discarded" if problems else "evaluated",
            "problems": problems, "ignored": ignored}


# ------------------------------------------------------------------ continue, halt, classify

def cont(root: Path, run_id: str, max_parallel: int) -> dict:
    run = Run.find(root, run_id)
    data = require_state(run, "planned", "running", "paused", "nominated")
    run.items(check=True)  # refuses with evals-changed
    if data["nominee"] and not data["gate"]:
        run.set_state("nominated")
        return gate_run(run, max_parallel)
    run.set_state("running")
    resume(run, max_parallel)
    return run.data


def halt(root: Path, run_id: str) -> list[int]:
    run = Run.find(root, run_id)
    require_state(run, "planned", "running", "paused", "nominated")
    run.set_state("paused")
    return halt_procs(run.procs.path)


def classify(root: Path, run_id: str, candidate: str, unit: str, cls: str) -> None:
    run = Run.find(root, run_id)
    if cls not in CLASSES:
        raise Refusal("bad-class", f"one of {', '.join(CLASSES)}")
    run.ledger.append({"type": "override", "candidate": candidate, "unit": unit, "class": cls, "by": "lead"})


# ------------------------------------------------------------------ gate

def gate(root: Path, run_id: str, max_parallel: int) -> dict:
    run = Run.find(root, run_id)
    data = require_state(run, "running", "paused", "nominated")
    run.items(check=True)  # refuses with evals-changed
    if any(c["status"] == "evaluating" for c in data["candidates"]):
        raise Refusal("evaluation-open", "run continue first")
    if not data["nominee"]:
        gates.check_uses(holdout_uses(root, run.skill), data["holdout_version"])
        nominee, info = gates.pick_nominee(data["candidates"], data["champion"], tune_holds(run))
        if nominee is None:
            run.mutate(lambda d: d.update(state="closed", result="no-nominee", nomination=info))
            return run.data
        run.ledger.append({"type": "nominee", "candidate": nominee, "info": info})

        def fix(d: dict) -> None:
            d.update(nominee=nominee, nomination=info, state="nominated")
            for b in d["briefs"]:
                b["ingested"] = b["ingested"] or "abandoned"
        run.mutate(fix)
    return gate_run(run, max_parallel)


def gate_run(run: Run, max_parallel: int) -> dict:
    run.set_state("nominated")
    data = run.data
    nominee, champion = data["nominee"], data["champion"]
    files = run.files(nominee)
    base_files = run.files(champion)
    changed = list(cand.diff_stats(base_files, files))
    wt.write_candidate(run.wt_po, KIND, run.skill, files)
    problems = (cand.path_problems(KIND, run.skill, base_files, files)
                + cand.size_problems(KIND, run.skill, base_files, files)
                + wt.prechecks(run.wt_po, KIND, run.skill, changed))
    grader = data["models"]["grader_gate"]
    held = run.side(HOLDOUT)
    for cid in (champion, nominee):
        if not evaluate(run, cid, HOLDOUT, held, max_parallel, grader):
            return run.data
    entries = run.ledger.read()
    record = gates.decide(entries, nominee, unit_holds(held, entries, champion, HOLDOUT),
                          unit_holds(held, entries, nominee, HOLDOUT), problems)
    record.update(holdout_version=data["holdout_version"], grader=grader, target=data["models"]["target"])
    if record["result"] == "gate-pass" and data["neighbours"]:
        record["neighbours"] = {}
        for name in data["neighbours"]:
            items = neighbour_items(run.wt_po, name)
            for cid in (champion, nominee):
                if not evaluate(run, cid, f"neighbour:{name}", items, max_parallel, grader):
                    return run.data
            entries = run.ledger.read()
            a = score(unit_holds(items, entries, champion, f"neighbour:{name}"))
            b = score(unit_holds(items, entries, nominee, f"neighbour:{name}"))
            record["neighbours"][name] = {"queries": len(items), "champion_not_fired": a, "nominee_not_fired": b,
                                          "steals_triggers": b < a}
    uses = holdout_uses(run.root, run.skill)
    uses[data["holdout_version"]] = uses.get(data["holdout_version"], 0) + 1
    write_json(skill_state(run.root, run.skill) / "holdout-uses.json", uses)
    run.mutate(lambda d: d.update(gate=record, result=record["result"], state="gated"))
    return run.data


# ------------------------------------------------------------------ status and bundle

def status(root: Path, run_id: str) -> dict:
    run = Run.find(root, run_id)
    data = run.data
    entries = run.ledger.read()
    slots = [e for e in entries if e.get("type") == "slot"]
    holds = tune_holds(run) if data["candidates"] and (run.dir / "worktree").exists() else {}
    kept = data.get("tune_scores", {})  # saved by bundle, which removes the worktree the scores are read from
    if data["state"] == "running":
        reason = stop_reason(run) if data["champion"] in holds else None
        step = "continue" if any(c["status"] == "evaluating" for c in data["candidates"]) else (
            f"gate ({reason})" if reason else "brief, then ingest")
    else:
        step = {"planned": "continue", "paused": "continue, or gate to end tuning",
                "nominated": "continue", "gated": "bundle", "closed": "none"}[data["state"]]
    return {
        "run_id": data["run_id"], "skill": data["skill"], "state": data["state"], "result": data["result"],
        "champion": data["champion"], "parent": data["parent"], "nominee": data["nominee"],
        "candidates": [{"id": c["id"], "status": c["status"], "round": c["round"],
                        "tune_score": score(holds[c["id"]]) if c["id"] in holds else kept.get(c["id"])}
                       for c in data["candidates"]],
        "used": {"target_processes": len(slots),
                 "grader_calls": sum(1 for e in slots if e.get("graded")),
                 "meta_spawns": sum(1 for e in entries if e.get("type") == "meta"),
                 "rounds": sum(1 for r in data["rounds"] if r.get("closed"))},
        "budget": data["budget"],
        "next": step,
    }


def bundle(root: Path, run_id: str) -> Path:
    run = Run.find(root, run_id)
    data = run.data
    if data["state"] not in ("gated", "closed"):
        raise Refusal("wrong-state", f"run is {data['state']}; bundle needs gated or closed")
    out = run.dir / "bundle"
    out.mkdir(exist_ok=True)
    if (run.dir / "worktree").exists():
        if data["result"] == "gate-pass":
            patch = wt.promotion_patch(run.wt_po, KIND, run.skill, run.files(data["nominee"]), data["base_commit"])
            (out / "promotion.patch").write_text(patch, encoding="utf-8")
        if data["gate"]:
            gate_record = dict(data["gate"], thresholds={"gain": data["gate"]["threshold"],
                                                         "hard_regression": "3 of 3 to 1 of 3 or fewer"})
            write_json(out / "gate.json", gate_record)
        (out / "summary.md").write_text(summary(run), encoding="utf-8")
        scores = {cid: score(h) for cid, h in tune_holds(run).items()}
        run.mutate(lambda d: d.update(tune_scores=scores))
        wt.remove(root, run.dir / "worktree")
    run.set_state("closed")
    return out


def summary(run: Run) -> str:
    data = run.data
    lines = [f"# Skill tuning run {data['run_id']}", "",
             f"Skill {data['skill']}, base commit {data['base_commit']}, result {data['result']}.",
             f"Target model {data['models']['target']}, tuning grader {data['models']['grader_tune']}, "
             f"gate grader {data['models']['grader_gate']}.", "", "## Rounds", ""]
    lines += [f"- Round {r['number']}: size {r['size']}, parent before {r['parent']}, "
              f"best tuning score {r.get('best_score')}, parent after {r.get('parent_after')}" for r in data["rounds"]]
    lines += ["", "## Cards", ""]
    for card in run.cards():
        lines += [f"### {card['candidate']} ({card['verdict']})", "", f"- Intent ({card['intent_claim'][:INTENT_CHARS]})",
                  f"- Net change in met units: {card['net']}", f"- Changed paths: {', '.join(card['changed']) or 'none'}",
                  f"- Classes: {card['classes']}", ""]
    gate_record = data.get("gate")
    if gate_record:
        lines += ["## Held-out units that changed state", ""]
        held = {i.id: i for i in run.side(HOLDOUT)}
        entries = run.ledger.read()
        for unit, pair in gate_record["units"].items():
            if is_met(pair["champion"]) == is_met(pair["nominee"]):
                continue
            item = held[unit.split("#")[0]]
            lines += [f"### {unit}", "", f"Champion held {pair['champion']} of {RUNS}, nominee {pair['nominee']} of {RUNS}.",
                      "Prompt: " + item.prompt, ""]
            if item.kind == "behaviour":
                slot = next((e for e in entries if e.get("type") == "slot" and e["set"] == HOLDOUT
                             and e["candidate"] == data["nominee"] and e["item"] == item.id
                             and e["status"] == "ok"), None)
                if slot:
                    lines += ["```text", excerpt(run.dir / slot["workdir"]).replace("```", "'''"), "```", ""]
    return "\n".join(lines) + "\n"
