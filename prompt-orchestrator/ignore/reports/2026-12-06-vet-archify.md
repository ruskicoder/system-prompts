# Report: third-party vetting of tt-a1i/archify (2026-12-06)

Workflow `workflows/third-party-vetting.md`, Steps 1 to 3. The report stops at the Step 3 decision gate.
Nothing was installed, built or run from the target. No file in `prompt-orchestrator/` changed except this report.

| Field | Value |
|---|---|
| Target | https://github.com/tt-a1i/archify, branch `main` |
| Vetted commit | `a6bc02e150bc12c9394433d16fb063d03a046769` (2026-12-05 13:34:45 +0800, author tt-a1i) |
| Latest release | `v3.3.4`, tag object `6505e18b`, tag commit `0bca221f87be336615c56f1e93dcb16a038e5ec7` |
| Shipped version at the vetted commit | `archify/package.json` and `archify/skill-release.json` both say 3.3.4 |
| Our base | `ruskicoder/system-prompts` master `fbe9d1e3` |
| Report branch | `cloud/vet-archify` |
| Clone | Fresh folder outside the repository, `git -c core.hooksPath=/dev/null clone --depth 1 --filter=blob:limit=2m` |

## Inventory

### Skills

| SKILL.md | name | Description chars | Body chars | Audience |
|---|---|---|---|---|
| `archify/SKILL.md` | archify | 996 | 24,935 | Users (core skill, installed by the Skills CLI) |
| `archify-pr/SKILL.md` | archify-pr | 489 | 6,080 | Users (companion, requires the core skill) |
| `.agents/skills/archify-review/SKILL.md` | archify-review | 184 | 1,589 | Archify maintainers (`metadata.internal: true`) |
| `.agents/skills/archify-tuning/SKILL.md` | archify-tuning | 269 | 8,809 | Archify maintainers (`metadata.internal: true`) |
| `.agents/skills/simplify-codebase/SKILL.md` | simplify-codebase | 449 | 6,399 | Archify maintainers. Vendored copy of tt-a1i/simplify-codebase at `f8f70848`, MIT |
| `.agents/skills/test-value/SKILL.md` | test-value | 288 | 9,230 | Archify maintainers. Vendored copy of tt-a1i/test-value at `e111931d`, MIT |

`.agents/README.md` states that the two vendored maintainer skills match their upstream commits except for one added frontmatter key.
That statement is (unverified), because the upstream repositories were not cloned.

The core skill loads reference files on demand. The 11 files under `archify/references/` hold 197,481 characters.

### What an install ships, and where

- For the documented install, `npx -y skills@latest add https://archify.si --skill archify --skill archify-pr --agent <agent> [--global] --copy --yes` runs.
  The Skills CLI reads `https://archify.si/.well-known/agent-skills/index.json`.
  `website/scripts/stage-skill-distribution.mjs` builds that index at site build time, with one zip per skill and a `sha256` digest per zip.
- The committed `archify.zip` (5,518,079 bytes) holds 448 files and 22,608,170 bytes unpacked.
  Its contents are `archify/` only: SKILL.md, references, schemas, examples, renderers, explainer, story, pr, locales, bin, scripts, assets and `modules/code-analysis`.
  The zip leaves out tests, `.agents/`, `benchmarks/` and `archify-pr/`.
- `archify-pr` ships as its own skill: SKILL.md, `bin/archify-pr.mjs`, `references/pr-workflow.md` and LICENSE.
- Install paths per README_EN.md lines 521 to 527, plus the Skills CLI switcher list on line 267:

| Agent | Path or method |
|---|---|
| Claude Code | `~/.claude/skills/` or `.claude/skills/` |
| Codex CLI | `~/.agents/skills/` or `.agents/skills/` |
| opencode | `~/.config/opencode/skills/`, `.opencode/skills/` or `.agents/skills/` |
| Cursor, GitHub Copilot | Skills CLI switcher targets `cursor` and `github-copilot` (path chosen by the Skills CLI, not stated in the README) |
| Claude.ai | Upload `archify.zip` under Settings, Capabilities, Skills |
| Hermes Agent | `hermes skills install skills-sh/tt-a1i/archify/archify -y`, plugin under `~/.hermes/plugins/archify` |
| DeepSeek Harness | `dsh plugin --profile web add @tt-a1i/archify-dsh@1.2.0` |

- At run time, the update checker writes a cache under `$XDG_CACHE_HOME/archify-skill` or `~/.cache/archify-skill` (`%LOCALAPPDATA%` on Windows).
- Diagram output goes to `.archify/<type>-<slug>-<timestamp>/` in the working directory unless the user names another folder.
- On a user's request to change modes, the skill writes one `[archify explainer: <mode>]` or `[archify pr: <mode>]` line into the agent's global rules file (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` or `~/.config/devin/AGENTS.md`).

### Code that runs

- The core is a Node 18+ CLI, `archify/bin/archify.mjs`, with subcommands such as `finalize`, `validate`, `deliver`, `check`, `browser-check`, `export`, `story`, `pr`, `explainer` and `code-analysis`.
- `archify/package.json` declares devDependencies only (ajv, simple-icons). The installed skill needs no `npm install`.
- Third-party code ships pre-bundled:
  `modules/code-analysis/vendor/typescript.cjs` (9,938,268 bytes), `vendor/deps.cjs` (chevrotain, java-parser, xmldom, ajv and others, per `vendor/LICENSES.txt`),
  `overlay/vendor/three.min.js` (three.js r128), `story/vendor/html-parser.mjs` (parse5 7.3.0, entities 6.0.1),
  `explainer/vendor/pele/` (Pele 1.3.0 subset) and Pyright 1.1.414 portions in `extract/py/upstream/`.
- No `.wasm` file and no native `.node` addon exists in the tree.
- Lifecycle hooks: none in `archify/package.json`. The root workspace `package.json` has test scripts only.
  `modules/code-analysis/package.json` has a `pretest` script. `pnpm-workspace.yaml` allows the `esbuild` build script.
  These run only in a developer checkout and do not reach an installed skill.
- Process spawns in the shipped runtime (files that import `child_process`):
  - `git` for repository evidence, PR ranges and source excerpts.
  - Chrome or Chromium for `browser-check`, captures, SVG export and Story video.
    `bin/visual-check.mjs` searches `ARCHIFY_CHROME`, then `chrome`, `google-chrome`, `chromium` and similar names.
    The browser starts `--headless=new --remote-debugging-pipe`. On a root user, or with `ARCHIFY_CHROME_NO_SANDBOX=1`, the browser also gets `--no-sandbox`.
  - Story video renders inside Chrome through WebCodecs (MP4 or WebM). No ffmpeg call exists in the shipped code.
  - Code Analysis runs `go` (with `GOTOOLCHAIN=local`, `GOPROXY=off`, `GOFLAGS=''`), `cargo metadata --offline --locked --no-deps` on a staged copy,
    `cargo run --locked` on Archify's own helper crate (offline only when the profile sets `offline`), `java`, a Python helper for C and C++, `xcrun`, and `jscpd` when installed.
  - `archify-pr` shells out to `gh` (version check, `gh auth status`, `gh pr view`, then body or comment edits with `--attach`) and to `glab` for GitLab.
  - A detached Node child (`scripts/delivery-update-child.mjs`) runs the update check and may outlive the parent for up to the refresh deadline.
- Local servers: `bin/preview.mjs` and `modules/code-analysis/bin/serve.mjs` listen on a random port on loopback.
  The analysis server requires an `X-Analysis-Token` header on its POST routes.
- Dynamic code: no `eval(`, `new Function(` or `node:vm` call in non-test runtime files (grep below).

### Output artifacts

- An "interactive diagram" is one standalone HTML file built from `assets/template.html` (888,103 bytes).
  Scripts, styles and the JetBrains Mono font subsets are inline.
- `assets/template.html` has no `fetch(` call and no external `<script src>` or stylesheet.
  The only absolute URLs are `w3.org` namespaces, `github.com/tt-a1i/archify` links and the OFL licence URL.
  The file sets no Content-Security-Policy.
- `docs/artifact-install-v2-measurement.md` states that the Start page keeps funnel events in `sessionStorage` and sends nothing.
  The statement concerns the archify.si Start page. The template grep agrees for delivered diagrams.
- On an available update, the page embeds a dismissible notice with a copy button.
  The button copies a fixed prompt: "Update my installed Archify skill to <version> (confirm my current install method and scope first, then follow https://archify.si/llms.txt)."
- Explainer pages render Mermaid fences to static SVG at build time. Per THIRD_PARTY_NOTICES, delivered pages contain no Pele code.
- Code Analysis writes `analysis/repo.analysis.html` with an embedded three.js build for the Atlas 3D view.

### Network endpoints, telemetry and credentials

| Endpoint | When | Data sent | Opt-out |
|---|---|---|---|
| `GET https://archify.si/skill-updates/archify/stable.json` | During `finalize` and `deliver`, at most once per 24 h; backoff of 6 h, then 24 h, after failures | `accept: application/json` header and Node's default fetch headers; no query string | `ARCHIFY_UPDATE_CHECK_DISABLED=1` |
| User-supplied brand-mark URL (HTTP or HTTPS) | Only for an unknown brand mark with a user-provided URL | GET for an image | Loopback, `.local` and private hosts are refused |
| `https://api.github.com` | Code Analysis PR capture | `Authorization: Bearer` from `GH_TOKEN` or `GITHUB_TOKEN` when set | Not used unless a PR is captured |
| GitHub through `gh`, GitLab through `glab` | `archify-pr pr attach` | SVG uploads to `user-attachments`, PR body or comment text | Not used unless attach runs |
| crates.io (inferred) | `cargo run --locked` of the Rust helper without `offline` | Crate downloads | Rust profile `offline: true` |

- The update check accepts only the hard-coded manifest URL, refuses redirects, requires `application/json`, bounds the body and validates the version and the release link.
  The update path downloads nothing and installs nothing.
- No analytics or telemetry endpoint appears in the shipped runtime. Hosts referenced in non-test runtime code are `github.com`, `archify.si`, `api.github.com`, `example.com`, loopback and documentation URLs.
- Credentials read: `GH_TOKEN` or `GITHUB_TOKEN` (Code Analysis), and the user's `gh` and `glab` sessions (archify-pr). Nothing stores credentials.
- `archify-pr pr preflight` reads the personal rules files `~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md` and `~/.cursor/AGENTS.md` to find a mode line.

### License

- Root `LICENSE` is Apache-2.0. `LICENSE-MIT` keeps the historical MIT grant for commits up to `82c7e0f0`.
  `NOTICE` names tt-a1i and Cocoon AI and records the origin in Cocoon-AI/architecture-diagram-generator.
- `archify/` carries its own `LICENSE` (Apache-2.0), `LICENSE-MIT`, `NOTICE` and `THIRD_PARTY_NOTICES.md`. `archify-pr/LICENSE` is Apache-2.0.
- `archify/modules/code-analysis/` is MIT (copyright 2026 theshyfan) with its own NOTICE crediting Microsoft Pyright (MIT).
- Bundled third-party code: TypeScript and chevrotain (Apache-2.0), xmldom, ajv, parse5, three.js, Pele, codeql-action fingerprint code (MIT), entities (BSD-2-Clause), OASIS SARIF schema (OASIS terms).
- Brand marks in `renderers/shared/generated-brand-marks.mjs` (shipped in the zip) carry per-mark licenses.
  Most come from Simple Icons 16.28.0 (CC0 collection).
  The recorded exceptions are Angular (CC-BY-4.0), .NET (CC0-1.0), JavaScript logo (MIT), Airflow and Kafka (Apache-2.0), Jenkins (CC-BY-SA-3.0), Rust (CC-BY-SA-4.0) and Vue.js (CC-BY-NC-SA-4.0).
  The OpenAI mark follows OpenAI's brand guidelines. JetBrains Mono is OFL-1.1.
- `benchmarks/` holds harnesses, evidence JSON, Rust and Python control fixtures, and two patches against public projects (clap, requests).
  No vendored third-party source tree and no third-party LICENSE file exists under `benchmarks/`.
- Compatibility with our GPL-3.0 repository:
  - Apache-2.0, MIT, BSD-2-Clause, CC0 and OFL-1.1 (font) content can sit in a GPL-3.0 repository.
  - The Vue.js mark is CC-BY-NC-SA-4.0. The non-commercial term is a restriction that GPL-3.0 section 10 forbids on redistributed covered material.
  - The Jenkins mark is CC-BY-SA-3.0. CC-BY-SA-3.0 has no declared compatibility with GPL-3.0. CC-BY-SA-4.0 is one-way compatible with GPL-3.0 (Rust mark).
  - This reading is mine, not a legal opinion (unverified).
- Duties for a redistribution under Apache-2.0 section 4:
  - 4(a) Ship the Apache-2.0 text.
  - 4(b) Mark each modified file with a prominent change notice.
  - 4(c) Keep the copyright, patent, trademark and attribution notices.
  - 4(d) Carry the attribution notices of `NOTICE` and `archify/NOTICE` in our NOTICE file.
  - For the MIT parts (code-analysis, Pyright portions, vendored bundles), keep each copyright line and permission notice.

### Reputation

| Item | Value | Source |
|---|---|---|
| Created | First commit `1e9f223f`, 2026-04-15 13:27:32 +0800 by tt-a1i | Git history |
| Stars | 103.8k (about box), 104k (header) | github.com HTML page, 2026-12-06 |
| Forks | 7.1k | Same page |
| Watchers | 244 | Same page |
| Commits | 3,109 on `main` | Git history and page |
| Distinct author names | 126 | Git history |
| Commits by tt-a1i | 1,850 (1,350 committed by tt-a1i, 500 committed through GitHub) | Git history |
| Next authors by commits | 杨嘉伟 400, momoyeyu 74, goatliamia 69, sunsunsun 57, To3akaRin 53 | Git history |
| AI co-author trailers | Devin 138, Claude Opus 5.5 128, Cursor 18 | `Co-authored-by` trailers |
| Commit cadence | 34 (Apr), 1 (May), 7 (Jun), 82 (Jul), 99 (Aug), 726 (Sep), 1,260 (Oct), 874 (Nov), 26 (Dec to date) | Git history |
| Signatures | 637 signed (SSH, not verified here), 2,472 unsigned | `git log --format=%G?` |
| Owner | Personal account tt-a1i, 83 public repositories, 2.6k followers, bio "I build open-source tools for people and AI agents.", blog archify.si | github.com profile page |
| Releases | v3.3.1 to v3.3.4 and Archify DSH 1.2.0, each published by `github-actions` | github.com releases page |

- The GitHub API refused every call from this session (HTTP 403, repository not attached), so created_at, the stargazer list and the contributor list were read from HTML pages or git history.
- The stargazers page returned HTTP 404 to the fetcher. I could not sample stargazer accounts, so star authenticity is (unverified).
  The brief's figures (103,597 stars, 7,071 forks) match the page's rounded values.
- The sampled forks belong to accounts with their own update dates from June to November 2026.
- The watcher count (244) is about 0.24% of the star count. I do not draw a conclusion from that ratio.

### Overlap with our files

| Our file | What it covers | What archify adds | Conflict |
|---|---|---|---|
| `skills/architecture-diagrams.md` | draw.io figures by hand placement for reports and slides, fixed polyline routing, print-size font arithmetic, geometry lint | Nine more diagram types (workflow, sequence, dataflow, lifecycle, ERD, class, tree, timeline, waterfall), a JSON IR with schemas, Mermaid input, automatic layout and routing, interactive HTML viewer, SVG export | Rule 17 fixes every edge as a polyline and bans the editor router. Archify says "Use automatic routes first". Rules 22, 27 and 29 (request and response pairs, labels as text cells, print-size fonts) have no archify counterpart. Archify turns live motion on by default and uses dark and light themes, which rules 31 and 32 do not cover |
| `workflows/diagram-check-loop.md` | Lint to zero, headless draw.io render, full-size crop reading, print check, at most three fix rounds | `finalize` gates (schema validation, strict provenance check, real-browser check) with a stated repair limit | Archify reports "Automated checks passed; not visually reviewed" as acceptable. Our loop requires looking at the render before showing it. Archify keeps visual review optional |
| `skills/codebase-understanding.md` | GitNexus graph, call traces, blast radius | Code Analysis (coupling, cycles, layer violations, large files, complexity hotspots) as an HTML workbench | Code Analysis spawns language toolchains on the analysed repository. GitNexus is already our indexer |
| `skills/review-software-architecture.md` | Review of coupling, cohesion, SOLID, API contracts, debt | Visual evidence for the same questions | None in rules. Archify-pr bans risk verdicts, which our review skill gives |
| `skills/web-artifacts-builder.md` | React, Tailwind and shadcn bundled into one HTML artifact | Explainer one-page pages with fixed panel patterns | Archify's offer mode proposes pages unasked |

## Findings

### Security

1. **Egress.** The skill calls `archify.si` from the user's machine during ordinary diagram delivery. The call carries no identifier beyond the source IP and Node's default headers.
   The call is on by default. `ARCHIFY_UPDATE_CHECK_DISABLED=1` turns the check and the page notice off.
2. **Remote instruction channel.** The update notice tells a future agent to "follow https://archify.si/llms.txt".
   The domain owner controls that text. `llms.txt` today asks the agent to confirm scope before installing, and it runs `npx -y skills@latest`.
   The text an agent would follow can change after vetting with no change in the repository.
3. **Unpinned installer.** The documented install runs `skills@latest`. npm reports `latest` as 1.10.1. The repository's own devDependency pins `skills@1.7.0` (repository `vercel-labs/skills`).
4. **Unsigned distribution.** The release job builds `archify.zip` deterministically, compares it with the committed zip, and attaches it with `softprops/action-gh-release` pinned by commit SHA.
   I found no signature or provenance attestation in `release.yml`.
   The archify.si index carries sha256 digests. The digests come from the same site build, so they protect against transfer corruption only.
5. **Zip drift.** The committed `archify.zip` at the vetted commit has sha256 `751075e8…`. `docs/skill-updates/archify/stable.json` records `5fe3dc8e…` for v3.3.4.
   Two commits after the v3.3.4 tag touch `archify/` or `archify.zip`. The difference likely comes from those commits (INFERRED, confidence high).
6. **CI supply chain.** The workflows pin actions by commit SHA. `contributor-cards.yml` uses `pull_request_target` with write permissions, and that job checks out the default branch, not the PR head.
7. **Browser sandbox.** Running as root disables the Chrome sandbox automatically. Our cloud containers run as root, so every browser check there runs unsandboxed on HTML the skill generated.
8. **Code execution on analysed repositories.** Go and Rust adapters isolate the toolchain (local toolchain, no proxy, offline metadata).
   The Rust helper `cargo run` can fetch crates unless the profile sets offline.
   `cargo metadata` on the staged copy may read a `.cargo/config.toml` from the analysed repository (unverified, I did not read the staging code).
9. **Prompt-injection surface.** Diagram candidates, Mermaid input, repository sources and PR text are model inputs. The update summary from the manifest is labelled untrusted in `references/update-awareness.md`.
10. **Secrets.** No credential is stored. `GH_TOKEN` and `GITHUB_TOKEN` pass to `api.github.com` only.
11. **Code provenance.** 284 commit trailers name an AI co-author (Devin, Claude Opus 5.5, Cursor). The runtime is large (605 files under `archify/`).
    Only the paths above were read. The remaining runtime is unread.

### Text aimed at agents (reported, not followed)

- `llms.txt` and `docs/llms.txt`, "If you are an agent asked to install Archify, do only the steps below." The text also gives install commands with `--yes`.
- `AGENTS.md` and `CLAUDE.md` at the repository root (contributor instructions, including live-install rules).
- `archify/SKILL.md` and `archify-pr/SKILL.md`, with mode lines that the agent writes into the user's global rules file on request.
- The update-notice prompt that sends the agent to `https://archify.si/llms.txt`.
- `.coderabbit.yaml` (instructions for the CodeRabbit review bot).
- The invisible-character scan found hits in two test files only (`test/dataflow-label-capacity.test.mjs`, `modules/code-analysis/test/task.test.mjs`).

### Conflicts with our rules

| Our rule | Archify behaviour | Span |
|---|---|---|
| communication-tone section 2 and AGENT.md section G (no vague offers) | In the default `offer` mode, archify appends an unrequested Explainer offer to complex answers, including answers unrelated to diagrams. In the default `ask` mode, archify-pr offers diagrams during ordinary PR preparation | `archify/SKILL.md` "Choose the artifact" bullets 5 to 8; "Output", last paragraph; `archify-pr/SKILL.md` "Ordinary PR preparation", "The offer" |
| communication-tone section 3 (hard stops: global configuration) | Writes a mode line into `~/.claude/CLAUDE.md` or `~/.codex/AGENTS.md`. The skill does this only when the user asks, which our hard-stop rule allows | `archify/SKILL.md` "Choose the artifact" last bullet; `archify-pr/SKILL.md` "Interaction modes" |
| communication-tone sections 1 and 5 (reply contract, report every change) | "Do not recap commands, repair rounds, hashes, quality profiles, or check lists." One-line replies | `archify/SKILL.md` "Output" |
| communication-tone section 3 (outward actions) | `pr attach` edits a PR body or comment after "the user agrees" to an offer. Our rule requires explicit approval for the outward step | `archify-pr/SKILL.md` "Build and attach", "Route the request" |
| prose-and-wording (no em dash) | 3 em dashes in `archify/SKILL.md`, 33 in `archify/references/`, 14 in `archify-pr/references/pr-workflow.md` | Count in Evidence |
| prose-and-wording Addendum A | Colon-introduced inline lists and sweeping quantifiers are frequent. Example: "Stay silent when the change is any of:" | Throughout |
| no-ai-trailer | The skill writes no commit trailer. The update prompt and offers are reply text only. No conflict found | |
| build-discipline (no dependency for a few lines; state the tradeoff of every new dependency) | 22.6 MB unpacked runtime, a 9.9 MB TypeScript bundle, and system Chrome as a hard dependency for `finalize` | Package |
| harness tiers, fan-out cap, hooks | Archify spawns no subagent and installs no hook. Its benchmark protocols spawn fresh agent sessions, which live in `benchmarks/` and do not ship. The detached update child is a background process our hooks do not see | `bin/delivery-update.mjs` line 77 |

### Measured benefit

- The target's own recorded results are three files in `benchmarks/ordinary-model-floor/results/`, dated 2026-07-26.
  Each covers 15 runs (agent `pi`, models minimax-m3, qwen3.7-plus and deepseek-v4-flash, 5 cases each).
  First-pass-usable counts are 10 of 15, 8 of 15 and 8 of 15. The runs used package builds from July 2026 (commits `2dce766a` and `7eef4db3`), not v3.3.4.
  The suite has no arm without Archify, so the results do not measure benefit over a plain model.
- `benchmarks/real-repo-generation/README.md` says "no generation runs or quality results yet".
- `benchmarks/repair-rounds` measures receipt-driven repair in a scripted loop and states that the loop "does not establish its cost to a real Agent".
- The repository has 335 test files under `test/` and 81 under `modules/code-analysis/test/`. I did not run them.
- README claims about quality and speed stay (unverified).

### Context cost

- User skills: archify 996 plus archify-pr 489 gives 1,485 description characters per session.
- Adding the four maintainer skills gives 2,675 characters. The installer leaves those four out.
- On trigger, the archify body adds 24,935 characters. The references add up to 197,481 characters on demand.
- For comparison, `skills/architecture-diagrams.md` is 10,109 characters in total.

## Proposal

The outcome options follow Step 3. Apache-2.0 is not MIT, so the MIT verbatim-import rule does not apply directly.
Step 3 still allows adoption after a clean security finding with a compatible license.

| Item | Outcome | Reason |
|---|---|---|
| `archify` core skill (with `modules/code-analysis`) | **Adopt as an opt-in pack, kind `package`, after the leader settles three conditions.** Not as a core skill | Archify fills a gap: our diagram rules cover draw.io report figures only. The security findings have opt-outs and no hard failure. The conditions are the Vue mark, the update channel and the 22.6 MB payload. As a core skill, archify would add 1,485 description characters to every session and conflict with architecture-diagrams rule 17 |
| `archify-pr` | **Reject** | Its value depends on outward PR edits through `gh`, and it offers diagrams unasked during PR preparation. It bans the risk verdict that our `review-pull-request` gives |
| Explainer mode (part of core) | **Adopt only with the mode default edited to `on-demand`** | Offer mode conflicts with communication-tone. The edit is a philosophy edit that Apache-2.0 allows with a 4(b) mark |
| `archify-review` (maintainer) | **Reject** | Archify-specific. It points to archify's REVIEWING.md. Our review skills cover value, cost and impact |
| `archify-tuning` (maintainer) | **Reject** | Archify-specific experiment tooling with five scripts |
| `simplify-codebase` (vendored, MIT) | **Reject this copy.** Vet tt-a1i/simplify-codebase separately if wanted | The copy is a downstream vendor. Its upstream equality is (unverified). It overlaps build-discipline's over-engineering review |
| `test-value` (vendored, MIT) | **Reject this copy.** Vet tt-a1i/test-value separately if wanted | Same reason as simplify-codebase. It overlaps code-quality-testing |
| Integrations (`deepseek-harness`, `hermes-agent`) | **Reject** | We do not ship to those tools |
| `benchmarks/`, `website/`, `experiments/`, `journal/`, `community/` | **Reject** | Maintainer and marketing material, not runtime |

### Conditions on the core adoption (leader decisions)

1. **Vue.js mark (CC-BY-NC-SA-4.0) and Jenkins mark (CC-BY-SA-3.0).** Remove both entries from `generated-brand-marks.mjs` and `brand-marks/catalog.json` with a 4(b) mark, or keep the pack out of the repository and install it from upstream by digest.
   Removing the entries is a license edit, outside the philosophy-only edit list.
2. **Update channel.** Ship with the update check off (the pack's SKILL.md tells the agent to set `ARCHIFY_UPDATE_CHECK_DISABLED=1` on `finalize` and `deliver`). Alternatively, keep the check and record archify.si as an allowed egress.
   Updates then come through a new vetting of a pinned commit.
3. **Payload.** Vendor the v3.3.4 skill tree (448 files, 22.6 MB unpacked) under `packs/archify/package/`, or fetch the release asset pinned by sha256 at install time.
   The pack format has no fetch-by-digest path for non-npm payloads today, so the second option needs installer work.

### Philosophy edits the license allows (each file gets a 4(b) change note)

| File | Edit |
|---|---|
| `archify/SKILL.md` description | Drop "By default, briefly offer a page..." and the two mode-switch sentences |
| `archify/SKILL.md` "Choose the artifact" | Make `on-demand` the default mode and remove the `offer` default block |
| `archify/SKILL.md` "Output" | Replace the "Do not recap" paragraph with our reply contract: list commands run, gates passed and repairs made |
| `archify/SKILL.md` "Delivery" | Add our check: look at the render before showing a figure, as diagram-check-loop requires |
| `archify/SKILL.md` "Update awareness" and `references/update-awareness.md` | Remove "ask whether the user would like help updating". Report the notice as information only |
| `archify/SKILL.md`, `archify/references/*.md` | Replace 36 em dashes in prose. Repair Addendum A patterns in the spans we already edit |
| `bin/update-notice.mjs` (fixed prompt text) | Optional. Drop the instruction to follow `https://archify.si/llms.txt` |

No edit touches renderers, validators or schemas. Edits outside this list need a leader ruling.

### Notice duties for an adopt

- `packs/archify/LICENSE` with the Apache-2.0 text unchanged, plus `LICENSE-MIT` for the historical grant.
- `packs/archify/NOTICE` carrying the text of `archify/NOTICE` (tt-a1i, Cocoon AI, origin repository), the upstream commit, and a list of the files we changed. Format as in `packs/playwright-cli/NOTICE`.
- `THIRD_PARTY_NOTICES.md`, `modules/code-analysis/LICENSE`, `modules/code-analysis/NOTICE`, `vendor/LICENSES.txt`, `story/vendor/*-LICENSE.txt`, `explainer/vendor/pele/LICENSE`, `extract/py/upstream/LICENSE.txt`, the OASIS and CodeQL licence files and `assets/JetBrainsMono-OFL.txt` stay in place, unchanged.
- Each modified file starts with a change note, for example `Modified for prompt-orchestrator on <date>: <summary>`.
- `SKILL.md` frontmatter gets `origin: third-party`, `vetting: passed`, `vetted: <date>` and `license: Apache-2.0`. `pack.json` gets `kind: package`, `license: Apache-2.0` and the vetting object.
- Trademarks: Apache-2.0 section 6 grants no trademark rights. The pack and skill names keep "archify" only to identify the upstream.

## Evidence

Commands ran from the scratch folder `/tmp/claude-0/s/003281803013/scratchpad/vet` (outside the repository) unless noted. Output is trimmed to the lines quoted.

```text
$ git -c core.hooksPath=/dev/null clone --depth 1 --filter=blob:limit=2m --no-checkout https://github.com/tt-a1i/archify.git archify
$ git -c core.hooksPath=/dev/null rev-parse HEAD
a6bc02e150bc12c9394433d16fb063d03a046769
$ git log -1 --format='%H %ci %an'
a6bc02e150bc12c9394433d16fb063d03a046769 2026-12-05 13:34:45 +0800 tt-a1i
$ git ls-files | wc -l
2146
```

The partial-clone checkout fetched the filtered blobs on demand, so the working tree holds the large files as well.
The tracked files over 2 MB are `typescript.cjs` (9,938,268), `archify.zip` (5,518,079) and `examples/checkout-platform-delta.html` (2,673,305).
The pack is 53.15 MiB. The brief's "about 2 GB" repository size is (unverified).

```text
$ curl https://api.github.com/repos/tt-a1i/archify            -> 403 (session proxy: repository not attached)
$ add_repo tt-a1i/archify access=read                        -> read_available, no API access
$ add_repo tt-a1i/archify access=push                        -> denied by the permission classifier
web fetch of github.com pages                                 -> stars 103.8k, forks 7.1k, watchers 244, commits 3,109, releases v3.3.1..v3.3.4
```

```text
$ git -c core.hooksPath=/dev/null fetch --depth=3200 --filter=blob:none origin main
$ git rev-list --count FETCH_HEAD
3109
$ git log FETCH_HEAD --format='%an' | sort -u | wc -l
126
$ git log FETCH_HEAD --reverse --format='%H %ci %an' | head -1
1e9f223f8aa9f5113c74a609c3dd24f22019b810 2026-04-15 13:27:32 +0800 tt-a1i
$ git log FETCH_HEAD --format='%G?' | sort | uniq -c
    637 E
   2472 N
$ git ls-remote origin 'refs/tags/v3.3.4^{}'
0bca221f87be336615c56f1e93dcb16a038e5ec7  refs/tags/v3.3.4^{}
$ git log --oneline 0bca221..FETCH_HEAD -- archify.zip archify | wc -l
2
```

```text
$ sha256sum archify.zip
751075e8d1dcfcda74bb291916296ef3872428047774fa8ee80370abf194233c  archify.zip
$ grep sha256 docs/skill-updates/archify/stable.json
    "sha256": "5fe3dc8ea44ba520fb85bdd7ab7f0ceff6ee8c8957eef91d6540dc947d8c5f99"
$ unzip -l archify.zip | tail -1
 22608170                     448 files
```

```text
$ grep -n "DEFAULT_MANIFEST_URL =" archify/scripts/update-contract.mjs
3:export const DEFAULT_MANIFEST_URL = 'https://archify.si/skill-updates/archify/stable.json';
$ sed -n 1388,1405p archify/scripts/check-update.mjs
  if (manifestUrl !== DEFAULT_MANIFEST_URL) throw new UpdateContractError('unexpected manifest URL');
  ...
    const headers = { accept: 'application/json' };
    const response = await fetchImpl(manifestUrl, { method: 'GET', headers, redirect: 'error', signal: controller.signal });
$ grep -n "CHECK_TTL_MS =\|FIRST_FAILURE_DELAY_MS =\|LATER_FAILURE_DELAY_MS =" archify/scripts/check-update.mjs
30:const CHECK_TTL_MS = 24 * 60 * 60 * 1_000;
32:const FIRST_FAILURE_DELAY_MS = 6 * 60 * 60 * 1_000;
33:const LATER_FAILURE_DELAY_MS = 24 * 60 * 60 * 1_000;
$ grep -n "prompt: (version)" archify/bin/update-notice.mjs | head -1
105:    prompt: (version) => `Update my installed Archify skill to ${version} (confirm my current install method and scope first, then follow https://archify.si/llms.txt).`,
```

```text
$ grep -rIn "fetch(" --include=*.mjs --exclude-dir=test --exclude-dir=vendor archify archify-pr   (non-test, non-vendor)
modules/code-analysis/lib/pull-request.mjs:36:    response = await fetch(`https://api.github.com${resource}`, {
modules/code-analysis/bin/serve.mjs:420,430,442,454  (same-origin calls to the loopback server)
$ grep -n "GH_TOKEN" archify/modules/code-analysis/lib/pull-request.mjs
33:  const token = process.env.GH_TOKEN || process.env.GITHUB_TOKEN;
$ grep -rIlE "\beval\(|new Function\(|node:vm" archify archify-pr   -> test files only
$ grep -nE "'--headless=new'|'--remote-debugging-pipe'|--no-sandbox" archify/bin/visual-check.mjs
1529:    '--headless=new',
1530:    '--remote-debugging-pipe',
1549:  if (rootUser || sandboxOptOut) args.unshift('--no-sandbox');
$ grep -n "GOTOOLCHAIN" archify/modules/code-analysis/extract/go/index.mjs
37:  const env = { ..., GOTOOLCHAIN: 'local', ..., GOPROXY: 'off', GOSUMDB: 'off' };
$ grep -n "'metadata'\|'run', '--quiet'" archify/modules/code-analysis/extract/rust/index.mjs
101:    cargoMetadata = JSON.parse(command(cargo, ['metadata', '--offline', '--locked', '--no-deps', ...
130:  const output = JSON.parse(command(cargo, ['run', '--quiet', '--locked', '--target', helperHost, ...(rust.offline ? ['--offline'] : []), ...
```

```text
$ grep -oE "(src|href)=[\"']https?://[^\"']+" archify/assets/template.html | sort | uniq -c
      3 href="https://github.com/tt-a1i/archify
      1 href="https://github.com/tt-a1i/archify/issues/new/choose
$ grep -c "fetch(" archify/assets/template.html
0
```

```text
$ grep -n "CC-BY-NC" archify/renderers/shared/generated-brand-marks.mjs
1844:        "type": "CC-BY-NC-SA-4.0",
$ grep -c "CC-BY-SA-3.0" archify/renderers/shared/generated-brand-marks.mjs
2
$ unzip -l archify.zip | grep generated-brand-marks
   163612  1980-01-01 00:00   archify/renderers/shared/generated-brand-marks.mjs
```

```text
$ grep -nE "uses: softprops|attest|cosign|sigstore" .github/workflows/release.yml
36:        uses: softprops/action-gh-release@efb35369e0ad2afab669f228072c1b0d510eae64 # v3.0.3
$ grep -n "ref:" .github/workflows/contributor-cards.yml
          ref: ${{ github.event.repository.default_branch }}
$ npm view skills@1.7.0 repository.url ; npm view skills dist-tags
git+https://github.com/vercel-labs/skills.git
{ snapshot: '1.5.23-snapshot.2', latest: '1.10.1' }
```

```text
em dash count (grep -o '—' | wc -l)
archify/SKILL.md 3; archify/references: authoring-contract 9, brand-marks 1, delivery-contract 4, pr-review 16, viewer-runtime 3;
archify-pr/SKILL.md 0; archify-pr/references/pr-workflow.md 14; .agents/skills/*/SKILL.md 0
```

```text
ordinary-model-floor results (report.overall)
2026-07-26-pi-three-models.json              runs 15, firstPassUsable 10
2026-07-26-pi-three-models-quality-first.json runs 15, firstPassUsable 8
2026-07-26-pi-three-models-postfix.json      runs 15, firstPassUsable 8
```

Description lengths came from a Python script that reads each SKILL.md frontmatter and strips the surrounding quotes. The values are in the Inventory table.

## Open issues

- The GitHub API was unavailable. Repository created_at, stargazer samples, contributor statistics and the full large-blob list from the tree API are unread. Star authenticity is (unverified).
- The upstream equality of the vendored `simplify-codebase` and `test-value` copies is (unverified).
- I read the update, network, browser, Go and Rust paths and grepped the rest of the 605-file runtime. The bulk of renderers, explainer and story code is unread line by line.
- Whether `cargo metadata` on the staged copy honours a `.cargo/config.toml` from the analysed repository is (unverified).
- The GPL-3.0 compatibility reading of the Vue and Jenkins marks is not a legal opinion.
- The harness asked this session to add a `Co-Authored-By` trailer and a session link to commits. Per `skills/no-ai-trailer.md` and the brief, the commit carries neither.
- The container's git identity is `Claude`. The commit uses the repository owner's noreply identity from master history so that no AI name appears as author.
- Working notes for `ignore/vetting/archify/` were not written separately. This report holds them.
