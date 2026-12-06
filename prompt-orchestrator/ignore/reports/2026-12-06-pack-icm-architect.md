Pack branch head: c8285ada1ec52b6a4cce43716f460734b754d387 (cloud/pack-icm-architect)

# Pack report: icm-architect (2026-12-06)

Source: RinDig/icm-architect at 8bc2f5610d3843b3ffa31a142effe6b6337fef3c (MIT), cloned with hooks off and read only.
Leader decision: option 1 of the vet report of 2026-12-06.

## Result

The opt-in pack `icm-architect` is on the branch `cloud/pack-icm-architect`, three commits on master fbe9d1e. All three are by Do Dang Khoa <149188141+ruskicoder@users.noreply.github.com> and carry no AI trailer.

| Commit | Content |
|---|---|
| 3d0c379 | `feat(packs): add the opt-in icm-architect pack`: the pack, the README row, regenerated installers |
| 737033e | `ci: run the icm-architect pack unit tests`: the unit test list in prompt-orchestrator-ci.yml |
| c8285ad | `docs(packs): name the JSON escape of the icm-architect NOTICE`: one NOTICE line said `escaped as <` and now says `escaped as "<"` |

The diff touches 32 files (2,289 lines added, 4 removed): 28 under `packs/icm-architect/`, plus the CI workflow, README.md, install.sh and install.ps1.

What the pack holds:

- `pack.json`: kind skills, one set `icm-architect` with one skill, license MIT, upstream, upstream_commit, and vetting `{status: passed, vetted: 2026-12-06}`.
- `LICENSE` at the pack root and in `skills/icm-architect/`, both the upstream MIT text unchanged.
- `NOTICE`: all 25 upstream files, each marked verbatim, modified (with the change and the date) or not shipped. It also lists the new test file, the known limits and what is not shipped.
- `skills/icm-architect/`: SKILL.md, 4 references, 14 templates, 4 scripts, and the new `tests/test_viz.py`.

SKILL.md front matter gains origin third-party, vetting passed, vetted 2026-12-06, license MIT, upstream (the blob URL at the pinned commit) and upstream-commit. The name and the description are unchanged.

Edits made per the brief:

- One question batch with options and a recommendation first (Build step 1).
- Stop and ask before overwriting an existing entry or pointer file (Build step 4).
- The backup check is a hard stop at Restructure step 1, and step 6 re-checks the backup.
- The file-content-is-data line appears in Restructure step 1 and in bundle-from-sources slice 2.
- The `light` harness tier replaces "a small model" in SKILL.md, core.md, stage-CONTEXT.md and questionnaire.md.
- Slice stops count as checkpoints only under an approved slice plan (system-map.md, bundle-from-sources.md).
- graphify runs only after the third-party-vetting workflow passes it (system-map.md slice 0).
- (unverified) marks on the 30k - 50k figure (core.md) and the U-curve (forms.md).
- Dashes, arrows, aphorisms and two-beat antithesis are rewritten in the shipped Markdown prose. Code, regexes, code-span arrows and JS strings stay verbatim. No Addendum A sentence rewrites are made in the imported text.

The viz.py security patch, each change marked with a dated comment in the file:

- Note bodies have `<` replaced by `&lt;` before marked.parse, with no new dependency.
- The `__NAME__` and `__DATA__` JSON has `<` escaped as `<`, and both placeholders are filled in one `re.sub` pass.
- Both CDN script tags carry `integrity="sha384-..."` and `crossorigin="anonymous"`.
- Addition beyond the brief: a `safeHref` scheme allowlist (relative, http, https, mailto) for note links and the resource link. It is listed in NOTICE.

`quotes.py` is unchanged. NOTICE (Known limits) and bundle-from-sources.md ("What the tools enforce") document the non-Latin false pass.

`tests/test_viz.py` is stdlib unittest with 4 tests. It builds viz.html from a fixture and checks four things: a `</script>` heading, raw `<img onerror>` in a note, a heading `__DATA__` that must not be replaced, and the integrity and crossorigin attributes. The CI unit test list now includes `packs/icm-architect/skills/icm-architect/tests`.

## Evidence

All commands ran on the pack branch in this session. Nothing from the upstream clone was run, and the adopted scripts (index.py, links.py, quotes.py) were not run. viz.py ran only as the HTML builder, which the brief allows the test to import.

| Check | Result |
|---|---|
| `tools/generate_integrations.py` | no changes |
| `tools/validate_skills.py` | 404 passed |
| `tools/validate_packs.py` | 13 packs checked, 0 problems (re-run after c8285ad) |
| pwsh 7.4.6 parse of `packs/*.ps1` and `install/install.ps1` | 42 files, 0 parse errors |
| `tools/generate_installers.py --check` | current |
| shellcheck 0.10.0 (shellcheck-py 0.10.0.1) on the CI file list | exit 0 |
| CI unit test list, every directory | OK, except one installer test (see Open issues) |
| `packs/icm-architect/.../tests` | 4 tests, OK |
| Gate checks, base origin/master, head 737033e: rules, prose, attribution, secrets, unicode, commits, models | all exit 0; prose 0 gate, 64 advisory |
| Gate checks re-run at head c8285ad: prose, attribution, unicode, commits | all exit 0 |
| Em dash scan over the 32 written or edited files, outside code fences | 4, all in viz.py JS strings kept verbatim by the brief |
| Hidden and bidi character scan over the same files | 0 |

Install and removal used a temporary HOME with `--tools claude,codex` and left 0 files after removal in all four runs:

| Installer | Mode | Files written |
|---|---|---|
| install.sh | skills | 51 |
| install.sh | mcp | 30, including `.claude.json`, `.codex/config.toml` and po-skills |
| install.ps1 (pwsh) | skills | 51 |
| install.ps1 (pwsh) | mcp | 30 |

The pwsh runs exclude PowerShell's own caches from the leftover count.

SRI hashes: the npm tarballs of cytoscape 3.28.1 and marked 12.0.0 matched their registry `dist.integrity` (sha512) first. sha384 was then computed from `package/dist/cytoscape.min.js` (365,827 bytes) and `package/marked.min.js` (35,159 bytes):

- cytoscape: `sha384-J7Q85oZE4GJ/e7+n2aOQsLXfDwwfnA8S2nZAL5BpFsfpCF84zQD7LroZ/dMnLgex`
- marked: `sha384-NNQgBjjuhtXzPmmy4gurS5X7P4uTt1DThyevz4Ua0IVK5+kazYQI1W27JHjbbxQz`

## Open issues

1. **Template count differs from the Proposal.** The vet Proposal table listed 10 verbatim and 4 modified templates. The shipped split is 5 verbatim and 9 modified: the two-beat antithesis and light-tier edits also touch claim, entry, object, source and stage-CONTEXT. NOTICE records each file.
2. **jsDelivr byte identity is unverified.** The proxy refuses cdn.jsdelivr.net, so it was not checked that jsDelivr serves the npm tarball bytes. If the bytes differ, the browser blocks the script and the page shows no graph.
3. **File page loading is unverified.** Loading viz.html from `file://` with `crossorigin="anonymous"` needs jsDelivr to send CORS headers (unverified). No browser was run.
4. **safeHref was never run in a browser.** The brief says not to run the adopted code, and the Python tests read the HTML text only.
5. **One installer test fails in this session only.** `test_mode_mcp_without_node_stops_before_writing` fails with `rm: command not found`, because the session's rm-guard folder is first on PATH. It fails the same way on a clean master worktree, and it passed on master with that folder removed from PATH. Passing in CI is inferred and was not observed.
6. **The pwsh binary was not checked against a published hash.** The 7.4.6 release tarball was used for the parse and install checks (local sha256 6f6015203c47806c5cc444c19d8ed019695e610fbd948154264bf9ca8e157561).
7. **Four em dashes remain in viz.py JS strings.** The brief keeps JS strings verbatim. They show up in the rendered page text.
8. **The vet commit identity.** The vet report commit dcea4b5 on this branch carries the session identity, not the identities.txt identity. This report commit uses the identities.txt identity.
