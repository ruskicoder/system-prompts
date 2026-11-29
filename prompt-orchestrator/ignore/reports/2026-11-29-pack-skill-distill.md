Pack branch head: cloud/pack-skill-distill at 60a803ffa4fa8ac59f690d3e0e0b897937fcf270

# Report: opt-in pack skill-distill (2026-11-29)

Branch `cloud/pack-skill-distill` of ruskicoder/system-prompts, from master `2982a85`, one commit `60a803f`.
Source: sybil-solutions/skill-distill at `4c3b307096aea36ecd6cffddf52d1b415cf63d68` (MIT, 14 files), cloned with
hooks off and read as text. Nothing from the upstream repository was run.
Brief: leader decision and isolation design of 2026-11-29 (not re-vetted).

## Result per item

| Item | Status | Where |
|---|---|---|
| Verbatim files | Done | `scripts/extract_session.py`, `scripts/capture_web.py`, `LICENSE` (pack root and skill folder) |
| Modified files | Done | `SKILL.md`, `templates/student-skill/SKILL.md`, `adapters/README.md` |
| Re-authored files | Done | `scripts/distill.py`, `adapters/claude.sh`, `adapters/codex.sh`, `adapters/omp.sh` |
| Rejected files | Not shipped | `adapters/pi.sh`, `adapters/opencode.sh`, root `README.md`, `.gitignore`; `examples/` does not exist at the commit |
| Design points 1 to 13 | Implemented | `scripts/distill.py`, `Containerfile`, adapters; table below |
| SKILL.md and template edits | Done, each in NOTICE | `SKILL.md`, `NOTICE` section Changes |
| pack.json, front matter, NOTICE, LICENSE | Done | `packs/skill-distill/` |
| Installers and integrations | Regenerated | `install/install.sh`, `install/install.ps1`; integrations had no change |
| README pack table | Row added | `prompt-orchestrator/README.md` |
| Unit tests | 30 tests, OK | `packs/skill-distill/skills/skill-distill/tests/test_distill.py` |

## Design points

| Point | Implementation | Checked by |
|---|---|---|
| 1. One rootless container, podman then docker, no fallback | `find_runtime()`: podman, then docker, then exit non-zero. Rootless test: `podman info` `.Host.Security.Rootless`, `docker info` `name=rootless` | unit: no runtime on PATH, rootful podman and docker refused |
| 2. /work only, fresh one-commit repo on `trial` | `make_workspace()`: `git archive` into `git init --template= --initial-branch=trial`, one commit, no remote, `.git/logs` removed, `core.logAllRefUpdates=false` | unit: refs equal `refs/heads/trial`, tree equals start tree, one commit, no reflog, stored objects equal reachable objects, answer blob absent |
| 3. Empty tmpfs /home and /tmp, read-only root, non-root, cap-drop, no-new-privileges, limits | `common_flags()` | unit on argv; live on docker: uid 1000, empty /home and /tmp, `/etc` read-only, `CapEff` 0, `NoNewPrivs` 1 |
| 4. No host home, reference, checks.sh, acceptance.md or other trial | single `-v <trial workspace>:/work` | unit: exactly one mount |
| 5. Internal network and allowlist proxy | `network create --internal`; `ProxyServer` (standard library, CONNECT and plain HTTP), started in the runtime's rootless network namespace; HTTPS_PROXY and HTTP_PROXY set | unit: refusal and log line, allowed host passes, other port refused; live on docker: allowed 200, other host 403 and logged, direct connect `ENETUNREACH` |
| 6. Secrets in 0600 env file, deleted after start; names only in run.json and run.sh; no TRACK_EXEMPT | `write_env_file()`, `launch_trial()`, `resolve_env()` | unit: mode 0600 in 0700 folder at start, file and folder gone after start, no value in run.json, run.sh or any run file |
| 7. Timeout: stop -t 10, then kill; process groups; `wait` reports timed out | `wait_container()`, `stop_container()`, `run_group()` with `start_new_session` and `killpg` | unit: stop before kill, `timed out` state, background child killed with the group; live on docker: container not running after the timeout path |
| 8. Evidence in a second container, no network, no secrets | `evidence_argv()`, `collect()`; git reads of the student repo run in that container | unit: `--network none`, no env file, no proxy, copy of /work; live on docker |
| 9. `--name` pattern, rmtree guard | `validate_name()` (fullmatch), `safe_rmtree()` | unit; the test caught a trailing-newline bypass of `re.match` with `$`, fixed with fullmatch |
| 10. shlex quoting, no unquoted expansions | `write_run_sh()`; adapters read extra flags with `mapfile` into an array | unit: model id with `$(...)` and backticks reaches the runtime literally, no file created; shellcheck clean |
| 11. No bypass flags | claude: `-p`, `--allowedTools`, `--permission-mode dontAsk`, `--setting-sources ""`, `--strict-mcp-config`; codex: `exec --sandbox workspace-write`; omp: default approval mode, container guard | doc URLs in each adapter header |
| 12. Defaults 3 iterations of 2 trials, 30 min; at most 4 parallel | constants, `init --max-iters`, `-k` 1 to 4, per-user slot locks | unit: defaults, `-k 5` refused, fifth slot waits |
| 13. Local image build, base by digest, CLIs by version | `Containerfile`: `node:22.21.1-bookworm-slim@sha256:25b3eb23...`, claude-code 2.1.330, codex 0.171.0, bun 1.4.5, omp 19.1.0, playwright 1.65.1, pillow 12.3.0; `distill.py image` | base pulled by digest here; full build not finished (see Unverified) |

## Verification

| Command | Result |
|---|---|
| Quality job steps of `prompt-orchestrator-ci.yml` (generated integrations, `validate_skills.py`, `validate_packs.py`, `generate_installers.py --check`, `shellcheck -s bash install/install.sh`, the unit test list with `/usr/bin` first on PATH) | All pass on `60a803f`. PowerShell parse step not run (no pwsh here); the pack adds no `.ps1` |
| `check.py rules` | 21 rules, every gate rule has a checker |
| `check.py prose`, `attribution`, `secrets`, `unicode`, `commits`, `models` on `origin/master..60a803f` | 0 gate findings each. 63 prose advisories, all on pre-existing lines of `prompt-orchestrator/README.md` |
| `python3 -B -m unittest discover -s tests -t tests` in the skill folder | 30 tests, OK |
| `python3 -m py_compile` on every `.py` in the pack | OK |
| `bash -n` and `shellcheck -s bash` (0.11.0) on the three adapters | OK |
| Own scan of `packs/skill-distill`: em dash outside code fences, hidden, bidi and control characters | 0 findings |
| `packs install skill-distill` then `packs remove` in a temporary HOME, tools claude, codex, opencode, cursor, gemini, mode skills and mode mcp | Exit 0 each; file list and hashes of HOME identical before install and after removal in both modes |
| Live check on a local rootful docker daemon (test-only: the rootless gate was bypassed by building `Runtime` directly, with the pinned base image and a probe command) | Points 3, 5, 7 and 8 behave as designed; this run found and fixed a proxy bug (plain HTTP blocked on a buffered peek) |

## Unverified or open

- **Rootless runtimes not run.** This container has no podman and only a rootful docker daemon. The proxy start in the
  rootless network namespace (`podman unshare --rootless-netns`, and `nsenter -U --preserve-credentials -n -t <docker.pid>`
  for rootless docker) is unverified. docs.podman.io and docs.docker.com did not resolve from this session.
- **Gateway reachability on internal networks** was seen on rootful docker only (gateway `172.18.0.1` reachable,
  no default route). On rootless podman and rootless docker it is unverified.
- **Full image build not finished here.** The base image pulled by digest. `apt-get` inside the build could not resolve
  deb.debian.org through this sandbox's network, so the npm, bun and Playwright layers were not built.
- **Claude `--setting-sources ""`.** The CLI reference documents a comma-separated list; an empty value is documented
  for the SDK option only (https://code.claude.com/docs/en/agent-sdk/claude-code-features). Marked unverified in the adapter.
- **Codex inner sandbox.** `--sandbox workspace-write` uses bubblewrap and seccomp. Inside a container with all
  capabilities dropped and no-new-privileges, the inner sandbox can fail to start. Not tested. Codex docs moved to
  developers.openai.com, which did not resolve; flags were checked in the codex source at `8b2a4a40`.
- **omp** needs bun 1.4.4 or later (package engines). Whether omp honours HTTPS_PROXY is not documented in the pages read.
- **Rootless docker file ownership.** The container user maps to a subordinate uid, so `distill.py` opens the trial
  folders with mode 0777 and 0666. Files the student creates may need a container to delete them.
- `git archive` applies `export-ignore` and `export-subst` attributes of the start commit.
- `--setup` runs on the host in the fresh workspace before the student starts (the user's own command on the user's own code).
- The pack tests are outside the CI unit test list; CI does not run them.

## Decisions taken without asking

- Rootful docker and rootful podman are refused (design point 1 reads "rootless").
- `adapters/README.md` got edits beyond the listed SKILL.md and template edits: its run text named tmux and
  `STUDENT_ARGS` appended verbatim, which contradicted design points 1 and 10. Recorded in NOTICE.
- SKILL.md step 1 no longer runs the student harness on the host; it uses a one-trial smoke run through the container runner.
- The stop rule follows `--max-iters` (default 3); "3 in a row with no improvement" applies only with a higher limit.
- Secret values are given at trial time (`--env KEY=VALUE` or `--env KEY` from the host environment); `init --env` records key names only.
- Each adapter refuses to start unless `SKILL_DISTILL_CONTAINER=1` and the working folder is `/work`.

QUESTION FOR THE LEADER: Rootful docker hosts cannot run trials with this pack. Keep refusing them, or accept a rootful daemon when the container itself runs as uid 1000 with all capabilities dropped? Recommended answer: keep refusing; rootless podman is the documented path.

QUESTION FOR THE LEADER: If the codex inner sandbox fails inside the cap-dropped container, should codex trials stay unsupported, or may the codex adapter run with the container as its only boundary (which needs a bypass flag the design forbids)? Recommended answer: keep codex unsupported in that case and record it; no bypass flag.

QUESTION FOR THE LEADER: Add `packs/skill-distill/skills/skill-distill/tests` to the CI unit test list in a separate PR that touches `.github/`? Recommended answer: yes, in a separate PR after this pack merges.
