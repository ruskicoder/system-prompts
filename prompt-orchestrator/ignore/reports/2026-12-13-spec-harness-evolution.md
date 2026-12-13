# Spec: gated tuning of skills against our own evals

| Field | Value |
|---|---|
| Status | Draft for leader approval. Nothing is built. |
| Scope | `prompt-orchestrator/` in `ruskicoder/system-prompts` |
| Working name | skill tuning. Tool folder `tools/skill_tune/`, workflow `workflows/skill-tuning.md`, state folder `ignore/skill-tune/`, worker agent `skill-tuner`. |
| Date | 2026-12-13 |

## 0. Provenance and clean-room rules

The ideas in this spec come from the vetting report on `rsi-gear/gear` at commit `f3304c0a` (MIT license), written on 2026-12-12. The ideas taken are generic. They are a split into a tuning set and a held-out set, a candidate per edit, a nominee fixed before the held-out run, a champion gate, a list of paths an editing agent may change, and per-edit outcome records. No text, code, file name, identifier, command name or configuration key is copied from that project. This spec carries no notice duty.

The implementer of this spec works as the clean room. The implementer must not read these sources:

- the `rsi-gear/gear` repository, its npm package `rsi-gear`, its documentation site and its examples;
- the related `rsi-gear/agent-hitch` repository;
- the vet report `prompt-orchestrator/ignore/reports/2026-12-12-vet-gear.md`, because it quotes source lines and file paths.

The implementer works from this spec and from our repository alone. Section 10 lists the repository files this spec relies on.

## 1. Goal and non-goals

**Goal.** Improve one of our skills (or one agent prompt, see section 5) with measured evidence. An agent proposes edits. Our existing evals score each edit. A candidate edit reaches master only when it beats the current champion on a held-out set that the proposing agent never saw, and a human approves the merge.

**Non-goals.**

- Model training or fine-tuning.
- Adoption of gear, Hitch, DSH, Docker or Codex runtimes, or of any code from them.
- Network installs. The loop uses Python 3 and the `claude` CLI already present on the machine. It installs nothing globally, starts no daemon and opens no network connection of its own. The `claude` CLI's own model calls are the only network traffic.
- Tuning more than one skill per run.
- Automatic merge to master.
- Editing evals, graders, validators, CI or hooks.

## 2. Roles

### 2.1 Lead

The lead is the main Claude Code session under `harness/HARNESS.md`. The lead drives the loop round by round. It runs `tools/skill_tune/` commands, spawns the Meta worker, reads the `[harness: ...]` tag, and talks to the user. Approvals and promotion go through the lead.

### 2.2 Target

The target is Claude Code running headless with the candidate's version of the skill installed. It is the same setup our evals already use. Two kinds of slot exist.

| Slot kind | Source item | One run is | Runs per item |
|---|---|---|---|
| Trigger slot | one query in `evals/<skill>/trigger.json` | one `claude -p` process started by `skills/skill-creator/scripts/run_eval.py --isolated`, with the candidate's skill folder as `--skill-path` | 3 |
| Behaviour slot | one case in `evals/<skill>/evals.json` | one `claude -p` process in a throwaway project that holds the candidate's skill, the always-on skills `communication-tone` and `prose-and-wording`, and the case's fixture files; then one grader call for that run | 3 |

The runs-per-item value of 3 comes from our release rule (section 4.1) and from the README's documented use of `--runs-per-query 3`.

Behaviour runs follow the method recorded in `evals/README.md` for the 2026-11-07 results. The README describes a `claude -p` process in a throwaway project with `Skill`, `Read`, `Glob`, `Grep`, `Bash`, `Write` and `Edit` allowed, and a separate grader call per expectation. No script in the repository runs `evals.json` cases today (checked by grep for `evals.json` in `skills/skill-creator/scripts/`: only `aggregate_benchmark.py` references it, and it aggregates results without running them). Section 9 therefore includes a new behaviour runner.

The grader is `skills/skill-creator/agents/grader.md`, called at one fixed tier for the whole run. The tier is recorded in the run file. The champion and the nominee are graded at the same tier in the same gate.

Scripted checks replace the grader wherever a script can decide. One example is the em dash check by `skills/ci-enforcement/check.py prose`, which the README already uses for em dash expectations.

### 2.3 Meta

The Meta worker is a delegated agent `skill-tuner` on the `worker` tier, defined as a new file `harness/agents/skill-tuner.md` in the format of the other agent files (front matter `name`, `description`, `tier: worker`, `effort: high`, `access`, `summary_limit`). The lead spawns it once per candidate.

The Meta worker runs in a scratch folder that the loop prepares. It never sees the repository. The scratch folder holds three parts.

| Part | Access | Content |
|---|---|---|
| `edit/` | read and write | copies of the target's editable files (section 5) at the parent candidate |
| `brief/` | read | the round brief: tuning-set items with prompts and expectations, the parent's tuning-set results per item, bounded transcript excerpts of failed tuning runs, up to 5 experience cards from earlier rounds, the size budget, and the fixed rules |
| `rules/` | read | copies of `skills/communication-tone.md` and `skills/prose-and-wording.md` |

The Meta worker may use `Read`, `Edit`, `Write`, `Glob` and `Grep` inside the scratch folder. It gets no `Bash` and no network tool. It returns a short statement of intent (at most 600 characters) and finishes. The loop computes the actual edit from the files in `edit/`. The loop ignores claims in the statement about scores or results.

### 2.4 Cost of a slot and of a round

Let `T` be the number of trigger items and `B` the number of behaviour cases in a set. One evaluation of one candidate on that set costs `3 × (T + B)` target processes and `3 × B` grader calls.

Worked example for `clean-code`, with item counts measured from the repository on 2026-12-13 (6 behaviour cases with 24 expectations, 18 trigger queries). With a one-third held-out share, the tuning set holds about 4 cases and 12 queries, and the held-out set about 2 cases and 6 queries. Exact counts depend on the grouping and hash split of section 3.2.

| Step | Target processes | Grader calls | Meta spawns |
|---|---|---|---|
| Champion on the tuning set (once per run) | 48 | 12 | 0 |
| One candidate on the tuning set | 48 | 12 | 1 |
| Held-out gate (champion and nominee) | 48 | 12 | 0 |
| One-round run, total | 144 | 36 | 1 |

### 2.5 Bounds from the harness

- **Parallelism.** For a round, the lead passes `--max-parallel N` to the tool. `N` is at most the fan-out cap for the current power mode in the active profile. As one example, `harness/profiles/claude-max.toml` sets surplus 6, normal 4, conserve 2 and critical 0. Target processes, grader calls and Meta spawns running at the same time count together against `N`.
- **Memory.** Before each process the tool waits for the memory floor that `run_eval.py` already uses (`--min-available-mb`, default 3072).
- **Power mode.** The lead re-reads the tag before each round. In Conserve mode a round has one candidate. In Normal or Surplus mode a round may have up to 2 candidates. In Critical mode the lead starts no round, and the run stays resumable.
- **Approval.** A one-round run starts about 144 headless `claude` processes (section 2.4). That is far above the 4 spawns at which section 7 of `HARNESS.md` requires a report before starting. The lead shows the `estimate` output and waits for the user's approval. One approval covers one run up to its stated budget.

## 3. Data model

### 3.1 Items and groups

An item is one trigger query or one behaviour case. A group is a set of items that must land on the same side of the split.

- Behaviour cases that share a fixture path in `files` form one group (transitive closure).
- Each trigger query forms its own group, unless a human-written file `evals/<skill>/groups.json` maps it to a named group. That file maps a group name to a list of query strings or case ids. It is protected (section 5).

### 3.2 Split

The split assigns each group to the tuning set (identifier `tune`) or the held-out set (identifier `holdout`).

1. Read the exposure list for the skill (section 3.8). Groups with an exposed item go to `tune`.
2. Order the remaining groups by `sha256(skill name + "/" + group name + "/" + split salt)`.
3. Within behaviour groups, and within trigger groups stratified by `should_trigger`, assign the first share of groups in that order to `holdout`, so that `holdout` holds the largest group count not above one third of each stratum. The rest go to `tune`.
4. Write the split file with the salt, the sha256 of `evals.json`, `trigger.json` and `groups.json`, and the item ids on each side.

The split is deterministic for a given salt and eval content. The salt is fixed per held-out version (section 3.8). A run refuses to continue when the digests of the eval files differ from the split file.

The current repository loop in `skills/skill-creator/scripts/run_loop.py` splits trigger queries with a seeded shuffle, without groups and without an exposure list. This spec replaces that split for tuning runs and leaves `run_loop.py` unchanged.

### 3.3 Minimum held-out size

A held-out set is usable when it holds at least 2 behaviour cases with at least 10 expectations, or at least 6 trigger queries with at least 2 negatives. A run on a skill with a held-out set below that size stops at `estimate` with the result `holdout-too-small`. The user then adds items to the evals, outside the loop.

On 2026-12-13, `academic-writing` (2 cases), `architecture-diagrams` (2 cases) and `issue-checker` (1 case, no trigger file) cannot meet the behaviour minimum. Their trigger sets can still meet the trigger minimum where one exists.

### 3.4 Candidate

A candidate is the full content of the target's editable files after one edit. Its id is the first 16 hex characters of `sha256` over the sorted list of `(relative path, file bytes)` pairs of those files. The id does not depend on who made the edit or when. Two identical edits share one id, and the loop evaluates that id once.

Each candidate record holds:

- id and parent id;
- the changed paths, with lines added and removed per path;
- the body size in bytes and the description size in characters;
- the pre-checks result (section 5.3);
- the statement of intent from the Meta worker, stored as text and marked as a claim.

The champion is candidate zero. Its content is the target's editable files at the base commit, which is the master commit at run start.

### 3.5 Run record

The run record is a JSON file plus an append-only ledger of JSON lines. The run file holds:

- run id, skill name, base commit, split file digest and held-out version;
- the target model, the grader tier and the Meta tier;
- the budget, the round count so far and the run state.

Run states are `planned`, `running`, `paused`, `nominated`, `gated` and `closed`.

Each ledger line records one finished slot run. It holds the candidate id, set (`tune` or `holdout`), item id, run index (1 to 3), the result, the process exit status and the runner version. For a trigger item, the result is triggered yes or no. For a behaviour item, it is met or missed per expectation with the grader's evidence line.

A slot run with a runner failure (timeout, crash, memory wait limit) records `runner-error`. It counts toward neither side of a comparison. The tool retries it once. A second failure marks the item `unscored` for that candidate.

### 3.6 Scoring

An item unit is one trigger query or one behaviour expectation. A unit is **met** for a candidate when it holds in at least 2 of its 3 runs. A trigger query holds when the trigger result equals `should_trigger`. A candidate's score on a set is the count of met units. Units marked `unscored` for either side of a comparison drop out of that comparison, and the comparison reports how many dropped out.

### 3.7 Experience card

The loop writes one experience card per evaluated candidate, after its tuning-set run. Cards contain tuning-set data only. A card holds:

- candidate id and parent id;
- changed paths and size deltas;
- the statement of intent, labelled as a claim;
- per unit, the change against the parent (`gained`, `lost`, `same`);
- the net change in met units;
- one failure class for each lost unit and each still-missed unit, from the fixed list below;
- the verdict (`discarded`, `kept-as-parent`, `nominated`).

| Failure class | Meaning |
|---|---|
| `fired-wrongly` | The skill triggered on a query where `should_trigger` is false |
| `did-not-fire` | The skill did not trigger where `should_trigger` is true |
| `rule-missing` | The skill text holds no rule that would produce the expected behaviour |
| `rule-not-applied` | The skill states the rule and the run did not follow it |
| `rule-overreach` | The run applied a rule where the case expected restraint |
| `form-violation` | The output broke a prose or format rule that a script checks |
| `runner-failure` | The run failed for a reason outside the skill |

The grader assigns the class from the transcript and the skill text. The lead can override a class in the ledger, and the override is recorded.

### 3.8 Held-out version and exposure list

The exposure list `ignore/skill-tune/<skill>/exposure.json` records the item ids that have appeared in a `tune` set or in a Meta brief. An exposed item is never moved to `holdout` again.

A held-out version is the pair (salt, held-out item ids). Each gate run against a version is counted in `ignore/skill-tune/<skill>/holdout-uses.json`. After 3 gate runs on one version, the version is spent. A new version needs at least 2 new items written by a human. Reshuffling with a new salt does not count, because exposed items stay in `tune`.

### 3.9 Budget and stop rule

The budget is set at `start` and recorded in the run file. Defaults:

| Budget field | Default |
|---|---|
| Rounds | 3 |
| Candidates per round | 1 (2 in Normal or Surplus mode, per section 2.5) |
| Target processes for the run | the `estimate` figure plus 10 percent for retries |
| Body growth over the champion | at most 10 percent of the champion's body bytes |
| Description length | at most 1024 characters (the limit in `packs/README.md`), and at most 15 percent longer than the champion's description |

The tuning phase stops at the first of these events:

- the round budget is used up;
- the process budget would be exceeded by the next candidate;
- the tuning score has not risen for 2 rounds in a row;
- every tuning unit is met;
- the power mode becomes Critical;
- the user calls `halt`.

## 4. Gate

### 4.1 Noise baseline

Our release rule in `harness/HARNESS.md` section 5 defines a gap as "an expectation met in fewer than 2 of 3 runs" and treats a single-run slip as run noise. The gate uses the same rule. A unit counts as met only at 2 of 3 or better (section 3.6). A one-run change therefore never moves a unit by itself.

### 4.2 Nominee

When the tuning phase stops, the tool picks the nominee. The nominee is the evaluated candidate with the highest tuning score. On a tie it is the smaller body, then the earlier candidate. A candidate becomes nominee only when its tuning score exceeds the champion's tuning score by at least the gain threshold of section 4.3, computed over the scored tuning units. Otherwise the run closes with the result `no-nominee`, and no held-out slot runs.

The tool writes the nominee id to the run file and the ledger before it starts a held-out slot. After that write, the nominee cannot change for this run.

### 4.3 Promotion rule

The tool runs the champion and the nominee on the held-out set in the same session, with the same target model and the same grader tier. The gate passes only when all four conditions hold.

1. The candidate under test is the nominee recorded before the held-out run.
2. The nominee's held-out score exceeds the champion's held-out score by at least the gain threshold `max(2, ceil(0.1 × scored held-out units))`.
3. No held-out unit moves from 3 of 3 for the champion to 1 of 3 or 0 of 3 for the nominee.
4. The nominee still passes the pre-checks of section 5.3 on the base commit's tree.

The threshold values in conditions 2 and 3 are proposals. Whether they separate real gains from noise on sets of this size is (unverified). Section 11 asks the leader to confirm them.

A passed gate yields `gate-pass` and a promotion patch (section 6.4). A failed gate yields `gate-fail`. Both results increment the held-out use count.

### 4.4 Evidence rules

- The gate reads only ledger results. A candidate's statement of intent, the Meta worker's reply and any score the Meta worker reports are never inputs to the gate or to nominee selection.
- Held-out results never enter a Meta brief, an experience card or a later round of the same run. The tool closes the run after the gate.
- The gate never selects among several candidates by held-out score. `run_loop.py` picks its best iteration by test score across iterations (`skills/skill-creator/scripts/run_loop.py:216-218`). That turns its test set into a selection signal. This spec forbids that pattern.

## 5. Writable roots and protected paths

### 5.1 Editable files per target kind

| Target kind | Editable files |
|---|---|
| Skill `<name>` | the body of `skills/<name>.md`, the `description` value in its front matter, and `skills/<name>/references/*.md` |
| Agent prompt `<name>` (only after the leader approves it, section 11; not in phases 0 to 5) | the body of `harness/agents/<name>.md` below the front matter |

Front-matter keys other than `description` are fixed (`name`, `origin`, `vetting`, `vetted`, `license`, `upstream`, `upstream-commit`, `argument-hint`). Scripts, assets and non-Markdown files inside a skill folder are fixed.

### 5.2 Protected paths

A candidate that touches a protected path is rejected before any slot run.

| Protected | Reason |
|---|---|
| `evals/**`, including `groups.json` | eval items and fixtures |
| `skills/skill-creator/**` and `skills/skill-creator.md` | runners and the grader |
| `skills/validate_skills.py`, `tools/validate_packs.py` | validators |
| `skills/ci-enforcement/**`, `.github/**` (repository root) | CI and the prose gate |
| `harness/scripts/**`, `harness/profiles/**`, `harness/HARNESS.md`, `harness/critical.toml` | hooks, tiers and budgets |
| `install/**`, `tools/**` | installers, generators and this tool |
| `AGENTS.md`, `CLAUDE.md`, `.claude/**` and other generated integration folders | core rules and generated output |
| `skills/communication-tone.md`, `skills/prose-and-wording.md`, `skills/no-ai-trailer.md`, `skills/build-discipline.md` | fixed constraints the target runs under |
| Any file with `origin: third-party` in its front matter | vetted content follows the MIT verbatim-import rule of `workflows/third-party-vetting.md`, so tuning edits would break its record |
| `packs/**` | opt-in packs with their own vetting records |

A skill whose own file is protected cannot be a target. The tool checks this at `estimate`.

### 5.3 Pre-checks on every candidate

The tool runs these checks in the worktree before any slot run.

1. The changed paths, computed by the tool from file contents, are inside the editable files of section 5.1.
2. `python3 -B skills/validate_skills.py skills/<name>.md` exits 0.
3. `python3 -B skills/ci-enforcement/check.py prose` reports 0 gate findings on the changed files.
4. The size budget of section 3.9 holds.

A failed check records the candidate with verdict `discarded` and class `form-violation`. It costs no target process.

## 6. Loop

### 6.1 Commands

The tool is a standard-library Python package `tools/skill_tune/` with one entry point and these subcommands. The names are ours.

| Subcommand | Effect |
|---|---|
| `estimate --skill S` | Builds the split, checks minimum sizes and protected status, and prints the planned slot runs, grader calls and Meta spawns per round and for the run. Writes nothing but a draft split file. |
| `start --skill S --budget ...` | Creates the run folder and the worktree, freezes the split, and runs the champion on `tune`. |
| `brief --run R` | Prepares the scratch folder for the next candidate and prints the path for the lead's Meta spawn. |
| `ingest --run R --scratch P` | Reads `edit/`, computes the candidate, runs the pre-checks and the tuning evaluation, writes the card, and chooses the next parent. |
| `continue --run R` | Re-runs missing slots after an interruption. Recorded slots are skipped. |
| `halt --run R` | Stops processes that the tool started, by their recorded process ids, and sets state `paused`. |
| `gate --run R` | Fixes the nominee, runs the held-out slots, and decides. |
| `status --run R` | Prints state, scores, budget used and the next step. |
| `bundle --run R` | Writes the promotion folder (section 6.4). |

### 6.2 Round

1. The lead reads the tag and sets `--max-parallel` and the candidate count.
2. For each candidate, the lead runs `brief`, spawns `skill-tuner` on the worker tier with the scratch path, waits for it, and runs `ingest`.
3. `ingest` evaluates the candidate on `tune` against its parent and writes the card.
4. The next parent is the best tuning-score candidate so far, with the tie rule of section 4.2.
5. The lead reports the round per `communication-tone`: candidates, score change and budget used.

### 6.3 State and isolation

State lives in the git-ignored folder `prompt-orchestrator/ignore/skill-tune/` (`/ignore/` is in `prompt-orchestrator/.gitignore`).

```text
ignore/skill-tune/<skill>/
  exposure.json
  holdout-uses.json
  runs/<run-id>/
    run.json
    split.json
    ledger.jsonl
    cards.jsonl
    candidates/<candidate-id>/   (editable files of that candidate)
    scratch/<candidate-id>/      (Meta scratch folder)
    worktree/                    (git worktree at the base commit)
    bundle/
```

The tool creates `worktree/` with `git worktree add --detach` at the base commit. Candidate files are written there, and `python3 -B tools/generate_integrations.py` runs there to produce the candidate's `.claude/skills/<name>/`. That generator takes no `--help` option. Called with `--help` on 2026-12-13, it regenerated its full output (392 files under `.claude/skills/` and the other integration folders). For that reason the tool runs it only inside the worktree. Whether the generator writes anything outside its working tree is (unverified) and is part of the phase 1 tests.

The shared checkout receives writes only under `ignore/skill-tune/`. `halt` and `bundle` remove nothing outside the run folder. `bundle` removes the worktree through `git worktree remove`.

### 6.4 Promotion

On `gate-pass`, `bundle` writes:

- `bundle/promotion.patch`, a `git diff` from the base commit to the nominee's files;
- `bundle/gate.json`, with both held-out scores, per-unit results, the thresholds and the held-out version;
- `bundle/summary.md`, with the cards, the round history and one held-out transcript excerpt per unit that changed state.

The tool commits nothing and pushes nothing. Promotion into master is a human step. The lead shows the bundle, and on the user's approval applies the patch on a new branch and opens a pull request through the normal CI path. Merging stays with the user, per `HARNESS.md` section 5.

## 7. Safety

- **Hard stops.** These follow `communication-tone.md` section 3. The tool performs no global install, starts no daemon, opens no network connection of its own, and makes no commit, push, branch or pull request. Starting a run and applying a promotion patch each need the user's approval.
- **Credentials.** No credential appears in any file the tool writes. The tool reads no credential file. Target and grader processes use the `claude` CLI's existing login. The tool copies `os.environ` minus `CLAUDECODE` into child processes, as `run_eval.py` already does, and writes no environment values to disk.
- **Worktree only.** Slot runs, generation and pre-checks happen in the run's worktree or in throwaway temporary projects, never in the shared checkout.
- **Meta containment.** The Meta worker sees the scratch folder only and has no `Bash` tool. The tool copies back only files under `edit/` that match the editable list. Other files the worker writes are ignored and logged.
- **Process ownership.** `halt` stops only process ids that the tool recorded as its own.
- **Permissions.** Target processes run with the allowed-tools list from section 2.2, without `--dangerously-skip-permissions`, as `HARNESS.md` section 4 requires.

## 8. Failure modes and controls

| Failure mode | Control |
|---|---|
| Small held-out set gives noisy gate results | Minimum size (3.3); 2-of-3 unit rule (3.6); gain threshold with a floor of 2 units (4.3); the leader confirms thresholds (section 11) |
| Repeated promotion against one held-out set overfits it | Use count per held-out version with a cap of 3 (3.8); exposed items never return to `holdout`; a new version needs new human-written items |
| Held-out leakage into proposals | Held-out data never enters a brief or card (4.4); the run closes after one gate; no selection by held-out score |
| Grader gaming, a skill tuned to the grader's phrasing | The Meta worker never sees the grader prompt; scripted checks replace the grader where possible; the human reads changed-unit transcripts in the bundle before approval |
| Eval or gate tampering | Protected paths (5.2); changes computed by the tool from content; eval digests checked on every `continue` |
| Prompt bloat | Body growth cap and description cap (3.9); ties go to the smaller candidate |
| Context cost of descriptions | A session loads the descriptions of all installed skills. A Python count over the front-matter `description` of `skills/*.md` on 2026-12-13 gave 63 skills and 27,017 characters (method: collapse whitespace in the description value). The description cap keeps one run from adding more than 15 percent of one description. |
| A broadened description steals triggers from neighbour skills | The trigger held-out set keeps at least 2 negatives (3.3). Section 11 asks whether to add a neighbour check. |
| Runner faults counted as skill failures | `runner-error` and `unscored` units drop out of comparisons and are reported (3.5, 3.6) |
| Model drift between champion and nominee runs | Both run on the held-out set in the same gate, with the same model and grader tier (4.3) |

## 9. Acceptance criteria, tests, phases and size

### 9.1 Acceptance criteria (EARS)

1. When the user runs `estimate` for a skill, the tool shall print the tuning and held-out item counts, the planned target processes, grader calls and Meta spawns, and any blocking result.
2. If the held-out set is below the minimum of section 3.3, then the tool shall stop with `holdout-too-small` and run no slot.
3. If the target skill file is protected under section 5.2, then the tool shall stop with `target-protected`.
4. The tool shall assign every item of one group to the same split side.
5. The tool shall assign an item listed in the exposure list to `tune`.
6. When the eval file digests differ from the split file, the tool shall refuse `continue` and `gate` with `evals-changed`.
7. If a candidate changes a path outside its editable files, then the tool shall discard the candidate before any slot run.
8. If a candidate fails `validate_skills.py`, the prose gate or the size budget, then the tool shall discard it before any slot run.
9. The tool shall count a unit as met only when it holds in at least 2 of 3 runs.
10. The tool shall write the nominee id to the ledger before the first held-out slot run starts.
11. The tool shall pass the gate only when the conditions of section 4.3 all hold.
12. The tool shall exclude held-out results from every brief and every experience card.
13. When a held-out version has 3 recorded gate runs, the tool shall refuse a new gate on that version with `holdout-spent`.
14. While the lead's power mode is Critical, the lead shall start no round.
15. The tool shall run no more processes at once than `--max-parallel`.
16. When `continue` runs after an interruption, the tool shall run only the slots missing from the ledger.
17. When `halt` runs, the tool shall stop only the process ids that it recorded.
18. The tool shall write files only under `ignore/skill-tune/` and inside its worktree and temporary projects.
19. When the gate passes, the tool shall write the bundle and shall make no commit, push or merge.

### 9.2 Test plan

**Unit tests.** These use the standard library `unittest`, with deterministic fixtures under `tools/skill_tune/tests/fixtures/`, and make no model call.

- Split: grouping by shared fixture files, `groups.json` grouping, stratification by `should_trigger`, the one-third share, determinism for a fixed salt, the exposure override, and digest mismatch detection.
- Candidate id: stable across file order, changes with one byte, identical for identical content.
- Path check: editable paths, protected paths, front-matter keys other than `description`, and files from a `third-party` origin.
- Scoring: 2-of-3 rule, `runner-error` retry, `unscored` drop-out.
- Gate: gain threshold at the boundary, hard-regression rule, nominee fixed before held-out, refusal when the candidate is not the nominee, and the held-out use cap.
- Ledger: append-only writes, resume after a truncated last line, and skipping of recorded slots.
- Generator isolation: run `generate_integrations.py` in a temporary worktree and assert that the shared checkout's `git status` is unchanged.

**Dry run.** One real run on one skill. The proposed skill is `clean-code` (6 cases, 24 expectations, 18 queries), limited to 1 round with 1 candidate. The expected cost from section 2.4 is about 144 target processes, 36 grader calls and 1 Meta spawn. The dry run passes when the run reaches `gated` or `no-nominee` with a complete ledger, and the shared checkout shows no change outside `ignore/`.

### 9.3 Phases and size

| Phase | Content | New or changed files | Model runs |
|---|---|---|---|
| 0 | Leader answers section 11. A human writes `evals/clean-code/groups.json` if paraphrase groups exist. | 0 to 1 | 0 |
| 1 | Deterministic core: split, ids, ledger, path check, scoring, gate, unit tests | about 6 modules and 6 test files, plus fixtures | 0 |
| 2 | Runners: behaviour runner, adapter over `run_eval.py --isolated`, grader call, worktree and generator handling | about 3 modules and 2 test files | about 10 smoke runs on one case and one query |
| 3 | Meta side: `harness/agents/skill-tuner.md`, brief builder, ingest, the `continue`, `halt`, `status` and `bundle` subcommands | about 3 modules and 1 agent file | 0 |
| 4 | Dry run on `clean-code` (9.2) | 0 | about 144 target processes, 36 grader calls, 1 Meta spawn |
| 5 | Docs: `workflows/skill-tuning.md`, a section in `evals/README.md`, and one line in the `HARNESS.md` agent table | 3 | 0 |

The total is about 21 to 22 new files and 2 changed files. The run counts are estimates from section 2.4 (unverified until phase 4).

## 10. Repository facts this spec relies on

Verified by reading the repository on 2026-12-13 at `ea37178` plus the vet commit on `cloud/vet-gear`:

- `evals/README.md`: trigger runs through `run_eval.py --isolated`, the 3-runs practice, and the gap definition "an expectation met in fewer than 2 of 3 runs".
- `harness/HARNESS.md`: tiers (section 1), power modes (section 2), delegation, headless `claude -p` and the fan-out cap (section 4), the release rule and merge as a hard stop (section 5), and the report before more than 4 spawns (section 7).
- `harness/profiles/claude-max.toml`: fan-out surplus 6, normal 4, conserve 2, critical 0.
- `skills/skill-creator/scripts/run_eval.py`: options `--eval-set`, `--skill-path`, `--description`, `--runs-per-query`, `--num-workers`, `--isolated`, `--min-available-mb` and `--model`.
- `skills/skill-creator/scripts/run_loop.py`: a seeded trigger split, an improver that sees training results only (lines 194-204), and best-iteration selection by test score (lines 216-218).
- `skills/skill-creator/references/schemas.md`: the `evals.json` schema.
- `skills/skill-creator.md`: `origin: third-party`, so it is protected.
- `skills/validate_skills.py` and `skills/ci-enforcement/check.py`, as run in `.github/workflows/prompt-orchestrator-ci.yml`.
- Eval sizes on 2026-12-13: 9 skills with `evals.json` (1 to 12 cases) and 8 with `trigger.json` (9 to 20 queries).

## 11. Open questions

QUESTION FOR THE LEADER: Are the gate thresholds right: a gain of at least `max(2, ceil(10 percent of scored held-out units))` and no unit dropping from 3 of 3 to 1 of 3 or worse? Recommended answer: yes for phase 4. Re-check them after 3 real gates by running the champion against itself on the held-out set and counting how many units move by chance.

QUESTION FOR THE LEADER: Which tier grades behaviour runs? The 2026-11-07 results in `evals/README.md` used an Opus call. Recommended answer: the lead tier (Opus 5.5) for held-out gates and the worker tier for tuning runs, recorded in the run file. Champion and nominee always share one grader tier.

QUESTION FOR THE LEADER: Are agent prompts under `harness/agents/` in scope for version 1? Recommended answer: no. Version 1 tunes skills only, because no agent prompt has evals today.

QUESTION FOR THE LEADER: Should a run also check neighbour skills' trigger sets for stolen triggers after a description change? Recommended answer: yes, as an optional step that the user names at `estimate`, limited to 2 neighbour skills, and run only on `gate-pass`.

QUESTION FOR THE LEADER: Where do the exposure list and held-out use count live? Recommended answer: in the git-ignored `ignore/skill-tune/<skill>/` for version 1. Losing that folder voids the exposure guarantee, so `estimate` warns when the folder is missing for a skill whose evals predate it.

QUESTION FOR THE LEADER: Who writes new held-out items when a version is spent or below minimum? Recommended answer: a human, or the lead with the user's review, in a normal pull request that touches only `evals/`. The tuning tool never writes eval items.

QUESTION FOR THE LEADER: Which skill pilots phase 4? Recommended answer: `clean-code`, because it has 6 cases and 18 queries and already scored 18 of 18 on trigger runs in November. A gain on it would show up mostly in behaviour units.

## 12. Leader decisions (2026-12-13)

The leader answered the open questions of section 11 and approved the build. These answers replace the recommendations where they differ.

1. Gate thresholds: accepted as written in section 4.3. Re-check them after 3 real gates with the champion-against-itself run.
2. Grader tier: Opus 5.5 grades held-out gates and Sonnet 5.5 grades tuning runs. The run file records both. Champion and nominee share one tier inside a gate.
3. Scope: skills and agent prompts. Agent prompts become a target only after two prerequisites. First, a best-practice basis for agent-prompt design, taken from web sources on agent-harness philosophy and vetted through workflows/third-party-vetting.md before use. Second, eval items for each agent prompt, written by a human or by the lead with the leader's review. Build skills first. Keep the editable-file table of section 5.1 data-driven, so an agent-prompt kind is later one table row plus its eval wiring. Write no agent-prompt code now.
4. Neighbour check: an optional step that the user names at `estimate`, limited to 2 neighbour skills, run only after a gate pass.
5. State: the git-ignored folder `ignore/skill-tune/`.
6. New held-out items: written by a human, or by the lead with the leader's review, through a normal pull request that touches only `evals/`.
7. Pilot skill for the dry run: `clean-code`.

Build scope of the first job: phases 1, 2, 3 and 5 of section 9.3. Phase 2 ends at unit-tested runner code against a fake runner. No `claude` process starts in this job. The smoke runs of phase 2 and the dry run of phase 4 run later on the leader's machine under the leader's approval.

Section 10 mentions the vet commit on a branch named after the vetted project. Ignore that mention. Do not fetch that branch.
