---
name: property-check
description: >
  Turn logic-heavy code into properties a program can check, then check them with a
  dependency-free explicit-state model checker that runs the project's own pure functions.
  Covers the six kinds of property (state, transitions, preconditions, postconditions,
  invariants and liveness), a red-first rule that makes each check fail once on a seeded
  defect, a hand-kept ledger in verify/ledger.tsv, and what exhaustive, bounded and sampled
  results mean. Use when the user asks to verify, model-check or prove the rules of a money
  path, a permission check, a state machine, a workflow, a parser or a protocol, or asks for
  invariants or liveness checks on such code. Runs only on the user's request.
origin: third-party
vetting: passed
vetted: '2026-11-28'
license: MIT
upstream: https://github.com/DeadInternetStudios/100x-engineer-skill/blob/007fe8e2c6ff607ece8f232a4ec8cd907c68d180/skills/100x/references/properties.md
upstream-commit: 007fe8e2c6ff607ece8f232a4ec8cd907c68d180
upstream-type: document
---

# Property check

The procedure and the checker come from the MIT project DeadInternetStudios/100x-engineer-skill.
The pack's `NOTICE` lists the changes. The pack import wrote `SKILL.md` new.

## When to use

| Use | Skip |
|---|---|
| The user asks for property checks, model checking or a proof of a rule | The user has not asked. Name the procedure in one line and continue the task |
| Code with state and rules (money, permissions, state machines, parsers, protocols) | Layout, copy and glue code |
| A model small enough to enumerate (a few thousand to a few hundred thousand states) | A property that must hold at every size. The tool ladder in `references/properties.md` names provers for that case |

## Files

| File | Role |
|---|---|
| `references/properties.md` | The procedure (six properties, tool ladder, red-first rule, blocks and seams, result levels, ledger upkeep) |
| `scripts/property-checker.mjs` | The checker template. Plain Node, no dependencies, no network. The pack import tested the template on Node 22 |
| `LICENSE` | MIT text of the upstream project |

In the reference, the checker is named `assets/property-checker.mjs`. In this pack, the checker sits at
`scripts/property-checker.mjs`. The reference also names `assets/money-checks.test.mjs` as a
property-test example. The pack does not ship that file.

## Run the checker

1. Read `references/properties.md` before the first check.
2. Copy the template into the project.

   ```bash
   cp "<skill folder>/scripts/property-checker.mjs" verify/check.mjs
   ```

3. Replace the implementation block with imports of the project's own pure functions. Replace the
   model block with the six properties. Keep the engine below the `ENGINE` line unchanged.
4. Run the check.

   ```bash
   node verify/check.mjs
   ```

   For JSON output, add `--json`. To raise the search limits, set `MAX_STATES` and `MAX_DEPTH`.

   ```bash
   MAX_STATES=500000 MAX_DEPTH=40 node verify/check.mjs --json
   ```

5. In a throwaway copy of the code, seed one defect per property and run the check there. Save the
   output to `verify/red/<id>.txt`. Without a `FAIL` line in that file, the property does not count.
6. Record one row per property in `verify/ledger.tsv`, as the note in the reference describes.

The template ships with a sample order model. To see the output format, run the template unchanged.

```bash
node "<skill folder>/scripts/property-checker.mjs"
```

On a violation, the checker prints a `FAIL` line with the shortest list of steps and exits with code 1.

## Report the result

- Name the level of each property (`exhaustive`, `bounded` or `sampled`).
- Use the word verified only for an exhaustive pass, and only for the model and its bounds.
- List the assumptions the model leaves out.
- Give the one command that reruns the check.

## Safety

Each `command` in a ledger row is a shell command. Before you run a command from the ledger of a
project you did not write, read the ledger.
