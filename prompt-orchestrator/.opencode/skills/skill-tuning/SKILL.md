---
name: skill-tuning
description: Gated tuning of one skill against its own evals. A headless skill-tuner
  worker proposes edits from a brief of tuning-set results, and tools/skill_tune scores
  each edit by trigger and behaviour runs. An edit reaches master only after it beats
  the current skill on a held-out set and the user approves the pull request. Use
  when the user asks to tune, improve or measure a skill against its evals.
argument-hint: <skill name>
---

<!-- Generated from workflows/skill-tuning.md by tools/generate_integrations.py. Edit the source file, not this one. This is an execution WORKFLOW packaged as an Agent Skill so it is discoverable and directly invocable ("/skill-tuning") in every compatible tool. -->

# Workflow: Skill Tuning

## When to Use
| Criteria | Match |
|----------|-------|
| Intention | improve one skill with measured evidence from `evals/<skill>/` |
| Input | a skill under `skills/` with `evals.json` or `trigger.json` |
| Power Mode | Normal or Surplus; Conserve runs one candidate per round; Critical starts no round |

## Required Skills
- communication-tone, prose-and-wording, build-discipline
- skill-creator, for the eval schema and `run_eval.py`

## Roles
| Role | Who | Does |
|------|-----|------|
| Lead | the main session | runs `tools/skill_tune` commands, reports, asks for approvals |
| Target | headless `claude -p` with the candidate skill installed | answers trigger queries and behaviour cases |
| Grader | `skills/skill-creator/agents/grader.md` in one headless call per behaviour run | grades the expectations a script cannot decide |
| Meta | headless `claude -p` with the `skill-tuner` role text, worker tier, started by `brief` | edits copies of the skill in a scratch folder |

The tool records the target model `sonnet`, the tuning grader `sonnet` and the gate grader `opus` in the
run file. Champion and nominee share one grader tier inside a gate.

## Rules
- One skill per run. For a skill whose own file is protected, the tool stops with `target-protected`.
- The tool writes under `ignore/skill-tune/`, in the run's git worktree and in temporary folders. The tool
  commits nothing, pushes nothing and installs nothing.
- Starting a run and applying a promotion patch each need the user's approval. The process count
  from `estimate` is usually far above the 4 spawns after which HARNESS.md section 7 asks for a report.
- Pass `--max-parallel` at most the fan-out cap of the current power mode. Target processes, grader
  calls and Meta spawns running at the same time count together against that cap.
- Re-read the `[harness: ...]` tag before each round and pass its mode to `brief --mode`.
- Held-out results stay out of briefs, cards and later rounds. The run closes after the gate.
- Eval items are written by a human, or by the lead with the leader's review, in a pull request that
  touches only `evals/`. The tool writes no eval items.
- Run commands from `prompt-orchestrator/` with `python3 -B -m tools.skill_tune`.

## Meta worker containment
The lead never spawns `skill-tuner` as a subagent inside the repository. `brief` starts it as a
headless `claude -p` process: the role text of `harness/agents/skill-tuner.md` and the brief are the
prompt, the scratch folder is the working directory, and the command line carries
`--tools Read Edit Write Glob Grep`, path-scoped `--allowedTools` rules (`Read(./**)`, `Glob(./**)`,
`Grep(./**)`, `Edit(./edit/**)`, `Write(./edit/**)`, relative to the scratch folder), `--setting-sources ""`,
`--strict-mcp-config` and `--permission-mode dontAsk`. No Bash and no network tool. The tool applies
the memory floor before the start and records the process in `procs.json`, so `halt` stops it. One
`brief` starts one process, which counts as one slot against `--max-parallel` of the commands running
beside it.

A smoke run on 2026-12-13 showed that bare tool names in `--allowedTools` let the worker read any file
the user can read, including `evals/`. With the path-scoped rules above, the same probe was denied for
reads, Glob, Grep and writes outside the scratch folder, while a read inside it and an edit under
`edit/` succeeded. Repeat the probe after any change to the Meta command line. A tool allowlist field in
the agent renderer is a separate, later change.

Every command that runs slots first makes one tiny `claude` call. A signed-out or expired login stops
the command with `auth-failed`, because `run_eval.py` would otherwise read it as "not triggered".

## Flow

### Step 1: Estimate
    python3 -B -m tools.skill_tune estimate --skill <name> [--rounds 3] [--candidates-per-round 1] [--neighbours a,b]

The output lists tuning and held-out item counts, planned target processes, grader calls and Meta
spawns per round and per run, the process budget and any blocking result (`holdout-too-small`,
`holdout-spent`). `--neighbours` names up to 2 skills whose positive trigger queries are run after a
gate pass, to see whether the edit takes their triggers. Show the output to the user and wait for
approval. The approval covers one run up to the stated budget.

### Step 2: Start
    python3 -B -m tools.skill_tune start --skill <name> --max-parallel <N>

Creates the run folder and the worktree at the master commit, freezes the split, records the tuning
items as exposed, and runs the champion on the tuning set. The champion is the current skill at
the master commit. The start is refused
with `split-changed` when the evals or the exposure list changed since the estimate.

### Step 3: Rounds
For each candidate of the round:

1. `brief --run <id> --mode <mode>` writes the scratch folder, runs the Meta worker there and prints
   the scratch path and the worker's statement of intent.
2. `ingest --run <id> --scratch <path> --max-parallel <N>` reads `edit/`,
   rejects changes outside the editable files, runs the pre-checks (path check, `validate_skills.py`,
   the prose gate, the size budget) and evaluates the candidate on the tuning set.

After the round, report the candidates, the score change and the budget used. `brief` refuses with
`tuning-stopped` when the round budget or the process budget is used, when the tuning score has not
risen for 2 rounds, or when the parent meets the tuning units in full. In Critical mode `brief` pauses the run.

### Step 4: Interruptions
`halt --run <id>` stops only the process groups the tool recorded and pauses the run.
`continue --run <id> --max-parallel <N>` runs the slots missing from the ledger and refuses with
`evals-changed` when the eval files differ from the split file. `status --run <id>` prints the state,
the scores, the budget used and the next step. `classify` overrides a failure class on a card; the
ledger records the override.

### Step 5: Gate
    python3 -B -m tools.skill_tune gate --run <id> --max-parallel <N>

Fixes the nominee in the ledger before any held-out run, then runs champion and nominee on the
held-out set. The gate passes when all four hold: the candidate is the recorded nominee; its held-out
score beats the champion's by at least `max(2, ceil(10 percent of scored units))`; no unit falls from
3 of 3 to 1 of 3 or fewer; the nominee passes the pre-checks on the base tree. Without a nominee the
run closes as `no-nominee`. A held-out version allows 3 gates, then the gate refuses with
`holdout-spent` until a human adds new items.

### Step 6: Bundle and promotion
    python3 -B -m tools.skill_tune bundle --run <id>

Writes `bundle/promotion.patch`, `bundle/gate.json` and `bundle/summary.md` and removes the worktree.
Show the bundle, including the held-out transcript excerpts of units that changed state. On the
user's approval, apply the patch on a new branch and open a pull request through the normal CI path.
Merging stays with the user.

## Outputs
- `ignore/skill-tune/<skill>/runs/<id>/`: `run.json`, `split.json`, `ledger.jsonl`, `cards.jsonl`,
  candidates, scratch folders, slot transcripts and the bundle.
- `ignore/skill-tune/<skill>/exposure.json` and `holdout-uses.json`. Losing these files voids the
  exposure record, and `estimate` warns when the folder is missing.
