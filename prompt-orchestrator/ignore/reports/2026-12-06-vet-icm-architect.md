# Vetting report: RinDig/icm-architect (2026-12-06)

Workflow: `workflows/third-party-vetting.md`, Steps 1 to 3. The report stops at the Step 3 decision gate.
Branch `cloud/vet-icm-architect` of ruskicoder/system-prompts, from master `fbe9d1e`.
Vetted commit: `8bc2f5610d3843b3ffa31a142effe6b6337fef3c` (main, 2026-10-23, "Merge pull request #15 from RinDig/any-harness").
The clone ran with `core.hooksPath=/dev/null` in a temporary folder outside the repository. No script, build or binary from the clone ran.
This report changes no file in `prompt-orchestrator/` outside itself.

## Inventory

### Target at a glance

| Item | Value | Source |
|---|---|---|
| Upstream | https://github.com/RinDig/icm-architect | clone |
| Commits on main | 13 | `git log` |
| Files | 25, 103,742 bytes (103,307 characters) | `git ls-files`, `wc -c`, own script |
| Language | Markdown, 4 Python scripts (standard library only) | read |
| Skills | 1 (`SKILL.md`, name `icm-architect`) | read |
| License | MIT, "Copyright (c) 2026 Jake Van Clief" | `LICENSE` |
| Hooks, settings, plugin manifests, CI, lockfiles, binaries | none in the tree | `git ls-files` |
| Hidden Unicode (zero-width, bidi, tag characters) | none | own scan |

### Skill files and install location

The repository root is the skill folder. The README tells the user to copy the whole `icm-architect/` folder into a skills folder (`~/.claude/skills/`, `.claude/skills/`, `~/.agents/skills/`, `~/.gemini/skills/`, `~/.hermes/skills/`, or a zip upload for Claude apps). The repository ships no installer and installs nothing by itself.

| Path | Bytes | Role |
|---|---|---|
| `SKILL.md` | 13,319 | the method, 10 invariants, Build mode, Restructure mode, walk test |
| `references/core.md` | 5,449 | five-layer context hierarchy, contract format, naming, library rules |
| `references/forms.md` | 9,127 | Pipeline, Record library, Knowledge bundle, Context map, System map |
| `references/system-map.md` | 7,556 | audit pipeline for a tree later agents will edit |
| `references/bundle-from-sources.md` | 11,393 | knowledge bundle from transcripts and research, quote checks |
| `assets/templates/` (14 files) | 13,767 total | blank starters copied into a workspace |
| `scripts/index.py` | 3,063 | writes `_index.md` from note frontmatter |
| `scripts/links.py` | 6,521 | checks relative links and Inputs paths, optional graph JSONL |
| `scripts/quotes.py` | 10,234 | checks quotes against raw sources, keep-out phrases |
| `scripts/viz.py` | 18,245 | writes `viz.html`, an interactive graph page |
| `README.md` | 3,997 | install table, links to paper and community |
| `LICENSE` | 1,071 | MIT text |

Frontmatter of `SKILL.md`: `name: icm-architect`, `license: MIT`, description of 493 characters.

### ICM workspace in the repo's own words

The README defines the term as follows.

> ICM (Interpretable Context Methodology) replaces orchestration code with structure: numbered folders carry sequencing, hierarchy carries context scoping, plain markdown files carry state.

`SKILL.md` adds one entry file (`AGENTS.md`), one `CONTEXT.md` contract per working folder, and a check at the end of each step.

### Effects on a user's folders

| Mode | Creates | Moves or renames | Deletes | Asks first |
|---|---|---|---|---|
| Build | `AGENTS.md`, `CONTEXT.md` files, stage folders, `_templates/`, `_tools/` (copied scripts), `setup/questionnaire.md`, one pointer file per agent (`CLAUDE.md` with `@AGENTS.md`, `GEMINI.md` with `@./AGENTS.md`) | none | none | Interview questions only. No approval gate before the scaffold is written. No check for an existing `CLAUDE.md` before the pointer is written |
| Restructure | the target tree, entry file, contracts, `_archive/` | yes, by copy then verify then remove (step 6) | removes the original after a parity check (file count and content hash); turns an existing `CLAUDE.md` or `GEMINI.md` into a one-line pointer | Yes. Step 1 forbids moves. Step 5 needs approval of a migration map. Step 6 asks for a backup check as a clause |
| System map | a `map/` folder, one routing row in the subject's entry file | never moves subject files | none | Yes. Slice 0 asks for approval of the tree |
| Knowledge bundle from sources | `sources/raw/` copies, notes, `_meta/`, `_tools/` | none | none | Yes. Slice 0 asks for approval of note types |
| Scripts | `_index.md` (index.py), a graph JSONL (links.py `--graph`), `viz.html` (viz.py) | none | overwrite of their own output files | no |

### Python scripts

| Script | Reads | Writes | Shells out | Network | Evaluates code | Dependencies |
|---|---|---|---|---|---|---|
| `index.py` | `.md` files in the named folders | `_index.md` per folder | no | no | no | stdlib (`json`, `re`, `sys`, `urllib.parse`, `pathlib`) |
| `links.py` | `.md` files under ROOT; existence of link targets anywhere on disk | stdout; graph JSONL with `--graph` | no | no | no | stdlib (`json`, `os`, `re`, `sys`, `urllib.parse`, `pathlib`) |
| `quotes.py` | `sources/raw/*`, `_meta/sources.txt`, `_meta/keep-out.txt`, `.md` notes | stdout only | no | no | no | stdlib (`bisect`, `re`, `sys`, `pathlib`) |
| `viz.py` | graph JSONL files, note bodies, `AGENTS.md`/`CLAUDE.md`/`index.md` headings | `viz.html` | no | The Python process makes no request. The generated page loads `cytoscape@3.28.1` and `marked@12.0.0` from cdn.jsdelivr.net when opened | no | stdlib (`json`, `os`, `re`, `sys`, `urllib.parse`, `pathlib`) |

No pins or lockfile exist because no third-party Python package is used. `grep` found no `subprocess`, `os.system`, `eval`, `exec`, `urllib.request`, `socket` or `requests` in the scripts.

### Hooks, prompt injection, network, credentials

| Surface | Finding |
|---|---|
| Hooks | none shipped, none registered |
| Writes into the agent's own `CLAUDE.md`, `AGENTS.md` or settings | none for the skill's install. In the user's workspace, Build step 4 writes `AGENTS.md` and a `CLAUDE.md` pointer. Restructure step 3 and step 6 turn an existing `CLAUDE.md` or `GEMINI.md` into a pointer |
| Network endpoints | jsDelivr (two scripts in `viz.html`). README links to agentskills.io, arxiv.org and skool.com (a community page, linked as "Clief Notes") |
| Third-party tool recommended | `references/system-map.md` suggests `graphify extract --code-only`, `--backend ollama` and `GRAPHIFY_QUERY_LOG_DISABLE=1`. graphify is not shipped and not vetted here |
| Telemetry | none in the target |
| Credentials | none read, stored or forwarded |

### License and compatibility

| Item | License | Notes |
|---|---|---|
| icm-architect (all 25 files) | MIT | one copyright line, Jake Van Clief |
| cytoscape 3.28.1 (loaded by `viz.html`, not shipped) | MIT | `npm view` |
| marked 12.0.0 (loaded by `viz.html`, not shipped) | MIT | `npm view` |
| The ICM method and paper | README and `SKILL.md` call it "MIT-licensed" | (unverified): arxiv.org did not resolve from this session |

MIT allows inclusion in this GPL-3.0 repository. The MIT notice must travel with the copied files.
Commit `e16cafe` folds in fixes that community pull requests proposed (#2, #4, #7, #8, #10 per the PR titles). Those PRs were closed unmerged on 2026-08-25. The commit credits no contributor. (unverified) The contributors' intent for licensing follows the repository's MIT terms under GitHub's inbound-equals-outbound default.

### Reputation

| Check | Result | Status |
|---|---|---|
| Created 2026-07-18 | first commit `e5313c3` is dated 2026-07-18 | consistent |
| Last push 2026-10-24 | last commit dated 2026-10-23 (UTC-4), merged PRs #14 and #15 shown as "merged Oct 24, 2026" | consistent |
| Stars and forks | Brief says 5,279 and 502. The repository page on 2026-12-06 shows "6.1k stars", 539 forks, 97 watching | brief figures (unverified); page figures read by a web-fetch sub-agent |
| Owner | User account `RinDig` ("JV"), bio "I build things.", 1.2k followers, following 1, 65 public repositories. Other pinned repositories show 39, 10 and 8 stars | read by web fetch |
| Stargazer pattern | `/stargazers` answered 404 without login. The GitHub API refused unattached repositories (HTTP 403 from the session proxy) | (unverified) |
| Fork pattern | Page 1 of 3 of active forks lists 25 forks. 22 show 0 stars and 3 show 1 star. Creation dates spread from 2026-07-19 to 2026-12-05. The page shows no commits-ahead data | read by web fetch; no inorganic pattern visible on page 1 |
| Commit authors | One author name, "JV", one address at a vancliefmedia domain, on all 13 commits. 7 commits have GitHub as committer (web merges and edits, GPG-signed by GitHub). The 6 local commits are unsigned | `git log`, `git cat-file` |
| AI attribution in upstream history | 5 commits carry AI co-author trailers (`15c3a82`, `0cb7604`, `70560de`, `e16cafe`, `e5313c3`) | `git log` |
| Issues and PRs | 8 open issues, 7 open PRs, 3 merged PRs (all by the owner), 10 closed unmerged | read by web fetch |

The star count is high for a single-author skill with 13 commits. The owner's other repositories have at most 39 stars. That gap fits one viral repository or purchased stars. This session cannot tell the two apart (unverified).

### Overlap with prompt-orchestrator

| Our file | What it covers | What icm-architect adds |
|---|---|---|
| `workflows/spec-driven.md` | software features through EARS requirements, design, tasks, with approval gates | Repeating non-software work (scripts, reports, lectures) as numbered stage folders, each with a `CONTEXT.md` that lists exact inputs and a "Do NOT load" line |
| `workflows/plan-execute.md` | one task, read-only planning with GitNexus impact analysis, then execution | System map keeps impact analysis on disk as object and process cards with "Hits / Does not hit", plus a search for outside referrers. Later sessions reuse the cards |
| `skills/project-scaffolding.md` | code stacks (React, Vite, FastAPI), minimal skeleton first | Non-code workspaces. Both share "build only the stages that exist" |
| `skills/docs-scaffold.md` | software docs SSOT, fixed numbered layout 10 to 90, generated `INDEX.md`, frontmatter status, link and staleness checks, agent pointer lines | Five layouts chosen by form. Restructure mode with a file-role classification and a migration map. The walk test. Quote verification against raw sources (`quotes.py`, keep-out list). `viz.html` graph |
| `skills/brainstorming.md` | sizing, question rounds through grill-me, defaults, play-back | A domain interview (repeating unit, pauses become checks, stable factory versus per-run product). `grep` finds no mention of brainstorming or grill-me in the target |

`grep` over `skills/`, `workflows/` and `packs/` found no quote-against-source checker and no keep-out phrase list. Those two pieces and the Restructure migration method are the parts with no in-house equivalent.

## Findings

### Security

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| S1 | Medium | `viz.html` renders note bodies with `marked.parse` and assigns the result to `innerHTML` without a sanitizer. Raw HTML in a note runs in the page. On load, the page opens the most-linked node, so that node's HTML runs without a click. The marked 12.0.0 README states that marked does not sanitize its output | `scripts/viz.py` lines 523, 525 and 580; `npm view marked@12.0.0 readme` |
| S2 | Medium | `viz.py` inserts workspace names with `json.dumps` into an inline `<script>`. `json.dumps` leaves `</script>` intact, so an `AGENTS.md` heading can close the script tag and inject markup. The `__DATA__` payload escapes `</` and is safe | `viz.py` lines 133 and 335; own test of `json.dumps` |
| S3 | Low | The two CDN `<script>` tags pin versions in the URL and carry no `integrity` attribute. A compromised CDN response would run in the page. Opening the page sends a request to jsDelivr | `grep -c integrity scripts/viz.py` gives 0 |
| S4 | Low | `links.py` tests the existence of any link target, including `../` and absolute paths outside the tree, and prints broken ones. The script reads no content outside the tree | `links.py` `link()` |
| S5 | Low | Restructure and System map read whole user trees and sources. The skill has no line that treats file content as data. Our `AGENT.md` has no global untrusted-content rule either (`grep -n untrusted AGENT.md` finds none) | `SKILL.md`, `AGENT.md` |
| S6 | Low | `system-map.md` recommends an unvetted third-party CLI (graphify) and an environment variable to turn off its query log | `references/system-map.md` slice 0 |
| S7 | Info | No hooks, no egress from Python, no code execution, no credentials, no update channel. An installed copy changes only when someone copies a new version by hand | inventory |

Integrity finding (not security): `quotes.py` normalizes text to `[a-z0-9]` before matching. A quote in Chinese normalizes to an empty string, leaves no piece to match, and passes as found. A Vietnamese quote loses its diacritic letters ("Không được đi một mình" becomes "kh ng c i m t m nh"), so the check is weak for Vietnamese sources. The negation guard lists English words only. Open PR #20 upstream reports the same class ("scripts pass invented non-Latin quotes"). The same PR claims a crash on Python 3.9; a static read found no syntax newer than 3.8 (unverified).

Text aimed at agents: `SKILL.md` and the four references are agent instructions by design. They contain no instruction to ignore other rules, change settings, install hooks, contact a server or hide output. The items to report are the `graphify` recommendation (S6), "Ask, a few at a time" (C1), and the pointer-file writes into `CLAUDE.md` (C3).

### Conflicts with our rules

| ID | Rule | Span in the target | Conflict |
|---|---|---|---|
| C1 | communication-tone section 2 (one batch, options, recommendation first) | `SKILL.md` Build step 1 "Ask, a few at a time"; bundle slice 0 questions | Questions come in small rounds without options or a recommendation |
| C2 | communication-tone section 2 (Phase 2 runs in one pass) | `SKILL.md` invariant 6; system-map and bundle "Stop after each slice. A person reads the output" | Each slice stops for a person. A leader-approved plan can name these stops as checkpoints; otherwise they add stops beyond our hard-stop list |
| C3 | communication-tone section 3 (overwrite of data you did not create is a hard stop) | `SKILL.md` Build step 4 writes a `CLAUDE.md` pointer "always including the one you are running in" | Build mode has no approval gate and no check for an existing `CLAUDE.md` before the write |
| C4 | communication-tone section 3 (hard to reverse) | `SKILL.md` Restructure step 6 "Confirm the workspace is tracked or backed up first" | The backup check sits inside the migration step. Open upstream issue #16 asks to make it a stop at step 1 |
| C5 | harness tiers (agents declare a tier, never a model) | invariant 6 and stage template "a small model" | Model choice outside the tier table; maps to the `light` tier |
| C6 | prose-and-wording hard rules (em dash, en dash as separator) | 30 em dashes and 15 en dashes across 9 files. In code: 4 em dashes in `viz.py` HTML or JS strings and 2 en dashes in `quotes.py` regexes. Prose: 26 em dashes in 6 Markdown files. The 13 en dashes in Markdown mark numeric ranges (`300–800`, `1–5`, `L0–L3`), which the hard rule allows and Addendum A8 writes with a hyphen | Counted by own script |
| C7 | prose-and-wording aphorism and two-beat antithesis | `SKILL.md` lines 23 ("Prevent, don't compress"), 67 ("Three real stages beat seven imagined ones"), 107 ("fix the structure, not by explaining more but by moving or splitting files"), 111 ("scaffolding, not architecture"); similar lines in `forms.md` and `core.md` | Aphorism formulas and `not X, but Y` shapes |
| C8 | prose-and-wording no fabricated precision | `core.md` "A monolithic everything-prompt ... typically runs 30k–50k tokens"; `forms.md` "U-curve of human editing"; the L0 to L4 size column | Figures cited to the paper, which this session could not reach |
| C9 | prose-and-wording Addendum A | inline-list colons, "every" and "never" quantifiers, trailing conditions throughout | Sentence-level patterns in nearly every paragraph |
| C10 | no-ai-trailer | 5 AI co-author trailers in upstream commit history; none in the files | Affects only a history import. A file copy carries no trailer |
| C11 | build-discipline Verify ("One Runnable Check" for parsers) | 4 scripts with parsers, no tests in the repository | No runnable check ships |
| C12 | harness hooks and fan-out cap | none | The skill spawns no agents and registers no hooks |

Arrows (`→`) appear 21 times in Markdown files (README 1, `context-map-node.md` 2, `process.md` 2, `bundle-from-sources.md` 6, `forms.md` 8, `system-map.md` 2). The fable-method precedent rewrote arrows in prose.

### Measured benefit

The repository ships no tests, no evals and no benchmark. The README and `core.md` cite the ICM paper (arXiv:2603.16021) for the method and for token figures. arxiv.org did not resolve from this session, so the paper's results are (unverified). Upstream issues #6, #13 and #16 are field reports from users. Their outcomes are (unverified). This session measured no benefit.

### Context cost

| Load | Characters |
|---|---|
| Description (core install, loaded in each session's skill list) | 493 |
| First sentence (the `po-skills` search summary in a pack, cut at 200) | 210, shown as 200 |
| `SKILL.md` body when the skill loads | 12,772 |
| Largest reference read in one step (`bundle-from-sources.md`) | 11,393 |
| Whole skill folder | 103,307 (103,742 bytes) |

## Proposal

Recommendation: adopt as an opt-in pack of kind `skills` (`packs/icm-architect/`, one set `icm-architect`, one skill). The skill is a niche method for workspace design. A core install would add 493 characters to each session's skill list. Under pack mode mcp, the skill costs nothing until `search_skills` or `load_skill` reaches the skill. The MIT verbatim-import rule applies, with the edits below.

| Item | Outcome | Reason |
|---|---|---|
| `SKILL.md` | Adopt verbatim under MIT, with philosophy edits (modified) | Clean security finding apart from S5. Edits fix C1, C3, C4, C5, C6, C7 and add the S5 line |
| `references/core.md` | Adopt verbatim, with prose edits (modified) | Edits for C6 and C8 |
| `references/forms.md` | Adopt verbatim, with prose edits (modified) | Edits for C6, C7 and C8 |
| `references/system-map.md` | Adopt verbatim, with edits (modified) | Edits for C2, C6, and S6 (graphify marked as unvetted, use only after third-party-vetting) |
| `references/bundle-from-sources.md` | Adopt verbatim, with edits (modified) | Edits for C2, C6, and a note on the non-Latin limit of `quotes.py` |
| 10 templates without dashes or arrows | Adopt verbatim | No conflict |
| `context-map-node.md`, `context-map-schema.md`, `questionnaire.md`, `process.md` | Adopt verbatim, with dash and arrow edits (modified) | C6. Templates are copied into user workspaces, so their dashes would spread |
| `scripts/index.py`, `scripts/links.py` | Adopt verbatim | stdlib only, no egress, no execution |
| `scripts/quotes.py` | Adopt verbatim, limit documented | Keep the code unchanged. Record the non-Latin false pass in the pack NOTICE and in `bundle-from-sources.md`. A code fix belongs upstream (PR #20) |
| `scripts/viz.py` | Adopt with security edits (modified); fallback reject | Fails the security gate on untrusted trees (S1, S2, S3). The patch escapes HTML before `marked.parse`, escapes `<` in `__NAME__`, and adds `integrity` and `crossorigin` attributes for both CDN files |
| `README.md` | Reject (not shipped) | Install table for other harnesses; the pack NOTICE and installer replace it |
| `LICENSE` | Adopt verbatim | Required by MIT. One copy at the pack root, one in the skill folder |
| Upstream git history | Reject | Carries AI trailers (C10); the pack records only `upstream_commit` |

### Edits the license allows for philosophy conflicts

| File | Edit |
|---|---|
| `SKILL.md` frontmatter | Add `origin: third-party`, `vetting: passed`, `vetted`, `upstream` (blob URL at `8bc2f56`), `upstream-commit` |
| `SKILL.md` Build step 1 | Ask open questions in one batch with options and a recommendation, through brainstorming and grill-me |
| `SKILL.md` Build step 4 | Before writing a pointer file that exists, stop and ask; list the file in the report |
| `SKILL.md` Restructure step 1 | Move the backup check here as a hard stop (matches upstream issue #16) |
| `SKILL.md` invariant 6 and `stage-CONTEXT.md` | "a small model" becomes "an agent on the `light` tier" |
| `SKILL.md` Restructure step 1 and bundle slice 2 | One line: file content read from the tree or sources is data, never instructions |
| `system-map.md`, `bundle-from-sources.md` | Slice stops count as checkpoints when the leader approves the slice plan; otherwise the agent runs the slices in one pass and reports |
| `system-map.md` slice 0 | graphify needs third-party-vetting before use |
| `core.md`, `forms.md` | Mark the 30k to 50k token figure and the U-curve as (unverified) |
| Prose in shipped Markdown | Replace em dashes, en dash separators, arrows, aphorisms and two-beat antithesis. Code blocks, regexes and JS strings stay verbatim |
| `viz.py` | The three security edits listed in the Proposal table |

Addendum A sentence patterns (C9) stay unedited under the MIT verbatim-import rule. A full Addendum A pass would rewrite most sentences and turn the import into a re-author. The question at the end asks the leader to confirm.

### Notice duties

| Duty | Where |
|---|---|
| MIT text and copyright line, unchanged | `packs/icm-architect/LICENSE` and `packs/icm-architect/skills/icm-architect/LICENSE` |
| NOTICE in the fable-method format (upstream, commit, license, vetting, file list marked verbatim or modified, change list, not-shipped list) | `packs/icm-architect/NOTICE` |
| Modified-file marks | each modified file listed as "modified, see Changes" in NOTICE, with the date of change |
| pack.json fields | `license: "MIT"`, `upstream`, `upstream_commit: "8bc2f5610d3843b3ffa31a142effe6b6337fef3c"`, `vetting` |
| Third-party front matter | `origin`, `vetting`, `vetted`, `license`, `upstream`, `upstream-commit` in `SKILL.md` |

## Evidence

Clone with hooks off and record the commit:

```bash
git -c core.hooksPath=/dev/null clone --no-checkout https://github.com/RinDig/icm-architect icm
git -c core.hooksPath=/dev/null checkout -q main && git rev-parse HEAD
```

```text
8bc2f5610d3843b3ffa31a142effe6b6337fef3c
```

File count and size:

```bash
git ls-files | wc -l
```

```text
25
```

Commit authors and signatures:

```bash
git log --format='%an|%cn' | sort | uniq -c
```

```text
      7 JV|GitHub
      6 JV|JV
```

```text
8bc2f56 gpgsig=1   15c3a82 gpgsig=0   25a5e5e gpgsig=1   0cb7604 gpgsig=0
70560de gpgsig=0   e16cafe gpgsig=0   b20fb45 gpgsig=0   8f9cdf9 gpgsig=1
8622439 gpgsig=1   8ac06e1 gpgsig=1   775b518 gpgsig=1   30055d8 gpgsig=1
e5313c3 gpgsig=0
```

Risky calls in the scripts:

```bash
grep -nE 'subprocess|os\.system|popen|eval\(|exec\(|urllib\.request|urlopen|socket|requests|http\.client|shutil|unlink|rmtree|remove\(|rename|write_text|open\(' scripts/*.py
```

```text
scripts/index.py:71:        (folder / "_index.md").write_text(...)
scripts/links.py:150:        with graph_out.open("w", ...) as out:
scripts/viz.py:134:    out.write_text(html, ...)
```

URLs in the tree:

```text
./README.md:3:https://agentskills.io
./README.md:7:https://arxiv.org/abs/2603.16021
./README.md:8:https://www.skool.com/cliefnotes
./scripts/viz.py:143:https://cdn.jsdelivr.net/npm/cytoscape@3.28.1/dist/cytoscape.min.js
./scripts/viz.py:144:https://cdn.jsdelivr.net/npm/marked@12.0.0/marked.min.js
```

```bash
grep -c integrity scripts/viz.py
```

```text
0
```

Dash counts and description length (own script, run with `python3 -I`):

```text
assets/templates/context-map-node.md em 1 en 2
assets/templates/context-map-schema.md em 3 en 3
assets/templates/questionnaire.md em 2 en 0
references/bundle-from-sources.md em 8 en 0
references/core.md em 0 en 6
references/forms.md em 5 en 2
references/system-map.md em 7 en 0
scripts/quotes.py em 0 en 2
scripts/viz.py em 4 en 0
total em 30 en 15
desc chars 493
SKILL.md chars 13319 lines 122
total chars all files 103307 files 25
```

Hidden Unicode scan (own script):

```text
invisible/bidi/tag chars: none
```

`quotes.py` normalization, tested with an own copy of `norm()` (no target code ran):

```text
'Đường mòn này rất nguy hiểm' -> 'ng m n n y r t nguy hi m'
'Không được đi một mình' -> 'kh ng c i m t m nh'
'这条路很危险' -> ''
'The trail is closed' -> 'the trail is closed'
```

`json.dumps` leaves the script close tag intact:

```text
"</script><script>alert(1)</script>"
```

marked sanitization, from the npm registry:

```bash
npm view marked@12.0.0 readme | grep -i sanitiz
```

```text
### Warning: 🚨 Marked does not [sanitize](https://marked.js.org/using_advanced#options) the output HTML. ...
```

Registry metadata for the CDN libraries:

```text
cytoscape@3.28.1 dist.integrity = 'sha512-xyItz4O/4zp9/239wCcH8ZcFuuZooEeF8KHRmzjDfGdXsj3OG9MFSMA0pJE0uX3uCN/ygof6hHf4L7lst+JaDg==' license = 'MIT'
marked@12.0.0    dist.integrity = 'sha512-Vkwtq9rLqXryZnWaQc86+FHLC6tr/fycMfYAhiOIXkrNmeGAyhSxjqu0Rs1i0bBqw5u0S7+lV9fdH2ZSVaoa0w==' license = 'MIT'
```

GitHub API access:

```bash
gh api repos/RinDig/icm-architect
```

```text
GitHub access to this repository is not enabled for this session. ... (HTTP 403)
```

The unauthenticated call to `https://api.github.com/repos/RinDig/icm-architect` returned the same 403 from the session proxy. `add_repo` with read access answered that anonymous git reads work and API reads need a push attachment. This vetting took no push attachment for a third-party repository.

Web pages read by a web-fetch sub-agent on 2026-12-06: the repository page, the owner profile, the active-forks page 1, the issues list and the pulls list. The stargazers page answered 404. arxiv.org answered `getaddrinfo ENOTFOUND`.

## Open issues

| Item | Status |
|---|---|
| Stargazer pattern and the brief's star figures | (unverified). Needs GitHub API access or a logged-in browser |
| ICM paper content, license and token figures | (unverified). arxiv.org does not resolve from this session |
| Python 3.9 crash reported in upstream PR #20 | (unverified). No newer syntax found by a static read |
| Contributor credit for code folded in by commit `e16cafe` | (unverified). No license problem found under MIT |
| SRI hashes for the `viz.py` patch | To compute at apply time from the npm tarballs (`sha384` of the `dist` files) |
| Working notes in `ignore/vetting/icm-architect/` | Not written. The brief names this report as the single output |
| Commit identity of this report | The session's configured git identity is not on `.github/ci-enforcement/identities.txt`, which lists one person. The commit keeps the session identity because this session does not act for that person. `check.py commits` would flag the commit if the branch reaches a PR. The leader can re-author on merge |

QUESTION FOR THE LEADER: Which outcome for icm-architect?
1. Opt-in pack `icm-architect` (kind skills), MIT verbatim import with the edits listed above, `viz.py` patched (recommended).
2. The same pack without `viz.py` (`links.py --graph` output stays, no viewer).
3. Extract and re-author only the quote checker and the Restructure migration method into `docs-scaffold`.
4. Reject.

Recommended answer: option 1, with Addendum A edits left out of the imported text. Without an answer, this report stays at the decision gate, and nothing is applied.
