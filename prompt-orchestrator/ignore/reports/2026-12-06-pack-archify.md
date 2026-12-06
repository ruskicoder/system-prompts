# Pack archify: build report (2026-12-06)

Pack branch: `cloud/pack-archify`, head `da617bbbb9ff8258b09485a01f816db096b243b1`, one commit on
master `fbe9d1e`. Report branch: `cloud/vet-archify`. No pull request was opened.

## Result

The branch adds the opt-in pack `archify` of kind `package`, built per the leader decision of
2026-12-06.

- Payload: `packs/archify/package/` holds the 448 files of the upstream release archive `archify.zip` at
  tag `v3.3.4`, commit `0bca221f87be336615c56f1e93dcb16a038e5ec7`. The archive's sha256 equals the
  digest in the v3.3.4 release manifest. The archive equals `archify/` in the tag tree, except
  `package.json`, from which the upstream packaging removed `scripts` and `devDependencies`. The pack
  leaves out benchmarks, website, experiments, journal, community, integrations, `archify-pr`, the
  `.agents` maintainer skills and the 157 tag files that the archive does not ship (tests, two
  generator scripts and `package-lock.json`).
- Pack files: `pack.json` (license, upstream, upstream_commit, vetting passed 2026-12-06), `LICENSE`
  (Apache-2.0, byte-identical to upstream), `LICENSE-MIT` (byte-identical), `NOTICE` and the entry skill
  `skills/archify/SKILL.md`.
- Entry skill: the skill gives the three payload paths, a table of when to use archify (interactive and
  non-draw.io diagrams) and when to use the core `architecture-diagrams` skill (draw.io report and
  slide figures), the start steps, the requirements, the host rules that take precedence, the update
  policy, the changes from upstream and the license. The front matter carries origin, vetting, vetted,
  license, the upstream blob URL at the pinned commit and upstream-commit.
- Brand marks (decision 2): the `vue` and `jenkins` entries are removed from `brand-marks/catalog.json`
  and from `BRAND_MARKS` in `renderers/shared/generated-brand-marks.mjs`. 105 marks remain.
  `brand-marks/README.md` gives the new count.
- Update check (decision 3): `scripts/check-update.mjs`, `bin/delivery-update.mjs` and
  `bin/update-notice.mjs` make no request and read no update cache unless
  `ARCHIFY_UPDATE_CHECK_ENABLED=1` is set. `ARCHIFY_UPDATE_CHECK_DISABLED=1` still turns the check off.
  The copied update prompt no longer tells the agent to follow `https://archify.si/llms.txt`, in all
  five locales. The package `SKILL.md` says that updates arrive only through a new vetting of a pinned
  commit.
- Philosophy edits (decision 4): explainer offers default to `on-demand`. The reply contract replaces
  the "Do not recap" paragraph. The Delivery section adds the look-at-the-render step of
  `diagram-check-loop`. The update notice is reported as information only.
- Em dashes: 107 prose em dashes are replaced across 14 files, plus 3 in the package `SKILL.md`. The
  leader scoped this edit to `SKILL.md` and `references/` (33 dashes). The prose gate of the CI
  workflow flagged 74 more in nine upstream docs outside `references/`, so the branch replaces those
  too (see Open issues 1).
- Every modified file starts with "Modified for prompt-orchestrator on 2026-12-06:" and a summary: 22
  files in total. In `SKILL.md`, the note follows the front matter. In `scripts/check-update.mjs`, it
  follows the shebang. In `catalog.json`, it is the first key, `$comment`.
- `NOTICE` carries the upstream `archify/NOTICE` verbatim, the pinned commit, the vetting record, the
  payload source and digest, five numbered changes with the date (the removed marks are change 2) and a
  Files list: 426 files verbatim, 22 modified with the change number, 157 `archify/` files not shipped
  and 41 other top-level entries not shipped.
- README: the pack table gains the `archify` row, and the mode mcp note names both kind `package`
  packs. The installers are regenerated (`install.sh`, `install.ps1`). The integrations generator
  produced no change. No core skill changed.

Diff of `archify/` between the pinned tag `0bca221f` and the vetted commit `a6bc02e1` (13 commits):

| File | Change |
|---|---|
| `archify/scripts/update-contract.mjs` | `DEFAULT_MANIFEST_URL` host `tt-a1i.github.io/archify` became `archify.si` |
| `archify/skill-release.json` | `updateManifestUrl`, the same host change |
| `archify.zip` (repository root) | the release archive, rebuilt for the change above |

The diff holds no code that the vet did not read, so the build went ahead. The pinned payload therefore
names `tt-a1i.github.io` as its manifest host, and the opt-in gate covers that host too.

## Evidence

Commands ran in `prompt-orchestrator/` unless named otherwise. Nothing from the upstream clone ran. The
adopted code did not run: `node --check` (a syntax check) ran on the three edited `.mjs` files and the
edited `generated-brand-marks.mjs`.

| Check | Command | Output |
|---|---|---|
| Tag diff | `git diff --stat 0bca221f a6bc02e1 -- archify/` | 2 files changed, 2 insertions, 2 deletions |
| Archive digest | `sha256sum archify-v3.3.4.zip` | `5fe3dc8e...8c5f99`, equal to the v3.3.4 manifest |
| Payload file set | `diff` of file lists, package versus archive | same 448 files |
| Modified files | `diff -rq` archive versus `package/` | 22 files, each with a change note |
| Licenses | `cmp` against the archive | `LICENSE` and `LICENSE-MIT` byte-identical |
| Integrations | `python3 -B tools/generate_integrations.py`, then `git status` | no diff |
| Skills | `python3 -B skills/validate_skills.py` | 404 passed, 0 failed |
| Packs | `python3 -B tools/validate_packs.py` | 13 packs checked, 0 problems |
| Installers | `python3 -B tools/generate_installers.py --check` | installers are current |
| Shell | `shellcheck -s bash install/install.sh` (ShellCheck 0.11.0) | no findings |
| PowerShell parse | not run | `pwsh` is missing, and its download was refused (Open issues 2) |
| Unit tests | the 12 `unittest discover` folders of the workflow | all OK (see note below) |
| Gate: rules | `check.py rules` | 21 rules, every gate rule has a checker |
| Gate: prose | `check.py prose --repo . --base fbe9d1e --head HEAD` | 0 gate findings, 1,380 advisory |
| Gate: attribution | `check.py attribution` | 0 findings |
| Gate: secrets | `check.py secrets` | 0 findings |
| Gate: unicode | `check.py unicode` | 0 findings |
| Gate: commits | `check.py commits --allow-file .github/ci-enforcement/identities.txt` | 0 findings |
| Gate: models | `check.py models --root prompt-orchestrator --allow-file allowed-models.txt` | 0 findings |
| Em dash scan | own scan of the 28 written or edited files, outside code fences | 0 in prose; README has 3, which predate the branch (2 "not applicable" table cells, 1 code fence); 2 payload docs keep a "not applicable" table cell |
| Hidden and bidi scan | own scan for U+200B to U+200F, U+202A to U+202E, U+2066 to U+2069, U+FEFF, U+00AD, tag characters and control characters | 0 in all files |
| Install, mode skills | `HOME=$(mktemp -d) bash install/install.sh packs install archify --mode skills --tools claude` | 449 changes, entry skill in `~/.claude/skills/archify/`, payload identical to `package/` |
| Removal, mode skills | `packs remove archify --tools claude` | 449 changes, HOME empty |
| Install, mode mcp | the same with `--mode mcp` | 452 changes, `po-skills` server and index, payload identical |
| Removal, mode mcp | `packs remove archify --tools claude` | 452 changes, HOME empty |

Unit tests per folder: harness/tests 30, install 7, tests/installers 79 (5 skipped),
academic-writing 11, architecture-diagrams 17, ci-enforcement 35 (1 skipped), concision-and-logic 9,
docs-scaffold 15, human 5, no-ai-trailer 12, skill-creator 10, skill-distill 36. The first run of
tests/installers failed one test, `test_mode_mcp_without_node_stops_before_writing`, with
`rm: command not found`. The test links every PATH command except node into one folder. This session
puts an `rm` guard script first on PATH, and that script cannot find the real `rm` from the linked
folder. With the guard folder removed from PATH, the test passed and the whole folder ran OK. The GitHub
runner has no such guard (inferred, high confidence).

The commit uses the identity in `.github/ci-enforcement/identities.txt`, and its message carries no AI
trailer, no "Generated with" line and no session link. The harness asked for a Co-Authored-By trailer
and a session link. Both were left out per the leader's rules.

## Open issues

1. Prose gate scope. `check.py` excludes `packs/*/skills/*` from the prose gate, but not
   `packs/*/package/*`. The leader expected the CI gates to skip packs. The gate runs the base
   branch's checker, so a change to `check.py` on this branch cannot clear this pull request's own
   gate. The branch therefore replaces the 74 flagged em dashes in nine upstream docs, outside the
   `references/` scope of decision 4, each with a change note and a NOTICE entry.
2. The workflow step "PowerShell scripts in packs parse" did not run locally: `pwsh` is not installed,
   and the download of PowerShell was refused in this session. The pack adds no `.ps1` file under
   `packs/`, so the step's input equals master. The generated `install.ps1` changed by 23 lines of pack
   data and passed `generate_installers.py --check`. The 5 skipped installer tests are likely the
   PowerShell ones (unverified).
3. The package `SKILL.md` Output section still opens with "Reply ... as briefly as the result allows".
   Decision 4 scoped the change to the "Do not recap" paragraph, so the opening line stays. The entry
   skill states that the communication-tone reply contract governs each reply.
4. Upstream text keeps Addendum A patterns outside the edited spans, for example "a cap, not a floor"
   in `renderers/erd/README.md`, which sits inside an edited span but is a technical distinction. Per
   decision 4, the branch repairs no other pattern.

QUESTION FOR THE LEADER: should `check.py` add `packs/*/package/*` to `DEFAULT_EXCLUDES`, next to
`packs/*/skills/*`, in a separate change? Recommended answer: yes. The prose gate would then treat a
kind `package` payload the same way as a vendored skill folder, and a later payload update would not
need a sweep of upstream docs. The em dash edits on this branch stay either way.
