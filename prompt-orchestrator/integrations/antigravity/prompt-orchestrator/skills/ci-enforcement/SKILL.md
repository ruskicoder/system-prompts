---
name: ci-enforcement
description: 'Turn the repository''s written rules into checks a pull request cannot
  skip. One rule registry (rules.yaml) lists every enforceable rule with its source
  skill, checker, scope and gate or advisory status. A standard-library checker gates
  prose (em dash, en dash separator, banned openers and phrases), AI attribution in
  commits and PR text, commit identities, model ids, and UI (axe-core, 24 px targets,
  reflow at 320 px and 400 percent zoom). Ships a pull_request workflow template,
  CODEOWNERS and branch protection templates, and a Claude Code guard that refuses
  admin merges, skipped hooks, force pushes to protected branches and branch protection
  changes. On demand only: enforces nothing until the user picks the rules. Use when
  the user asks to add or change CI checks, a rule, branch protection or required
  checks, or asks which rules are enforced and how.'
argument-hint: '[rules | prose | attribution | commits | models | ui | secrets | unicode
  | install <repo>]'
---

<!-- Generated from skills/ci-enforcement.md by tools/generate_integrations.py. Edit the source file, not this one. -->

# CI enforcement

Skills state rules; this skill makes the enforceable ones fail a pull request. The companion
folder `ci-enforcement/` holds the registry, the checker, the guard, templates and tests.

## Rule registry

`rules.yaml` is the single list of enforceable rules. Each entry has:

| Field | Meaning |
|---|---|
| `id` | Stable rule id, for example `prose.em-dash` |
| `rule` | The rule in one sentence |
| `source` | The skill or overlay that states it |
| `checker` | `check.py <id>`, `guard.py <id>`, or `none` |
| `scope` | `prose`, `commits`, `ui`, `config` or `code` |
| `enforcement` | `gate` fails the check; `advisory` is reported only |
| `runs` | `ci`, `local` or `manual` |
| `layer` | `guidance` (prose only), `pre-action` (PreToolUse hook), `post-action` (Stop hook) or `merge` (CI) |

The contract, tested by `tests/test_check.py` and by `check.py rules` in CI:

- A gate rule without a checker fails.
- A checker in `check.py` or `guard.py` without a rule fails.
- A rule naming a checker that does not exist fails.
- The layer must match the checker: `check.py` rules are `merge`, `guard.py` rules are
  `pre-action` or `post-action`, rules without a checker are `guidance`.

A rule only a person or a model can judge (logic, tone, review) carries `checker: none` and
`enforcement: advisory`.

## Checker

`check.py` uses the Python standard library and the sibling skills' scanners:
`no-ai-trailer/scripts/ai_trailer.py`, `human/scripts/banned_phrase_scan.py` and
`concision-and-logic/scripts/draft_scan.py`.

| Subcommand | Gates | Advisory |
|---|---|---|
| `rules` | registry contract | |
| `prose` | em dash, spaced en dash, banned opener, hard banned phrase | soft phrases, `draft_scan.py` tells, the Addendum A shapes (`prose.inline-list-colon`, `prose.quantifier`, `prose.back-reference`, `prose.sequence-word`, `prose.x-not-y`, `prose.spaced-dash`) |
| `text` | The same rules as `--added-only`, on raw text: a commit message, a PR title and body, a reply | |
| `sweep` | | Worklist of findings per file for a system-wide pass |
| `protection` | | Required checks and `enforce_admins` of the default branch |
| `attribution` | AI attribution in commit messages, PR title and body | |
| `commits` | author or committer not on the identity allowlist | |
| `models` | model id not in `allowed-models.txt`; harness agent naming a model or an unknown tier | |
| `secrets` | cloud keys, tokens, API keys and PEM private keys in changed files, generated agent folders and fixtures included (lockfiles, `node_modules` and a match containing `EXAMPLE` are skipped) | |
| `unicode` | invisible format characters (Unicode Cf: zero-width, bidirectional controls) in changed agent rule files (`AGENTS.md`, `CLAUDE.md`, `SKILL.md`, `.cursorrules`, `.mdc` and tool folders) | |
| `ui` | axe-core WCAG 2.2 A and AA, targets under 24 CSS px without spacing (WCAG 2.5.8), horizontal scroll at 320 CSS px | |

Exit codes: 0 no gate finding, 1 gate finding, 2 usage error or missing tool. A missing tool
fails the job; it never passes silently.

`prose` reads only files the pull request changed (`git diff base...head`), only prose files
(`.md`, `.mdx`, `.markdown`, `.txt`, `.rst`). Exempt: code files, code fences and spans, block
quotes, HTML comments, a table cell holding only a dash, generated integration folders, test
fixtures, skill folders of opt-in packs (`packs/<pack-id>/skills/`), files marked `origin: third-party` (vendored text stays as written), and files that
state in their first lines that they are generated (checked at their source instead).

`ui` runs `ui_probe.cjs` (Playwright and axe-core) at each project width, at 320 by 256 CSS px with
device scale 4 (1280 by 1024 at 400 percent zoom), and in each colour scheme from the config
(`templates/ui-config.example.json`). The probe only measures; `check.py` judges, so the rules are
unit-tested without a browser.

```bash
python3 -B skills/ci-enforcement/check.py rules
```

```bash
python3 -B skills/ci-enforcement/check.py prose --repo . --base origin/master --head HEAD
```

```bash
python3 -B skills/ci-enforcement/check.py models --root .
```

## Guard rails

| Piece | File | What it holds |
|---|---|---|
| Workflow | `templates/ci-enforcement.yml` | `pull_request` trigger (never `pull_request_target`), `contents: read`, no secrets, actions pinned by commit SHA, checker and allowlists read from the base commit |
| Owners | `templates/CODEOWNERS` | `.github/`, the checker and the registry need the owner's review |
| Protection | `templates/branch-protection.json` | required check `ci-enforcement-gate`, `enforce_admins: true`, code owner review, no force push or deletion |
| Identities | `templates/identities.txt` | author and committer allowlist for `check.py commits` |
| Local guard | `guard.py` | Claude Code PreToolUse hook; refuses `gh pr merge --admin`, `--no-verify` and hook overrides, force pushes to or deletion of `main`, `master`, `release/*`, and `gh api` or `curl` writes to branch protection or rulesets. On Write, Edit and MultiEdit it warns about text that breaks prose-and-wording, and refuses only in block mode (see Prose enforcement layers) |

Register the guard by merging `templates/claude-settings-hook.json` into `~/.claude/settings.json`. The
template holds two matchers, one for Bash and one for Write, Edit and MultiEdit.

A repository that runs the hooks in a shared or cloud environment commits
`templates/claude-settings-hook.repo.json` as `.claude/settings.json` and vendors the scripts with
`harnessctl.py ci-install`, which copies `guard.py`, `check.py`, `rewrite.py`, `merge_gate.py` and the
scanners to `.harness/ci/`. The repository template names `${CLAUDE_PROJECT_DIR}/.harness/ci/ci-enforcement/guard.py`
and has no existence test. A missing script makes `python3` exit with code 2, so the hook refuses the call
instead of passing the call silently. The user-level template keeps the existence test on purpose, because a
machine without the skill must still edit. Whether a cloud session loads the committed settings is
unverified.

## Prose enforcement layers

The local wording rules warn by default. `guard.prose-edit`, `guard.prose-message` and
`guard.prose-bash-write` return a note with up to three violations, and the action goes ahead. To turn
refusal back on, set `[prose] guard = "block"` in the user's `harness.toml`, or in a repo `.harness.toml`
for that repository. The CI merge gate and the other guard rules (force push, `--no-verify`, admin merge,
protection changes and AI attribution) refuse as before. Where the table below says a layer refuses
wording, the local layers do so in block mode.

CI sees a pull request after the fact. The layers below refuse wording violations where the violations
start. The layers scan text with one checker. The Addendum A shapes block only the text a change adds,
because older files would fail the pull requests that touch the files.

| Layer | Hook or script | Refuses |
|---|---|---|
| Edit | `guard.py` rule `guard.prose-edit`, PreToolUse on Write, Edit, MultiEdit | An edit that adds a finding to a prose file, a code comment or a locale or template string |
| Message | `guard.py` rule `guard.prose-message`, PreToolUse on Bash | Commit, tag, PR, issue or release text sent through `git`, `gh`, `fj`, `tea` or `glab` |
| Bash write | `guard.py` rule `guard.prose-bash-write`, Pre and PostToolUse on Bash | A command that leaves a finding in a file (`sed -i`, `cat >`, a script) |
| Reply | `guard.py` rule `guard.prose-display`, MessageDisplay | Nothing is refused. A reply with a finding is shown as a validated model rewrite (see Reply display) |
| Git | `pre-commit` and `commit-msg` from `ci-install` | A commit whose added lines or message carry a finding, from any agent CLI or a person |
| Merge | `merge_gate.py`, run by the orchestrator before a merge | A merge when the PR title, body or added diff lines carry a finding |
| Server | `prose --added-only` and `text --event` in the CI gate job | A pull request whose added text or title and body carry a finding |
| Judge | Prompt hook in `templates/claude-settings-hook.json` | Aphorisms, antithesis, unverified claims and fabricated precision in an edit, read by a model (see Judge) |

The edit layer rebuilds the file as the edit leaves the file, then compares the findings with the current
file. A finding present only after the edit blocks the call with exit 2 and a message naming the line, the
rule and the text. Lines that were already wrong stay as written, and a changed line must be clean.

| Files | Rules checked |
|---|---|
| `.md`, `.mdx`, `.markdown`, `.txt`, `.rst` | Everything in `check.EDIT_GATES`: em dash, spaced en dash, banned opener, hard banned phrase, aphorism shapes, exemption markers and Addendum A1, A2, A4, A6 (sentence openers "A" and "An"), A7, A8 |
| Code files (`.py`, `.js`, `.ts`, `.sh`, `.yml` and similar) | Em dash, spaced en dash and banned opener on comment lines |
| Locale files and UI templates (`.json`, `.yml` under `locales`, `i18n`, `messages`, `strings`; `.tsx`, `.vue`, `.html`) | The strings and text nodes, read by `ui_strings.py`, with the same rules as prose |
| TOML and Rust under the same folders, or under the folders named by `ui_paths` in `.harness.toml` | TOML values through `tomllib` and single-line Rust string literals (`{name}` placeholders read as one word), with the same rules as prose |
| Fixtures, vendored pack text, `node_modules`, generated files and `origin: third-party` files | Skipped |

Text that must stay verbatim goes in a block quote or an inline code span, which the checker masks.
Only `prose.quantifier` takes a waiver: a line that states a universal rule carries the token
`prose-allow`. Dashes, openers and phrases take no waiver. An edit that adds a `Generated from` header or
`origin: third-party` to a file that lacked the marker is refused (`prose.exemption-marker`), because the
marker skips the prose checks and the leader decides exemptions. A crash inside the checker prints a
warning and allows the call (exit 1), so a broken checker shows up and editing continues.

The Bash write layer skips commands that rewrite the working tree from history (`git checkout`, `merge`,
`pull`, `rebase`, `reset`, `stash`) and read-only commands, so text from other people does not block the
agent. The layer compares the files the command changed with the files before the command.

### Check commands

| Command | Use |
|---|---|
| `check.py prose --added-only --base B --head H` | Gate the text added since the merge base, in prose, comments and UI strings |
| `check.py text FILE` or `text -` | Scan raw text as prose: a commit message, a PR body, a reply |
| `check.py text --event EVENT.json` | Scan the pull request title and body of a GitHub event |
| `check.py sweep --repo .` | Worklist of edit-gate findings per tracked file, for a system-wide prose pass |
| `check.py protection OWNER/NAME` | Read-only audit of required checks and `enforce_admins` through `gh api` (GET) |
| `merge_gate.py --title-file T --body-file B --diff-file D` | Merge routine gate; the caller fetches the files with its own forge tool |

### Reply display

No Claude Code hook can reject a reply before the reply is shown (verified against a summary of the hooks
reference, unverified against the page itself). A Stop hook that blocks makes the model answer again, which
costs tokens and repeats the message on screen. The MessageDisplay hook avoids that. The hook fires once per
message with the full text (`delta`), and the stdout field `displayContent` replaces the shown text. The
transcript and the main model keep the original, so no turn repeats and no context grows.

1. The hook checks the text with `check.EDIT_GATES`. A clean reply passes with no model call.
2. The hook splits the reply into paragraphs and keeps code fences whole. Paragraphs with findings go to a
   small model through `claude -p`, in parallel, with the findings listed, using the signed-in login. Clean
   paragraphs and code fences stay as written.
3. `rewrite.py` validates the result. Code spans, URLs, numbers and paths stay. The markdown structure and the
   length stay. The content words change under a bound, and no gate finding is left. The hook tries twice.
4. A paragraph rewrite that passes is shown. A failed rewrite leaves the original paragraph on screen, and the
   outcome is logged to `display.log` in the guard state folder.

The nested `claude -p` call sets `CLAUDE_PROSE_REWRITE=1` and loads no settings, so the guard skips itself
there. A paragraph rewrite takes about 5 seconds with `--effort low`, and the hook has a 60 second timeout.

### Judge

Rules that need meaning have prompt hooks in `templates/claude-settings-hook.json` (prompt in
`templates/prose-judge-prompts.md`). A small model reads the added text before an edit and returns `ok: false` only for a confident finding of an aphorism, a two-beat
antithesis, a claim reported as verified with no evidence, or a figure with no evidence. The pattern
detectors `prose.aphorism` and `prose.precision` cover the shapes the detectors can see. The judge costs
tokens and time on a prose edit and on a reply, and the verdict varies between runs, so treat a judge block
as a prompt to fix the evidence or the wording.

## The limit with an admin identity

The agent commits and pushes as `ruskicoder`, which is a repository admin. Stated plainly:

- An admin can lift branch protection, remove a required check, or merge past a red check in the
  web interface. The remote gate is advisory against the agent's own account.
- GitHub does not let an author approve their own pull request, so a code owner review cannot come
  from the same account. With one account, the merge waits for an admin action.
- What still holds: `enforce_admins: true` stops an accidental push or merge that skips the checks
  until someone deliberately turns it off, and the local guard refuses the agent's attempts to
  merge with `--admin`, skip hooks, force-push a protected branch or change protection.
- A separate bot account with write access, not admin, would make the gate binding for the agent.
- A check judged by a language model reads pull request text, diffs and comments as data and takes
  no instruction from the text. In CI the judge is advisory. At edit time the judge
  blocks, because the leader chose that trade of tokens for coverage.

## Adding a rule

1. Write the rule in its source skill first.
2. Add the checker function to `check.py` (or `guard.py`) and its id to `CHECKERS` (or `GUARDS`).
3. Add the registry entry. Gate only if the check is deterministic.
4. Add a pass fixture and a fail fixture under `tests/`.
5. Run the verification commands below.

## Installing in a repository

Only on the user's command, from inside the repository, with the rules the user picked. No rule
is enforced in CI until the user names it.

```bash
python3 ~/.local/share/prompt-orchestrator/harness/scripts/harnessctl.py ci-install --rules commits.ai-attribution,secrets --dry-run
```

`--rules` is required: `all`, or rule ids and id prefixes from `rules.yaml`, comma separated.
Every gate rule left out is installed as advisory: it reports and never fails a check.
`ci-install` vendors the checker and its scanners into `.harness/ci/` with that registry, applies
the repository's profile on top, then adds the host's job. Nothing is committed or pushed.

`--prose-skip GLOB` (repeatable) lists paths of generated markup, for example `specs/platform/*/mockups/*.html`.
The command writes the globs to `.harness/ci/ci-enforcement/prose-skip.txt`, next to the checker. For a listed path the
checker drops the Addendum A sentence shapes (`prose.spaced-dash`, `prose.x-not-y`, `prose.inline-list-colon`,
`prose.back-reference`, `prose.quantifier`, `prose.opening-article`, `prose.aphorism`). The em dash, en dash separator,
banned openers and phrases, exemption markers, commit and pull request text, attribution, secrets and invisible
characters stay on for listed paths too. The merge gate takes the checker from the base commit, so the skip file counts
only after the commit that installs the file is on the base branch, and a pull request cannot widen the list. The
repository takes a new checker by running `ci-install` again on a branch and merging the refreshed `.harness/ci/` files. The Rust port reads
`prose-skip.txt` from the folder of its executable, or from the path in `CI_ENFORCEMENT_PROSE_SKIP` (the Python checker
honours the same variable).

| Remote | Writes |
|---|---|
| GitHub | `.github/workflows/harness-rules.yml` from `templates/harness-rules.github.yml` |
| GitLab | `.gitlab/harness-rules.yml`, and a `.gitlab-ci.yml` that includes it when none exists; an existing one is left alone with a note |
| Forgejo (`--host-kind forgejo`, or a remote host naming forgejo or codeberg) | `.forgejo/workflows/harness-rules.yml` with the job `ci-enforcement-gate`; `--runner-label` sets the `runs-on` label (default `docker`). The workflow uses no `uses:` step and fetches the base and the pull request head with the job token |
| Other | local `pre-commit` and `commit-msg` hooks in the repository's hooks folder (the main one for a linked worktree), never committed; existing hooks that are not ours stay; nothing when `core.hooksPath` is set, since git would ignore them |

Profile: `own` when the remote owner is the account the agent signs in as (`gh api user`,
`glab api user`); `external` otherwise or when the account cannot be read. `ci_profile` in
`.harness.toml` or `--profile` overrides. In `external` repositories the prose style rules
(em dash, en dash separator, banned openers and phrases) are advisory; AI attribution,
credentials and invisible characters still gate. The installed job runs `rules`, `prose`,
`attribution`, `secrets` and `unicode`; a check the base commit's checker does not have yet is skipped with a warning.

For a harness repository like this one, `templates/ci-enforcement.yml` adds the `commits` and
`models` gates; copy `templates/identities.txt` to `.github/ci-enforcement/identities.txt` and
`templates/CODEOWNERS` to `.github/CODEOWNERS`, then adjust handles. For UI repositories, add a UI
config and set the repository variable `CI_ENFORCEMENT_UI_CONFIG`. Branch protection is a hard stop
for the leader.

## Rust port of the prose checker

The crate in `ci-enforcement/rust/` ports the prose checker for runners without Python. The binary `prose-check` mirrors the `check.py` subcommands `rules`, `prose` and `text`, including the `--added-only` mode of `prose`. The options, the output lines and the exit codes 0, 1 and 2 match. The subcommands `sweep`, `protection`, `attribution`, `commits`, `models`, `secrets`, `unicode` and `ui` stay in `check.py`, and the binary exits with code 2 for those subcommands.

### Install steps

1. Install the stable Rust toolchain with rustup.
2. Build the binary from the repository root:

```bash
cargo build --release --locked --manifest-path skills/ci-enforcement/rust/Cargo.toml
```

3. Copy `skills/ci-enforcement/rust/target/release/prose-check` onto the runner path, or build the binary inside the job.
4. Pass the registry with `--registry`. Without the option the binary reads `rules.yaml` from the folder above the crate.

```bash
prose-check --registry skills/ci-enforcement/rules.yaml prose --added-only --repo . --base origin/master --head HEAD
```

| check.py call | prose-check call |
|---|---|
| `check.py rules` | `prose-check rules` |
| `check.py prose --repo . --base B --head H` | `prose-check prose --repo . --base B --head H` |
| `check.py prose --added-only --base B --head H` | `prose-check prose --added-only --base B --head H` |
| `check.py text FILE`, `text -`, `text --event EVENT.json` | `prose-check text FILE`, `text -`, `text --event EVENT.json` |

### Parity rule

Python stays the source of truth. The Rust binary prints the same finding ids, the same line numbers, the same messages and the same exit code as `check.py` for the same input. The Rust port treats a difference as a defect.

- Changes to `addendum_a.py`, `check.py`, `ui_strings.py`, `rules.yaml` or the scanners in `human/scripts/banned_phrase_scan.py` and `concision-and-logic/scripts/draft_scan.py` land with the matching Rust change in the same pull request.
- The parity test runs `check.py` and `prose-check` on the shared fixtures in `tests/fixtures/parity/` and fails on a difference. New detectors add a fixture line there.
- The workflow `.github/workflows/prose-checker-rust.yml` builds the crate and runs the parity test on pull requests that touch the checker.
- After a change to a phrase list in `banned_phrase_scan.py`, run `python3 -B skills/ci-enforcement/rust/gen_banned_data.py` to refresh `rust/src/banned_data.rs`.

Run the parity test locally:

```bash
cargo test --release --locked --manifest-path skills/ci-enforcement/rust/Cargo.toml
```

## Verification

```bash
python3 -B -m unittest discover -s skills/ci-enforcement/tests -v
```

```bash
python3 -B skills/ci-enforcement/check.py rules
```

The browser test runs when `node`, `playwright` and `axe-core` resolve, and is skipped otherwise.
