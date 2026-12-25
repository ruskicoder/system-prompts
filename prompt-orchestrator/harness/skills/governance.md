---
name: governance
description: Rules behind the harness governance hooks (blast radius, decision table, intent contract, context rotation, takeover, AFK, grants). Use when a hook message starts with 'harness', when rotating or taking over a session, or when the user types a harness phrase.
---

# Skill: Governance gates (Claude Code)

Hooks enforce these rules. For a rotating session, the rotation steps replace core section O of the
orchestrator, and the blast radius gate adds to core Stage 1.5. Gate messages carry the full
`harnessctl.py` command and the session id.

## Blast radius

The gate scores a tool call on reversibility, reach, outward effect, data loss and scope. T2 runs and
lands in the decision log. T3 asks the user, and a subagent returns a T3 action to the lead as an open
issue. Do not work around a refusal.

## Decisions

The gate logs T2 actions. For a choice that no tool call shows, run `harnessctl.py decide` with the
choice and the undo step. When the stop hook hands you the table, copy the table verbatim into the reply.

## Intent

In a session with a role, restate the task and record the restatement with `harnessctl.py intent propose`
before the first change. The user's own reply confirms the contract. Silence, a yes from another chat
and your own reading do not count. After a rejection, or with an empty, wide or widened scope, wait for
the user's yes.

## Rotation

The gate warns at 55 and 60 percent of the window. At 65 percent the gate allows the handover steps. Run
the four steps without asking.

1. Run `harnessctl.py rotate snapshot`.
2. Fill `charter.md` and the handover file.
3. Run `harnessctl.py rotate check`.
4. Start the successor with the line `harness takeover: <lineage>` as the whole prompt.

For the start, use `initiation` `user_asked` first. When a message or an automated event started the
turn, the app refuses `user_asked`. Then propose with `own_initiative` and the same values, and put the
takeover line in the reply so the user can paste the line instead of clicking the card.

In upper mode (`harness rotate: upper`) the warnings move to 65 and 70 percent and the block to 75. The
block stays at or below 75 percent. End a checked claim with `Verified by <evidence>.` and an unchecked
claim with `Carried from <source>.`

## Takeover

Read the handover and the Read first paths, run the Verify first steps, write the receipt, then run
`harnessctl.py rotate verify`. Change nothing before the pass.

## AFK

While `harness afk:` is on, keep working and park questions with `harnessctl.py park`. After AFK ends,
show the table, then the parked items one at a time.

## Focus

The `[harness focus: ...]` block names the open work. Answer the message first, then continue the work,
unless the user changes or stops the work. Keep the plan or task list current, because the block and
the handover are built from the list.

## Phrases

The user types these phrases. Do not type a phrase on the user's behalf. The gate refuses a grant, AFK,
rotate or intent phrase in the text you send to another session, message, timer or agent.

| Phrase | Effect |
|---|---|
| `harness role: <name>` | opts the session into rotation, contract and drift checks |
| `harness takeover: <lineage>` | claims a handover in a fresh session |
| `harness rotate: now`, `defer`, `off`, `upper`, `normal` | forces, delays, relaxes or widens rotation |
| `harness afk: on`, `until HH:MM`, `<N>h`, `off` | starts or ends AFK |
| `harness grant: <classes> until <time>` | allows T3 classes (`push`, `merge`, `deploy`, `release`, `message`, `delete`, `remote-exec`, `spend`) |
| `harness intent: off` | stops the contract checks for this work |
