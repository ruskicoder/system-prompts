---
name: clean-room-review
description: Optional independent review of a merge request or commit range by a fresh
  reviewer that holds no builder context. The brief names the exact head, the checks
  and the rules files. The reviewer returns CLEAN, FINDINGS or UNSURE for that head,
  and a new push voids the verdict. Use when the user asks for an independent, clean-room
  or fresh-context review before a merge, or sets a review step in the repository
  config.
argument-hint: '[PR number or base..head] [generic|rewrite]'
---

<!-- Generated from skills/clean-room-review.md by tools/generate_integrations.py. Edit the source file, not this one. -->

# Skill: Clean-Room Review

## Purpose
The builder and the checker both miss changes that keep the wording and break the meaning. The reviewer holds no builder context and reads the change against the original, then reports what differs. The review is optional and starts only on request or by repository config.

## Roles
- The lead (the orchestrator) writes the brief, starts the reviewer, reads the verdict and merges only on CLEAN.
- The reviewer reads the brief, the repository and the rules files. The reviewer has no other context and runs read-only commands.
- The owner decides the UNSURE cases.

## Config
The reviewer has no default runner. The user sets the runner for the project and the person in `.harness.toml` (the nearest file from the working directory) or in the user `harness.toml`.

    [review]
    runner  = "local-session"
    model   = "sonnet"
    account = "khang"
    rules   = ["docs/rules.md"]
    ledger  = "ignore/sessions/reviews"
    profile = "generic"

- `runner` is free text such as `local-session`, `cloud`, `headless-cli` or `subagent`. The lead starts the reviewer by that route. When the runner is unset, the lead asks the user once.
- `rules` lists rules files that bind the review beyond the checks below. The brief names the rules files and the reviewer reads the rules files.
- `ledger` is the folder where the lead saves the report. Cloud reviewers return the report as text.
- `profile` is `generic` or `rewrite`.

## Checks
The profile `generic` runs checks 1 to 6. The profile `rewrite` runs the generic checks and the rewrite checks.

Generic checks
1. The head in the brief equals the head in the repository, and the reviewer states the head in the report.
2. The reviewer compares the exact change with the original on the base, diff by diff.
3. The claims in the merge request body match the diff.
4. The text follows the prose and wording rules. The reviewer runs the repository checker when the repository has one (`check.py prose --added-only`) and reads the added lines otherwise.
5. The rules files named in the brief hold for the change.
6. The tests and CI results the body cites belong to the reviewed head.

Rewrite checks
1. Numbers, negations, scope words, conditions, reasons, commands, paths, identifiers and requirement ids stay unchanged.
2. The change deletes no decision, date, answerer or procedure step. The history keeps a replaced decision with the date of the replacement and the answerer.
3. Waiver markers sit only on lines that state a rule.
4. The explanations the body says were deleted match the diff.

## Flow
1. The lead runs `harnessctl.py review brief --repo DIR --pr N --orchestrator ID`. The tool resolves the head, reads the config and writes the brief. GitHub remotes use `gh`. Other hosts such as Forgejo use `git ls-remote` on `refs/pull/N/head` and the remote default branch as the base, and `--remote NAME` and `--base REF` override both. The id is the live orchestrator session id, which the lead reads from the metadata of the lead session.
2. The lead starts one fresh reviewer by the configured runner and passes the brief. The fresh session or the headless run holds no builder context by construction.
3. The reviewer returns the report with the lines `Verdict`, `Reviewed head` and `Reviewed base`, then the findings.
4. The lead saves the report in the ledger file named with the date, the repository and the merge request number.
5. Before the merge, the lead runs `harnessctl.py review verify --report FILE --repo DIR --pr N`. The command exits 0 only for a CLEAN verdict on the current head.
6. FINDINGS go to the builder. After the fix and a new push, the lead starts a new fresh reviewer, because the first reviewer ends after the report.
7. UNSURE goes to the lead and then to the owner. The owner decides, and the lead records the answer in the ledger.

## Guards
- The reviewer edits no file and starts no session.
- The lead merges only on CLEAN for the current head, and discards a verdict after a push.
- The brief carries no explanation of the change from the builder.
- The lead starts a review only on request or by config, because a review costs one session.

## Related
- `skills/review-pull-request.md` for the review that posts on the host.
- `skills/ci-enforcement.md` for the prose gate the review reuses.
